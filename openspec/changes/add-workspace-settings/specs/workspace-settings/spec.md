## ADDED Requirements

### Requirement: Workspace Settings Entry and Navigation
工作区概览页标题栏 SHALL 提供工作区设置入口，点击后打开 `WorkspaceSettingsDialog` 管理当前工作区的信息、成员与偏好；设置页的「工作区设置」分区 MUST 仅作为引导说明指向概览页入口，不得继续显示为不可操作的占位内容。

#### Scenario: Overview header opens workspace settings
- **WHEN** 用户在工作区概览页点击标题栏的工作区设置图标（`workspaceSettingsButton`）
- **THEN** Desktop 打开针对当前工作区的 `WorkspaceSettingsDialog`，标题与内容对应当前工作区，且与只读信息入口 `DetailsDialog` 相互独立

#### Scenario: Settings page placeholder guides to overview entry
- **WHEN** 用户打开设置页并选择「工作区设置」分区
- **THEN** 该分区显示本地化引导文案与工作区设置入口说明，提示在工作区概览页标题栏的设置入口中调整工作区级设置，且不提供重复的写入表单

#### Scenario: Dialog closes and cancels in-flight work
- **WHEN** 工作区设置对话框关闭或工作区切换
- **THEN** 对话框丢弃所有过期异步响应（通过单调序号校验），关闭子对话框并停止后续刷新

### Requirement: Workspace Basic Info Editing
工作区设置 SHALL 允许编辑工作区名称与所有者并持久化到 Desktop 工作区存储（`~/.hek-desktop/v2/workspaces.json`），同时 MUST 将工作区 ID、创建时间等不可变标识作为只读信息展示，不得提供修改入口。

#### Scenario: Rename workspace
- **WHEN** 用户把工作区名称修改为合法且不重复的新名称并保存
- **THEN** Desktop 原子更新 `workspaces.json`（`schema_version` 3，保留 `workspace_id` 与 `created_at`），尽力更新 Core workspace binding 的名称为新名称，首页工作区列表与概览页标题显示新名称

#### Scenario: Rename validation fails
- **WHEN** 用户提交的名称去空格后为空、超过 30 个字符或与其他工作区大小写不敏感重名
- **THEN** 保存被拒绝并显示本地化校验错误，`workspaces.json` 与现有 binding 不被修改

#### Scenario: Edit owner
- **WHEN** 用户修改工作区所有者并保存
- **THEN** Desktop 去掉首尾空白后保存新所有者；若输入为空则回落到系统默认用户名（`default_owner()`），首页行与设置对话框显示更新后的所有者

#### Scenario: Read-only identity fields
- **WHEN** 用户查看工作区设置的基本信息分区
- **THEN** 工作区 ID 与创建时间以只读文本展示，工作区路径展示并可复制/在文件资源管理器中打开，且没有可编辑控件

#### Scenario: Workspace data backward compatibility
- **WHEN** Desktop 读取旧版 `schema_version` 2 的 `workspaces.json`（不含 `agent_language` 字段）
- **THEN** 工作区记录正常加载，`agent_language` 视为空字符串（跟随全局），下次写入升级为 `schema_version` 3 且不丢失已有字段

### Requirement: Core Binding Status and Resynchronization
工作区设置 SHALL 展示当前工作区与 HEK Core 的 workspace binding 同步状态（成功、跳过原因、错误），并提供“重新同步”操作；Desktop MUST 将跳过原因与错误以本地化文案呈现，不得静默忽略。

#### Scenario: Binding sync status visible
- **WHEN** 工作区设置加载并完成 scope/binding 同步
- **THEN** 基本信息分区显示绑定状态（`ok` 时显示同步成功及主仓库信息；`skipped` 时显示具体原因，如无成员、缺少主仓库、多个主仓库、Core 不可用；`error` 时显示错误摘要与补救提示）

#### Scenario: Manual resynchronization succeeds
- **WHEN** 用户在绑定状态异常时点击“重新同步”
- **THEN** Desktop 在后台线程重新执行 `WorkspaceBindingService.sync_workspace` 并刷新绑定状态、成员列表与概览页 scope；成功后状态变为正常，不新增轮询定时器

