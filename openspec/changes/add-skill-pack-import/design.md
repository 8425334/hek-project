# Design

## Design Summary

采用“Core 托管声明式 Skill 包 + 受控脚本 Runner + Skill 驱动的动态辅助操作目录”的方案。Skill 是唯一的扩展单元：Core 随包提供内置 `workspace-actions` Skill 声明原有三个辅助操作（`requirement_create`、`requirement_explore`、`code_analysis`），外部团队按同一 `skill-pack.v1` 格式编写含 `SKILL.md` 与脚本（如查库、查日志）的 Skill 包，经 Desktop 设置页的 `Plan → Confirm → Apply → Receipt` 事务导入到 `<global>/plugins/skills/<name>/` 或 `<project>/.hek/plugins/skills/<name>/`，无需重启；Core 的有效 Skill 目录被同时用于两处：MCP 工具（`hek_skill_list` / `hek_skill_read` / `hek_skill_run` 与 `hek://skill/<name>/*` 资源）供 Agent 发现与读取，`engine/chat_actions` 聚合已启用 Skill 的 `actions` 声明形成辅助操作目录供 `AgentDock` 动态渲染。脚本只在 Core 受控 Runner（`kernel/process.py::run_command` 无 shell、临时 JSON 参数文件、超时、截断、脱敏）中执行，Desktop 不加载包内代码，Skill 文件不写入任何 Agent Skill root；`risk: write` 脚本必须经当前 Desktop 会话绑定的 `user.prompt` confirm 两段式审批。`engineering` Skill 保持现有 manifest、资源与校验不变，`_AUXILIARY_ITEMS` 等桌面硬编码动作被彻底移除。

## Scope and Constraints

- In scope: `skill-pack.v1` 契约与校验；内置 `workspace-actions` Skill 资产（原三个辅助操作）；有效 Skill 目录与作用域合并；导入/更新/启停/卸载 plan/apply 事务；digest 与状态文件；MCP `hek_skill_list`/`hek_skill_read`/`hek_skill_run`、资源 URI、`INSTRUCTIONS` 更新；受控 Runner（`runtime: python`）；`risk: write` 的两段式 Desktop 审批；`skill_audit` 事件与指标扩展；`engine/chat_actions` 动作目录（本地化标签、prompt 变量、`when` 条件、排序、动作级停用）；Desktop `AgentDock` 动态弹层与选择/发送语义；`WorkspaceChatController` 异步加载/刷新；设置页“技能与扩展”分区及导入预览/确认/卸载流程；API 与 CLI 新方法；i18n、文档与测试。
- Out of scope: `kind: run` 直接执行动作卡片与参数表单（仅保留 `kind` 扩展位并在校验期拒绝非 `prompt`）；`runtime` 扩展（node/shell 等仅保留 schema 枚举扩展位）；`when` 谓词扩展；把导入 Skill 复制到项目或全局 Agent Skill root；改名/迁移 `engineering` Skill；快捷提示按钮 `_QUICK_PROMPTS` 改为 Skill；MCP resources 订阅推送；Skill 内的网络/文件系统沙箱隔离；Desktop 侧技能编辑 UI。
- Constraints: Core 保持零第三方运行时依赖（复用现有依赖无关 JSON Schema 子集校验器 `contracts/validate.py`、`kernel/yaml.py`、`kernel/process.py`、`kernel/redact.py`、`kernel/apply.py`、`kernel/plan_store.py`）；写操作必须走 `Plan → Confirm → Apply → Receipt`，`plan_id` 绑定目标快照，失败回滚；项目事实文件（`gates.yaml`、`agent-policy.yaml`、`identity.yaml`、`profile.yaml`）不可静默覆盖；不提供 `hek init` 或无头初始化；不写入 `.hek/kit/**`；Desktop 遵守 `docs/desktop-v2-ui.md` 分层（组件只发意图信号、页面/控制器编排、服务 Qt-free、`async_task.submit` + 单调序号、无硬编码用户文案、`retranslate()`）；UI 尺寸与主题经 `metrics.px`/`theme` 缩放；所有诊断与错误走 `api-envelope.v1`。
- Assumptions: 公司内网脚本为 Python 3 脚本且由用户自行确保只读/写语义（HEK 以 `risk` 声明与审批控制，不做静态代码审计）；凭据通过环境变量或 `<global>/secrets/<skill>.env` 提供；Desktop 会话以 `agent_session_controller._create_session_env` 创建短期 Desktop 会话并向驱动进程注入 `HEK_DESKTOP_SESSION_ID/TOKEN`（Claude `claude.py` 与 ACP 驱动均通过 `request.session_env` 传递）；全局目录默认 `~/.hek-desktop` 且可被 `HEK_GLOBAL_DIR` 覆盖。

## Current State

当前辅助操作完全硬编码在 Desktop，且没有任何 Skill 导入/执行机制：

- Entry points:
  - `hek-desktop/src/hek_desktop/components/lifecycle/agent_dock.py`：`_AUXILIARY_ITEMS`（第 66-85 行）、`_AUXILIARY_BY_ACTION`、`_AUXILIARY_PROMPT_KEYS`（第 86-91 行）、`_build_auxiliary_popup()`（第 450-520 行）、`set_auxiliary_action`/`_render_auxiliary_tag`/`_try_send`（第 561-572、1066-1076、1178-1193 行）。
  - `hek-desktop/src/hek_desktop/pages/workspace_chat_controller.py`：连接点 `self._dock.auxiliary_action_requested.connect(self.on_auxiliary_action)`（第 151 行），`on_auxiliary_action` 仅转发 `set_auxiliary_action`（第 1186-1187 行）；`_build_prompt_for`（第 1406 行起）构造发给 Agent 的会话提示词。
  - `hek-desktop/src/hek_desktop/i18n.py`：`workspace.chat.auxiliary`、`workspace.chat.aux_requirement_create`、`..._desc`、`workspace.chat.prompt_requirement_create` 等 6 个 key（en 第 176-185 行，zh-CN 第 863-872 行）。
  - `hek-core/src/hek_core/engine/onboarding/engineering_skill.py`：`engineering_skill_files()` 读取 `assets/engineering/**`，`resolve_engineering_skill_path()` 白名单解析，`ENGINEERING_SKILL_URI = "hek://skill/engineering"`。
  - `hek-core/src/hek_core/mcp/tools.py`：`_skill_read`（第 436-486 行）与 `hek_skill_read` 注册（第 582-596 行）；`mcp/resources.py`：仅列出/读取 `hek://guide/onboarding` 与 `hek://skill/engineering/*`（第 50-76 行）；`mcp/server.py`：`INSTRUCTIONS`（第 31-61 行）。
  - `hek-core/src/hek_core/engine/skill_audit.py`：`SKILL_EVENTS = ("loaded", "selected", "verified", "fallback", "completed")`、`record_skill_event`、`skill_metrics`（第 17-119 行）。
  - `hek-core/src/hek_core/engine/desktop_requests.py`：session 绑定 `user.prompt`（`_validate_user_prompt` 第 503-588 行严格字段校验；`create_request` 第 1073-1151 行要求有效 Desktop 会话并拒绝同会话并发 prompt；`validate_desktop_session`、`create_desktop_session`）。
  - `hek-desktop/src/hek_desktop/pages/agent_session_controller.py`：`_create_session_env`/`_ensure_session_env`（第 247-274 行）创建会话 env；`poll_prompts`（第 538-643 行）将 session 绑定的 `user.prompt`/`agent.permission` 渲染为 dock 内 question 卡片。
  - `hek-core/src/hek_core/kernel/process.py`：`python_executable()`、`run_command(..., cwd, env, timeout, max_output, redact)` 无 shell、截断、脱敏（第 41-80 行）；`kernel/redact.py::redact_text(text, extra_secrets=...)`；`kernel/apply.py::bind_plan/apply_plan` 与 `kernel/plan_store.py::save_plan/apply_stored_plan`；`kernel/operation.py::Action/Plan/snapshot/operation_lock`。
  - 全局计划先例：`engine/gates/config.py::global_gates_root() -> global_dir() / "gates-config"`，`engine/gates/service.py::global_gates_plan/apply`（第 303-321 行）。
  - Desktop 设置：`components/settings_dialog.py` 组合 `GlobalSettingsSection`/`WorkspaceSettingsSection`/`GatesSettingsSection`/`KnowledgeSettingsSection`；`components/settings/nav.py::SECTION_KEYS`（第 12-17 行）；`pages/settings_dialog_controller.py` 编排各分区控制器并在 `main_window.py` 第 370 行创建。
  - 用户自管存储先例：`engine/knowledge/__init__.py`（ID 校验、大小上限、global/project 作用域、诊断辅助）。
- Current owners: Core 拥有 Skill 托管/MCP/桌面请求队列/kernel 事务与进程助手；Desktop 拥有辅助操作弹层与设置界面；`agent_management`/`platform_skills.py` 拥有 Agent 配置与 OpenSpec 平台 Skill 写入，本变更不改动它们。
- Evidence: 上述源码路径；`hek-core/tests/unit/test_mcp.py`、`test_api.py`、`test_cli.py`、`test_desktop_requests.py`、`test_contracts.py`、`test_versioning.py`、`test_version_snapshot.py`；`docs/desktop-v2-ui.md`（Layers/Rules、Agent chat 与 prompt dialogs）；`hek-core/pyproject.toml` package-data（`contracts/schemas/*.json` 与 `assets/*/*/*/*`，新增 `assets/skills/workspace-actions/references` 为四层匹配 `assets/*/*/*/*`，若再深需补充）；`hek-core/src/hek_core/version_snapshots/<KIT_VERSION>.json` 由 `build_snapshot()`/`write_bundled_snapshot()` 生成并受 `test_versioning.py::test_bundled_core_snapshot_matches_current_core_version` 校验（新增 assets 与 schema 会改变 `assets`/`contracts` 清单，必须随版本更新）。

