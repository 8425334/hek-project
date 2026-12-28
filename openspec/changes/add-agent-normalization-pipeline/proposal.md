## Why

HEK 当前对支持的 Agent 平台的管理是碎片化的：Agent 注册表（`adapters/agents/registry.py`，7 个）与 Desktop 多处硬编码表（5 个）漂移；root entry、平台 Skills/commands、OpenSpec schema、MCP 配置、治理 hooks、遗留 Skill 清理分别由 `engine/onboarding/agent_mcp.py`、`agent_hooks.py`、`platform_skills.py` 与 `onboarding/service.py` 实现，并在 onboarding、repair、migration 三处重复拼装，reason/适用 agent/漂移判定不一致；除 Claude 外其他 Agent 没有确定性的治理 hooks 却无处暴露能力差异；项目内同时使用多个 Agent 时无法归一化，只能按 `.hek/state/onboarding.json` 的单个 `agent` 管理；MCP server 没有 Agent 配置漂移的发现与调度能力，Agent 只能通过 `hek_project_check`/`hek_repair_diagnose` 间接感知问题且需要人工发起。

参考 `docs/refactor-baseline.zh.md` §1.3（支持的 Agent 平台）、§2.2（安装/升级/卸载/修复）、§2.5（Engineering Skill 与 Agent）与 §3.2/§8.1（adapters/ 与 engine/ 目录职责）。本变更把 Agent 管理收敛为数据驱动的描述符 + 统一归一化管线（漂移检测 → 归一化计划 → Desktop 确认 → 事务应用 → 校验），并让 MCP server 作为编排者惰性自动发现漂移、生成项目级确认请求；首批稳定覆盖 `claude`、`codex`、`opencode`、`cursor`、`gemini` 五个 Agent。

## What Changes

- **Agent 描述符单一数据源**：扩展 `adapters/agents/registry.py` 为五个稳定 Agent 的完整描述符（root entry 模板映射、skill/command 路径、OpenSpec schema 资产、MCP 配置适配器与路径、hooks 能力与设置路径、启动 argv 配方、探测命令、`managed` 标记）。`workbuddy`/`trae-work` 保留兼容解析但不纳入归一化与 Desktop 稳定选择器。
- **Core 统一归一化引擎**：新增 `engine/agent_management/`，对显式传入的 Agent 集合（或按项目证据检测到的受支持 Agent 集合）计算规范化漂移模型（每个 Agent 的能力矩阵、findings、目标文件/动作），复用现有路径安全与 `Plan → Confirm → Apply → Receipt`（`plan_id` 快照绑定、备份、回滚、回执）。漂移类别统一覆盖：managed root entry、平台 Skills/Claude commands、OpenSpec schema、HEK MCP 配置、治理 hooks（按能力矩阵，仅 Claude 为原生，其余 `unsupported` 不伪造配置）、遗留 engineering Skill 副本、无效配置（manual finding，不破坏性覆盖）；共享 `AGENTS.md` 去重，未带 HEK 标记的用户 root entry 与无效 JSON/TOML 配置保持保留/仅报告。
- **安装/维护流程接入同一管线**：`onboarding.build_plan`、upgrade/reinstall、`repair.diagnose`、`migration.service.build_migration_plan` 改为消费统一归一化引擎计算 Agent 相关期望文件与 findings，移除重复拼装；保持既有 plan 输出、finding id/code、升级/修复行为与测试兼容（旧 helper 可保留薄导出）。
- **运行时 Agent 归一化**：`environment.agents` 返回描述符（capabilities、launch 配方、`managed` 标记）；Desktop 的 `services/agent_cli.py`、`environment_service.py`、`onboarding_service.py`、`components/onboarding/wizard.py`、`pages/agent_session_controller.py` 不再维护重复的 Agent 字面表，统一消费 Core 描述符（UI 图标映射只保留 id→资产）。
- **MCP 编排者自动发现漂移并生成请求**：MCP server 在 `initialize` 与受限节流的 `tools/call` 之后（按参数中的项目根/cwd 惰性推断，无后台线程）调用只读漂移检测；仅对已安装且非 legacy 的项目、仅对受支持且被检测到证据的 Agent，按漂移 fingerprint 去重，必要时取代旧 pending 请求，生成项目级（不绑定会话）的新 `desktop_requests` 操作 `agent.normalize`；同 fingerprint 的终态请求（rejected/cancelled/failed/approved）抑制重复生成；编排失败 fail-open，绝不影响 MCP 工具结果，也绝不写项目文件（只写全局请求队列与事件）。
- **Desktop 确认与执行**：`request_flow.py` / `desktop_request_service.py` / `components/desktop_requests/dialog.py` 支持 `agent.normalize` 请求，展示按 Agent 分组的 findings/动作摘要；用户 Confirm 后通过 Desktop channel 调用 `agent.normalize.plan`（快照绑定 `plan_id`）与 `agent.normalize.apply`（事务备份/回滚/回执）；确认时漂移已变化则以 `agent.drift-changed` 失败并刷新/等待下一次编排请求。`workspace-scope` 聚合待处理请求的行为扩展到该操作。
- **API/MCP 暴露与边界**：新增只读 API `agent.status` 与 MCP 工具 `hek_agent_status`（返回描述符、按 Agent 漂移 findings、受影响动作摘要与 pending 请求）；`agent.normalize.plan` / `agent.normalize.apply` 为 Desktop channel only，MCP 不暴露任何归一化写工具。新增诊断码 `agent.drift-changed`、`agent.normalize-failed`、`agent.unsupported`，既有 `onboarding.*` 诊断码保持兼容。
- **指引与文档**：更新 MCP server instructions、handoff 提示、onboarding guide 与 Core-hosted engineering Skill（新增 `references/agent-normalization.md`）说明 Agent 不得直接改写受 HEK 管理的 Agent 配置、漂移由 MCP 自动上报到 Desktop 确认、可通过 `hek_agent_status` 查看状态；同步 README、`docs/refactor-baseline.zh.md`、`docs/desktop-v2-ui.md`。

