## Why

HEK Desktop 工作区聊天的“辅助操作”弹层（需求创建、需求探索、代码分析）目前完全硬编码在 `hek-desktop/src/hek_desktop/components/lifecycle/agent_dock.py` 的 `_AUXILIARY_ITEMS`、`_AUXILIARY_BY_ACTION`、`_AUXILIARY_PROMPT_KEYS` 与 `i18n.py` 中，既不能动态启用/停用，也无法导入团队自己的排查能力。与此同时，公司内部问题排查需要一种可分发的能力包：写好符合 HEK 规范的 Skill（`SKILL.md` 说明 + 若干脚本，例如查询数据库、查询线上日志）后，直接导入 HEK UI 即可在 Agent 会话中被发现、读取并通过受控方式执行脚本。

HEK v2 已经具备实现该能力的基础（参见 `docs/refactor-baseline.zh.md` §2.5 Engineering Skill 与多 Agent、§24.8 MCP / 实时查询扩展预留、§28 HEK Desktop 原型设计与交互结果）：`engineering` Skill 由 Core 托管并仅通过 HEK MCP（`hek_skill_read` 与 `hek://skill/engineering/*` 资源）提供、不写入项目 Skill root；Desktop 会话（Claude SDK 与 ACP 驱动）显式注入同一个 `hek mcp` 服务；`desktop_requests` 已有 session 绑定的 `user.prompt` 交互队列；写入类操作已有 `Plan → Confirm → Apply → Receipt` 事务与快照绑定、备份、回滚、操作锁；`kernel/process.py` 提供无 shell、超时、截断、脱敏的子进程执行助手；`kernel/redact.py` 提供脱敏能力；`skill_audit.py` 已记录 `.hek/state/skill-events.jsonl` 审计事件。

缺口的是一套通用机制：Skill 包规范与有效 Skill 目录、外部 Skill 的导入/启停/卸载事务、受控脚本执行与审批、以及由 Skill 声明驱动的动态辅助操作目录。原有三个辅助操作也改为由内置 Skill 声明，使内置能力与外部 Skill 使用同一模型，不再维护两套来源。

## What Changes

