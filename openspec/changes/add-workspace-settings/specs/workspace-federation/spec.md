## ADDED Requirements

### Requirement: Member Removal and Primary Switching Plans
HEK Core SHALL 通过既有 `remove_member_plan/apply_remove_member` 与 `set_primary_plan/set_primary_apply` 完成成员移除与主仓库切换，并在 Desktop 提供对应的服务封装；任何成员关系变更 MUST 经由 Plan → Confirm → Apply 并保持每个工作区恰好一个主仓库。

#### Scenario: Removing primary with replacement
- **WHEN** 调用 `remove_member_plan(workspace_id, unit_id, new_primary_unit_id=...)` 移除当前主仓库并指定新主仓库
- **THEN** 计划包含旧主仓库移除成员与身份更新，以及新主仓库 `primary: true` 的更新；应用成功后 binding 的 `primary_unit_id` 与成员列表同步更新并重新生成 briefs

#### Scenario: Removing the last member
- **WHEN** 工作区仅剩一个成员仓库且用户请求移除该成员
- **THEN** 移除流程按既有 Core 规则执行身份更新并清理成员关系，Desktop 在工作区设置中明确提示该工作区将不再包含成员仓库，后续绑定同步返回可诊断的跳过原因

#### Scenario: Primary switching keeps other memberships
- **WHEN** 用户通过 `set_primary_plan/apply` 将主仓库从 A 切换到 B
- **THEN** 仅 A 与 B 在工作区 `workspace_id` 下的 `primary` 标记发生变化，同一项目在其他工作区的成员关系保持不变

#### Scenario: Desktop membership service exposes plans
- **WHEN** Desktop 调用 `MembershipService` 的主仓库切换或成员移除方法
- **THEN** 服务以只读/薄封装方式透传 Core 返回的 `status`、`blocked`、`diagnostics`、`plan_id`、`errors` 等字段，不自行改写响应语义

### Requirement: Binding Name Update and Path Resynchronization
HEK Core SHALL 提供仅更新已有 workspace binding 名称的辅助接口，并在工作区路径变化后通过 `sync_workspace_binding` 重建绑定中的成员路径与主仓库映射；binding 更新 MUST 通过 `workspace-binding.v1` 校验并保存。

#### Scenario: Rename updates existing binding name
- **WHEN** Desktop 工作区改名成功且该工作区已存在 Core binding
- **THEN** 调用名称更新辅助后 binding 的 `name` 变为新名称，`workspace_id`、`primary_unit_id` 与 `units` 保持不变，并通过 `workspace-binding.v1` 校验

#### Scenario: Rename without existing binding
- **WHEN** 工作区改名时 Core binding 尚未创建
- **THEN** 名称更新辅助不做任何写入并返回可识别结果（未找到），Desktop 仍保留本地改名结果，后续成功同步时使用新名称

#### Scenario: Path relocation resyncs binding units
- **WHEN** 工作区路径变更后执行 `sync_workspace` 中新的目录可发现声明本工作区成员关系且唯一主仓库的项目
- **THEN** `sync_workspace_binding` 更新 binding 中每个 `unit_id` 的 `path` 为主仓库/成员仓库在新目录下的解析路径，保持工作区关联信息一致

#### Scenario: Path relocation cannot resync
- **WHEN** 新目录下未发现成员、主仓库缺失或重复、或 Core 不可用
- **THEN** `sync_workspace` 返回既有 `skipped` 原因（`no-members`、`primary-missing`、`primary-duplicate`、`core-unavailable`）或 `error`，不覆盖旧 binding，供 Desktop 展示并重试

### Requirement: Binding Sync Status Reporting
Desktop `WorkspaceBindingService.sync_workspace` 的结果 SHALL 携带可供界面展示的结构化状态（`status` 与 `reason`/`error`/`primary_path`/`unit_ids`），工作区设置 MUST 展示该状态而不是静默忽略跳过与错误。

#### Scenario: Status exposed to workspace settings
- **WHEN** 工作区设置加载当前工作区 scope 或执行重新同步
- **THEN** 界面展示同步结果状态与本地化原因说明，`ok` 时展示主仓库路径与成员单位，`skipped`/`error` 时展示具体原因与补救提示

#### Scenario: Sync failures do not break settings read
- **WHEN** Core 不可用或同步返回错误
- **THEN** 工作区设置的读取与展示仍可完成，仅绑定状态区域显示错误/跳过说明，其他成员与基本信息仍可用
