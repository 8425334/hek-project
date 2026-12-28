# 工作区设置（add-workspace-settings）

## Why

HEK v2 的设置页已有「工作区设置」分区，但目前只是占位说明（`hek-desktop/src/hek_desktop/components/settings/workspace_section.py`，文案“工作区级设置项属于具体工作区，请在工作区页面内调整”），而工作区概览页并没有对应的设置入口。结合 `docs/refactor-baseline.zh.md`（工作区/多仓协同、Plan → Confirm → Apply、项目事实保护）与 `docs/desktop-v2-ui.md`（分层与组件化规则），当前存在以下缺口：

- Desktop 工作区记录（`WorkspaceService`，`~/.hek-desktop/v2/workspaces.json`）只有 create / list / get / delete，没有更新能力：创建后无法在 GUI 中重命名工作区、修改所有者、修改工作区路径，也无法保存任何工作区级偏好。
- Core 已实现成员管理计划/应用 `set_primary_plan/set_primary_apply`（切换主仓库）与 `remove_member_plan/apply_remove_member`（移除成员），但 Desktop `MembershipService` 只暴露了添加成员（`add_member_plan/apply_member_plan`）；概览页的“添加项目”之外没有完整的成员仓库管理入口。
- 工作区概览页加载 scope 时，`WorkspaceBindingService.sync_workspace` 的 `skipped`（`no-members`、`primary-missing`、`primary-duplicate`、`core-unavailable`）与 `error` 结果被静默忽略，用户无法看到 Core workspace binding 是否同步、主仓库是否唯一，也没有重新同步入口。
- 缺少工作区级偏好覆盖：
  - Agent 工作语言只有全局设置（`services/agent_language.py`，QSettings），无法按工作区指定；
  - 门禁只有「全局通用门禁」与「项目 `gates.yaml`」两层（见活动变更 `add-gates-management`），多仓工作区无法为成员仓库设置统一的工作区默认门禁层。

因此需要新增完整的「工作区设置」能力：从工作区概览页标题栏进入工作区设置对话框，管理基本信息、成员仓库、路径重定位与工作区级偏好（Agent 工作语言、工作区默认门禁层），所有写操作遵守现有事务化与分层约束。

## What Changes

- **BREAKING**：无。`gates.*` API/CLI/MCP 新增的 `workspace_id` 均为可选参数，缺省时解析结果与现状完全一致；`workspaces.json` 从 `schema_version` 2 升级为 3，读取器继续兼容 v2 数据（缺少 `agent_language` 字段视为“跟随全局”）。
- **入口与占位更新**：
  - 工作区概览页（`pages/workspace_overview_page.py`）标题栏在 board / info / switch 之外新增工作区设置图标按钮（`workspaceSettingsButton`），打开 `WorkspaceSettingsDialog`；信息入口（`DetailsDialog`）保持只读。
  - 设置页「工作区设置」分区（`components/settings/workspace_section.py`）改为引导说明，指出工作区级设置在工作区概览页的标题栏设置入口中调整（保留全局/通用门禁分区不变）。
- **工作区存储与更新（Desktop）**：
  - `Workspace` 模型新增可选字段 `agent_language`（空字符串 = 跟随全局；`auto` / `en` / `zh-CN` 表示工作区覆盖）。
  - `WorkspaceService` 新增 `update_workspace(workspace_id, *, name=None, owner=None, path=None, agent_language=None)`：加锁、校验、原子写回；名称复用 `validate_workspace_name` 并排除自身做大小写不敏感重名校验，`owner` 去空格且空值回落 `default_owner()`，路径复用 `validate_workspace_path` 并要求目录存在，`agent_language` 用允许值校验；`workspace_id` 与 `created_at` 不可修改。
  - `_SCHEMA_VERSION` 升级为 3，保存 `agent_language`；读取兼容 v2 记录。
- **Core federation binding 辅助（Core）**：
  - 新增“仅更新 binding 名称”的辅助接口（工作区改名且 binding 已存在时直接更新并校验保存，避免 `sync_workspace` 在 `primary-missing` 等状态下跳过导致 binding 名称陈旧）。
  - 路径重定位后沿用 `sync_workspace` 重建 binding 的 unit 路径与 primary 映射。
