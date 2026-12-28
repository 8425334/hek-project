# Design

## Design Summary

把当前分散在 `adapters/agents/registry.py`、`engine/onboarding/agent_mcp.py`、`agent_hooks.py`、`platform_skills.py`、`onboarding/service.py`、`repair/service.py`、`migration/service.py` 以及 Desktop 多处字面表中的 Agent 管理逻辑，收敛为三层：

1. **描述符层**：`adapters/agents/registry.py` 成为五个稳定 Agent（`claude`、`codex`、`opencode`、`cursor`、`gemini`）的唯一数据源，声明每个平台的能力、资产路径、MCP/hooks 适配器、启动配方与探测命令；Desktop 只消费描述符，不再维护重复列表。
2. **归一化管线层**：新增 Core `engine/agent_management/`，对目标 Agent 集合计算规范化漂移模型（findings + desired actions），并复用既有 `Plan → Confirm → Apply → Receipt` 生成快照绑定的归一化计划与事务应用。onboarding/upgrade/reinstall/repair/migration 全部改为消费该管线，消除三处重复拼装。
3. **MCP 编排层**：MCP server 在 `initialize` 与受限节流的 `tools/call` 之后惰性检测当前项目漂移；检测到漂移时在全局 `desktop_requests` 队列生成项目级 `agent.normalize` 请求（按漂移 fingerprint 去重/取代/抑制），不写项目文件、不绑定会话、失败不影响工具结果。Desktop 聚合该请求并向用户展示 findings，确认后通过 Desktop channel 执行 `agent.normalize.plan` + `agent.normalize.apply`。

## Scope and Constraints

- In scope: 五个稳定 Agent 的描述符与能力矩阵；统一漂移模型与多 Agent 证据检测；资产类别（managed root entry、平台 OpenSpec Skills/Claude commands、OpenSpec schemas、MCP 配置、治理 hooks 能力、遗留 engineering Skill 副本、无效配置 manual finding）；onboarding/upgrade/reinstall/repair/migration 改造复用；`agent.status` / `agent.normalize.plan` / `agent.normalize.apply` API；MCP `hek_agent_status` 与惰性自动请求编排；`desktop_requests` 新操作 `agent.normalize` 及其 Desktop 对话框/控制器/服务/事件处理；Desktop 运行时 Agent 列表/探测/启动/图标消费 Core 描述符；诊断码、Skill/指引/文档、Core 与 Desktop 测试及版本 bump。
- Out of scope: `workbuddy`/`trae-work` 的归一化、MCP 配置或 hooks 适配；为未验证的平台臆造 hooks/权限配置格式；Agent 运行时权限系统的重写；多 Agent 并行会话编排；Desktop 之外（CLI/API 非 Desktop channel）的归一化写入入口；把归一化请求做成会话绑定（`user.prompt` 式）请求；后台线程/常驻守护进程轮询；新增持久化契约文件或项目事实文件。
- Constraints: 初始化/维护写入仍 GUI-only（Desktop channel）；归一化 apply 必须走 Plan → Confirm → Apply → Receipt（`plan_id` 快照绑定、操作锁、备份、失败回滚）；不覆盖项目事实与未带 HEK 标记的用户文件；无效 JSON/TOML 配置只报告 manual finding，不破坏性写入；Core 零第三方运行时依赖；Desktop 遵循分层/意图信号/i18n/异步序号规则；MCP 编排只写全局请求目录与事件，fail-open；未知/未支持 Agent fail-closed 为 `agent.unsupported` 且不产生动作；项目未安装（无 `.hek/VERSION`）或需要 legacy 迁移时不参与自动编排；受保护控制面与审批边界不变。
- Assumptions: 五个 Agent 现有配置格式与资产位置（`.mcp.json`、`.cursor/mcp.json`、`.gemini/settings.json`、`opencode.json`、`.codex/config.toml`、各 `skill_root`、`.claude/commands/opsx`、`.claude/settings.json`）为已验证事实，不新增未验证平台格式；写终端/Detect 使用的启动配方等价于现有 Desktop `agent_cli.py` 行为（`cursor` 桌面模式传 `prompt or project_path`，`opencode` 为 `run <prompt>`，其余为 `<prompt>`）；Desktop 服务可直接懒加载 `hek_core`（现有约定）或经 API 缓存描述符，两种方式语义一致；MCP stdio 进程生命周期内节流状态仅存内存，重启后首次 `initialize` 会重新检测（可接受，因为去重/抑制由请求队列持久化）。

## Current State