## Capabilities

### New Capabilities

- `agent-normalization`: 五个稳定 Agent 的单一描述符数据源、统一漂移检测模型与能力矩阵、安装/维护流程复用统一管线、事务化归一化 Plan/Apply（Desktop channel only）、MCP 编排者惰性自动发现与 `agent.normalize` 请求生成/去重/抑制规则、只读 `hek_agent_status` 与 Desktop 确认执行/展示。

### Modified Capabilities

- `onboarding-migration-desktop`: 初始化、升级/重装、修复与迁移计划的 Agent 相关文件与 findings 必须由统一归一化管线生成，保持既有只读检查、计划确认、备份回滚与 GUI-only 边界。
- `workspace-scope`: 工作区范围的待处理请求聚合与确认对话框覆盖 `agent.normalize` 请求（展示 findings、Desktop Confirm 执行归一化 Plan/Apply、事件刷新）。

## Impact

- Core：`adapters/agents/registry.py`；新增 `engine/agent_management/`（漂移模型、能力适配器、plan/apply）；改造 `engine/onboarding/service.py`、`agent_mcp.py`、`agent_hooks.py`、`platform_skills.py`、`engine/repair/service.py`、`engine/migration/service.py`；`engine/desktop_requests.py`（新增 `agent.normalize` 操作、参数校验、fingerprint 去重/终态抑制辅助）；`mcp/tools.py`（`hek_agent_status`）、`mcp/server.py`（惰性编排与 instructions）、`api/server.py`（`agent.status`、`agent.normalize.plan/apply`、`environment.agents` 扩展）；`contracts/diagnostics.yaml`；`assets/engineering/**`、`assets/guides/**`、`assets/templates/root/**`；README 与测试。
- Desktop：`services/agent_cli.py`、`environment_service.py`、`onboarding_service.py`、`desktop_request_service.py`、`pages/request_flow.py`、`pages/agent_session_controller.py`、`components/onboarding/wizard.py`、`components/desktop_requests/dialog.py`、`i18n.py`、离屏测试。
- 数据：不新增项目内持久化契约或项目事实文件；漂移报告为只读 API 响应；新增全局请求队列中的 `agent.normalize` 记录（沿用请求记录 schema v1）；归一化 apply 复用既有 plan/receipt/backup 结构，并在 `onboarding.json` 不变的前提下记录回执；事件新增 `agent.normalized`。
- 兼容性：`workbuddy`/`trae-work` 保留在注册表解析中但不参与归一化；既有 onboarding/repair/upgrade/migration 的 finding 码、plan 结果与测试保持兼容；Desktop 稳定 Agent 选择器仍为 5 个。
- 版本：Core 与 Desktop 均需按规则 bump 版本。