#### Scenario: Manual resynchronization fails
- **WHEN** 重新同步仍返回跳过或错误
- **THEN** 状态区域显示最新原因/错误并保持“重新同步”可再次点击，设置对话框其它已保存内容不受影响

### Requirement: Workspace Member Repository Management
工作区设置 SHALL 提供成员仓库的完整管理：列出成员仓库（名称、路径、unit ID、是否主仓库、HEK 初始化状态），并支持添加成员、移除成员与切换主仓库；所有修改 MUST 通过 HEK Core membership 的 Plan → Confirm → Apply 流程完成，Desktop 不得直接写 `.hek/project/identity.yaml`。

#### Scenario: Member list shows unit id and primary
- **WHEN** 用户打开成员仓库分区
- **THEN** 列表显示工作区内每个项目的名称、路径、从 `.hek/project/identity.yaml` 只读解析的 `unit_id`、本工作区主仓库标记与 HEK 初始化状态，未初始化的项目可被识别

#### Scenario: Add member uses plan confirm apply
- **WHEN** 用户点击添加成员并提交一个已初始化 Git 仓库路径
- **THEN** Desktop 复用 `AddMemberDialog` 与 Core `add_member_plan` 展示预览，经用户确认后调用 `apply_member_plan`，成功后刷新成员列表、绑定状态与概览页 scope；未初始化仓库按既有规则转入 HEK onboarding 向导

#### Scenario: Remove non-primary member
- **WHEN** 用户移除一个非主仓库成员并确认
- **THEN** Desktop 调用 Core `remove_member_plan` 与 `apply_remove_member` 解除该仓库对本工作区的成员关系（不删除仓库目录），成功后刷新成员列表与绑定状态，且其他工作区的成员关系保持不变

#### Scenario: Remove primary requires new primary
- **WHEN** 用户尝试移除主仓库且工作区仍有其他成员
- **THEN** 界面要求在移除前选择新的主仓库；未选择时不得发起计划，选择后调用 `remove_member_plan(workspace_id, unit_id, new_primary_unit_id=...)` 并应用，确保工作区始终恰好一个主仓库

#### Scenario: Switch primary repository
- **WHEN** 用户选择另一个成员仓库作为主仓库并确认
- **THEN** Desktop 调用 Core `set_primary_plan` 与 `set_primary_apply`，成功后主仓库标记与绑定状态刷新，且仅变更主仓库成员关系

#### Scenario: Plan blocked and stale responses
- **WHEN** Core 计划返回 `blocked`、错误或用户在执行期间关闭/重新加载对话框
- **THEN** 对话框显示本地化阻塞诊断或错误信息，不写入任何文件；过期异步响应被丢弃，重复点击在忙碌状态下被禁用

### Requirement: Workspace Path Relocation
工作区设置 SHALL 允许在工作区目录搬迁后修改工作区路径记录；Desktop MUST 先校验新目录并预扫描项目、本地写入优先、随后尽力重新同步 Core binding，并在同步失败时提示原因与提供重试，不得静默回滚或静默失败。

#### Scenario: Validate path and preview detected projects
- **WHEN** 用户在基本信息分区选择或输入新的工作区路径并提交
- **THEN** Desktop 校验路径为非空且存在的目录，预扫描该目录下的 Git 仓库并在确认界面展示将发现的仓库数量/名称；目录无效或未发现仓库时给出明确提示

#### Scenario: Save local path first and resync binding best-effort
- **WHEN** 用户确认新的工作区路径
- **THEN** Desktop 先原子更新 `workspaces.json` 中的 `path`（保持 `workspace_id` 不变），随后调用 `WorkspaceBindingService.sync_workspace` 重建 Core binding 的成员路径与主仓库映射；scope 使用新路径重新扫描

#### Scenario: Resync failure surfaces warning and retry
- **WHEN** 路径保存后 Core binding 重同步返回 `skipped` 或 `error`
- **THEN** 新路径保留在 `workspaces.json` 中，设置页展示失败原因与“重新同步”入口；用户可在修复问题后重新同步，且本地路径不回滚

#### Scenario: Overview reloads after path change
- **WHEN** 工作区路径保存完成后
- **THEN** 概览页重新加载 scope、项目列表与需求生命周期上下文，页面显示与新路径一致的工作区信息

