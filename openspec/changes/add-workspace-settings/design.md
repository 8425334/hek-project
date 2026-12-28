# Design

## Design Summary

在工作区概览页标题栏新增工作区设置入口，打开 `WorkspaceSettingsDialog`（基本信息 / 成员仓库 / 默认偏好三个分区），并补齐底层能力：

1. Desktop `WorkspaceService` 新增原子更新方法，`workspaces.json` 升级为 `schema_version: 3`（只新增可选 `agent_language` 字段，向后兼容 v2 读取）；
2. Desktop `MembershipService` 补齐 Core 已实现的 `set_primary_plan/apply` 与 `remove_member_plan/apply_remove_member` 封装，成员管理全部走 Core Plan → Confirm → Apply；
3. Core 增加“仅更新已有 binding 名称”的辅助，配合既有 `sync_workspace` 解决改名与路径重定位后的 binding 同步，并把同步状态结构化展示到设置页；
4. Core 门禁引擎在 `add-gates-management` 的全局通用门禁层之上新增工作区默认门禁层（`<global HEK dir>/gates-config/workspaces/<workspace_id>.yaml`），优先级为「预设/清单默认 < 全局 < 工作区 < 项目」，高风险修改需要绑定工作区配置 digest 的 Desktop GUI 审批，`gates.*` 入口新增可选 `workspace_id` 透传；
5. Desktop 工作区级 Agent 工作语言覆盖保存在工作区记录中，启动 onboarding 向导与 upgrade/reinstall 对话框时按“工作区覆盖优先，否则回落全局”注入提示词。

该方案解决了工作区设置占位、无更新能力、成员管理不完整、绑定同步静默失败以及缺少工作区级默认（Agent 语言、门禁）的问题，同时保持项目事实保护、Desktop GUI 审批与分层组件化规则不变。

## Scope and Constraints

- In scope：工作区设置入口与对话框；基本信息（名称、所有者）编辑与只读诊断；Core binding 状态展示与重新同步；成员仓库完整管理（列表、添加、移除、切换主仓库）；路径重定位；工作区级 Agent 工作语言；工作区默认门禁层（Core 存储/合并/计划/应用/审批 + Desktop 面板与控制器）；相关 API/CLI/MCP 可选 `workspace_id`；i18n、主题与测试。
- Out of scope：设置内删除工作区入口（保留首页行删除与现有确认流程）；成员仓库的 Git 提交/合并；工作区路径的“自动迁移/复制目录”；工作区自定义门禁（`custom_gates` 仍只在 Project Detail）；项目级事实文件（`profile.yaml`/`identity.yaml`/`ai.json`/`approval.yaml`/`gates.yaml`）的任何直接编辑；工作区导入/导出与绑定文件体检（P2 后续）。
- Constraints：
  - 所有写操作遵守 Plan → Confirm → Apply → Receipt（Core 侧）或确认对话框 + `async_task.submit` + 单调序号丢弃过期响应（Desktop 本地工作区记录）；
  - 初始化与审批仅限 Desktop GUI；受保护控制面与高风险门禁必须人工 GUI 审批；
  - 不新增第三方运行时依赖（Core 保持 stdlib-only，Desktop 仅既有 PySide6 等）；
  - `docs/desktop-v2-ui.md` 分层：页面只定义 `Page` 子类；可复用组件在 `components/`；组件只发 intent signal，不导航、不直接调用服务；无硬编码用户可见文案（中英文键集合一致）；无轮询定时器（事件驱动或用户操作触发刷新）；
  - 同一项目可加入多个 workspace，成员变更只能影响当前 `workspace_id` 下的成员关系；
  - 工作区门禁配置与审批记录只写入用户级全局目录，不写入任何项目仓库。
- Assumptions：
  - 活动变更 `add-gates-management` 的全局通用门禁层（`global_gates_root`、`plan_global_gates_config`、`approve_global_gate_config`、`gates.overview/global_*` 等）按现有实现作为本方案前提；
  - 现有 `Workspace` 记录字段（`workspace_id`、`name`、`path`、`owner`、`created_at`）与首页创建/删除流程保持不变。

## Current State

- Entry points：
  - 工作区概览页标题栏动作在 `hek-desktop/src/hek_desktop/pages/workspace_overview_page.py` 的 `_build_ui` 中创建（`board_button`、`info_button`、`switch_button`），通过 `PageHeader.add_action` 加入；尚无设置入口；
  - 设置页「工作区设置」分区 `hek-desktop/src/hek_desktop/components/settings/workspace_section.py` 只渲染标题、卡片标题与 `settings.workspace_notice` 提示文案；
  - 成员添加入口在工作区概览页 `_open_add_member` / `_plan_add_member` / `_apply_add_member`，使用 `AddMemberDialog` 与 `MembershipService.plan_add/apply_add`；
  - 门禁全局层管理入口在 `components/settings/gates_section.py` + `pages/gates_controller.py` 的 `GatesGlobalController`，面板为 `components/gates/panel.py` 的 `GatesConfigPanel(project_mode=False)`；
  - Agent 语言注入在 `components/onboarding/wizard.py`（`agent_language_instruction()`）与 `components/upgrade/dialog.py`（`append_agent_language_instruction(prompt)`），全局值存于 QSettings（`services/agent_language.py`）。