- 新增 Core Skill 包规范 `skill-pack.v1`（`contracts/schemas/skill-pack.v1.json`）与 `engine/skills`：包清单校验（`schema_version`、`name`、`version`、`description`、`entry`、`scripts[]`、`actions[]`）、保留名与命名空间、路径白名单、体积/文件数/扩展名/符号链接限制、digest 计算与防篡改。
- 新增内置 Skill `workspace-actions`（`hek-core/assets/skills/workspace-actions/`，含 `manifest.yaml`、`SKILL.md`、`references/requirement-create.md|requirement-explore.md|code-analysis.md`），以 `actions` 声明原有三个辅助操作 `workspace-actions.requirement_create`、`workspace-actions.requirement_explore`、`workspace-actions.code_analysis`，保留现有标题/描述 i18n key、图标（`add_task`/`explore`/`code`）与顺序（10/20/30）；prompt 引导 Agent 通过 `hek_skill_read(skill="workspace-actions", path="references/...")` 读取对应流程说明。`engineering` Skill 的现有 manifest、资源 URI 与校验保持兼容，不迁移。
- 新增 Core 有效 Skill 目录：内置资产（`engineering` + `assets/skills/*`）+ 全局 `<global>/plugins/skills/<name>/` + 项目 `<project>/.hek/plugins/skills/<name>/`，优先级 project > global > builtin；启停状态与 digest 记录在全局 `<global>/v2/skills.json` 与项目 `.hek/skills.yaml`；被禁用、非法或被篡改的包不进入目录并给出诊断，不影响其他 Skill。
- 新增 Core 导入事务 `engine/skills/service.py`：`skill.import.plan/apply`、`skill.set-enabled.plan/apply`、`skill.remove.plan/apply`，支持目录或 zip 源（在仓库外临时目录解压校验），遵守 Plan → Confirm → Apply → Receipt（`plan_id` 快照绑定、备份、回滚、操作锁、回执），同名同版本不同 digest 需显式确认更新；全局作用域复用 `global_gates_root()` 同类全局计划根模式。
- 扩展 HEK MCP：新增 `hek_skill_list`；泛化 `hek_skill_read(skill, path)`（缺省 `skill="engineering"` 保持向后兼容）；新增 `hek_skill_run(skill, script, arguments, path)`；资源扩展为 `hek://skill/<name>` 与 `hek://skill/<name>/<relative>`；更新 MCP `INSTRUCTIONS` 说明已导入 Skill 的发现与执行方式。
- 新增 Core 受控脚本 Runner `engine/skills/runner.py`：首期仅支持 `runtime: python`（使用 `kernel/process.py::python_executable()`），无 shell、参数经临时 JSON 文件作为唯一 argv 传入、`cwd` 为项目根、超时与输出字节上限、`kernel/redact.py` 脱敏（含已注入的凭据值）、环境变量仅基础集合 + 清单声明的 `env_required`（来源宿主环境或 `<global>/secrets/<skill>.env`，缺失即 `skill.env-missing` 阻断）；`risk: write` 脚本必须经当前 Desktop 会话绑定的 `user.prompt` confirm 审批（两段式：先返回 pending 与 `request_id`，Agent 轮询 `hek_desktop_request_status`，确认后凭 `approval_request_id` 执行且指纹匹配、单次消费），手动 CLI 无有效 Desktop 会话时返回 `desktop.channel-unavailable`。
- 扩展 `engine/skill_audit.py`：新增 `run`、`run-failed`、`run-denied` 事件并纳入 `skill_metrics` 聚合；事件只记录脚本 id、退出码、耗时、是否截断/脱敏等元数据，不记录明文输出与凭据。
- 新增 Core 辅助操作目录 `engine/chat_actions`：有效动作目录完全由已启用 Skill 的 `actions` 聚合而成（不再有独立 builtin 动作表），动作 id 为 `<skill_name>.<action_id>`；解析本地化标签（内置用 `i18n_key` 由 Desktop `tr()` 解析，外部包用内联多语言映射并回退 `en`）、`prompt` 模板变量（`{input}`、`{project}`、`{project_name}`、`{root}`、`{workspace}`、`{language}`）、`when` 条件（首期 `project_markers`、`agent`、`language`）、`order` 排序与动作级启停覆盖；v1 `kind` 仅支持 `prompt`，其他 `kind`（如未来的 `run`）在校验期拒绝并保留扩展位。
- Desktop：`AgentDock` 移除 `_AUXILIARY_ITEMS`/`_AUXILIARY_BY_ACTION`/`_AUXILIARY_PROMPT_KEYS` 与静态弹层构建，新增 `set_auxiliary_actions(actions)` 动态重建弹层（空目录不弹层、超过 3 项可滚动/换行且不裁切、未知图标回退、`retranslate()` 更新全部文案、保留既有选择/发送/清空与弹出定位行为）；`WorkspaceChatController` 通过新增 Qt-free 服务异步加载/刷新动作目录（`async_task.submit` + 单调序号，上下文含 root、项目、workspace、agent、语言），在会话/项目/语言/设置变更后刷新并处理已选动作失效；新增 `components/settings/skills_section.py` 与 `pages/skills_controller.py`，在 `SettingsDialog`（`SettingsNav` 新增一节）提供 Skill 与扩展管理：列表展示内置/全局/项目 Skill 及来源、版本、脚本、`env_required`、贡献动作与启用开关，导入流程选择 zip 或目录 → 预览计划（文件、脚本、risk、env、动作、冲突）→ 确认 → 应用 → 回执摘要并刷新，卸载同样走计划确认；缺失环境变量仅警告不阻塞导入；全部文案 i18n 且 `retranslate()`，组件只发意图信号。
- API/CLI：新增 `skill.catalog`、`skill.import.plan/apply`、`skill.set-enabled.plan/apply`、`skill.remove.plan/apply`（沿用 `api-envelope.v1`）与 `hek skills list|import|enable|disable|remove` CLI 子命令，与 Desktop 共用同一 Core 引擎函数；现有 `skill.verify`、`skill.record-event`、`skill.metrics` 保持不变。
- 扩展点（本次不实现）：动作 `kind: run` 直接执行卡片与参数表单、`runtime` 白名单扩展（node/shell 等）、`when` 条件扩展、更多内置 Skill。快捷提示按钮（`_QUICK_PROMPTS`：解释/下一步/检查）本次不改。
- 非破坏性：现有三条辅助操作界面标题、描述、图标与顺序保持不变；`hek_skill_read(path=...)` 旧调用保持可用；`hek://skill/engineering` 与 engineering Skill 资产/校验保持可用；无项目数据迁移。内部 API 变化（非用户数据不兼容）：移除 `agent_dock.py` 静态常量，动作 id 由未限定值（如 `requirement_create`）改为限定值（`workspace-actions.requirement_create`）；若有外部脚本直接调用 `AgentDock.set_auxiliary_action("requirement_create")`，需改用限定 id（已记录的对话事件不持久化动作 id，无需迁移）。

## Capabilities

### New Capabilities