- **成员仓库完整管理（Desktop）**：
  - `MembershipService` 增加 `plan_set_primary/apply_set_primary` 与 `plan_remove_member/apply_remove_member` 薄封装，透传 Core 的 `status/blocked/diagnostics/plan_id` 响应。
  - Desktop 新增只读辅助（例如 `services/workspace_settings_service.py`）解析每个项目的 `unit_id`、是否本工作区主仓库、HEK 初始化状态，并汇总 `WorkspaceBindingService.sync_workspace` 的绑定同步状态与项目列表。
  - 工作区设置对话框「成员仓库」分区：成员列表（名称、路径、unit_id、主仓库标记、HEK 状态）、添加成员（复用现有 `AddMemberDialog` 与 Core `add_member_plan/apply_member_plan`）、移除成员（确认对话框；移除主仓库时必须选择新主仓库）、切换主仓库（确认 + 计划/应用）；阻塞诊断、失败回显、过期序号丢弃与成功后刷新 scope/binding。
- **路径重定位（Desktop）**：
  - 工作区设置「基本信息」分区可修改工作区路径：校验目录存在并预扫描新目录下的项目，展示将发现的仓库数量/名称提示；
  - 采用“本地写入优先”：先原子更新 `workspaces.json`，再 best-effort 调用 `WorkspaceBindingService.sync_workspace` 重建 Core binding；同步失败/跳过时在设置页展示原因与“重新同步”按钮，不回滚本地路径；路径变化后概览页重新加载 scope、项目列表与生命周期上下文。
- **工作区级偏好（Desktop + Core）**：
  - **Agent 工作语言**：工作区设置中选择“跟随全局 / 跟随界面语言 / English / 简体中文”；启动 onboarding 向导与 upgrade/reinstall 对话框时按“工作区非空覆盖优先，否则回落全局设置”解析并注入提示词（`components/onboarding/wizard.py`、`components/upgrade/dialog.py`）。
  - **工作区默认门禁层（Core）**：新增 `<global HEK dir>/gates-config/workspaces/<workspace_id>.yaml`（`gates-config.v1` 结构，拒绝 `custom_gates`）；合并优先级为「预设/清单默认 < 全局通用门禁 < 工作区默认 < 项目 `gates.yaml` 覆盖」；来源标签区分 `global / workspace / project`；`resolve_effective` 新增可选 `workspace_id`（与 `workspace_config`）参数。
  - **高风险审批**：工作区配置中禁用默认硬门禁、放宽 `hard_gate` 或可放宽参数阈值属于高风险，需要绑定工作区配置 digest 的 Desktop GUI 审批（`desktop-gui` channel，独立工作区审批记录路径），draft/摘要变化后旧审批失效；`plan` 返回 `gates.approval-required` 与高风险原因。
  - **API/CLI/MCP 透传**：新增 `gates.workspace.get/plan/apply` 与审批入口；`gates.overview/status/run/watch` 及 CLI `hek gates ... --workspace <workspace_id>`、MCP `hek_gates_status` / `hek_gates_run` 接受可选 `workspace_id`；未传时行为保持兼容。已持有 `workspace_id` 的内部调用（需求生命周期、工作区看板等）按需透传。
  - Desktop `GatesService` 增加工作区门禁方法；`components/gates/panel.py` 扩展支持工作区 scope 的来源/标题；新增工作区门禁控制器，在工作区设置对话框「默认偏好」分区复用 `GatesConfigPanel` 完成查看、差异预览、应用与高风险审批。
- **本地化、样式与测试**：
  - 新增 `workspace_settings.*`、`workspace.*`、`gates.workspace.*` 等中英文 i18n 键（键集合一致），支持语言切换 `retranslate()`、明暗主题、tooltip 与 accessibleName。
  - 新增 Core 单测（工作区门禁层/审批/`workspace_id` 透传/binding 名称辅助）与 Desktop 离屏测试（工作区设置对话框各流程、工作区服务更新、成员管理、路径重定位、Agent 语言解析、门禁工作区控制器）。
  - 按仓库规则递增 `2.0.X` 补丁版本（在实现阶段完成）。