- Current owners：
  - 工作区记录与生命周期：`services/workspace_service.py`（`Workspace`、`WorkspaceService`、`_SCHEMA_VERSION = 2`，只有 create/list/get/delete）；
  - Core 绑定同步：`services/workspace_binding_service.py`（`sync_workspace` 返回 `status: ok|skipped|error` 与 `reason: incomplete-input|core-unavailable|no-members|primary-missing|primary-duplicate`）、`services/scope_service.py`（`WorkspaceScopeService.load` 忽略跳过原因）；
  - 成员计划：Core `hek-core/src/hek_core/engine/federation/membership.py` 已实现 `add_member_plan/apply_member_plan`、`set_primary_plan/set_primary_apply`、`remove_member_plan/apply_remove_member`；Desktop `services/membership_service.py` 只封装 `plan_add/apply_add`；
  - 门禁解析/应用：Core `hek-core/src/hek_core/engine/gates/config.py` 的 `resolve_effective`（合并 `global_overrides` 与 `project_overrides`，`_merge_overrides` 仅两层）、`global_gates_risk`、`record/verify_global_gate_config_approval`、`plan_global_gates_config`；`engine/gates/service.py` 的 `gates_overview/gates_status/gates_plan/gates_apply/gates_run/global_gates_get/global_gates_plan/global_gates_apply/approve_global_gate_config`；`engine/gates/runner.py` 调用 `resolve_effective`；API `hek-core/src/hek_core/api/server.py`、CLI `cli/main.py`、MCP `mcp/tools.py` 的 gates 方法均无 `workspace_id` 参数。
- Evidence：
  - `hek-desktop/src/hek_desktop/services/workspace_service.py:46`（`Workspace` 字段）、`:111`（`WorkspaceService` 写方法）、`:224`（`_load_unlocked` 忽略未知字段）；
  - `hek-desktop/src/hek_desktop/components/settings/workspace_section.py:11`；`hek-desktop/src/hek_desktop/i18n.py:645-646`（`settings.card_workspace` / `settings.workspace_notice`）；
  - `hek-desktop/src/hek_desktop/services/workspace_binding_service.py:39-105`（同步状态与跳过原因）；
  - `hek-core/src/hek_core/engine/federation/membership.py:220-378`（`set_primary_*`、`remove_member_*`）；
  - `hek-core/src/hek_core/engine/gates/config.py:429-724`（`resolve_effective`）、`:325-375`（`global_gates_risk`）、`:377-427`（全局审批）；
  - `openspec/specs/workspace-federation/spec.md`、`openspec/specs/workspace-scope/spec.md`、`openspec/specs/gates-engine/spec.md`、活动变更 `openspec/changes/add-gates-management/**`。
- Limitations：工作区创建后不可更新；成员只能添加不能移除/切换主仓；绑定同步失败不可见；Agent 语言与门禁均无工作区级覆盖。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    OverviewPage[WorkspaceOverviewPage] -->|打开入口/刷新scope| WSController[WorkspaceSettingsController]
    OverviewPage --> Header[PageHeader workspaceSettingsButton]
    WSController --> WSService[WorkspaceSettingsService]
    WSController --> WSSvc[WorkspaceService.update_workspace]
    WSController --> MemSvc[MembershipService<br/>set_primary/remove_member]
    WSController --> BindSvc[WorkspaceBindingService.sync_workspace]
    WSController --> GatesSvc[GatesService.workspace_*]
    WSController --> AgentLang[agent_language 解析]
    Dialog[WorkspaceSettingsDialog components] -->|intent signals| WSController
    Dialog --> Basic[BasicInfoSection]
    Dialog --> Members[MembersSection]
    Dialog --> Prefs[PreferencesSection + GatesConfigPanel workspace scope]
    WSSvc --> Store[(workspaces.json v3)]
    MemSvc --> CoreMem[Core federation.membership]
    BindSvc --> CoreBinding[Core lifecycle.workspace.sync_workspace_binding<br/>binding.update_binding_name]
    GatesSvc --> CoreGates[Core gates.service<br/>gates.workspace.get/plan/apply]
    CoreGates --> GatesCfg[Core gates.config<br/>resolve_effective workspace layer]
    GatesCfg --> WSGatesFile[(global HEK dir/gates-config/workspaces/id.yaml)]
    GatesCfg --> WSAop[(workspace approvals<br/>gate-config-workspace-hex.json)]
    AgentLang --> Prompt[OnboardingWizard / UpgradeDialog prompts]
    SettingsPlaceholder[SettingsPage WorkspaceSettingsSection 引导说明] -.指向.-> Header