- `skill-packs`: Skill 包规范与有效 Skill 目录、内置 `workspace-actions` Skill（承载原三个辅助操作）、导入/更新/启停/卸载事务与 digest 校验、MCP `hek_skill_list`/`hek_skill_read`/`hek_skill_run`、受控脚本执行与审计、写风险脚本审批、资源 URI、Core API/CLI 契约。
- `chat-auxiliary-actions`: 由已启用 Skill 的 `actions` 聚合的辅助操作目录（本地化、prompt 模板展开、`when` 条件、排序与动作级启停）、Desktop `AgentDock` 动态弹层与选择/发送语义、控制器异步加载与刷新、设置页 Skill 与扩展管理及导入流程、v1 仅 `kind: prompt` 的扩展位。

### Modified Capabilities

- 无。本次全部为新增能力；既有 capabilities 的规范行为不变，现有 `hek_skill_read` 调用兼容性由 `skill-packs` 的 ADDED Requirements 约束。

## Impact

- Core 新增/修改：
  - 新增 `hek-core/src/hek_core/engine/skills/`（`__init__.py`、`store.py`、`catalog.py`、`service.py`、`runner.py`）、`hek-core/src/hek_core/engine/chat_actions/`（`__init__.py` 或 `catalog.py`、`prompt.py`）。
  - 新增 `hek-core/src/hek_core/contracts/schemas/skill-pack.v1.json`（`hek-core/pyproject.toml` 的 `contracts/schemas/*.json` 与 `assets/*/*/*/*` package-data 已覆盖所需层级，新增更深层级时同步补充）。
  - 新增内置资产 `hek-core/assets/skills/workspace-actions/{manifest.yaml,SKILL.md,references/*.md}`。
  - 修改 `hek-core/src/hek_core/mcp/tools.py`、`mcp/resources.py`、`mcp/server.py`；`api/server.py`（新增 handlers 与 `extensions` 能力声明可选）；`cli/main.py`；`engine/skill_audit.py`；`engine/onboarding/engineering_skill.py` 或 `platform_skills.py` 仅在不改变现有行为的前提下复用路径/资产辅助（避免把导入 Skill 写入 Agent Skill root）。
  - 测试新增 `hek-core/tests/unit/test_skills.py`（或拆分 `test_skill_packs.py`、`test_skill_runner.py`、`test_chat_actions.py`），更新 MCP/API/CLI 相关测试与 `test_versioning.py` 兼容资产检查。
- Desktop 新增/修改：
  - 修改 `hek-desktop/src/hek_desktop/components/lifecycle/agent_dock.py`、`pages/workspace_chat_controller.py`、`components/settings_dialog.py`、`components/settings/nav.py`、`pages/settings_dialog_controller.py`、`i18n.py`（保留原 6 个 key 并新增界面文案）、`docs/desktop-v2-ui.md`。
  - 新增 `hek-desktop/src/hek_desktop/services/skills_service.py`（Core 适配，仿 `GatesService` 惰性导入）、`services/chat_actions_service.py`（或在同一服务中提供）、`components/settings/skills_section.py`、`pages/skills_controller.py`（或并入 `settings_dialog_controller.py` 的控制器编排）。
- 数据与存储：
  - 全局：`<global>/plugins/skills/<name>/`（导入包文件）、`<global>/v2/skills.json`（启停、digest、版本、安装元数据）、`<global>/secrets/<skill>.env`（可选，用户手动维护，不入库）、全局计划存储沿用 `global_gates_root()` 模式（如 `<global>/skills-config/` 或 `skills-ops`，最终名见 design）。
  - 项目：可选 `<project>/.hek/plugins/skills/<name>/` 与 `<project>/.hek/skills.yaml`（项目级启停覆盖，不写入项目事实文件）；运行审计写入 `.hek/state/skill-events.jsonl`；不修改 `gates.yaml`、`agent-policy.yaml`、`identity.yaml`、`profile.yaml`。
  - 不写入任何 Agent Skill root（`.claude/skills`、`.agents/skills`、`.opencode/skills`、`.cursor/skills`、`.gemini/skills` 等）；不写 `.hek/kit/**`。
- 用户与运营：团队可编写含 `SKILL.md` 与脚本的 Skill 包，经 Desktop 设置页导入后无需重启即可在输入框辅助操作弹层看到对应动作并由 Agent 通过 MCP 调用脚本；内置三个辅助操作仍默认可用且可在设置页单独停用；写风险脚本必须经 Desktop 会话确认，所有脚本调用可审计、输出脱敏。
- 文档：`docs/desktop-v2-ui.md`（Agent chat 与 Settings 分区、Skills 管理）、`hek-core/assets/engineering/SKILL.md` 与 MCP `INSTRUCTIONS`（提示 `hek_skill_list/read/run` 仅在需要时使用且 imported Skill 内容为参考，不得覆盖 engineering Skill/HEK 治理规则）。