- 注册表：`adapters/agents/registry.py` 定义 `AgentSpec(id,label,kind,command,root_file,skill_root,openspec_tool,aliases)` 与 7 个 Agent；`api/server.py::environment.agents` 只返回原始字段；Desktop `services/agent_cli.py`、`environment_service.py`、`onboarding_service.py`、`components/onboarding/wizard.py`、`pages/agent_session_controller.py`、`components/tool_icons.py` 各自维护 5 个 Agent 字面表，与 Core 漂移。
- 资产逻辑：`onboarding/service.py::build_plan` 内联 `_root_entry_file`/`_root_entry_template`（模板仅 `root/claude.md.tmpl`、`agents.md.tmpl`、`gemini.md.tmpl`）、拼装 `platform_skill_files(agent)`、`openspec_schema_files()`、`desired_agent_mcp_settings(root, agent)`、`desired_claude_hook_settings(root, agent)`、`legacy_engineering_skill_dirs(root)` 并生成私有 `Action`；`repair/service.py::diagnose` 与 `migration/service.py::build_migration_plan` 重复同样的拼装并各自定义 finding id/reason；`desktop_request_service.py::execute` 只处理 `approval.apply` 与 `onboarding.install`（onboarding 走向导）；`request_flow.py` 忽略 `user.prompt` 之外的会话请求并只识别人工触发的 `approval.apply`/`onboarding.install`。
- MCP：`mcp/server.py` 只做协议分发，`initialize` 与 `tools/call` 不触发任何项目检查；`mcp/tools.py` 无 Agent 状态/漂移只读工具；`engine/desktop_requests.py` 的 `OPERATIONS` 仅 `onboarding.install`、`approval.apply`、`user.prompt`、`requirement.draft`，且 `request_flow`/服务端对未知操作直接失败。
- 迁移/升级口径：`migration` 仅支持记录的单个 `effective_agent`；`agent_hooks` 仅 Claude 适用；`agent_mcp` 对 `workbuddy`/`trae-work` 不适用；`platform_skills` 对 Claude 额外安装 `.claude/commands/opsx/*`；项目同时存在多个 Agent 目录时只有记录的单个被归一化，其余仅被清理遗留 engineering 副本。

- Entry points: `hek-core/src/hek_core/adapters/agents/registry.py`、`engine/onboarding/service.py`（`build_plan`、`check_installation`、`handoff`）、`engine/onboarding/agent_mcp.py`、`agent_hooks.py`、`platform_skills.py`、`engine/repair/service.py`、`engine/migration/service.py`、`engine/desktop_requests.py`、`mcp/server.py`、`mcp/tools.py`、`api/server.py`、`hek-desktop/src/hek_desktop/services/agent_cli.py`、`environment_service.py`、`onboarding_service.py`、`desktop_request_service.py`、`pages/request_flow.py`、`components/onboarding/wizard.py`、`pages/agent_session_controller.py`。
- Current owners: Core 拥有 Agent 文件期望、合并策略与事务写入；Desktop 拥有选择、展示与触发；MCP 仅提供工具/资源接口；`desktop_requests` 拥有 MCP→Desktop 的持久化请求队列。
- Evidence: `hek-core/tests/unit/test_adapters.py`、`test_agent_mcp.py`、`test_agent_hooks.py`、`test_onboarding.py`、`test_upgrade.py`、`test_mcp.py`、`test_desktop_requests.py`；`hek-desktop/tests/test_gui_offscreen.py`；`openspec/changes/core-host-engineering-skill/design.md`（MCP-only Agent 接口与 `.hek/kit/**` 逻辑路径）；当前未提交变更 `add-requirement-draft` / `add-workflow-profiles`（Desktop channel 与会话绑定模式）。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    Desc[adapters/agents/registry.py 描述符] --> AM[engine/agent_management 统一归一化引擎]
    Assets[assets/templates + openspec + engineering] --> AM
    AM --> Onb[onboarding / upgrade / reinstall]
    AM --> Rep[repair]
    AM --> Mig[migration]
    AM --> API[api/server.py agent.status / agent.normalize.plan/apply]
    API --> Desk[Desktop 服务/控制器/请求对话框]
    MCP[mcp/server.py 编排钩子 + hek_agent_status] --> AM
    MCP --> Req[engine/desktop_requests agent.normalize 队列]
    Req --> Desk
    Desk --> API
    Desc --> EnvAPI[environment.agents]
    EnvAPI --> Desk
    AM --> Kernel[kernel plan_store / apply / backup / receipt]