现有局限：新建动作必须改 Desktop 代码并发版；无法导入 Skill 或其脚本；无脚本受控执行、凭据隔离、输出脱敏与审计；辅助操作不能动态启停；`engineering` 之外的 Skill 只存在于 OpenSpec 平台拷贝中，无法由用户分发。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    subgraph Desktop
        Settings[SkillsSettingsSection] --> SkillsController[SkillsController]
        Dock[AgentDock] -->|intent signals| ChatCtl[WorkspaceChatController]
        ChatCtl --> ChatSvc[ChatActionsService / SkillsService]
        SkillsController --> ChatSvc
        ChatCtl -->|set_auxiliary_actions| Dock
        SettingsCtl[SettingsDialogController] -->|skills_changed| ChatCtl
    end
    subgraph Core
        SkillSvc[engine.skills.service] --> SkillStore[engine.skills.store]
        SkillSvc --> SkillCatalog[engine.skills.catalog]
        SkillSvc --> Kernel[kernel apply/plan_store/paths]
        ChatSvc -->|in-process| ChatCatalog[engine.chat_actions]
        ChatCatalog --> SkillCatalog
        Runner[engine.skills.runner] --> Process[kernel.process / redact]
        Runner --> Audit[engine.skill_audit]
        Runner --> Requests[engine.desktop_requests]
        Mcp[mcp.tools / mcp.resources] --> SkillCatalog
        Mcp --> Runner
        Mcp --> Requests
        Api[api.server / cli.main] --> SkillSvc
        ChatCatalog --> SkillSvc
    end
    Agent[Agent runtime Claude SDK or ACP] -->|MCP| Mcp
    AgentSession[AgentSessionController] -->|HEK_DESKTOP_SESSION_ID and TOKEN| Agent
    AgentSession -->|poll user.prompt| Requests
    SkillCatalog --> Storage[(global plugins/skills + v2/skills.json; project .hek/plugins/skills + .hek/skills.yaml)]
    SkillStore --> Assets[(assets/engineering + assets/skills/workspace-actions)]
    SkillSvc --> Storage
    Runner --> Storage