### Requirement: Workspace Agent Working Language Preference
工作区设置 SHALL 提供工作区级 Agent 工作语言选项（跟随全局、跟随界面语言、English、简体中文），并 MUST 在所有由 Desktop 启动的引导式 Agent 提示词中按“工作区覆盖优先，否则回落全局设置”解析语言。

#### Scenario: Choose workspace override
- **WHEN** 用户在默认偏好分区选择 Agent 工作语言并保存
- **THEN** Desktop 将取值保存到工作区记录的 `agent_language` 字段（合法值为空字符串、`auto`、`en`、`zh-CN`），刷新界面显示，不影响全局 Agent 语言设置与其他工作区

#### Scenario: Prompt injection uses workspace override else global
- **WHEN** 用户从该工作区启动 onboarding 向导或 upgrade/reinstall 对话框
- **THEN** 生成的 Agent 提示词使用工作区非空语言覆盖值；若工作区未覆盖（空字符串），则使用全局 Agent 工作语言设置解析出的语言指令

#### Scenario: Follow interface language option
- **WHEN** 工作区 Agent 工作语言设置为 `auto`
- **THEN** 提示词语言跟随当前界面语言解析，且不修改全局设置

### Requirement: Workspace Default Gates Layer Management in Settings
工作区设置 SHALL 在默认偏好分区提供工作区默认门禁层的管理入口，复用门禁配置面板展示全局通用门禁与工作区默认层来源，并支持预览差异、应用与高风险 Desktop GUI 审批；工作区默认门禁层 MUST 遵循「预设/清单默认 < 全局通用门禁 < 工作区默认 < 项目 `gates.yaml`」的合并优先级。

#### Scenario: Load workspace gates defaults
- **WHEN** 用户打开工作区设置的默认偏好分区并查看门禁配置
- **THEN** Desktop 通过 `GatesService` 加载工作区默认门禁配置、门禁目录与来源信息，面板标题与来源标签按工作区范围展示（不提供项目自定义门禁增删改功能）

#### Scenario: Preview and apply normal workspace gates change
- **WHEN** 用户修改工作区默认门禁的启用状态、tier 或参数并请求应用
- **THEN** Desktop 调用 Core `gates.workspace.plan` 展示差异预览，用户确认后调用 `gates.workspace.apply` 写入 `<global HEK dir>/gates-config/workspaces/<workspace_id>.yaml`，生成备份与回执并刷新配置摘要

#### Scenario: High-risk workspace gates change requires GUI approval
- **WHEN** 工作区默认门禁配置禁用默认硬门禁、放宽 `hard_gate` 或放宽受保护参数阈值导致计划返回 `gates.approval-required`
- **THEN** 面板展示高风险原因与受影响门禁，用户通过 Desktop GUI 审批（`desktop-gui` channel，本地审批人）并绑定该工作区配置 digest 后自动重新规划并可应用；审批被拒绝、取消、或草稿/digest 变化后旧审批失效并保持阻塞

#### Scenario: Workspace gates cannot define custom gates
- **WHEN** 工作区门禁配置请求包含非空 `custom_gates`
- **THEN** Core 计划/校验以阻塞错误拒绝该配置，项目自定义门禁仍只能在 Project Detail 管理

### Requirement: Workspace Settings Localization and Accessibility
工作区设置对话框的所有用户可见文案 SHALL 提供英文与简体中文双语键且键集合一致，MUST 在语言与主题切换时正确刷新（`retranslate()` 与动态样式），并为图标按钮提供 tooltip 与 accessibleName。

#### Scenario: Switch language retranslate
- **WHEN** 用户在对话框打开期间切换界面语言
- **THEN** 对话框标题、分区导航、字段标签、按钮、提示、错误与状态文案全部切换为对应语言，已编辑草稿与当前选中分区保留

#### Scenario: Theme and accessibility
- **WHEN** 用户切换到深色主题或使用键盘/读屏浏览设置对话框
- **THEN** 对话框与门禁面板使用当前 Material 3 主题颜色，图标按钮具备本地化 tooltip 与 accessibleName，分区切换与对话框关闭可被键盘操作