```

依赖方向：`pages/controllers` → `components`（仅信号）与 `services`；`services` → Core 模块（延迟导入，Qt-free）；Core 不依赖 Desktop。`components/settings/workspace_section.py` 保持只读引导，不持有业务逻辑。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `hek-desktop/src/hek_desktop/services/workspace_service.py` | `Workspace.agent_language`；`update_workspace` 校验/加锁/原子保存；schema v3 读写兼容 v2 | 标准库、`i18n.tr` | UI、Core binding | modify |
| `hek-desktop/src/hek_desktop/services/workspace_settings_service.py`（新增） | 汇总工作区设置视图数据（成员 `unit_id`/主仓/HEK 状态、绑定状态、路径预扫描）；编排改名后的 binding 名称更新与路径重同步；保持 Qt-free 可注入 fake | `workspace_service`、`workspace_binding_service`、`project_service`、`membership_service`、`scope_service` | 导航、弹窗、异步调度 | add |
| `hek-desktop/src/hek_desktop/services/membership_service.py` | 新增 `plan_set_primary/apply_set_primary`、`plan_remove_member/apply_remove_member` 薄封装 | Core `federation.membership` | 成员校验规则重写、UI | modify |
| `hek-desktop/src/hek_desktop/services/agent_language.py` | 新增工作区覆盖解析（工作区非空优先，否则全局），提示词注入接受 `workspace_language` | `i18n` | 工作区存储读写 | modify |
| `hek-desktop/src/hek_desktop/services/gates_service.py` | 新增 `workspace_get/workspace_plan/workspace_apply/approve_workspace_gate_config`；`overview/run/status` 透传 `workspace_id` | Core `gates.service`、`approval.center` | 门禁校验/合并规则 | modify |
| `hek-desktop/src/hek_desktop/pages/workspace_settings_controller.py`（新增） | 异步加载/保存/成员计划应用/路径重定位/重同步/Agent 语言保存；单调序号丢弃过期响应；向概览页发变更通知 | 上述 services、`async_task`、Qt 对话框 | 组件布局、直接写 Core 文件 | add |
| `hek-desktop/src/hek_desktop/pages/gates_controller.py` | 抽取共享层控制器基类并新增 `WorkspaceGatesController`（工作区门禁 get/preview/apply/审批） | `GatesService`、`ConfirmDialog`、`AsyncTaskSignals` | 面板渲染逻辑 | modify |
| `hek-desktop/src/hek_desktop/components/workspace_settings/`（新增） | `WorkspaceSettingsDialog` 及 `BasicInfoSection`、`MembersSection`、`PreferencesSection`；只渲染状态并发出 intent signals | Qt、`ui/style`、`GatesConfigPanel`、`tag.py` | 调用服务、导航、持久化 | add |
| `hek-desktop/src/hek_desktop/components/gates/panel.py` | 支持工作区 scope 的标题与来源标签（`global/workspace/project`），不提供自定义门禁区域 | `gates` 文案、`theme` | 调用服务 | modify |
| `hek-desktop/src/hek_desktop/pages/workspace_overview_page.py` | 标题栏新增 `workspace_settings_button`；打开并托管设置对话框/控制器；设置变更后重载 scope；注入 Agent 语言覆盖 | 新增 controller、既有 scope 加载 | 表单字段校验细节 | modify |
| `hek-desktop/src/hek_desktop/components/onboarding/wizard.py`、`components/upgrade/dialog.py` | 使用工作区 Agent 语言覆盖生成提示词 | `agent_language` | 工作区记录读取 | modify |
| `hek-desktop/src/hek_desktop/components/settings/workspace_section.py` + `i18n.py` | 占位段改为引导说明；新增双语键 | `i18n`、`ui/style` | 工作区写入 | modify |
| `hek-core/src/hek_core/engine/federation/binding.py` / `lifecycle/workspace.py` | 新增 `update_binding_name(workspace_id, name)`（校验并保存现有 binding，无 binding 返回 not found） | `utils/jsonio`、contracts 校验 | 工作区发现逻辑 | modify |
| `hek-core/src/hek_core/engine/gates/config.py` | 工作区门禁层存储/校验/风险/合并/审批；`resolve_effective(..., workspace_id=None, workspace_config=None)` | kernel Plan/apply、contracts | Desktop UI、MCP | modify |
| `hek-core/src/hek_core/engine/gates/service.py` | `gates.workspace.get/plan/apply`、`approve_workspace_gate_config`；`gates_overview/gates_status/gates_run` 增加可选 `workspace_id` 透传 | `gates.config`、`apply_stored_plan` | 工作区存储 | modify |
| `hek-core/src/hek_core/engine/gates/runner.py` | `gates_run(..., workspace_id=None)` 传递给 `resolve_effective` | `gates.config` | — | modify |
| `hek-core/src/hek_core/api/server.py`、`cli/main.py`、`mcp/tools.py` | API `gates.workspace.get/plan/apply` 与可选 `workspace_id` 参数；CLI `--workspace`；MCP `hek_gates_status/run` 可选 `workspace_id`（无写入工具） | `gates.service` | 规则实现 | modify |
| `hek-core/src/hek_core/engine/lifecycle/*`、`federation/board.py`、`engine/approval/center.py` | 已持有 `workspace_id` 的调用透传到 `resolve_effective`/overview/run（仅门禁解析相关调用） | `gates.config` | 新增工作区层逻辑 | modify |

## Runtime Flows

### 改名 / 修改所有者（工作区设置基本信息）

```mermaid
sequenceDiagram
    participant User as 用户
    participant Dialog as WorkspaceSettingsDialog
    participant Ctrl as WorkspaceSettingsController
    participant Store as WorkspaceService
    participant Bind as WorkspaceSettingsService
    participant Core as Core binding
    User->>Dialog: 编辑名称/所有者并点击保存
    Dialog->>Ctrl: save_basic_info_requested(name, owner)
    Ctrl->>Store: update_workspace(id, name, owner)
    Store-->>Ctrl: 校验失败 WorkspaceValidationError/WorkspaceExistsError 或新 Workspace
    Ctrl->>Bind: 改名时 best-effort update_binding_name + sync_workspace(name)
    Bind->>Core: update_binding_name(id, name) / sync_workspace
    Core-->>Bind: {ok|not found|skipped|error}
    Bind-->>Ctrl: 绑定状态（不作为本地保存失败）
    Ctrl-->>Dialog: 刷新字段、绑定状态与错误提示
    Ctrl-->>Overview: workspace_changed → 重载 scope/标题/项目列表
```

失败分支：本地校验失败直接回显错误不触碰 Core；binding 更新/同步失败不回滚本地已保存名称，只更新绑定状态提示（与路径重定位同一“本地写入优先”策略）；过期异步响应按 `seq` 丢弃。

### 移除成员 / 切换主仓库

```mermaid
sequenceDiagram
    participant User as 用户
    participant Dialog as MembersSection
    participant Ctrl as WorkspaceSettingsController
    participant Mem as MembershipService
    participant Core as Core membership
    User->>Dialog: 选择成员点击移除（主仓则先选新主仓）
    Dialog->>Ctrl: remove_member_requested(unit_id, new_primary)
    Ctrl->>Mem: plan_remove_member(workspace_id, unit_id, new_primary_unit_id)
    Mem->>Core: remove_member_plan
    Core-->>Mem: preview/blocked + plan_id/diagnostics
    Mem-->>Ctrl: 响应
    Ctrl-->>Dialog: 展示计划/阻塞诊断与确认
    User->>Dialog: 确认应用
    Dialog->>Ctrl: confirm_apply_requested
    Ctrl->>Mem: apply_remove_member(workspace_id, plan_id)
    Mem->>Core: apply_remove_member
    Core-->>Mem: ok/error + binding/briefs
    Ctrl-->>Dialog: 刷新成员列表/绑定状态
    Ctrl-->>Overview: workspace_changed → 重载 scope
```

切换主仓库同理：`plan_set_primary` → 预览/确认 → `apply_set_primary`；`noop` 仅提示不写盘。添加成员沿用概览页现有 `AddMemberDialog` 流程，从设置分区发起后复用相同编排或发出请求由页面既有处理器执行。

### 路径重定位

```mermaid
flowchart TD
    A[用户选择/输入新路径] --> B[WorkspaceSettingsService.preview_path<br/>校验目录存在 + scan_projects]
    B -->|无效/无仓库| E[显示本地化错误, 不保存]
    B -->|有效| C[确认对话框: 展示将发现仓库数量/名称]
    C -->|取消| E2[关闭对话框, 无变更]
    C -->|确认| D[WorkspaceService.update_workspace(path=...)]
    D -->|失败| E3[显示错误, 原路径不变]
    D -->|成功| F[WorkspaceBindingService.sync_workspace 重同步]
    F -->|ok| G[绑定状态正常, 重载 scope]
    F -->|skipped/error| H[保留新路径, 展示原因 + 重新同步入口]
    H --> I[用户修复后点击重新同步 → F]
```

### 工作区默认门禁保存与高风险审批

```mermaid
sequenceDiagram
    participant User as 用户
    participant Panel as GatesConfigPanel(workspace)
    participant Ctrl as WorkspaceGatesController
    participant Svc as GatesService
    participant Core as Core gates.service/config
    User->>Panel: 编辑工作区默认门禁并点击预览/应用
    Panel->>Ctrl: preview_requested(config)
    Ctrl->>Svc: workspace_plan(workspace_id, config)
    Svc->>Core: plan_workspace_gates_config（校验/风险/审批检查）
    alt 高风险且无审批
        Core-->>Svc: blocked + gates.approval-required + config_digest + high_risk
        Ctrl-->>Panel: 展示高风险原因与审批入口
        User->>Panel: 点击 GUI 审批
        Panel->>Ctrl: approve_requested
        Ctrl->>Svc: approve_workspace_gate_config(digest, approver, channel=desktop-gui)
        Svc->>Core: record_workspace_gate_config_approval
        Ctrl->>Svc: 重新 workspace_plan(workspace_id, config)
    end
    Core-->>Svc: preview + plan_id
    Svc-->>Ctrl: 计划结果
    User->>Panel: 确认应用
    Panel->>Ctrl: apply_requested
    Ctrl->>Svc: workspace_apply(workspace_id, plan_id)
    Svc->>Core: apply_stored_plan（写 workspaces/<id>.yaml, 备份/回执/失败回滚）
    Ctrl-->>Panel: 刷新配置/摘要/来源
    Ctrl-->>Overview: 刷新（下次运行门禁生效）
```

### Agent 工作语言解析

```mermaid
flowchart LR
    UI[current_language] --> Resolve
    Global[全局 agent_language QSettings] --> Resolve
    WS[Workspace.agent_language 空/auto/en/zh-CN] --> Resolve{工作区非空?}
    Resolve -->|是| WVal[使用工作区值: auto→跟随界面, 或明确语言]
    Resolve -->|否| GVal[使用全局值: auto→跟随界面, 或明确语言]
    WVal --> Prompt[agent_language_instruction / append_agent_language_instruction]
    GVal --> Prompt
    Prompt --> Wizard[OnboardingWizard 提示词]
    Prompt --> Upgrade[UpgradeDialog 提示词]
```

## Interfaces and Data

- Inputs and outputs：
  - `WorkspaceService.update_workspace(workspace_id: str, *, name: str | None = None, owner: str | None = None, path: str | None = None, agent_language: str | None = None) -> Workspace`：`None` 表示不修改；`name` 去空格、非空、≤30、排除自身大小写不敏感唯一；`owner` 去空格、空值回落 `default_owner()`；`path` 复用 `validate_workspace_path`；`agent_language` 允许 `""`/`"auto"`/`"en"`/`"zh-CN"`（非法值抛 `WorkspaceValidationError`）；`workspace_id`/`created_at` 不可改。
  - `Workspace.agent_language: str = ""`（默认空 = 跟随全局）。
  - `bind name helper`：`update_binding_name(workspace_id: str, name: str) -> dict[str, Any]`，返回 `{"ok": bool, "updated": bool, "path": str | None, "error": str | None}`；binding 不存在时 `ok=False, updated=False, error="binding not found"`；存在时保持 `primary_unit_id`/`units` 不变，经 `workspace-binding.v1` 校验后 `save_binding`。
  - `MembershipService` 新方法：`plan_set_primary(workspace_id, new_primary_unit_id) -> dict`、`apply_set_primary(workspace_id, plan_id) -> dict`、`plan_remove_member(workspace_id, unit_id, *, new_primary_unit_id=None) -> dict`、`apply_remove_member(workspace_id, plan_id) -> dict`（直接透传 Core 响应）。
  - `WorkspaceSettingsSnapshot`（新增服务返回）：`workspace: Workspace`、`members: list[MemberInfo(project, unit_id, is_primary, hek_version)]`、`binding: dict`（`status/reason/error/primary_path/unit_ids/unit_paths`）、`effective_agent_language: str`（解析后代码）；`WorkspaceSettingsService.preview_path(path) -> list[Project]` 只读不保存。
  - Agent 语言：`agent_language_instruction(ui_language=None, *, workspace_language=None)`、`append_agent_language_instruction(prompt, *, workspace_language=None)`、`resolve_effective_agent_language(workspace_language, ui_language=None) -> str`。
  - Core gates：
    - `gates.workspace.get(workspace_id)` → `{status, config, present, digest, path, error}`（默认配置 `{"schema_version":1,"preset":"standard","auto_detect":True,"gates":{}}`）；
    - `gates.workspace.plan(workspace_id, config, reason=...)` → 计划响应含 `status/blocked/plan_id/config_digest/high_risk/validation_errors/errors/diagnostics/warnings`；
    - `gates.workspace.apply(workspace_id, plan_id)` → 应用回执（`status/exit_code/receipt/backup_id/rolled_back/errors`）；
    - `approve_workspace_gate_config(digest, approver_id, *, requester="desktop-user", channel="desktop-gui")` → `{status, approval|error_code|errors}`；
    - `gates.overview(root, *, workspace_id=None)`、`gates_status(root, *, workspace_id=None)`、`gates_run(root, ..., workspace_id=None)`（runner 同步透传），API 参数 `workspace_id` 可选；CLI `--workspace`；MCP `hek_gates_status`/`hek_gates_run` 新增可选 `workspace_id` 字段；
    - `resolve_effective(root, *, config=None, global_config=None, workspace_id=None, workspace_config=None, require_approval=True)`：返回新增 `workspace_config_digest`（存在工作区层时），高风险条目 `layer="workspace"`。
- Validation and errors：
  - 工作区：`WorkspaceNotFound`、`WorkspaceValidationError`（含 `error.*` 文案键）、`WorkspaceExistsError`、`WorkspaceError`；路径预扫描无效目录/无仓库返回本地化错误；`scan_projects` 可能抛 `ProjectScanError` 被包装为 `WorkspaceError`。
  - 成员：Core 返回 `blocked`（如 `workspace.primary-missing`、`workspace.membership-invalid`、`identity.missing`、`workspace.binding-stale`）与 `errors/diagnostics`，Desktop 用 `localize_diagnostic`/既有 `_member_errors` 模式本地化展示。
  - 门禁：`GatesConfigError` 错误码沿用 `gates.config-invalid`、`gates.unknown-gate`、`gates.approval-required`、`gates.approval-channel`、`schema.unsupported`；非法 `workspace_id` 格式（不匹配 `^[a-z0-9][a-z0-9-]{1,63}$`）返回阻塞/校验错误且不解析路径；非 `desktop-gui` channel 审批被拒绝。
- Persistence / schema：
  - `~/.hek-desktop/v2/workspaces.json`（可被 `HEK_DESKTOP_V2_DATA` 覆盖）：
    ```json
    {
      "schema_version": 3,
      "workspaces": [
        {"workspace_id": "ws-...", "name": "...", "path": "...", "owner": "...", "created_at": "...", "agent_language": ""}
      ]
    }
    ```
    读取兼容 v2（缺 `agent_language` 视为 `""`）；写入临时文件 `os.replace` 原子替换并保持锁；写失败抛 `WorkspaceError`。
  - 工作区门禁层：`<global HEK dir>/gates-config/workspaces/<workspace_id>.yaml`（`gates-config.v1`；`schema_version: 1`；拒绝非空 `custom_gates`）；存在时校验失败以 `gates.config-invalid` 阻塞解析并给出 remedy。
  - 工作区审批记录：`<global HEK dir>/gates-config/workspaces/approvals/gate-config-workspace-<hex_digest>.json`（`scope="gate_config"`、`digest` 为工作区配置摘要、`channel="desktop-gui"`、`approver_id`、`subject_id="workspace-gates.yaml"`）；草稿/digest 变化后旧记录不匹配即阻塞。
  - 合并规则：预设/清单默认 → 全局 `gates` 覆盖 → 工作区 `gates` 覆盖 → 项目 `gates` 覆盖（`_merge_gate_override` 逐字段合并，`params` 按参数键合并）；`preset` 取工作区非空 → 全局非空 → 项目非空 → `standard`；`auto_detect` 工作区非空 → 全局非空 → 项目；`domains` 项目非空优先，否则工作区非空，再否则全局；来源记录 `global/workspace/project`。
- Compatibility：`gates.*` 所有新增参数可选，缺省时 `resolve_effective` 结果、digest 与既有调用完全一致；现有 `gates.global.*`、项目 `gates.plan/apply`、MCP 工具名与只读/运行边界不变；`add-gates-management` 的全局层优先级不变，只在其与项目层之间插入工作区层；`workspaces.json` v2 可被新版读取，旧版 Desktop 读取 v3 时忽略 `agent_language`（字段向前兼容）。

## Quality and Operations

- Security and permissions：工作区门禁配置与审批只写入用户级全局目录，路径按 workspace_id 白名单格式校验且限制在 `gates-config/workspaces/` 内，防止路径穿越；审批必须 `desktop-gui` channel 且绑定工作区配置 digest；Desktop 不直接写 `.hek/project/identity.yaml` 或项目 `gates.yaml`；工作区路径/成员操作复用 Core 校验（路径包含、主仓库唯一、防删除受保护目录不涉及）。
- Reliability：Desktop 本地更新加锁 + 原子替换；Core 计划/应用使用 `save_plan`/`apply_stored_plan`（绑定快照、备份、回执、失败回滚）；所有异步操作使用 `async_task.submit` + 单调 `seq`，过期响应丢弃；关闭对话框取消等待并丢弃结果；binding 同步失败不破坏本地记录，可重试；工作区门禁应用失败保留旧配置并可重新计划。
- Observability：Core 计划/应用返回 `plan_id`、`receipt`、`backup_id` 与诊断；工作区门禁应用/项目门禁运行写入既有回执/报告（gate-report 记录 `effective_config_digest`，含工作区层影响）；绑定同步状态结构化（`status/reason/primary_path/unit_ids`）在设置页可见。
- Performance and capacity：工作区设置只在小规模成员（通常 1–N 个仓库）上执行目录扫描与文件读写；工作区门禁配置解析读取单个 YAML（无工作区层时不额外 I/O，保证既有路径性能不变）；不新增轮询定时器。
- UX / accessibility：对话框使用 M3 卡片/按钮样式与 `GatesConfigPanel(combo_size="small")`；加载/空/错误/忙碌状态明确；高危操作（移除主仓、切换主仓、改路径重同步失败）有确认或提示；所有文案双语、可 `retranslate()`；图标按钮提供 tooltip 与 accessibleName；门禁高风险展示原因列表与审批入口。

## Delivery and Rollback

- Implementation order：
  1. Workspace 存储与更新（`Workspace.agent_language`、schema v3、`update_workspace`、单测）；
  2. Core binding 名称辅助 + Desktop `MembershipService` 主仓/移除封装 + `WorkspaceSettingsService`（identity 解析、绑定状态、路径预览）；
  3. Core 门禁工作区层（存储/校验/风险/合并/resolve_effective 透传/审批/API/CLI/MCP/内部调用透传）；
  4. Desktop `GatesService` 工作区方法 + `GatesConfigPanel` workspace scope + `WorkspaceGatesController`；
  5. Agent 工作语言工作区解析与提示词注入；
  6. Desktop `components/workspace_settings/` + 概览页入口 + 设置页占位更新 + i18n/主题；
  7. 测试补齐、README 更新、版本 bump、全量验证。
- Migration / rollout：无需数据迁移；`workspaces.json` 读取兼容 v2，首次更新写回 v3；无工作区上下文时门禁解析保持原行为，可逐模块交付；不涉及 feature flag 或部署序列。
- Rollback：代码层可整体回退；数据层 `workspaces.json` v3 多出的 `agent_language` 字段可被回退版本忽略，回退后 v3 文件仍可读（旧版忽略额外字段）；工作区门禁配置文件与审批记录位于全局用户目录，可删除对应 `<workspace_id>.yaml` 与审批文件恢复为仅全局+项目层；Core 应用失败自动回滚备份。
- Stop conditions：工作区更新校验/并发测试失败；`resolve_effective` 在未传 `workspace_id` 时摘要或行为与基线不一致；高风险工作区配置可在无 GUI 审批时应用；成员移除/主仓切换绕过 Core plan/apply 直接写 identity；Desktop 分层测试（pages 仅 Page 子类、组件不调服务）或 i18n parity 失败；任一既有门禁/联邦/工作区测试回归。

## Decisions and Alternatives

### D1: 概览页标题栏设置入口 + 设置页引导说明

- Choice：在工作区概览页标题栏新增 `workspaceSettingsButton` 打开 `WorkspaceSettingsDialog`；设置页「工作区设置」分区改为引导说明指向该入口，不承载写入表单。
- Reason：工作区设置天然属于具体工作区，概览页已具备当前 `workspace_id`、scope 与刷新能力；设置页需要额外工作区选择器且与“设置页只做全局偏好/通用门禁”的现有职责不符。
- Alternatives：设置页分区内嵌工作区选择器（增加选择状态与跨页刷新复杂度）；两处都实现（重复入口与状态同步）。
- Consequences：设置页占位文案与 i18n 键需更新；概览页新增一个控制器与对话框生命周期管理。
- Owner：`pages/workspace_overview_page.py`、`components/settings/workspace_section.py`

### D2: 工作区存储扩展与 schema v3 兼容

- Choice：`Workspace` 新增 `agent_language: str = ""`；`_SCHEMA_VERSION` 升为 3，写回全部字段；读取 v2/v3 均兼容，缺字段视为 `""`。
- Reason：工作区级偏好与工作区记录同生命周期、同锁、同原子写入；可选字段向后兼容，无需迁移脚本。
- Alternatives：把偏好存到 QSettings 按 workspace_id 分键（数据分散、测试需双存储、删除工作区清理遗漏）；新建独立工作区设置文件（增加文件一致性问题）。
- Consequences：`workspaces.json` 版本号变化；旧版 Desktop 读取 v3 忽略新字段；需测试 v2 读取与 v3 写回。
- Owner：`services/workspace_service.py`

### D3: 更新语义与只读标识

- Choice：`update_workspace` 只接受 `name/owner/path/agent_language` 的显式传参；`workspace_id`、`created_at` 不可变；名称/路径/所有者/语言复用既有校验或统一校验；`None` 表示保持原值。
- Reason：工作区 ID 被 `identity.yaml`、Core binding、`.hek/state` 引用，修改会破坏关联；局部更新接口便于不同分区保存互不覆盖。
- Alternatives：整对象替换（并发覆盖风险、易丢字段）；允许改 ID（需迁移所有项目身份与 binding，风险与收益不匹配）。
- Consequences：字段校验错误以 `WorkspaceValidationError/WorkspaceExistsError` 返回并本地化回显。
- Owner：`services/workspace_service.py`

### D4: 改名/路径后的 Core binding 同步采用“本地写入优先 + 名称辅助”

- Choice：改名时本地 `workspaces.json` 保存后，调用 `update_binding_name`（binding 存在即更新并校验保存）并 best-effort `sync_workspace(name=new)`；路径变更时本地保存后 best-effort `sync_workspace`；同步失败只展示状态并可重试，不回滚本地记录。
- Reason：现有 `sync_workspace` 在 `no-members/primary-missing/primary-duplicate/core-unavailable` 时跳过，若作为原子前提会导致用户无法修正工作区状态（例如先改路径再补齐成员）；用户已确认本地写入优先。
- Alternatives：严格原子回滚（用户可能被卡在旧路径/旧名称）；直接修改 binding JSON 不做 `workspace-binding.v1` 校验（不安全）。
- Consequences：绑定状态区域必须清晰展示失败原因与重试入口；改名在无 binding 时仅本地生效，后续同步创建工作区 binding 时带新名称。
- Owner：`hek-core/src/hek_core/engine/federation/binding.py`、`lifecycle/workspace.py`、`services/workspace_settings_service.py`

### D5: 成员管理复用 Core 计划/应用与现有对话框模式

- Choice：`MembershipService` 仅增加薄封装；设置对话框成员分区发出 intent signal，由控制器/页面执行 `plan_* → 预览 → confirm → apply_*`；移除主仓库时必须先在 UI 选择新主仓库；添加成员复用 `AddMemberDialog` 流程。
- Reason：Core 已实现并测试主仓切换与成员移除，保持唯一写入路径与回滚/briefs 一致性；复用现有交互与错误本地化。
- Alternatives：Desktop 直接编辑 `identity.yaml`（违反事实保护与事务模型）；重新实现一套成员写入逻辑（与 Core 规则漂移）。
- Consequences：需要从 identity 只读解析 `unit_id`/主仓；成员列表与绑定状态需要联动刷新。
- Owner：`services/membership_service.py`、`services/workspace_settings_service.py`、`pages/workspace_settings_controller.py`

### D6: 路径重定位校验与确认

- Choice：先校验目录存在并预扫描展示将发现的仓库，再确认保存；保存后重同步 binding，失败保留新路径并展示原因与重试。
- Reason：路径是工作区发现项目的根，错误路径会让 scope 瞬间为空；预扫描可避免误操作；本地优先与 D4 一致。
- Alternatives：直接保存不预览（误操作风险高）；同步失败回滚（同 D4 拒绝）。
- Consequences：路径预扫描只读、可复用 `scan_projects`；概览页收到变更信号后重载 scope。
- Owner：`services/workspace_settings_service.py`、`pages/workspace_settings_controller.py`

### D7: 工作区默认门禁层存储于 Core 全局目录、优先级与 digest 绑定审批

- Choice：配置存 `<global HEK dir>/gates-config/workspaces/<workspace_id>.yaml`；优先级「预设/清单默认 < 全局 < 工作区 < 项目」；`resolve_effective` 增加可选 `workspace_id`/`workspace_config`；高风险工作区修改需 `desktop-gui` 审批记录绑定工作区配置 digest，独立审批路径。
- Reason：Core 是门禁解析的唯一权威，Desktop/CLI/MCP 需一致生效；用户已确认存储位置、优先级与审批要求；放在全局目录且按 workspace_id 隔离避免污染项目且满足同一项目多工作区。
- Alternatives：存 `workspaces.json` 仅 Desktop 生效（CLI/MCP/Agent 不生效）；存工作区根目录（工作区根禁止承载状态/事实，且单仓工作区会污染项目）；项目层高于工作区（违背项目显式覆盖意图）。
- Consequences：需要把 `workspace_id` 透传到 API/CLI/MCP 与已持有工作区上下文的内部调用；不传参保持兼容；新增工作区层校验/风险/审批/摘要逻辑与测试。
- Owner：`hek-core/src/hek_core/engine/gates/{config,service,runner}.py`、`api/server.py`、`cli/main.py`、`mcp/tools.py`、Desktop `services/gates_service.py`、`pages/gates_controller.py`

### D8: 工作区 Agent 工作语言覆盖语义

- Choice：`Workspace.agent_language` 取值 `""`（跟随全局）/`auto`（跟随界面语言）/`en`/`zh-CN`；解析时非空覆盖全局；通过 `agent_language_instruction/append_agent_language_instruction` 的 `workspace_language` 参数注入 onboarding 与 upgrade/reinstall 提示词，`UpgradeDialog` 增加工作区语言入参。
- Reason：全局设置保持不变，工作区级覆盖可独立设置；`auto` 允许工作区在全局固定语言下仍跟随界面语言。
- Alternatives：只允许 en/zh-CN 覆盖（无法在固定全局语言下恢复跟随界面）；把语言写入项目事实（污染项目且跨项目不一致）；在 Core 提示词生成处解析（当前提示词由 Desktop 生成）。
- Consequences：需要更新向导/升级对话框构造与测试；`retranslate` 与设置页全局语言选项互不影响。
- Owner：`services/agent_language.py`、`components/onboarding/wizard.py`、`components/upgrade/dialog.py`、`services/workspace_service.py`

### D9: Desktop 组件/控制器分层与门禁控制器复用

- Choice：新增 `components/workspace_settings/` 组件包（仅渲染 + intent signals）与 `pages/workspace_settings_controller.py`（异步编排、对话框/确认框、序号令牌、错误本地化）；从 `GatesGlobalController` 抽取共享层控制器基类并新增 `WorkspaceGatesController`；`GatesConfigPanel` 通过 scope 参数支持工作区来源标签，不新增重复面板。
- Reason：符合 `docs/desktop-v2-ui.md` 规则与既有 `GatesGlobalController` 模式，减少复制；门禁面板已支持非项目模式（无自定义门禁区），只需扩展 scope 展示。
- Alternatives：在页面内联所有控件（违反 components 规则）；复制一套工作区门禁面板（维护两份逻辑）；让组件直接调用服务（违反分层）。
- Consequences：需要补充离屏测试覆盖新组件/控制器与 page-only-Page 结构约束；i18n 新增键并保持双语一致。
- Owner：`components/workspace_settings/*`、`components/gates/panel.py`、`pages/workspace_settings_controller.py`、`pages/gates_controller.py`、`pages/workspace_overview_page.py`

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| 工作区记录更新、schema v2→v3 兼容、名称/owner/路径/语言校验 | unit | `cd hek-core && python -m unittest tests.unit.test_versioning -v`；Desktop 新服务/存储测试：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k workspace_service -v` | 校验错误类型正确、v2 可读、写回 v3、原子保存、唯一性排除自身 |
| Core binding 名称辅助与成员移除/主仓切换封装 | unit | `cd hek-core && python -m unittest tests.unit.test_federation -v` | 改名更新 binding 名称并通过 `workspace-binding.v1`；无 binding 返回 not found；`set_primary/remove_member` 计划/应用成功、缺新主仓 blocked、多工作区成员关系不变 |
| 成员仓库完整管理与设置对话框流程 | integration（offscreen） | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k workspace_settings -v` | 成员列表显示 unit_id/主仓/HEK 状态；添加/移除/切换主仓走计划预览确认；阻塞/错误回显；过期序号丢弃；成功后概览 scope 刷新 |
| 路径重定位校验、本地优先与重同步失败展示 | integration（offscreen） | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k workspace_settings -v` | 无效目录不保存；确认后本地路径更新并尝试同步；同步失败保留路径并显示原因与重新同步按钮；概览重载 |
| 工作区门禁层存储/校验/优先级/digest | unit | `cd hek-core && python -m unittest tests.unit.test_gates -v` | 全局<工作区<项目合并生效；来源正确；`custom_gates` 被拒绝；无 `workspace_id` 行为与基线一致；有效摘要随工作区层变化 |
| 高风险工作区门禁审批 | unit | `cd hek-core && python -m unittest tests.unit.test_gates -v` | 无审批 blocked + `gates.approval-required`；desktop-gui 审批绑定 digest 后可应用；digest 变化/非 GUI channel 失效；失败回滚 |
| API/CLI/MCP `workspace_id` 透传与向后兼容 | contract | `cd hek-core && python -m unittest tests.unit.test_api tests.unit.test_mcp tests.unit.test_cli -v` | `gates.overview/status/run/watch`、`gates.workspace.get/plan/apply` 契约正确；缺省参数与既有测试一致；MCP 无配置写入工具 |
| Desktop 门禁工作区控制器/面板审批流程 | integration（offscreen） | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k workspace_settings -v`、`-k gates -v` | 面板显示工作区来源；无自定义门禁区；高风险展示原因与审批入口，审批后自动重规划并应用；草稿变化旧审批失效 |
| Agent 工作语言工作区覆盖与提示词注入 | unit/integration | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k agent_language -v`、`-k workspace_settings -v` | 工作区空值回落全局；`auto` 跟随界面；明确语言覆盖全局；向导与升级/重装提示词包含解析后的语言指令 |
| i18n parity、主题与可访问性；Desktop 分层规则 | structural/unit | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k i18n -v`、`-k theme -v`、`-k pages_define_only_page_classes -v` | 中英文键集合一致且无硬编码文案；深色主题正常；pages 仅定义 Page 子类；组件不直接调服务 |
| 版本一致性与全量回归 | build/regression | `python scripts/bump_version.py`；`python -m unittest hek-core/tests/unit/test_versioning.py`；`python -m unittest discover -s hek-core/tests -t hek-core -v`；`python -m unittest discover -s hek-desktop/tests -t hek-desktop -v` | 版本四处一致为 `2.0.X`；Core/Desktop 全量测试通过 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 工作区门禁层需要把 `workspace_id` 透传到多处 Core 内部调用（生命周期、看板、检查、审批），遗漏会导致 Desktop 与 CLI/MCP 解析结果不一致 | 中 | 先在 `resolve_effective/service` 集中参数，再逐调用点补齐并加回归测试；未传参保持兼容 | no |
| R2 | 活动变更 `add-gates-management` 尚未归档，其全局层接口可能有细节调整 | 中 | 实现前以当前 `openspec/changes/add-gates-management` 与代码为准复核全局层函数签名；工作区层复用全局辅助模式降低耦合 | no |
| R3 | 移除最后一个成员后工作区无成员，后续 `sync_workspace` 返回 `no-members` 跳过 | 低 | 按 Core 规则允许移除，设置页明确提示并在绑定状态显示跳过原因；不静默失败 | no |
| R4 | 工作区改名/改路径的 Core binding 同步失败（如 `primary-missing`）导致绑定与本地记录暂不一致 | 中 | 本地写入优先（已确认）；名称辅助保证已有 binding 可改名；设置页展示状态与重新同步入口 | no |
| R5 | 成员 `unit_id` 解析依赖 `.hek/project/identity.yaml` 的只读加载，未初始化或身份缺失项目可能没有 unit_id | 低 | 缺失时列表显示占位并禁用主仓/移除相关操作并给出本地化说明 | no |
| R6 | 同一项目属于多个工作区，工作区默认门禁仅在显式传入 `workspace_id` 时生效，独立项目运行（不传 workspace_id）不会应用工作区层 | 低 | 在 Desktop 工作区上下文（设置面板、概览运行门禁、生命周期、看板）统一传入当前 workspace_id，并在文档/UI 提示层来源 | no |
| R7 | `workspaces.json` 版本升为 3 后旧版 Desktop 回退读取 | 低 | 旧版读取器忽略未知字段；保留 v2 读取兼容测试与回滚说明 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [ ] C1 Confirm the recommended architecture and component boundaries in D1（概览页标题栏入口 + 设置页引导说明）与 D9（新增 `components/workspace_settings/` + 控制器抽取）。
- [ ] C2 Confirm interface, data, compatibility, and migration choices in D2/D3/D4（`workspaces.json` schema v3、`update_workspace` 语义、本地写入优先与 binding 名称辅助）及 D7（工作区门禁层存储位置/优先级/审批）。
- [ ] C3 Confirm delivery, rollback, verification, and accepted residual risks in D5/D6/D8 与 Risks R1–R7（含路径重定位本地优先、工作区门禁 `workspace_id` 透传范围）。
- [ ] C4 Resolve every item marked as blocking in Risks and Open Questions（当前无 blocking 项，确认即可）。