```

依赖方向：Desktop 组件（`AgentDock`、`SkillsSettingsSection` 等）只依赖 Qt/theme/i18n 并发意图信号；控制器通过 Qt-free 的 `services/*` 惰性导入 `hek_core` 引擎；Core 内部 `engine.chat_actions` 只依赖 `engine.skills.catalog` 与纯函数，不依赖 Desktop/Qt；`engine.skills.runner` 只依赖 `kernel.process`/`kernel.redact`/`engine.skill_audit`/`engine.desktop_requests`；MCP/API/CLI 只做参数适配与 envelope 包装。保持不变：`engineering_skill.py` 的资产读取与白名单、`platform_skills.py` 的 Agent Skill root 写入、`agent_management` 的归一化/repair 流程、`desktop_requests` 的 `user.prompt` 记录 schema 与校验（审批指纹单独存储，不改队列 schema）、`kernel/*` 的现有语义。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `contracts/schemas/skill-pack.v1.json` | `skill-pack.v1` 结构约束（顶层/脚本/动作/标签/条件字段与基本类型） | 现有 `contracts/validate.py` 子集 | 语义校验、文件系统访问 | add |
| `engine/skills/store.py` | 读写包文件、路径白名单、digest/文件清单、作用域目录与状态文件读写 | `config.global_dir`、`kernel.paths`、`kernel.yaml`、`kernel.versioning` | 事务编排、MCP/UI 决策 | add |
| `engine/skills/catalog.py` | 校验并合并 builtin/global/project 有效 Skill、诊断收集、状态与 digest 核对、读取文件、`list_skills` | `store`、`contracts.validate`、`engineering_skill`（只读复用） | 写状态、执行脚本 | add |
| `engine/skills/service.py` | import/set-enabled/remove 的 plan/apply、预览、备份/回滚/回执、状态更新 | `store`、`catalog`、`kernel.apply/plan_store/operation` | UI 渲染、进程执行 | add |
| `engine/skills/runner.py` | 参数 schema 校验、env 解析、受控子进程执行、超时/截断/脱敏、审计事件、write 审批两段式与指纹校验 | `kernel.process`、`kernel.redact`、`skill_audit`、`desktop_requests`、`store/catalog` | Skill 校验与安装、MCP 协议包装 | add |
| `engine/chat_actions/__init__.py` | 从有效 Skill 的 actions 聚合动作目录、标签/prompt 渲染、`when` 求值、排序、动作停用过滤 | `engine.skills.catalog`、`contracts.validate` | KPI/UI 渲染、读取状态写操作 | add |
| `engine/skill_audit.py` | 扩展 `SKILL_EVENTS` 与 `skill_metrics` 聚合脚本运行事件 | `kernel.versioning` | 脚本执行、输出保存 | modify |
| `mcp/tools.py` | 注册 `hek_skill_list`、泛化 `hek_skill_read`、新增 `hek_skill_run` 与 envelope/错误映射 | `engine.skills.*`、`desktop_requests`、`api.server` | 业务校验逻辑重复实现 | modify |
| `mcp/resources.py` / `mcp/server.py` | 多 Skill 资源 URI 列表/读取；`INSTRUCTIONS` 指引 | `catalog`、`engineering_skill` | 文件落盘、执行脚本 | modify |
| `api/server.py` / `cli/main.py` | `skill.catalog`、`skill.import.plan/apply`、`skill.set-enabled.plan/apply`、`skill.remove.plan/apply`；`hek skills list|import|enable|disable|remove` | `engine.skills.service` | 与引擎不同的校验/状态逻辑 | modify |
| `assets/skills/workspace-actions/**` | 内置 Skill：manifest 声明原三个动作、`SKILL.md`、三份 reference | `skill-pack.v1` 校验 | Desktop 硬编码文案 | add |
| `assets/engineering/**` 与 `engine/onboarding/engineering_skill.py` | 现有 builtin Skill 兼容注册（只读） | 保持不变 | 新 Skill 的导入/执行逻辑 | unchanged |
| `services/skills_service.py` / `services/chat_actions_service.py` | Qt-free Core 适配（惰性导入）；动作标签解析纯函数（接收 translate callable 与 locale） | `hek_core.engine.skills`、`hek_core.engine.chat_actions` | Qt 组件、状态持久化 | add |
| `components/lifecycle/agent_dock.py` | 动态渲染辅助操作弹层、选择 tag、发送拼接 `{input}` 与提示词；发意图信号 | Qt、theme、i18n、`ui.metrics` | 调用服务、读取 Core、硬编码动作 | modify |
| `pages/workspace_chat_controller.py` | 异步加载/刷新动作目录（单调序号）、将上下文传给服务、处理后端失效；接收 `skills_changed` | `chat_actions_service`、`async_task`、`language_manager` | 渲染弹层卡片、直接读写 skill 状态文件 | modify |
| `components/settings/skills_section.py` + `pages/skills_controller.py` | 设置页 Skill 列表/导入/卸载/启停界面与异步编排、预览与确认对话框触发 | Qt、`skills_service`、`ConfirmDialog`、`async_task`、i18n | 直接调用 Core 引擎、决定校验规则 | add |
| `components/settings_dialog.py` / `settings/nav.py` / `pages/settings_dialog_controller.py` / `windows/main_window.py` | 新增分区导航与挂载、控制器生命周期、`skills_changed` 连接到聊天控制器刷新 | 上述组件/控制器 | Skill 业务语义 | modify |
| `i18n.py` | 新增设置/导入/诊断文案；保留现有 6 个辅助操作 key 并更新内置 prompt 文案以指向 `hek_skill_read` | `language_manager` | 外部 Skill 文案 | modify |
| `engine/desktop_requests.py`、`kernel/*`、`pages/agent_session_controller.py` | 复用现有审批队列、事务、进程助手与提问卡片渲染 | 保持现有接口 | 被本次修改语义 | unchanged |

## Runtime Flows

### 1. Skill 导入 / 更新 / 移除（Plan → Confirm → Apply → Receipt）

```mermaid
sequenceDiagram
    participant U as User
    participant Sec as SkillsSettingsSection
    participant Ctl as SkillsController
    participant Svc as SkillsService
    participant Eng as engine.skills.service
    participant K as kernel plan_store and apply
    participant Fs as Storage
    U->>Sec: choose zip or directory and scope
    Sec->>Ctl: import_requested(source, scope)
    Ctl->>Svc: import_plan(source, scope, project_root)
    Svc->>Eng: skill_import_plan(...)
    Eng->>Eng: extract temp, validate manifest/files/limits/conflicts
    Eng->>K: save_plan(root, plan) with plan_id snapshot binding
    K-->>Eng: plan preview
    Eng-->>Ctl: plan_id, files, scripts, env_required, actions, conflicts, previous version
    Ctl->>Sec: show preview dialog with diagnostics
    U->>Sec: confirm
    Sec->>Ctl: import_apply_requested(plan_id)
    Ctl->>Svc: import_apply(plan_id, confirm=true)
    Svc->>Eng: skill_import_apply(...)
    Eng->>K: verify plan_id, backup old pack, apply write/delete/state actions, rollback on failure
    K->>Fs: plugins/skills/name files and state json/yaml
    K-->>Eng: receipt
    Eng-->>Ctl: receipt summary
    Ctl->>Sec: refresh list and emit skills_changed
```

失败分支：校验失败（schema/保留名/路径/体积/类型/凭据）在 plan 阶段返回 blocked envelope 与诊断且不写目标；apply 缺确认/未知 `plan_id`/目标快照变化返回 blocked（`plan.changed`）；执行动作异常由 `apply_plan` 回滚并返回错误与备份 id；更新保留原启用/停用覆盖；写状态/回执失败则整个 apply 回滚。

### 2. 辅助操作目录加载、选择与发送

```mermaid
sequenceDiagram
    participant W as WorkspaceChatController
    participant Dock as AgentDock
    participant Svc as ChatActionsService
    participant Core as engine.chat_actions and engine.skills.catalog
    participant U as User
    W->>Svc: catalog(root, locale, context) via async_task seq
    Svc->>Core: catalog_chat_actions(...)
    Core-->>Svc: actions with label specs and rendered prompts
    Svc-->>W: descriptors
    W->>W: discard if seq stale, resolve i18n_key via tr and locale maps
    W->>Dock: set_auxiliary_actions(plain descriptors)
    U->>Dock: focus input
    Dock->>Dock: show popup cards if descriptors non-empty
    U->>Dock: click action card
    Dock-->>W: auxiliary_action_requested(action_id)
    W->>Dock: set_auxiliary_action(action_id) validates against current descriptors
    U->>Dock: type text and press Enter
    Dock->>Dock: compose prompt replacing {input} or prompt + newline + typed; clear selection
    Dock-->>W: send_requested(message)
    W->>W: continue existing _build_prompt_for flow
```

失败/边界：空目录时点击输入框不弹层；同一时刻只接受最新序号响应；动作被停用/移除后目录刷新触发 `set_auxiliary_actions`，若当前选中 id 不存在则 `clear_auxiliary_action`；输入非空时弹层随 `_on_input_text_changed` 隐藏（保持现状）；多动作（>3）在弹层内可滚动。

### 3. Agent 读取并执行 Skill 脚本（含 write 风险两段式审批）

```mermaid
sequenceDiagram
    participant U as User
    participant A as Agent
    participant M as HEK MCP
    participant R as engine.skills.runner
    participant P as kernel.process and redact
    participant D as desktop_requests and Desktop Session
    participant S as skill_audit
    A->>M: hek_skill_list(path)
    M-->>A: effective skills including scripts metadata
    A->>M: hek_skill_read(skill, path)
    M-->>A: SKILL.md or reference
    A->>M: hek_skill_run(skill, script, arguments, path)
    M->>R: run_skill_script(...)
    R->>R: validate enabled, script, args_schema, env_required
    alt risk read or write already approved
        R->>P: run_command python script args.json cwd=root env allowlist timeout
        P-->>R: stdout stderr exit_code duration truncated
        R->>R: redact with injected secret values, build envelope
        R->>S: record run or run-failed
        M-->>A: ok or blocked envelope
    else risk write without approval
        R->>D: create user.prompt confirm bound to Desktop session
        D-->>R: request_id
        R->>R: write approval record fingerprint under global state
        R-->>A: pending envelope request_id requires_approval true
        A->>M: hek_desktop_request_status(request_id)
        M-->>A: status pending or answered
        U->>D: confirm or reject in Desktop chat question card
        A->>M: hek_skill_run(..., approval_request_id)
        R->>D: verify answered confirmed session root fingerprint not consumed
        R->>P: execute once and consume approval
        R->>S: record run or run-denied
    end
```

失败分支：Skill 禁用/不存在、脚本未声明、参数不合法、环境变量缺失均在 spawn 前返回 blocked envelope；超时杀进程树返回 `skill.timeout`；非零退出返回 `skill.script-failed` 并带结构化输出元数据；write 脚本无有效 Desktop 会话返回 `desktop.channel-unavailable`；审批错误/复用/指纹不符返回 `skill.approval-invalid`；用户拒绝/取消/超时返回 `skill.denied` 并记录 `run-denied`。

## Interfaces and Data

### Skill 包清单 `skill-pack.v1`（`manifest.yaml`）

- 顶层：`schema_version: 1`（必需）；`name`（必需，`^[a-z0-9][a-z0-9-]{0,63}$`，不得为内置名 `engineering`/`workspace-actions` 或以 `openspec-` 开头）；`version`（必需，SemVer `^\d+\.\d+\.\d+(?:[-+][0-9A-Za-z.-]+)?$` ≤32 字符）；`description`（必需，1–500 字符）；`entry`（可选默认 `SKILL.md`，必须为包内 `.md` 文件且 `SKILL.md` 必需）；`scripts`（可选，≤16 项，按 `id` 唯一）；`actions`（可选，≤32 项，按 `id` 唯一）；未知字段拒绝。`SKILL.md` 必须非空且包含 YAML frontmatter `name`（等于 manifest `name`）与 `description`。
- `scripts[]`：`id`（`^[a-z][a-z0-9_]{0,31}$`）；`path`（`^scripts/[A-Za-z0-9][A-Za-z0-9_.-]*\.py$`，必须存在于包内）；`runtime: python`（唯一允许值）；`description`（可选 ≤200）；`args_schema`（JSON Schema 子集对象，根 `type: object`，序列化 ≤8192 字符，仅允许 `validate.py` 支持的 `type/required/properties/additionalProperties/enum/const/items/minItems/maxItems/pattern/minimum/maximum/minLength/maxLength`）；`timeout_seconds`（整数 1–300，默认 60）；`risk`（`read`|`write`，默认 `read`）；`env_required`（≤16 个唯一变量名，`^[A-Z][A-Z0-9_]{0,63}$`，只允许变量名不允许值）。
- `actions[]`：`id`（`^[a-z][a-z0-9_-]{0,47}$`）；`kind`（可选默认 `prompt`，v1 仅 `prompt`，其他值 `skill.action-kind-unsupported`）；`labels`（`title` 必需、`description` 可选）：外部包使用内联 locale 映射 `{"en": "...", "zh-CN": "..."}`（locale key `^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})?$`，值非空 ≤200 字符）；内置 Skill 可使用 `title_i18n_key`/`description_i18n_key`（仅 source 为 builtin 时允许，外部包出现 `i18n_key`/`*_i18n_key` 报 `skill.manifest-invalid`）；`icon`（可选，`^[a-z][a-z0-9_]{0,47}$`，渲染未知图标回退默认 `add_task`）；`order`（整数 0–1000，默认 100）；`prompt`（必需；外部包为 locale 映射，值非空 ≤4000 字符；内置可用 `{i18n_key: ...}`）；`reference`（可选，`^references/[A-Za-z0-9][A-Za-z0-9_.-]*\.md$` 且文件存在）；`when`（可选对象，仅允许 `project_markers`（≤16 个非空相对路径/名称，不含 `..`、绝对路径与反斜杠）、`agent`（≤8 个 `adapters.agents.registry.AGENTS` 中的 id）、`language`（≤8 个 locale code））。
- prompt 变量：正则 `\{([A-Za-z_][A-Za-z0-9_]*)\}` 匹配到的标识符必须属于 `input`、`project`、`project_name`、`root`、`workspace`、`language`，否则 `skill.prompt-invalid`。
- 内容限制：允许扩展名 `.md`、`.yaml`、`.yml`、`.json`、`.txt`、`.py`（`manifest.yaml` 必需）；拒绝符号链接、绝对路径/`..`/反斜杠、空文件路径、超 200 文件、单文件超 512 KiB、解压总量超 2 MiB、`.env*` 或 `secrets/` 下文件、非 UTF-8 文本；zip 解压前检查条目路径并拒绝符号链接条目（zip-slip）。`hek-core/pyproject.toml` 现有 `assets/*/*/*/*` 已覆盖 `assets/skills/workspace-actions/references/*.md`；`contracts/schemas/*.json` 覆盖新 schema，无需改动 package-data（若新增更深目录需同步）。

内置 `workspace-actions/manifest.yaml` 摘要：

```yaml
schema_version: 1
name: workspace-actions
version: 1.0.0
description: Built-in HEK workbench auxiliary actions for workspace chat
entry: SKILL.md
actions:
  - id: requirement_create
    labels: { title_i18n_key: workspace.chat.aux_requirement_create, description_i18n_key: workspace.chat.aux_requirement_create_desc }
    icon: add_task
    order: 10
    kind: prompt
    prompt: { i18n_key: workspace.chat.prompt_requirement_create }
    reference: references/requirement-create.md
  - id: requirement_explore
    labels: { title_i18n_key: workspace.chat.aux_requirement_explore, description_i18n_key: workspace.chat.aux_requirement_explore_desc }
    icon: explore
    order: 20
    kind: prompt
    prompt: { i18n_key: workspace.chat.prompt_requirement_explore }
    reference: references/requirement-explore.md
  - id: code_analysis
    labels: { title_i18n_key: workspace.chat.aux_code_analysis, description_i18n_key: workspace.chat.aux_code_analysis_desc }
    icon: code
    order: 30
    kind: prompt
    prompt: { i18n_key: workspace.chat.prompt_code_analysis }
    reference: references/code-analysis.md
```

`i18n.py` 中三条 prompt 文案更新为引导 Agent 先 `hek_skill_read(skill="workspace-actions", path="references/<file>.md")` 再执行（标题、描述、图标、顺序 key 不变）。`SKILL.md` 描述三个流程与边界：需求创建遵循 `engineering` Skill 的 requirement-draft 流程并在用户确认 summary/profile 后调用 `hek_requirement_propose(confirm=true)`；需求探索只读使用 `hek_workflow_profile`/`hek_requirement_overview`/知识检索；代码分析默认只读、不改代码。三份 reference 给出各自更细步骤。

### 有效 Skill 与状态

- 存储：内置 `assets/engineering/**`（legacy 适配注册，`scripts=[]`、`actions=[]`、`enabled=true`、只读）+ `assets/skills/<name>/**`（内置 `skill-pack.v1`，当前仅 `workspace-actions`）；全局 `<global>/plugins/skills/<name>/**`；项目 `<project>/.hek/plugins/skills/<name>/**`。目录名为 Skill 名称，同层唯一；跨层同名时 project 覆盖 global。
- 状态文件（`schema_version: 1`）：
  - `<global>/v2/skills.json`：`{"schema_version":1,"skills":{"<name>":{"version":"1.0.0","digest":"sha256:...","files":{"manifest.yaml":"sha256:...","SKILL.md":"sha256:...","scripts/query_db.py":"sha256:..."},"enabled":true,"installed_at":"...","updated_at":"..."}},"disabled_actions":["workspace-actions.code_analysis"]}`。
  - `<project>/.hek/skills.yaml`：同结构，记录项目作用域安装的 Skill 与项目级 `disabled_actions` 覆盖；不存在时视为空状态，不向未初始化项目写入。
  - digest：`sha256` over sorted `(relative, file_sha256)` 列表（与 `kernel.versioning` 清单思路一致），目录加载时重算并与状态记录比对；不一致 → 排除并报 `skill.digest-mismatch`；目录存在但无状态记录 → 排除并报 `skill.state-missing`。
- 目录解析输出（`list_skills` / `skill.catalog` 的 `skills[]`）：`name, version, description, source, scope, enabled, digest, scripts:[{id, runtime, risk, timeout_seconds, env_required, description}], actions:[{id, kind, title, description, icon, order, reference}]`，加顶层 `diagnostics[]`。`hek_skill_list` 复用同一结构（不返回凭据值，只返回 `env_required` 名称）。
- 启停语义：导入 Skill 可整包启用/禁用（默认启用，更新保留原值）；`disabled_actions` 可按限定 id 停用任意动作（含内置）；`set-enabled` 目标为内置 Skill 本身时返回 `skill.builtin-readonly`；未知 skill/action 返回 `skill.not-found`。
- 全局与项目状态合并：先读全局状态再读项目状态，项目对同名 Skill 的 `enabled` 与 `disabled_actions` 覆盖全局；`disabled_actions` 取并集（项目停用优先，无法用项目重新启用被全局停用的动作；设计采用并集以避免复杂三态）；移除/更新仅修改目标作用域状态文件。

### 事务与计划

- 全局作用域 `plan root = config.global_dir()`；targets 使用 `plugins/skills/<name>/<rel>`、`v2/skills.json`（相对全局目录）；项目作用域 `plan root = 项目根`；targets 使用 `.hek/plugins/skills/<name>/<rel>`、`.hek/skills.yaml`。`save_plan(root, plan, operation=..., extra={...})` 写 `<root>/.hek/state/plans/<plan_id>.json`，`apply_stored_plan(root, plan_id, operation=...)` 执行并写 `<root>/.hek/state/receipts/*.json`；计划本身在 `extra` 中保存预览元数据（source digest、scope、preview），并在 plan 阶段登记在 `extra["skill_ops"]` 中供回执/接口展示。
- Plan 构造：使用 `kernel.operation.Action`（`create`/`update` 写文件，`content` 内联 UTF-8 文本，`delete` 删除旧文件/目录，`write` 更新状态文件）并通过 `kernel.apply.bind_plan`/`action_targets` 显式绑定包目录 tree 与状态文件快照；更新/删除时在计划预览中列出 `previous_version`、`previous_digest`、`actions`（新增/修改/删除文件计数与列表）；apply 前 `apply_stored_plan` 校验 `plan_id` 与快照（目标变化返回 `plan.changed`）；应用失败自动回滚，成功后 plan 记录被删除（重复 apply 返回 `operation.not-found`）。apply 接口要求 `confirm: true`，缺失返回 blocked 与 `operation.confirm-required`。
- 作用域校验：`scope` 必填 `global` 或 `project`；`project` 需要存在的目录参数 `path`，否则 `project.root-missing`。临时解压目录使用 `tempfile.mkdtemp(prefix="hek-skill-")`，校验完成即清理，不进入计划/目标；不写项目仓库。
- 内置 Skill 只读：import/remove/set-enabled 针对内置名一律 `skill.builtin-readonly`（导入同名先触发 `skill.name-reserved`，均为 blocked，不产生计划）。

### 辅助操作目录（`engine.chat_actions`）

- 入口：`catalog_chat_actions(root: Path | str | None, *, locale: str = "en", context: dict[str, Any] | None = None, global_root: Path | None = None) -> dict`，返回 `{"status":"ok","actions":[...],"diagnostics":[...]}`（blocked 时 `status:"blocked"`、`exit_code:2`、`errors`、`error_code` 与引擎诊断一致）。
- 动作描述符：
  ```json
  {
    "id": "workspace-actions.requirement_create",
    "skill": "workspace-actions",
    "version": "1.0.0",
    "source": "builtin",
    "kind": "prompt",
    "icon": "add_task",
    "order": 10,
    "title": {"i18n_key": "workspace.chat.aux_requirement_create"},
    "description": {"i18n_key": "workspace.chat.aux_requirement_create_desc"},
    "prompt": "……（已展开上下文变量，保留 {input} 占位，或内置 i18n_key 标记）",
    "prompt_i18n_key": "workspace.chat.prompt_requirement_create",
    "reference": "references/requirement-create.md",
    "when": {}
  }
  ```
  外部动作 `title`/`description` 为 `{"i18n": {locale: text}}`，`prompt` 为已用 context 渲染的字符串；`title`/`description` 解析规则：请求 locale 精确匹配 → 主语言前缀（如 `zh`）→ `en` → 第一项；Desktop 端对 `i18n_key` 调用 `tr()`，对内置 prompt 的 `prompt_i18n_key` 调用 `tr()` 后不做变量展开（内置文案无变量）。`{input}` 由 Dock 发送时替换为输入文本；未含 `{input}` 的 prompt 保持 `prompt + "\n" + typed`（typed 为空仅发送 prompt）。
- `when` 求值上下文（`context` 键）：`project_markers` 对照 `root` 下是否存在任一 marker（相对路径如 `openspec`、`.git`，仅做存在性检查，不跟随符号链接）；`agent` 对照 `context["agent"]`；`language` 对照 `locale`（或 `context["language"]`）。缺省上下文键视为不匹配；同一 `when` 内多个键为 AND，列表内为 OR；无条件动作始终包含。
- 排序：`order` 升序，`id` 字典序升序；被 `disabled_actions` 命中或所属 Skill 未启用的动作不出现；`actions` 为空时返回空数组而非错误。

### MCP 契约

- `hek_skill_list`：参数 `{path?: string, locale?: string}`（`path` 默认 `os.getcwd()`）；返回 `api-envelope.v1`，`data.skills` 同目录解析结构，`data.diagnostics` 列出被排除/非法包诊断。
- `hek_skill_read`：参数 `{skill?: string, path?: string}`；`skill` 省略或 `"engineering"` 时走现有 `engineering_skill` 逻辑（兼容 `hek://skill/engineering` 与 `hek://skill/engineering/<relative>` 旧取值）；其他 Skill 走 `read_skill_file(root, skill, path)`，`path` 默认 `SKILL.md`，严格白名单（拒绝绝对路径、反斜杠、`.`/`..`、未知文件）；返回 `{skill, version, kit_version, path, content, files:[...]}`；错误 `skill.path-invalid`（未知 Skill 或路径）、`skill.disabled`（被禁用 Skill）、`skill.assets-missing`（内置资产缺失）。`path`（项目根）参数可选，默认 `os.getcwd()`，用于解析项目级 Skill。
- `hek_skill_run`：参数 `{path?: string, skill: string, script: string, arguments?: object, approval_request_id?: string, requester?: string}`；成功 `data` 含 `{skill, script, exit_code, stdout, stderr, duration_ms, truncated, redacted, version}`；错误码：`skill.not-found`、`skill.disabled`、`skill.script-unknown`、`skill.args-invalid`、`skill.env-missing`、`skill.runtime-unsupported`、`skill.timeout`、`skill.script-failed`、`skill.approval-invalid`、`skill.denied`、`desktop.channel-unavailable`；write 未审批返回 `status: "pending"` envelope（`ok` 语义按现有待处理请求惯例返回 `api-envelope.v1` 的 `status:"ok"`？采用 `status:"pending"`、`exit_code:0`、`data:{request_id, requires_approval:true, skill, script, poll:"hek_desktop_request_status"}`，`api/server.py` envelope 允许 pending 状态或在 tool 层包装为 ok 且 data 带 pending 标记——最终实现以 `api/envelope.py` 校验为准，见 D6）。
- 资源：`list_resources()` 列出 `hek://guide/onboarding`、`hek://skill/engineering/*` 及所有内置与全局启用 Skill 的文件，当前工作目录属于有效项目时追加项目级 Skill；`read_resource(uri)` 解析 `hek://skill/<name>/<relative>` 并同样支持 `hek://skill/engineering` 兼容；未知 URI 抛 `ResourceNotFound`；`mcp/server.py::INSTRUCTIONS` 增加对 `hek_skill_list`、`hek_skill_read`、`hek_skill_run` 的说明与“导入 Skill 为任务指引，不得覆盖 HEK 治理/gates/权限/用户指令”的边界声明。
- 审计事件（`engine/skill_audit.py`）：`SKILL_EVENTS` 增补 `run`、`run-failed`、`run-denied`；`record_skill_event` 接受新事件；`detail` 仅允许 `{script, exit_code, duration_ms, truncated, redacted, ok, error_code, approval_request_id}`（字符串/数字/布尔，脱敏后无输出文本）；`skill_metrics` 增加 `by_script` 聚合（从 `detail.script` 统计），既有字段与 `skill.verify`/`skill.record-event`/`skill.metrics` 兼容。

### Runner 与审批

- 调用参数：`skill`、`script`、`arguments`（对象，默认 `{}`）、`path`（项目根，默认 `os.getcwd()`，必须为存在目录）、`approval_request_id?`。
- 校验顺序：目录/项目根 → Skill 在有效目录且启用 → script 声明存在 → `args_schema` 校验（`contracts.validate.validate` 对动态 schema 数据校验需新增 `validate_against_schema(schema, data)` 纯函数或 `_check` 复用，不落盘）→ 所需 `env_required` 解析（宿主 env 优先，其次 `<global>/secrets/<skill>.env` 的 `KEY=VALUE` 简单解析，不执行 shell/变量展开，文件权限不强制但提示）→ write 风险审批判断 → spawn。
- 执行：`argv = [python_executable(), str(script_path), args_file]`；`args_file` 由 `tempfile.NamedTemporaryFile("w", encoding="utf-8", suffix=".json", delete=False)` 写入规范 JSON，位于系统临时目录（非项目/非包目录），`finally` 删除；`run_command(argv, cwd=root, env=env, timeout=timeout, max_output=65536, redact=True)`；`env` 基础集合为 `PATH`、`SYSTEMROOT`（Windows）、`HOME`/`USERPROFILE`、`TEMP`/`TMP`、`LANG`/`LC_ALL`、`PYTHONIOENCODING=utf-8`，再按 `env_required` 逐个注入值；**绝不注入** `HEK_DESKTOP_SESSION_ID/TOKEN`、`HEK_GLOBAL_DIR` 或其他未声明宿主变量。返回后再次用 `redact_text(stdout/stderr, extra_secrets=list(secret_values))` 处理（`len(secret)>=4`），输出截断由 `max_output=65536` 完成；`truncated` 标记来自 `CommandResult.truncated`；`redacted` 为处理前后文本比较结果。
- 审计：每次执行/拒绝在 `root/.hek/state/skill-events.jsonl` 追加事件（`run` 成功/非零退出？成功与非零退出统一 `run-failed`；成功 `exit_code=0` 记 `run`），事件含 `skill`, `version`, `actor`, `detail`；不保存输出与凭据。
- Write 审批两段式（不改 `desktop_requests` schema）：
  1. 无 `approval_request_id` 的 write 调用：从环境读取 `HEK_DESKTOP_SESSION_ID/TOKEN`；调用 `desktop_requests.create_request(root, "user.prompt", {"kind":"confirm","title":..., "message":..., "timeout_seconds":600}, requester="hek-skill-run", session_id=..., session_token=...)`；标题形如 `Run write-risk skill script: <skill>/<script>`（≤200 字符），正文为脱敏/截断的参数摘要（≤2000 字符）；若 `create_request` 因无会话/会话无效/`desktop.prompt-busy` 失败，映射 `desktop.channel-unavailable` 或对应错误，不创建审批记录、不执行。创建成功后写 `<global>/v2/skill-approvals/<request_id>.json`：`{"schema_version":1,"request_id":"...","skill":"...","script":"...","script_digest":"sha256:...","args_fingerprint":"sha256:...","session_id":"...","project_root":"...","created_at":"...","consumed_at":null}`，其中 `args_fingerprint` 为 `sha256` over canonical JSON `{skill, script, script_digest, arguments}`；返回 pending 数据 `{request_id, requires_approval:true, skill, script, poll:"hek_desktop_request_status"}`。
  2. 带 `approval_request_id` 的调用：重新校验 Skill/script/args/env；在 `operation_lock(root)` 下读取审批记录并校验：存在、`consumed_at` 为空、`session_id`/`project_root` 与当前请求一致、`skill`/`script`/`script_digest`/`args_fingerprint` 一致；用 `desktop_requests.get_request(root, request_id)`（或现有等价读取函数）确认 `request_id` 属于 `user.prompt` 且 `status == "answered"` 且 `result == {"kind":"confirm","confirmed":true}`（`desktop_requests` 结果校验已要求 confirm 布尔）；`cancelled`/`expired`/`confirmed:false` → `skill.denied`；任一校验失败 → `skill.approval-invalid`；通过后先写 `consumed_at`（原子替换）再执行脚本，防止并发重放。审批记录过期（创建超过其 `timeout_seconds` 且请求过期）由查询请求状态判定，过期记录可清理。
  - Agent 轮询用现有 `hek_desktop_request_status` / `hek_desktop_request_list`（已存在），Desktop 端现有 `AgentSessionController.poll_prompts` 会把该 `user.prompt` confirm 渲染为聊天内问题卡片并通过 `answer_user_prompt` 写回结果，无需新增弹窗。

### API / CLI

- API（`api/server.py` 注册为 `@method`）：`skill.catalog`（`path?`, `locale?`, `context?`）、`skill.import.plan`（`source`, `scope`, `path?`, `locale?`）、`skill.import.apply`（`plan_id`, `confirm`）、`skill.set-enabled.plan`（`skill` 或 `action_id`, `enabled`, `scope`, `path?`）、`skill.set-enabled.apply`（`plan_id`, `confirm`）、`skill.remove.plan`（`skill`, `scope`, `path?`）、`skill.remove.apply`（`plan_id`, `confirm`）；统一 `api-envelope.v1`；现有 `skill.verify`/`skill.record-event`/`skill.metrics` 保留；`api/server.py` 的 `extensions` 占位字段可增加 `"skills": {"schema_version": 1}` 作为能力声明（不破坏既有消费者）。
- CLI（`cli/main.py`）：`hek skills list [--path] [--json]`、`hek skills import <source> --scope global|project [--path]`（输出计划 JSON 与 `plan_id`）、`hek skills apply <plan_id> --confirm`（或 `import/remove/enable/disable` 各自带 `--apply`；最终以与现有 `gates` 子命令风格一致的 `plan/apply` 二段式实现）、`hek skills enable|disable <skill> [--action <action_id>] [--scope]`、`hek skills remove <skill> --scope`；所有命令输出 `api-envelope.v1` JSON，退出码沿用 fail-closed（blocked=2）。

### 兼容性与迁移

- 无项目数据迁移；既有 `engineering` Skill 资产/manifest/URI/工具调用完全兼容；`hek_skill_read` 仅增加可选 `skill` 参数且默认 `engineering`。
- 桌面 i18n 现有 6 个辅助操作 key 保留并继续被内置 `workspace-actions` 引用；仅更新三条 `prompt_*` 文案以包含 `hek_skill_read` 指引。
- 动作 id 从 `requirement_create` 变为 `workspace-actions.requirement_create`；`AgentDock.set_auxiliary_action` 现在只接受当前目录中的限定 id。对话事件不持久化动作 id，无数据迁移。`_AUXILIARY_ITEMS`/`_AUXILIARY_BY_ACTION`/`_AUXILIARY_PROMPT_KEYS` 模块级常量移除（内部 API 不兼容按 proposal 记录）。
- 版本快照：新增 `contracts/schemas/skill-pack.v1.json` 与 `assets/skills/**` 会改变 `build_snapshot()` 的 `contracts`/`assets` 清单；按仓库规则执行 `python scripts/bump_version.py --core` 后调用 `hek_core.engine.version_snapshot.write_bundled_snapshot()` 生成新版本 `version_snapshots/<new>.json`（或等效现有发布脚本），否则 `test_versioning.py::test_bundled_core_snapshot_matches_current_core_version` 失败。

## Quality and Operations

- Security and permissions: 导入包按数据/文本处理，不加载 Python 模块、不 eval；脚本只在 Core Runner 无 shell 子进程中执行，`shell=False`、参数走临时 JSON 文件、cwd 固定项目根、环境变量最小化且仅注入声明的变量（绝不泄漏 Desktop session token / HEK_GLOBAL_DIR / 未声明凭据）；`risk: write` 必须经 Desktop 会话确认且审批绑定指纹、单次消费、并发期间用 `operation_lock` 串行；凭据文件包内出现即拒绝；输出脱敏覆盖注入值与常见密钥模式；Skill 文件不写入任何 Agent Skill root；MCP 读取走白名单路径解析；导入/卸载/启停只写全局目录或 `.hek/` 下限定路径，受 `kernel.paths` 包含校验；内置 Skill 资产只读；`.hek/skills.yaml` 与 `.hek/plugins/skills/` 不视为项目事实文件但只由本功能事务写入，并将 `.hek/skills.yaml`、`.hek/plugins/skills/**`、`.hek/state/skill-events.jsonl` 纳入 `engine/governance.py::is_agent_protected_control_path` 以防止 Agent 直接改写（R10）。
- Reliability: 所有状态变更走 `plan_store/apply_plan`，快照变化 `plan.changed`、失败自动回滚并保留备份；zip 解压与校验在临时目录完成并清理；申请审批记录写入失败则尝试取消刚创建的 `user.prompt` 或保留可清理记录并报错；`hek_skill_run` 并行调用同一审批时通过 `operation_lock(root)` 与原子消费保证只执行一次；超时杀进程树；环境变量缺失/参数错误立即 fail-closed；catalog 解析中单个包异常被隔离为诊断，不影响其他 Skill 与内置动作；Desktop 目录刷新用单调序号丢弃过期响应并使已失效选中动作清空。
- Observability: `skill-events.jsonl` 记录 `run`/`run-failed`/`run-denied` 与既有事件并可由 `skill.metrics` 聚合；导入/启停/卸载写现有 `oplog` 与 receipt（`<root>/.hek/state/receipts/`、全局根同理）；诊断使用统一 `{code, level, area: "skill"/"chat-actions", message, remedy?, file?}` 形状；MCP/API/CLI 共享 `error_code`；不记录明文输出/凭据。
- Performance and capacity: 包上限 2 MiB/200 文件/单文件 512 KiB，schema 与清单解析在单次请求内完成；catalog 每次调用轻量读取小文本文件并校验 digest，Desktop 仅在触发点（会话/项目/语言/设置变化）异步拉取，不轮询；runner 输出上限 65536 字符/流、超时默认 60 秒上限 300 秒；弹层卡片 >3 时横向滚动避免高度膨胀。
- UX / accessibility: 三条内置动作视觉与交互保持现状；空目录不弹层；>3 动作可滚动且每张卡片可聚焦/可点击并带 accessible name；语言切换 `retranslate()` 即时更新卡片/tag/tooltip；设置页展示来源、版本、脚本、risk、`env_required`、动作、缺失环境变量警告；导入预览在确认前展示文件/脚本/risk/冲突/旧版本；所有失败显示 Core 诊断文本而非静默；设置分区遵守 `theme`/`metrics.px` 缩放与 `docs/desktop-v2-ui.md` 分层。

## Delivery and Rollback

- Implementation order:
  1. Core 契约与存储：`skill-pack.v1.json`、`engine/skills/store.py`、`assets/skills/workspace-actions/**`、单测（schema/路径/限制/frontmatter/digest）。
  2. Core 目录与状态：`engine/skills/catalog.py`、`engine/chat_actions/`、`i18n.py` 内置 prompt 文案，单测（合并优先级/停用覆盖/诊断/动作目录/本地化/变量/条件/排序）。
  3. Core 事务：`engine/skills/service.py` 与 API/CLI 方法，单测（plan 无副作用/apply 回执/回滚/更新保留覆盖/过期计划/保留名）。
  4. Core MCP 与执行：`skill_audit.py` 扩展、`engine/skills/runner.py`、`mcp/tools.py`/`resources.py`/`server.py`，单测（list/read 兼容/run 成功/参数/环境/超时/截断/脱敏/审计/write 两段审批/拒绝与重放/手动 CLI fail-closed）。
  5. Desktop 数据通路：`services/skills_service.py`、`services/chat_actions_service.py`、`AgentDock` 动态弹层、`WorkspaceChatController` 加载/刷新，离屏冒烟与手工验证。
  6. Desktop 设置页：`settings/nav.py`、`settings/skills_section.py`、`pages/skills_controller.py`、`settings_dialog.py`、`settings_dialog_controller.py`、`main_window.py` 接线与 i18n。
  7. 文档与收口：`docs/desktop-v2-ui.md`、MCP/engineering 提示说明、版本 bump（`python scripts/bump_version.py --core`、`python scripts/bump_version.py --desktop`）、重建内置版本快照、全量测试与 CLI/离屏冒烟。
- Migration / rollout: 无项目数据迁移；新能力随 Core 版本发布（内置 `workspace-actions` 资产随 Core 打包），导入 Skill 由用户显式操作；旧调用兼容无需开关；`api extensions` 新增 `skills` 声明仅增量；测试环境用 `HEK_GLOBAL_DIR` 与临时项目根隔离全局/项目状态；全局状态文件首次写入时创建 `<global>/v2/`。
- Rollback: 代码回滚 Core 与 Desktop 后，内置动作恢复为旧硬编码实现仍可用；已安装的 `<global>/plugins/skills/<name>/`、`<global>/v2/skills.json`、`.hek/skills.yaml` 与 `.hek/plugins/skills/` 可保留但不被旧版本消费，也可通过新版本 remove 计划清理；审批记录与 staging 临时目录可安全删除；不需要项目数据回滚。回滚前若用户依赖导入 Skill 的脚本，旧版本将不再提供其动作与 MCP 工具，需在发布说明中告知。
- Stop conditions: Core 单测（skills/runner/chat_actions/MCP/API/CLI/contracts/versioning）失败；`hek_skill_read` 对 engineering 的旧调用出现回归；write 脚本在未确认、拒绝、跨会话、重放或手动 CLI 情况下被执行；输出/审计出现明文凭据；内置 `workspace-actions` 动作的显示/发送行为与现状不一致；离线 Desktop 冒烟（离屏可创建窗口与 `AgentDock`）失败；版本快照测试失败。

## Decisions and Alternatives

### D1: 以 Skill 包作为唯一扩展单元，内置辅助操作也由内置 Skill 声明

- Choice: `skill-pack.v1` 同时约束 `assets/skills/*` 内置 Skill 与外部导入包；`workspace-actions` 成为内置 Skill 声明原三个动作；`engineering` 保持现有 manifest/资源作为 builtin 兼容注册；不保留独立 builtin 动作表。
- Reason: 内置与外部走同一校验、目录、MCP、动作目录路径，消除双重来源与 Desktop 硬编码；内置 Skill 同时充当外部作者样例；`engineering` 迁移会牵动 `skill_audit` 字段校验与既有测试/版本快照，风险大于收益。
- Alternatives: 继续在 Desktop/Core 维护 builtin 动作清单并只把外部动作插件化（两套模型、无法 dogfood）；把三个动作合并进 `engineering` Skill（改坏现有 manifest 校验并混淆治理 wrapper 与具体任务入口）。
- Consequences: 新增 `assets/skills/workspace-actions/**` 与目录适配层；`i18n.py` prompt 文案需小幅更新指向 `hek_skill_read`；内置动作默认不变。
- Owner: Core `engine/skills` + `assets/skills` + Desktop `AgentDock`。

### D2: Skill 通过 HEK MCP 托管与执行，不写入 Agent Skill root

- Choice: 导入 Skill 文件留在 Core 管理目录，经 `hek_skill_list`/`hek_skill_read`/`hek_skill_run` 与 `hek://skill/<name>/*` 暴露；不复制到 `.claude/skills` 等目录，不在 Desktop 进程加载包内代码。
- Reason: 与现有 `engineering` Skill 托管边界一致；`platform_skills.py` 仅管理 OpenSpec 平台 Skill 且 repair/normalization 会清理遗留副本；Desktop 会话（Claude SDK 与 ACP）已显式注入 `hek mcp`，一份实现覆盖所有 Agent 运行时且可强制参数校验、审批、脱敏与审计。
- Alternatives: 导入时写入各 Agent 的 skill root（需要多套平台目录、drift/repair 协调、无法覆盖所有运行时，并违反 HEK v2 边界）；让 Agent 直接 shell 执行 Skill 脚本（无法强制 schema/env/审批/脱敏/审计）；在 Desktop 进程加载 Skill 的 Python 入口（安全与崩溃风险）。
- Consequences: 依赖 Agent 使用 HEK MCP；MCP `INSTRUCTIONS` 与 `_build_prompt_for` 会话头需提示可用 Skill；无 MCP 的手动 CLI 会话读不到导入 Skill（与现有工程 Skill 行为一致）。
- Owner: Core `mcp/*` + `engine/skills`。

### D3: 受控 Runner 的脚本协议与运行时范围

- Choice: v1 仅支持 `runtime: python`（`kernel/process.py::python_executable()`，遵循 `HEK_PYTHON`）；参数对象经临时 JSON 文件作为唯一额外 argv 传入 `[python, script, args_file]`；`shell=False`、cwd 为项目根、`kernel/process.py::run_command` 执行并复用其超时/截断/脱敏能力，`max_output=65536`；输出以 envelope 返回 `stdout/stderr/exit_code/duration_ms/truncated/redacted`。
- Reason: Python 跨 Windows/macOS 行为一致且与 Core 同解释器；JSON 文件避免命令行转义、长度限制与进程列表泄漏敏感参数；现有 `run_command` 已实现无 shell、超时、截断、脱敏与进程树终止，零新依赖。
- Alternatives: 支持 shell/node 字符串（平台差异、引用/注入风险大，放到后续白名单）；参数走 argv 拼接或 stdin（前者泄漏/转义问题，后者与交互脚本冲突）；直接 `subprocess.run` 新写一份（重复实现已有安全特性）。
- Consequences: 外部 Skill 脚本须用 Python 编写并遵循 argv[1] 读取 JSON 的协议；未来扩展运行时需要新白名单与对应解释器解析。
- Owner: Core `engine/skills/runner.py` + `kernel/process.py` 复用。

### D4: 凭据只声明变量名，值来自宿主环境或全局 secrets 文件，输出强制脱敏

- Choice: 清单仅允许 `env_required` 变量名（正则校验，不接受值）；运行时优先读宿主环境，缺失时读 `<global>/secrets/<skill>.env` 的简单 `KEY=VALUE`；仍缺失则 spawn 前返回 `skill.env-missing`（仅列出缺失名称）；子进程环境只含最小基础变量 + 声明变量，绝不传入 Desktop 会话 token、`HEK_GLOBAL_DIR` 等宿主变量；stdout/stderr 再经 `redact_text(extra_secrets=注入值)` 脱敏；包内 `.env*` 或 `secrets/` 文件在校验期拒绝。
- Reason: 避免凭据进入仓库/包/计划/回执/日志；缺失时 fail-closed 比返回空值或静默跳过更安全；复用 `kernel/redact.py` 现有模式。
- Alternatives: 清单内联凭据或包内 `.env`（泄漏到版本控制与导入包复制）；继承全部宿主环境（会把 session token 等泄漏给第三方脚本）；缺变量时继续运行（脚本以意外默认值连到错误环境）。
- Consequences: 用户需在启动 Desktop 的环境中设置变量或手动维护 `<global>/secrets/<skill>.env`；secrets 文件解析保持极简（不支持 shell 展开/引用），文档需说明格式；输出脱敏只能尽力匹配，无法阻止脚本把机密编码变形输出（在风险声明与 import 预览中告知）。
- Owner: Core `engine/skills/runner.py` + `kernel/redact.py`。

### D5: `risk: write` 复用 Desktop session 的 `user.prompt` confirm 队列，两段式审批

- Choice: write 脚本首次 `hek_skill_run` 校验后创建 session 绑定的 `user.prompt` confirm（复用 `desktop_requests.create_request` 现有严格参数校验与 `AgentSessionController.poll_prompts` 的提问卡片渲染），不修改 `user.prompt` 记录 schema；单独在 `<global>/v2/skill-approvals/<request_id>.json` 保存 Skill/script/script_digest/args_fingerprint/session/project 的审批绑定，`hek_skill_run(approval_request_id=...)` 在 `operation_lock(root)` 下核对 `answered`+`confirmed:true`+指纹一致+未消费后原子标记消费并执行一次；拒绝/取消/过期返回 `skill.denied`；无有效 Desktop 会话的 write 调用返回 `desktop.channel-unavailable`。
- Reason: 现有队列已强制 session 绑定、单会话单 pending、超时过期与结构化结果校验，且 Agent 聊天界面已能渲染 confirm 卡片并写回答案，无需新 UI 或改变队列契约；独立审批记录实现精确指纹绑定与单次消费，避免改动共享 `user.prompt` 参数白名单。
- Alternatives: 给 `user.prompt` 增加可选 metadata 字段（触发既有校验/测试/规范改动，收益只是少一个记录文件）；同步阻塞工具调用等待用户点击（无内建事件循环，易超时/死锁）；依赖 Agent 自身权限层作为唯一确认（`approve-all` 模式下无法兜底，且手动 CLI 行为不一致）；write 脚本第一版直接禁止（会阻挡真实排查/修复场景）。
- Consequences: Agent 需要两轮调用与轮询（MCP instructions 与工具描述说明流程）；审批记录需清理策略（按请求过期或成功消费后删除/标记）；手动 CLI 仅能运行 read 脚本。
- Owner: Core `engine/skills/runner.py` + `engine/desktop_requests.py`（只读复用）。

### D6: 目录聚合、标签解析与动作目录 API 形状

- Choice: `engine.chat_actions.catalog_chat_actions(root, locale, context)` 聚合有效 Skill 的 actions；`i18n_key` 仅内置 Skill 可用，Core 返回 `{i18n_key: ...}` 标记由 Desktop 用 `tr()` 解析，外部包使用内联 locale 映射由 Desktop/服务按“当前 locale → 主语言前缀 → en → 首项”回退；prompt 变量 `{project}`/`{project_name}`/`{root}`/`{workspace}`/`{language}` 由 Core 纯函数展开，`{input}` 保留由 Dock 在发送时替换，未含 `{input}` 时维持 `prompt + "\n" + typed`；动作按 `order`、`id` 排序；`when` 由 Core 求值；`disabled_actions` 取全局与项目并集。
- Reason: 本地化文本仍以 Desktop `i18n.py` 为单一来源且保留现有 key；外部包不依赖 Desktop 内部 key 命名空间；变量展开集中 Core 可测试且 Desktop 不重复逻辑；Dock 保持只做展示与简单字符串替换，不调用服务。
- Alternatives: Core 直接返回已翻译文本（需把中英文案迁出 `i18n.py` 或复制一套翻译）；Desktop 自己解析 `when` 与模板（CLI/API 与 Desktop 行为易漂移）；三态启停（项目可重新启用全局停用项，增加状态复杂度与 UI 语义负担）。
- Consequences: `services/chat_actions_service.py` 提供无 Qt 的标签解析（接收 translate callable 与 locale），控制器负责把 `i18n_key` 交给 `tr`；`{input}` 替换为 Dock 中一行逻辑；并集停用语义写入 specs 与文档。
- Owner: Core `engine/chat_actions` + Desktop `services/chat_actions_service.py` + `pages/workspace_chat_controller.py` + `AgentDock`。

### D7: 导入/更新/删除统一走 kernel 事务并在计划中内联文件内容

- Choice: 全局作用域 `plan root = global_dir()`，项目作用域 `plan root = 项目根`；计划把校验后的 UTF-8 文本文件作为 `Action(kind="create"/"update", content=...)` 内联、旧文件 `delete`、状态文件 `write`，用 `kernel.apply.bind_plan` 绑定包目录 tree 与状态文件快照，`save_plan` 保存，apply 走 `apply_stored_plan`（含备份、回滚、回执、操作锁）；更新/删除前备份由 kernel 处理；预览元数据保存在 plan `extra`，apply 要求 `confirm: true`。
- Reason: 允许的文件均为 UTF-8 文本且总量 ≤2 MiB，内联内容使 `plan_id` 完整绑定即将写入的字节，避免计划与临时文件之间被替换；完全复用 `apply_plan` 的原子写、备份、回滚、回执与锁，不引入新事务框架；与 `global_gates_root()` 先例一致（仅把根设为 `global_dir()` 以便状态/插件路径与现有全局布局一致）。
- Alternatives: 计划只引用临时目录的 `source`（临时目录清理/被篡改问题，plan_id 未绑定来源字节）；直接 `shutil.copytree` 写目标（无快照绑定/回滚/回执）；为全局技能另建独立 plan store（重复现有机制）。
- Consequences: 计划 JSON 体积可到数 MB（可接受）；项目作用域计划落在项目 `.hek/state/plans`（现有 HEK 计划位置），全局计划落在 `<global>/.hek/state/plans`，回执分别位于对应根的 `.hek/state/receipts`；apply 后计划记录被消费删除（重复 apply 返回 `operation.not-found`）。
- Owner: Core `engine/skills/service.py` + `kernel/apply.py`/`plan_store.py` 复用。

### D8: MCP 读取/资源泛化与 `engineering` 兼容适配

- Choice: `hek_skill_read` 增加可选 `skill` 参数，缺省 `engineering` 时完全沿用 `engineering_skill.py` 的路径解析与错误码；其他 Skill 通过 `resolve_skill_path` 白名单读取包内文本；`hek://skill/<name>` 作为入口 `SKILL.md` 别名，`hek://skill/<name>/<relative>` 读取文件；`hek_skill_list` 返回有效 Skill 与诊断；`list_resources` 覆盖内置 + 全局启用 Skill，cwd 为有效项目时追加项目级 Skill。
- Reason: 保持现有 `engineering` 调用与测试零回归；统一 URI 语法便于 Agent 与客户端；资源列表无 `path` 参数，使用进程 cwd（Desktop 会话与 `hek mcp` 均以项目为 cwd）是现有 MCP 进程模型的自然选择。
- Alternatives: 新建 `hek_custom_skill_read` 与不同 URI 方案（调用方需区分内置/外部，工具面膨胀）；把 engineering 也迁入新引擎（牵动 `skill_audit._REQUIRED_MANIFEST_FIELDS`、资源测试与版本快照，收益小）。
- Consequences: `engineering` 在目录中通过适配记录呈现（无 scripts/actions）；`list_resources`/`read_resource` 在无项目目录时仍返回内置与全局 Skill；未知 URI 维持 `ResourceNotFound`。
- Owner: Core `mcp/tools.py` + `mcp/resources.py` + `engine/skills/catalog.py`。

### D9: Desktop 分层与刷新触发

- Choice: `AgentDock` 只接收解析后的纯文本描述符列表（`set_auxiliary_actions`），不感知 Core；`WorkspaceChatController` 通过 Qt-free 服务异步拉取（`async_task.submit` + 递增 `self._action_seq` 丢弃过期响应），触发点为会话激活、项目切换、语言变化（`language_manager.language_changed`）与 `SettingsDialogController.skills_changed`（由 `MainWindow` 连接到 `WorkspaceChatController.refresh_auxiliary_actions`）；设置页组件 `SkillsSettingsSection` 只发 `import_requested(source, scope)`、`apply_requested(plan_id)`、`remove_requested(skill, scope)`、`set_enabled_requested(skill_or_action, enabled)`、`refresh_requested` 等意图信号，`pages/skills_controller.py` 负责异步调用与预览/确认对话框，`SettingsDialogController` 管理其生命周期。
- Reason: 遵循 `docs/desktop-v2-ui.md` 的组件/页面/服务分层与 `async_task` 约定；序号令牌避免快速切换会话/项目时旧响应覆盖新目录；`skills_changed` 信号不引入页面间直接依赖；弹层超过 3 项时用横向 `QScrollArea`（卡片少于等于 3 时保持等宽 Expanding，超过 3 时固定卡片宽度可横向滚动，弹层宽度限制在 dock 宽度内）保持单手可达且不裁切。
- Alternatives: 在 `AgentDock` 内直接调用服务或轮询 Core（违反分层）；每次打开弹层同步请求（卡顿且无法跨语言/项目一致）；设置应用后靠重启/重新进入会话生效（不满足“动态启用”）。
- Consequences: 设置页新增导航分区与 i18n key；`SettingsDialogController` 新增 `skills_changed` 信号与 `SkillsController` 取消/清理逻辑；需要更新 `main_window.py` 接线并在既有 offscreen 冒烟（如存在）中覆盖。
- Owner: Desktop `components/lifecycle/agent_dock.py`、`pages/workspace_chat_controller.py`、`components/settings/*`、`pages/skills_controller.py`、`pages/settings_dialog_controller.py`、`windows/main_window.py`。

### D10: 审计事件扩展与密钥/输出边界

- Choice: 在现有 `.hek/state/skill-events.jsonl` 上新增 `run`/`run-failed`/`run-denied`，`record_skill_event` 的 `detail` 限制为元数据对象并由 `skill_metrics` 聚合 `by_script`；执行输出仅存在于 `hek_skill_run` 返回 envelope，不落盘到审计或回执；导入/启停/卸载审计沿用 `engine/oplog.py` 与 receipt 机制。
- Reason: 复用已有审计文件与 `skill.metrics` API/CLI，避免新日志通道；元数据足够排查“哪个 Skill/脚本被执行/失败/拒绝”；输出可能含敏感业务数据，不应持久化到项目。
- Alternatives: 新建 `skill-runs.jsonl` 存输出（扩大敏感数据面与文件体积）；不审计脚本调用（失去治理可观测性）；把运行事件扩大为完整 stdout（违反脱敏与最小化原则）。
- Consequences: 需要更新 `skill_audit.py` 的 `SKILL_EVENTS` 与既有 `skill.record-event` 校验（新增合法事件值）；`skill_metrics` 既有输出字段保持并新增 `by_script`。
- Owner: Core `engine/skill_audit.py` + `engine/skills/runner.py`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| `skill-pack.v1` schema/语义校验与保留名/路径/大小/扩展名/凭据限制 | unit / contract | `python -m unittest hek-core/tests/unit/test_skills.py -v`（含 `SkillPackValidationTests`、`SkillPackSafetyTests`）与 `python -m unittest hek-core/tests/unit/test_contracts.py -v` | 合法包通过；非法清单/保留名/符号链接/越界/超限/凭据文件被拒绝且给出对应诊断；契约 schema 可加载并通过 `validate` |
| 内置 `workspace-actions` Skill 与 `engineering` 兼容 | unit | `python -m unittest hek-core/tests/unit/test_skills.py -v`（`BuiltinSkillTests`）与 `python -m unittest hek-core/tests/unit/test_version_snapshot.py hek-core/tests/unit/test_versioning.py -v` | `workspace-actions` 三个动作、顺序/图标/key 正确；`engineering` 文件/版本/资源不变；版本快照在 bump 后重建并通过 |
| 作用域合并优先级、启用/停用、篡改/无状态包隔离 | unit | `python -m unittest hek-core/tests/unit/test_skills.py -v`（`SkillCatalogTests`、`SkillEnablementTests`） | project 覆盖 global；禁用/篡改/无状态包被排除且诊断存在；其余 Skill 与内置动作不受影响 |
| 导入/更新/移除事务：plan 无副作用、apply 回执/回滚/备份、过期计划、保留覆盖 | unit / integration | `python -m unittest hek-core/tests/unit/test_skills.py -v`（`SkillImportTransactionTests`） | plan 不改目标；apply 成功后目录/状态/回执正确；失败回滚；`plan.changed`/缺确认被拒；更新保留停用状态并备份 |
| MCP `hek_skill_list/read/run` 与资源兼容 | unit / integration | `python -m unittest hek-core/tests/unit/test_mcp.py -v`（新增用例） | list 返回有效 Skill 与诊断；`hek_skill_read(path=...)` 旧调用兼容；`hek://skill/engineering` 与 `hek://skill/workspace-actions/...` 可读；未知/禁用返回对应错误码 |
| Runner 参数/环境/超时/截断/脱敏/审计与 write 两段审批 | unit / integration | `python -m unittest hek-core/tests/unit/test_skills.py -v`（`SkillRunnerTests`、`SkillApprovalTests`） | 合法脚本返回结构化结果并记 `run`；无效参数/缺环境不 spawn；超时/非零退出映射错误并记 `run-failed`；输出截断与脱敏；审批确认后仅执行一次、拒绝记 `run-denied`、重放/错误指纹/无会话均被拒 |
| 辅助操作目录：来源、排序、本地化回退、prompt 变量、条件、停用 | unit | `python -m unittest hek-core/tests/unit/test_chat_actions.py -v` | 默认仅三内置动作（限定 id、order 10/20/30）；导入动作按 order/id 合并；禁用项不出现；变量展开与 `when` 过滤正确；非 `prompt` kind 在清单校验期被拒 |
| API / CLI 契约与 envelope 一致性 | unit / CLI | `python -m unittest hek-core/tests/unit/test_api.py hek-core/tests/unit/test_cli.py -v` 与 `python -m hek_core.cli.main skills list --path . --json`（或 `hek skills list --json`） | 新 API 方法返回 `api-envelope.v1` 且与引擎诊断一致；CLI plan/apply 二段式与退出码正确；既有 `skill.verify/record-event/metrics` 通过 |
| Desktop 动态弹层/标签/发送语义与初始化 | manual offscreen（或现有检查方式） | 引入 `QApplication` 离屏运行 `AgentDock`：调用 `set_auxiliary_actions` 传 0/2/6 个描述符，模拟选择/输入/发送/`retranslate()`；`python -m compileall -q hek-desktop/src/hek_desktop` 与 `python -c "import os; os.environ['QT_QPA_PLATFORM']='offscreen'; from PySide6.QtWidgets import QApplication; from hek_desktop.components.lifecycle.agent_dock import AgentDock; app=QApplication([]); d=AgentDock(); d.set_auxiliary_actions([]); ..."`（按实现补充） | 空目录不弹层；卡片按序重建；6 项可滚动且全部可点击；发送拼接正确；语言切换后文案更新；旧静态常量已删除 |
| 设置页导入/启停/卸载与目录刷新不重启 | manual offscreen + unit（服务） | 离屏构造 `SettingsDialog`/`SkillsSettingsSection` 与 `SkillsController`（模拟 `SkillsService`）验证信号与状态；全量核心测试 `python -m unittest discover -s hek-core/tests -t hek-core -v` | 导入确认后发出 `skills_changed` 并刷新 `AgentDock`；禁用/移除后对应卡片消失；错误诊断可见；全量核心测试通过 |
| 版本与打包 | build / contract | `python scripts/bump_version.py --core`、`python scripts/bump_version.py --desktop`、`python -m unittest hek-core/tests/unit/test_versioning.py -v`、`python -m pip install -e hek-core` 后 `hek skills list --json` | Core/Desktop 独立版本合法；bundled snapshot 与 live `build_snapshot()` 一致；打包后资产/schema 可读 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 外部脚本可执行任意代码（网络、文件、数据库写入），HEK 仅约束启动与输出，不是沙箱 | 误用/恶意脚本可造成副作用或数据风险 | 导入预览列出全部文件、`risk`、`env_required` 并要求确认；write 风险强制 Desktop 审批；文档明确“导入即信任代码”，首期只允许 Python 与已声明脚本；后续可评估 OS 级沙箱与网络代理策略 | no |
| R2 | `<global>/secrets/<skill>.env` 明文存放凭据 | 本机其他进程/用户可读取 | 仅作为宿主环境变量缺失时的可选便利；文档建议优先用系统环境变量/密钥管理注入；不写入项目、不写日志；限制文件权限并提示 | no |
| R3 | `write` 审批两段式要求 Agent 遵守“pending → 轮询 → 带 `approval_request_id` 重调”流程，部分模型可能不重试或误用 | write 脚本无法执行或流程卡住 | 工具描述与 MCP instructions 明确流程与 `request_id` 用法；未带审批的重复调用复用已有 pending 请求（`desktop.prompt-busy` 时返回已有/错误可读）；超时后清理；错误码 `skill.approval-invalid`/`desktop.channel-unavailable` 给出可操作说明 | no |
| R4 | MCP resources 没有 project path 参数，依赖服务进程 cwd；某些客户端启动 cwd 可能不是项目根 | 项目级 Skill 资源列表/读取可能缺失 | `hek_skill_read`/`run`/`list` 均支持显式 `path` 参数；资源仅作为便捷通道，内置/全局 Skill 始终可见；Desktop 会话与标准项目配置以项目根为 cwd；资源解析失败不影响工具调用 | no |
| R5 | 动作 id 改为限定 id，若有外部脚本或用户侧自动化直接调用内部 `AgentDock.set_auxiliary_action("requirement_create")` 会失效 | 内部 API 破坏（非用户数据） | 已在 proposal 明确为内部不兼容；`set_auxiliary_action` 继续校验并安全清空未知 id；文档与 i18n key 保持；无持久化动作 id 需迁移 | no |
| R6 | 新增资产/schema 改变 `assets`/`contracts` 快照，若忘记重建 bundled `version_snapshots/<core>.json` 会导致 `test_versioning` 失败 | CI 失败/发布阻断 | 任务中显式包含 bump 后调用 `write_bundled_snapshot()` 并运行 `test_versioning.py`；把该检查列为 stop condition | no |
| R7 | 弹层超过 3 个动作时的横向滚动在触控板/键盘可达性与 QSS 样式上需要适配 | 交互退化或样式不协调 | 采用 `QScrollArea` + 固定宽度卡片 + `metrics.px` 缩放，保留 tab/键盘焦点与 accessible name；卡片数 ≤3 时保持现有等宽外观；实现后离屏与人工验证 | no |
| R8 | 审批/脚本执行过程中的 `user.prompt` 与 Agent 权限层（Claude/ACP permission）同时触发，交互上可能出现两次确认 | 体验困惑 | 文档/说明区分：Agent 工具权限由 Agent 运行时管理，HEK 的 confirm 仅在 `risk: write` 时出现；只读脚本只受 Agent 权限层；后续可考虑会话级别 always-allow（不在本次范围） | no |
| R9 | `when.project_markers` 使用相对 marker 存在性检查，符号链接/大小写差异可能导致判定不同 | 条件动作显示不一致 | 复用 `kernel.paths` 安全拼接、不跟随链接；marker 仅做存在性判断并在校验期限制为相对安全路径；文档说明匹配规则 | no |
| R10 | 项目级 `.hek/skills.yaml`、`.hek/plugins/skills/` 与 `.hek/state/skill-events.jsonl` 首次出现于 `.hek/` 下；`governance.EXCLUDED_DIRS` 已包含 `.hek`（不会被视为受治理源码），但 `is_agent_protected_control_path` 尚未保护这些路径 | 若不加保护，Agent 可通过直接写文件绕过导入/状态事务或伪造 Skill 文件 | 已核对 `engine/governance.py`：`.hek` 在 `EXCLUDED_DIRS` 中，`PROTECTED_CONTROL_PATHS`/`is_agent_protected_control_path` 未覆盖技能路径；实现时在 `is_agent_protected_control_path` 增加 `.hek/skills.yaml`、`.hek/plugins/skills/**` 与 `.hek/state/skill-events.jsonl`（仅 HEK 事务/Runner 写入），并补 `test_agent_normalize`/治理相关用例；任务见 1.4 | no（已核对，按 1.4 实现保护） |
| R11 | 交互式脚本/长输出或写入型数据库脚本若被误声明为 `read`，审批保护会被绕过 | 安全边界依赖作者正确声明 | 导入预览显著展示 `risk`，设置页显示每个脚本 risk 标签；文档要求写操作必须声明 `write`；后续可加静态提示（如 SQL 写关键字警告，不在本次范围） | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [x] C1 Confirm the recommended architecture and component boundaries in D1, D2, D6, D8, D9 (统一 Skill 包模型、MCP 托管、动作目录聚合与 Desktop 分层刷新).
- [x] C2 Confirm interface, data, compatibility, and migration choices in D3, D4, D5, D7 (Python-only runner 协议、凭据策略、两段式 write 审批、内联内容的 kernel 事务与状态文件、`engineering`/旧调用兼容).
- [x] C3 Confirm delivery, rollback, verification, and accepted residual risks in D10 and Risks R1–R9, R11 (审计事件扩展、脚本信任模型、secrets 文件、审批交互、弹层滚动).
- [x] C4 Confirm the R10 mitigation: `.hek/skills.yaml`、`.hek/plugins/skills/**` 与 `.hek/state/skill-events.jsonl` 加入 `is_agent_protected_control_path` 保护（由 HEK Skill 事务/Runner 独占写入），并确认无其他阻塞性风险。