```

依赖方向：`adapters.agents`（纯数据）→ `engine/agent_management`（域逻辑 + 各能力适配器）→ 安装/维护引擎、API、MCP；Desktop 只依赖 Core 暴露的描述符/API 与请求队列，不反向定义 Agent 规则；`desktop_requests` 不反向依赖归一化引擎的具体实现（请求参数校验保持轻量，执行在 Desktop 服务端）。MCP 编排器只依赖 `engine/agent_management` 的只读检测与 `desktop_requests` 的请求创建/去重接口，不依赖 Desktop。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `adapters/agents/registry.py` | 五个稳定 Agent 的描述符（路径、模板、MCP/hooks 能力、launch 配方、探测命令、`managed` 标记）；别名解析保持兼容 | — | 文件写入、漂移判定、Desktop 展示逻辑 | modify |
| `engine/agent_management/`（新增：`model.py`、`adapters/*`、`service.py`、`plan.py`） | 目标 Agent 集合解析与证据检测；期望文件计算（root entry/skills/commands/schema/MCP/hooks/legacy cleanup）；漂移模型与 fingerprint；归一化 Action 生成；plan/apply 事务封装；事件发出 | registry、assets、kernel、onboarding 既有合并器 | 初始化向导 UI、MCP 协议、持久化契约扩展 | add |
| `engine/onboarding/agent_mcp.py` / `agent_hooks.py` / `platform_skills.py` | 保留为底层适配器/薄导出（既有 inspect/desired/helper API 兼容），由管线统一调用 | registry、assets | 独立拼装整项目 plan、重复定义漂移模型 | modify |
| `engine/onboarding/service.py`、`engine/repair/service.py`、`engine/migration/service.py` | 调用统一管线计算 Agent 相关期望/actions/findings，保持既有 plan 输出与调用语义 | agent_management、kernel | Agent 期望/合并规则 | modify |
| `engine/desktop_requests.py` | 新增 `agent.normalize` 操作与参数校验；按项目/fingerprint 查询 pending 与终态请求的辅助接口；事件 | events、registry | 漂移检测本身、执行归一化写入 | modify |
| `mcp/server.py`（编排钩子） | `initialize` 与节流后的 `tools/call` 触发惰性漂移检测与请求生成；编排异常 fail-open；instructions 更新 | agent_management、desktop_requests | 协议外写项目文件、后台常驻线程 | modify |
| `mcp/tools.py` | 新增只读 `hek_agent_status`；不新增归一化写工具；工具 schema 与说明 | agent_management、api | Plan/Apply 写入 | modify |
| `api/server.py` | 新增 `agent.status`（只读）、`agent.normalize.plan` / `agent.normalize.apply`（Desktop channel only）；`environment.agents` 返回描述符/capabilities/launch | agent_management、registry | UI 展示 | modify |
| `contracts/diagnostics.yaml` | 新增 `agent.drift-changed`、`agent.normalize-failed`、`agent.unsupported`；保留既有 `onboarding.*` 码 | — | 业务判定 | modify |
| Desktop `services/*`、`pages/*`、`components/*` | 消费 Core 描述符做探测/选择/启动/图标；处理 `agent.normalize` 请求（展示 findings、Confirm 执行 plan/apply、处理 stale drift、刷新）；i18n | Core API/服务、async_task | 定义 Agent 能力矩阵、直接写项目文件 | modify/add |
| `assets/engineering/**`、`assets/guides/**`、`assets/templates/root/**` | `references/agent-normalization.md`、Skill/guide/handoff/MCP 指令 | — | 强制裁决（仅指引） | add/modify |

## Runtime Flows

```mermaid
sequenceDiagram
    participant A as Agent CLI + MCP stdio
    participant M as mcp/server.py 编排器
    participant N as engine/agent_management
    participant Q as desktop_requests 队列
    participant D as HEK Desktop
    participant C as Core API (Desktop channel)
    A->>M: initialize / tools/call(path=...)
    M->>N: detect_drift(root)（惰性、节流、fail-open）
    N-->>M: {fingerprint, agents, findings, actions}
    alt 有可修复/可执行漂移且未被抑制
        M->>Q: create/get agent.normalize 请求（项目级，params 有界）
        Q-->>M: pending request
    end
    M-->>A: 正常协议/工具响应（不变）
    D->>Q: 聚合 pending 请求
    D->>D: RequestDialog 展示按 Agent 分组 findings/动作摘要
    D->>C: agent.normalize.plan(path, agents, expected_fingerprint)
    C->>N: 重新计算净漂移 + 生成计划
    C-->>D: plan_id / actions / 或 agent.drift-changed
    D->>C: agent.normalize.apply(plan_id, confirm=true)
    C->>N: kernel apply_stored_plan（锁/备份/回滚/回执）
    N-->>C: receipt + agent.normalized 事件
    D->>Q: decide_request(approved, result={plan_id, receipt_id})
```

失败分支：项目未安装/legacy → 编排跳过；无可支持 Agent 或 recorded agent 不在五个稳定集合 → `agent.unsupported`（warning/不产生动作）；配置 JSON/TOML 无效 → manual finding，不生成破坏性 Action；用户拒绝/取消 → 请求进入 `rejected`/`cancelled`，同 fingerprint 不再自动生成；确认时漂移已变化 → `agent.drift-changed`（blocked），不写文件，Desktop 记录 `failed` 并刷新；apply 失败 → kernel 回滚并记录 `agent.normalize-failed`；MCP 编排内部异常被吞掉且不影响工具响应。

## Interfaces and Data

- **描述符**（`AgentSpec` 扩展或伴生 `AgentCapabilities` 数据）：对五个稳定 Agent 增加 `managed: bool`、`root_entry_template`（如 `root/claude.md.tmpl`）、`command_root`（仅 claude `.claude/commands/opsx`）、`mcp` 描述（`mode: "json-mcpServers"|"json-mcp"|"toml-block"`、路径、条目形状）、`hooks` 能力（`mode: "native"|"unsupported"`、设置路径、事件/命令）；`launch` 配方（argv 生成规则等价现有 `agent_cli.py`：`cursor` desktop 模式、`opencode` `run`、其他）；`probe` 命令。`environment.agents` 响应在兼容字段（`id,label,kind,command,available,root_file,skill_root,openspec_tool`）之外增加 `managed`、`capabilities`、`launch`；注册表仍可解析 `workbuddy`/`trae-work`，但 `managed=false`。
- **漂移模型**（只读，API 响应稳定键，不新增持久化契约）：
  `{status: "ok"|"blocked", project_root, kit_version, agents: [{id, label, detected, evidence: [...], managed, capabilities: {...}, status: "current"|"drift"|"manual"|"unsupported"}], findings: [{id, agent, category: "root_entry"|"platform_skills"|"openspec_schema"|"mcp"|"hooks"|"legacy_skill"|"config", status: "repairable"|"manual"|"info", code, target, message, remedy?}], fingerprint: "sha256:...", up_to_date: bool, actions_summary: [...]}`。`fingerprint` 对排序后的 `(agent, category, code, target, status)` 与 `KIT_VERSION`、期望资产摘要规范哈希；检测纯只读、无写入/事件。
- **目标 Agent 集合**：API/工具可传 `agents: [ids]`（去重、仅五个稳定集合，否则 `agent.unsupported`）；不传时安装/维护流程沿用既有单选语义（onboarding 用参数 agent、upgrade/reinstall/repair/migration 用 `onboarding.json` 记录的 agent），漂移编排使用「受支持且检测到证据」的集合 = 记录的受支持 agent ∪ 有任一证据的受支持 agent（证据：其 MCP 配置路径存在、其 skill_root 目录存在、其 root entry 文件存在、或 agent 特有目录）。绝不因归一化给无证据 Agent 创建配置。
- **资产规则**：沿用现有规则并对多 Agent 去重：`AGENTS.md` 由 codex/opencode/cursor 共享只生成一次；无 HEK 标记的已存在 root entry 保留（不产生同步动作，状态为保留/不阻塞）；`platform_skills` 对每个目标 Agent 安装其 `skill_root` 下 `openspec-*` Skill 与 Claude commands；OpenSpec schemas 两套项目级资产只计算一次；MCP 配置按描述符适配器合并用户设置（JSON 合并/TOML marker block）；hooks 仅 `mode=native` 的 Agent（当前仅 claude）安装/检查，其他 Agent 返回 `unsupported` 能力信息、不产生 findings/动作；遗留 engineering Skill 目录对所有五个 Agent 的 skill_root 检测并移除（保持现行为）；无效配置为 manual finding（`code` 复用 `onboarding.mcp-invalid` / `onboarding.hooks-invalid` 等既有码），不生成写入动作。
- **归一化 Plan/Apply**：`agent.normalize.plan({path, agents?, expected_fingerprint?})`（仅 Desktop channel）→ 重新检测漂移；若传入 `expected_fingerprint` 且与当前不一致返回 blocked `agent.drift-changed` 且不保存 plan；否则生成 `Action` 列表（create/sync/remove）并通过 `kernel.plan_store.save_plan` 保存（operation `agent.normalize`，快照绑定），返回 `plan_id`、findings、actions、fingerprint。`agent.normalize.apply({path, plan_id, confirm: true})`（仅 Desktop channel）→ `apply_stored_plan`（锁、备份、回滚、回执），成功后发出 `agent.normalized` 事件（含 `plan_id`、`receipt_id`、agents、fingerprint）。无漂移时 plan 返回 `up_to_date: true` 且空 actions。既有 `onboarding/upgrade/reinstall/repair/migration` 不经过新 API，仍由各自原有事务入口调用统一管线的期望/actions 计算。
- **MCP 编排**：`mcp/server.py` 维护进程内 per-root 上次检测时间（默认节流 300s，可注入测试 clock/间隔）；触发点 = `initialize`（以 `path` 参数或 cwd 作为候选根，仅当其为已安装项目）与 `tools/call` 完成后（从 arguments 的 `path`/`project_root`/`repo` 提取候选根，或使用 cwd；跳过无路径的纯资源类调用；节流内跳过；`hek_project_check`/`hek_onboarding_check`/`hek_repair_diagnose`/`hek_upgrade_apply`/`hek_repair_apply`/`hek_agent_status` 强制重新检测）。每次调用 `agent_management.detect_drift(root)`：若存在 repairable findings，计算 fingerprint，若队列中存在同 fingerprint 的任意请求（pending 或终态）则跳过；若存在不同 fingerprint 的 pending `agent.normalize` 请求则将其取消（actor `mcp-orchestrator`，error 标记 superseded）后再创建；创建 `create_request(root, "agent.normalize", params, requester="mcp-orchestrator")`，参数严格校验：`{agents: [supported ids], fingerprint, findings: [{agent, category, code, status, target}]}`，findings 最多 50 条、每条字段长度受限（无文件内容）。编排全程 try/except 吞错，不影响 MCP 响应。不绑定 Desktop session（项目级），`end_desktop_session` 不取消它。
- **`agent.normalize` 请求记录**：沿用 `desktop_requests` schema v1 与状态机 `pending → approved | rejected | failed | cancelled`；`decide_request` 对 approved 可携带 `{plan_id, receipt_id, agents}` 摘要（校验为简单 JSON 摘要）；`list_requests` 支持既有过滤；`get_request`/`list_requests` 不变。
- **MCP 工具**：新增 `hek_agent_status`（`path` 必填，可选 `agents`）只读返回漂移模型、能力矩阵摘要、当前相关 pending `agent.normalize` 请求摘要（request_id/status/fingerprint/findings 计数）；不暴露 plan/apply 写工具。`mcp/server.py` instructions 增加：Agent 不得直接改写受 HEK 管理的 `.mcp.json`/`opencode.json`/`.codex/config.toml`/`.cursor/mcp.json`/`.gemini/settings.json`/`.claude/settings.json`/skill 根下受管理文件，漂移由 MCP 自动上报并等待 Desktop 确认，可用 `hek_agent_status` 查看。
- **Desktop**：`services/agent_cli.py` 的 `agent_argv`/`agent_label` 与 `environment_service.OPTIONAL_AGENT_TOOLS`、`onboarding_service` 的 agent 列表、`wizard.py`、`agent_session_controller.py` 从 Core 描述符/`environment.agents` 派生；`tool_icons.py` 只保留 id→图标资产（含未知 id fallback）。`desktop_request_service.execute` 增加 `agent.normalize` 分支：校验请求并调用 Core `agent.normalize.plan`（携带请求 fingerprint 作为 `expected_fingerprint`）→ `agent.normalize.apply(confirm=true)`，成功 `decide_request(approved, result={plan_id, receipt_id, agents})`，漂移变化/失败则 `decide_request(failed, error=...)`；`request_flow.py` 打开请求对话框并展示按 Agent 分组的 findings 与动作预览（可复用 Core 只读 preview），确认后异步执行；`dialog.py` 增加 `agent.normalize` 标题/详情渲染；i18n 中英文齐全。
- **诊断码**：新增 `agent.drift-changed`（blocked）、`agent.normalize-failed`（blocked）、`agent.unsupported`（warning）；既有 `onboarding.skills-*`、`onboarding.hooks-*`、`onboarding.mcp-*`、`onboarding.legacy-skill-copy`、`openspec.schema-missing`、`configuration.invalid` 继续用于对应 finding，保证 repair/onboarding 既有测试与下游兼容。
- **兼容性**：公开 Python 模块/函数（`desired_agent_mcp_settings`、`inspect_agent_mcp`、`desired_claude_hook_settings`、`inspect_claude_hooks`、`platform_skill_files`、`inspect_platform_skills`、`legacy_engineering_skill_dirs`、`managed_skill_manifest`、`_root_entry_file`、`_root_entry_template` 等）保持可导入且语义不变（可由统一引擎委托或保留实现）；`onboarding.build_plan`、`repair.diagnose`、`migration.build_migration_plan` 的 Agent 相关 action/finding id/字段保持兼容；`environment.agents` 仅增字段；`desktop_requests` 既有操作行为不变。

## Quality and Operations

- Security and permissions：归一化写操作只经 Desktop channel（`_require_desktop`）与 `plan_id + confirm` 事务；MCP 不暴露写工具，自动编排只写全局请求目录（`<global>/requests/<project-key>/`）与项目事件日志，不写项目文件；请求参数 sanitize（枚举 agent、类别/代码/目标长度上限、无文件内容）；所有目标路径经 `normalize_posix`/`ensure_within`/`ensure_safe_target` 校验；不覆盖未带 HEK 标记的用户文件与无效配置；`workbuddy`/`trae-work` 与未知 agent fail-closed 为 `agent.unsupported`。
- Reliability：漂移检测与 fingerprint 为纯函数、确定性（排序输入）；plan 快照绑定目标文件内容，apply 时漂移变化触发 `plan.changed`/`agent.drift-changed`；请求生成按 fingerprint 去重，pending 取代与终态抑制避免重复请求风暴；MCP 编排异常隔离 fail-open；节流状态进程内仅内存，测试可注入时钟与节流间隔；无后台线程/常驻进程；请求队列沿用现有 200 文件上限清理。
- Observability：`agent.normalize` 请求沿用 `desktop_request` 事件（created/decided/cancelled）；apply 成功发出 `agent.normalized` 项目事件（plan_id/receipt_id/agents/fingerprint），Desktop 现有 `ProjectEventWatcher` 触发刷新；诊断码稳定可测试；回执/备份走现有 kernel receipt 与 backup 目录。
- Performance and capacity：漂移检测只读项目内少量小文件（Asset 文本/JSON/TOML），按 MCP 每根节流（默认 300s）与强制触发工具白名单执行；无新增轮询；Desktop 仅在收到请求时计算平面预览；请求记录大小有界（≤50 条 findings、字段截断）。
- UX / accessibility：Desktop 请求对话框按 Agent 分组展示 findings 类型/目标/严重级别与动作计数（无原始文件内容），Confirm/Decline 按钮带本地化说明，执行中显示进度与取消，失败展示诊断（含 `agent.drift-changed` 刷新提示）；所有新增文案中文/英文 i18n 且 `retranslate()`；未知 findings 类别有可读 fallback；不新增常驻页面。

## Delivery and Rollback

- Implementation order: (1) 扩展 `adapters/agents/registry.py` 描述符与 `environment.agents`，补 Core 描述符测试；(2) 新增 `engine/agent_management/`（模型、适配器、漂移、plan/apply）并把 onboarding/repair/migration 改为消费它，跑既有回归保持输出兼容；(3) `desktop_requests` 新增 `agent.normalize` 与去重/终态查询辅助，`mcp/server.py` 惰性编排与 `hek_agent_status`、API `agent.status`/`agent.normalize.plan/apply`；(4) Desktop 描述符消费与请求对话框/流/服务/i18n/离屏测试；(5) Skill/指引/文档更新；(6) 全量 Core/Desktop 测试、`openspec validate`、版本 bump。
- Migration / rollout：无项目数据迁移；既有项目在首次检测后若存在 drift 会在全局队列生成 `agent.normalize` 请求，由用户在 Desktop 确认后归一化；旧 helper 与既有 onboarding/upgrade/reinstall/repair/migration 入口不变；`workbuddy`/`trae-work` 项目仅显示不支持/不自动处理；`managed` 描述符在 Desktop 与 Core 同版本时生效。
- Rollback：回退描述符扩展、`engine/agent_management/`、三处流程改造、API/MCP 新工具/编排钩子与 Desktop 请求处理即可；已生成的 `agent.normalize` 请求在旧 Desktop 上属于未知操作会被忽略/无法执行（可以取消，不造成项目写入）；已应用的归一化文件通过标准备份/回执与 repair/upgrade 可恢复；`agent.normalized` 事件旧监听器忽略未知事件类型；无持久化 schema 回退负担。
- Stop conditions: 既有 onboarding/repair/upgrade/migration 回归测试出现行为变化（finding 码/plan action/输出结构）；MCP 编排导致工具响应延迟、异常或写入项目文件；Desktop 离屏测试/全量 Core 测试失败；受保护控制面或 Desktop-only 边界被绕过；`openspec validate` 失败。

## Decisions and Alternatives

### D1: 五个稳定 Agent 的描述符单一数据源，Desktop 不再维护字面表

- Choice: 扩展 `adapters/agents/registry.py` 描述符（含能力矩阵、MCP/hooks 适配器信息、launch 配方、probe、`managed`），Core `environment.agents` 返回完整描述符，Desktop 服务/控制器/向导/环境探测全部派生自描述符；`workbuddy`/`trae-work` 保留解析兼容但 `managed=false`，不参与归一化与稳定选择器；仅 UI 图标 id→资产映射留在 Desktop。
- Reason: 直接消除当前 Core 7 个 vs Desktop 5 个的漂移与五处重复字面表；为统一管线与运行时 launch 提供同一事实来源；用户明确首批只覆盖五个稳定 Agent。
- Alternatives: 保留 Desktop 字面表并从 Core 生成同步文件（仍会漂移且需要构建步骤）；把 `workbuddy`/`trae-work` 也纳入（缺少验证过的 MCP/hooks/命令适配，需臆造格式）。
- Consequences: `environment.agents` 响应字段扩展但仍向后兼容；Desktop 需接受描述符驱动并对缺失字段/未知 id 做 fallback；未管理 Agent 的既有行为只保留基础解析。
- Owner: `adapters/agents/registry.py`、`api/server.py`、Desktop `services/agent_cli.py` / `environment_service.py` / `onboarding_service.py`、`components/onboarding/wizard.py`、`pages/agent_session_controller.py`。

### D2: 统一归一化引擎覆盖资产期望与漂移模型，安装/维护流程复用且保持输出兼容

- Choice: 新增 `engine/agent_management/` 计算规范化期望/动作/漂移/fingerprint；onboarding、upgrade/reinstall、repair、migration 改为调用它，不再各自拼装；既有 `agent_mcp.py`/`agent_hooks.py`/`platform_skills.py` 保留为底层适配器或薄导出；现有 plan/finding id/code 保持兼容；旧 helper 可导入且行为不变。
- Reason: 消除三处重复拼装与不一致文案/适用范围；单一规则源保证 onboarding 安装、修复与自动归一化结果一致；兼容既有大量单测与 Desktop 依赖，降低回归风险。
- Alternatives: 只在新功能里新建一套管线而不改既有流程（继续双源漂移，不满足 D 需求）；彻底重写并改 finding 码/输出（破坏现有 UI/测试与外部消费者）。
- Consequences: 需要细致的等价性测试；内部模块结构变化但公开 API 兼容；未来新增资产类别只需在管线中扩展一次。
- Owner: `engine/agent_management/`、`engine/onboarding/**`、`engine/repair/service.py`、`engine/migration/service.py`。

### D3: 多 Agent 共存按证据检测归一化，能力矩阵诚实标注，不伪造平台配置

- Choice: 显式传入 `agents` 时按传入集合；自动编排使用「记录的受支持 agent ∪ 有任一证据的受支持 agent」；无证据 Agent 不创建配置；hooks 仅对 `mode=native`（当前 Claude）安装/检查，其他四个标注 `unsupported` 且仍依赖 MCP 治理与指引；未带 HEK 标记 root entry 保留、无效 JSON/TOML 为 manual finding、共享 `AGENTS.md` 去重。
- Reason: 支持项目内多 Agent 共存而不污染未使用的 Agent；无法验证 hooks 格式的平台不臆造配置（fail-closed/诚实能力矩阵）；保留既有用户文件与错误配置，避免破坏性覆盖。
- Alternatives: 对五个 Agent 全部创建配置/hooks（污染项目且可能生成错误格式）；仅管理记录的单个 Agent（不满足多 Agent 归一化）；覆盖无标记文件（违反项目事实不可静默覆盖）。
- Consequences: 非 Claude 的确定性文件级 hooks 仍缺失（由后续验证平台格式后扩展能力矩阵）；自动请求只针对检测到证据的 Agent；`agent.unsupported` 对未管理 Agent 显式可见。
- Owner: `engine/agent_management/`、`adapters/agents/registry.py`、`engine/onboarding/agent_hooks.py`。

### D4: 归一化写入仍只走 Desktop channel 的 Plan → Confirm → Apply → Receipt，MCP 只读

- Choice: 新增 `agent.status`（只读）、`agent.normalize.plan` 与 `agent.normalize.apply`（`_require_desktop`，`plan_id` 快照绑定 + `confirm=true`，复用 `apply_stored_plan` 锁/备份/回滚/回执）；MCP 仅新增只读 `hek_agent_status`，不提供任何归一化写工具；Desktop 确认请求时携带请求 fingerprint 作为 `expected_fingerprint`，漂移变化则 `agent.drift-changed` 阻塞且不写文件。
- Reason: 与现有初始化/需求创建/审批/模板升级边界一致，防止 Agent 自我改写治理配置（MCP/hooks/skill 配置）；plan 快照绑定避免确认的漂移与实际写入不一致。
- Alternatives: 暴露 MCP `hek_agent_normalize_apply(confirm=true)`（Agent 可绕过用户确认修改 MCP/hooks 配置）；允许 CLI/直接 API 写入（违反 GUI-only 维护与 Desktop channel 约束）。
- Consequences: 手动 Agent 会话只能通过自动队列/Desktop 触发归一化；API 测试需要模拟 Desktop channel；`agent.normalize` 请求结果绑定 receipt/plan 摘要。
- Owner: `engine/agent_management/plan.py`、`api/server.py`、`mcp/tools.py`、Desktop `services/desktop_request_service.py`。

### D5: MCP server 作为惰性编排者自动发现漂移并生成项目级请求，按 fingerprint 去重/取代/抑制

- Choice: MCP server 在 `initialize` 与受限节流的 `tools/call` 之后同步调用只读漂移检测（节流默认 300s，特定工具强制检测，无后台线程/守护进程）；仅已安装且非 legacy 的项目参与；存在 repairable findings 时，若队列中无同 fingerprint 的任何请求（含终态），则取消不同 fingerprint 的旧 pending `agent.normalize` 并创建项目级（非会话绑定）`agent.normalize` 请求，params 有界（agents/fingerprint/findings 摘要，无文件内容）；编排异常全部吞掉 fail-open；成功后发出既有 `desktop_request` 事件与 apply 后的 `agent.normalized` 事件。
- Reason: 满足“MCP server 作为编排者自动发现漂移并生成请求”且不要求常驻进程；惰性触发发生在每次 Agent 交互自然路径上；fingerprint 去重与终态抑制避免重复打扰/请求风暴，也保证用户拒绝后不会立即复现；不绑定会话使任何 Agent 会话的发现都能送达 Desktop。
- Alternatives: 后台线程定时轮询（增加生命周期/并发/资源问题，测试不确定）；每次工具调用无节流检测（延迟与 IO 抖动）；会话绑定请求（会话关闭即丢失，且手动 CLI 无法触发）；允许对同 fingerprint 反复生成（用户拒绝后骚扰）。
- Consequences: 若用户长期不打开 Desktop，请求停留在全局队列（容量受现有 200 文件上限保护）；MCP 进程重启后首次 initialize 会再次检测但被持久化去重/终态规则挡住；新漂移（文件或期望版本变化）产生新 fingerprint 才会重新请求；测试需注入时钟/节流间隔并隔离全局 HEK 目录。
- Owner: `mcp/server.py`、`engine/agent_management/`、`engine/desktop_requests.py`。

### D6: 不新增持久化契约文件，复用现有请求/计划/回执结构并新增有界漂移模型与诊断码

- Choice: 漂移模型为只读 API 响应稳定结构，不做持久化 schema；`agent.normalize` 请求沿用 `desktop_requests` schema v1 与状态机；plan/receipt/backup 复用 kernel 结构；新增诊断码 `agent.drift-changed`、`agent.normalize-failed`、`agent.unsupported`，finding 继续复用既有 `onboarding.*`/`openspec.schema-missing`/`configuration.invalid` 码。
- Reason: 避免为瞬态读模型增加迁移负担；请求/计划/回执已有契约与安全属性；保持既有 UI/修复诊断码兼容。
- Alternatives: 为漂移报告引入 `agent-normalize.v1.json`（无持久化必要，增加契约维护）；全部改用新诊断码（破坏兼容与现有测试）。
- Consequences: 漂移响应结构由单测锁定键名；请求参数校验在 `desktop_requests` 内联实现并有边界测试；诊断文档需同步新增码。
- Owner: `engine/desktop_requests.py`、`contracts/diagnostics.yaml`、`mcp/tools.py`、`api/server.py`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| 五个稳定 Agent 描述符/能力矩阵/启动配方与 `environment.agents` 兼容扩展 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "adapters or api" -v` | 描述符字段齐全、`workbuddy`/`trae-work` `managed=false` 且可解析、`environment.agents` 保留旧字段并新增 managed/capabilities/launch |
| 归一化引擎漂移模型/多 Agent 证据/fingerprint/能力矩阵/保留策略 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "agent_management or agent_normalize" -v` | 多 Agent 共享 AGENTS.md 去重、无标记 root entry 保留、无效配置 manual、非 Claude hooks unsupported 无动作、legacy skill 清理、fingerprint 确定性 |
| onboarding/repair/upgrade/migration 复用管线且输出兼容 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "onboarding or repair or upgrade or migration or agent_mcp or agent_hooks" -v` | 既有行为与 finding 码/plan 结果不变；所有流程 Agent 动作来自统一管线 |
| `agent.status` 只读、`agent.normalize.plan/apply` Desktop-only、快照/回滚/回执/事件 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "agent_normalize or api or mcp" -v` | 非 Desktop 被拒；plan_id 绑定；漂移变化 `plan.changed`/`agent.drift-changed`；apply 写失败回滚；`agent.normalized` 事件含 plan_id/receipt_id |
| `agent.normalize` 请求参数校验、状态机与去重/取代/终态抑制 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "desktop_requests" -v` | 越界/注入参数被拒；同 fingerprint 不重复；不同 fingerprint 取代旧 pending；rejected/cancelled/failed/approved 后同 fingerprint 不再创建；项目级非会话绑定 |
| MCP 惰性编排（initialize/tools-call 节流、强制工具、fail-open、不写项目文件）与 `hek_agent_status` | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "mcp" -v` | 注入时钟验证节流；已安装项目有漂移生成请求、无漂移/未安装/legacy 不生成；编排异常不影响工具响应；工具只读且 schema 无写入口 |
| Desktop 描述符消费与 `agent.normalize` 请求展示/确认/失败刷新/i18n | integration offscreen | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "agent or request or onboarding" -v` | 向导/环境探测/启动不再硬编码 Agent 列表；对话框展示 findings；Confirm 调 plan+apply 并记录 approved；漂移变化显示失败并刷新；中英文 `retranslate()` 通过 |
| 全量回归与仓库校验 | full suite | `python -m unittest discover -s hek-core/tests -t hek-core`；`cd hek-desktop && python -m unittest tests.test_gui_offscreen`；`openspec validate add-agent-normalization-pipeline --strict --no-interactive` | 全部通过；change 校验通过；按规则完成 Core/Desktop 版本 bump 与 versioning 测试 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 自动编排请求可能打扰用户或产生请求风暴/延迟 | 体验与性能 | fingerprint 去重、同 fingerprint 终态抑制、pending 取代、300s 节流与工具白名单、fail-open、无后台线程；离屏/单测注入时钟覆盖 | no |
| R2 | 非 Claude 四个 Agent 缺少文件级确定性 hooks | 治理仍依赖 MCP/提示而非进程内阻断 | 能力矩阵标注 `unsupported` 且不臆造配置；MCP instructions/handoff 明确；后续验证平台 hooks 格式再扩展 | no |
| R3 | 多 Agent 共享 `AGENTS.md` 或未带 HEK 标记 root entry 的期望冲突 | 可能误覆盖用户文件或重复动作 | 共享路径去重；未标记文件按既有保留语义不生成同步动作；仅带 HEK 标记文件同步；补专门测试 | no |
| R4 | 既有 onboarding/repair/migration 的 finding 码/输出由多处拼装迁移到单管线时行为漂移 | 现有测试/Desktop 依赖回归 | 先写等价性测试与统一 finding 表，再替换调用；保留旧 helper 导出与码；全量回归与 stop condition 门禁 | yes（实现前先列等价矩阵并在首个任务中验证） |
| R5 | Desktop `request_flow` 对 `agent.normalize` 的确认语义（plan 预览与 confirm 之间漂移变化） | 可能确认后失败或写入与展示不一致 | 请求携带 fingerprint → plan 校验 `expected_fingerprint` → 变化返回 `agent.drift-changed` 且不写；Desktop 显示失败并刷新；单测覆盖 | no |
| R6 | MCP `tools/call` 同步检测增加延迟 | Agent 交互体验 | 仅对含路径/相关工具触发节流检测、只读小文件、异常吞掉；性能测试覆盖节流路径 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [x] C1 确认推荐架构与组件边界（D1 描述符单一数据源；D2 统一引擎覆盖三处安装/维护流程；D3 多 Agent 证据检测与 hooks 能力矩阵）。
- [x] C2 确认接口、数据、兼容与迁移选择（D4 Desktop channel only + MCP 只读；D5 MCP 惰性编排/项目级请求/fingerprint 去重与终态抑制；D6 不新增持久化契约、复用现有请求结构）。
- [x] C3 确认交付、回滚、验证与残余风险（R2 非 Claude hooks 暂不支持、R3 共享 root entry 保留语义、R1 自动请求体验约束）。
- [x] C4 确认阻塞项 R4 的等价矩阵先行任务已接受，且无其他未决阻塞问题。