## Capabilities

### New Capabilities

- `workspace-settings`：工作区概览页标题栏设置入口与 `WorkspaceSettingsDialog` 的完整行为，包括基本信息与只读诊断、Core binding 状态展示与重新同步、成员仓库完整管理（添加/移除/切换主仓库）、路径重定位、工作区级 Agent 工作语言覆盖与工作区默认门禁层管理（含高风险 GUI 审批）、i18n/主题/可访问性要求。

### Modified Capabilities

- `workspace-federation`：补充成员移除与主仓库切换的 Core 计划/应用流程、binding 名称更新辅助与路径重同步、绑定同步状态对 Desktop 可见（不静默）；既有主仓 coordinator、单 Agent 会话、briefs 与看板要求保持不变。
- `workspace-scope`：工作区概览页标题栏新增可写设置入口，与只读信息入口（`DetailsDialog`）职责分离；设置变更后概览页重新加载 scope、项目列表与生命周期上下文。
- `gates-engine`：在 `add-gates-management` 引入的全局通用门禁层基础上，新增工作区默认门禁层（存储、校验、合并优先级、来源）、工作区高风险配置的 digest 绑定 GUI 审批、`resolve_effective`/overview/status/run/watch 的可选 `workspace_id` 透传与 `gates.workspace.*` API 契约。

## Impact

- **受影响模块**：
  - Core：`hek-core/src/hek_core/engine/federation/{binding,membership,identity}.py`、`engine/lifecycle/workspace.py`、`engine/gates/{config,service,runner}.py`、`engine/approval/center.py`（如涉及）、`engine/federation/board.py`、`engine/lifecycle/checks.py`（`workspace_id` 透传）、`api/server.py`、`cli/main.py`、`mcp/tools.py`；
  - Desktop：`services/workspace_service.py`、`services/membership_service.py`、`services/workspace_binding_service.py`、`services/workspace_settings_service.py`（新增）、`services/gates_service.py`、`services/agent_language.py`、`components/workspace_settings/`（新增：对话框/分区/成员管理/基本信息/偏好）、`components/gates/panel.py`、`components/onboarding/wizard.py`、`components/upgrade/dialog.py`、`components/settings/workspace_section.py`、`pages/workspace_overview_page.py`、`pages/workspace_settings_controller.py`（新增或并入页面控制器）、`pages/gates_controller.py`、`i18n.py`、`ui/style.py`；
  - 测试：`hek-core/tests/unit/test_federation.py`、`test_gates.py`、`test_api.py`、`test_mcp.py`、`test_versioning.py`；`hek-desktop/tests/test_gui_offscreen.py`（及必要的新服务单测）。
- **数据与事实保护**：
  - `workspaces.json` 升级为 `schema_version: 3`，只新增可选 `agent_language` 字段，读取兼容 v2；
  - 工作区默认门禁配置与审批记录只写入用户级全局目录（`<global HEK dir>/gates-config/workspaces/`），不写入任何项目仓库，不改 `.hek/project/gates.yaml` 的项目事实语义；
  - `.hek/project/identity.yaml` 的成员关系修改只通过 Core `membership` 计划/应用完成，Desktop 不直接写项目文件；
  - 受保护控制面与高风险门禁仍要求 Desktop GUI 人工审批。
- **用户影响**：用户可在工作区概览页设置入口中重命名工作区、改所有者/路径、管理成员与主仓库、查看绑定状态并重试同步、设置工作区级 Agent 工作语言与默认门禁层；首页删除工作区入口保持现状。
- **依赖与兼容**：无新增第三方运行时依赖；Python 3.11+ / PySide6 不变；`gates.*` 新增参数全部可选，未传 `workspace_id` 时与现有行为等价；依赖活动变更 `add-gates-management` 的全局通用门禁层（本变更不修改其既有行为，只在其上叠加工作区层）。
