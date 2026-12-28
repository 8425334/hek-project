## ADDED Requirements

### Requirement: Workspace Default Gates Layer Storage and Precedence
门禁引擎 SHALL 支持工作区默认门禁层，存储于 `<global HEK dir>/gates-config/workspaces/<workspace_id>.yaml`（`gates-config.v1` 结构且 MUST 拒绝非空 `custom_gates`），并 MUST 按「预设/清单默认 < 全局通用门禁 < 工作区默认 < 项目 `.hek/project/gates.yaml` 覆盖」的优先级合并生效。工作区层建立在活动变更 `add-gates-management` 的全局通用门禁层之上，不改变无工作区上下文时的既有解析结果。

#### Scenario: Workspace layer overrides global and is overridden by project
- **WHEN** 同一门禁在全局通用门禁、工作区默认层与项目 `gates.yaml` 中分别配置了启用状态、tier、hard_gate 或参数
- **THEN** 生效结果按「全局 < 工作区 < 项目」逐字段合并（`params` 按参数键合并），最终有效值来自优先级最高的配置层，且有效门禁记录对应来源 `global`/`workspace`/`project`

#### Scenario: Workspace config without workspace context is ignored
- **WHEN** 调用方未传入 `workspace_id`（例如独立的项目检查、CLI 未指定 `--workspace`）
- **THEN** 解析结果与未引入工作区层前一致，仅包含预设/清单默认、全局通用门禁与项目 `gates.yaml`

#### Scenario: Workspace layer rejects custom gates
- **WHEN** 工作区默认门禁配置包含非空 `custom_gates`
- **THEN** 校验返回阻塞错误并拒绝计划/应用，项目自定义门禁不变

#### Scenario: Workspace layer participates in effective digest
- **WHEN** 带 `workspace_id` 解析有效门禁
- **THEN** `effective_config_digest` 基于合并后的有效门禁计算并随工作区层变化而变化，解析结果包含 `workspace_config_digest`（存在工作区层时）

### Requirement: Workspace Gate Configuration Plan Apply and Approval
HEK Core SHALL 提供工作区默认门禁层的读取、计划与应用流程（`gates.workspace.get/plan/apply`），复用事务化 Plan → Confirm → Apply → Receipt、备份与回滚；工作区配置中禁用默认硬门禁、放宽 `hard_gate` 或放宽受保护参数阈值 MUST 视为高风险，需要绑定工作区配置 digest 的 Desktop GUI 审批（`desktop-gui` channel）后才可应用。

#### Scenario: Normal workspace gates change applies transactionally
- **WHEN** 用户对工作区默认门禁做非高风险变更并执行 plan 后 apply
- **THEN** `gates.workspace.plan` 返回绑定快照的 `plan_id` 与差异/摘要，`gates.workspace.apply` 写入 `<global HEK dir>/gates-config/workspaces/<workspace_id>.yaml` 并生成备份与回执；写盘失败可回滚

#### Scenario: High-risk workspace gates change is blocked without approval
- **WHEN** 工作区默认门禁配置禁用默认硬门禁、放宽 `hard_gate` 或放宽可放宽参数阈值且没有匹配 digest 的工作区审批记录
- **THEN** `gates.workspace.plan` 返回 `blocked` 与 `gates.approval-required` 诊断，列出高风险门禁与原因，不写入配置文件

#### Scenario: GUI approval bound to workspace digest unblocks plan
- **WHEN** 用户通过 Desktop GUI 审批入口为当前工作区配置 digest 记录审批（`channel="desktop-gui"`，本地审批人）并重新规划
- **THEN** 校验通过并允许应用；审批记录的 `scope` 为 `gate_config`、`digest` 与工作区配置摘要一致、审批记录存于该工作区独立的审批路径

#### Scenario: Approval invalidated by digest change or non-GUI channel
- **WHEN** 审批后草稿或工作区配置摘要发生变化，或以非 `desktop-gui` channel 尝试记录审批
- **THEN** 旧审批不再满足高风险要求（重新阻塞）或审批被拒绝并返回错误

### Requirement: Workspace Context Propagation for Gates APIs and Tools
门禁读取、状态、概览与运行入口 SHALL 接受可选 `workspace_id` 并透传到 `resolve_effective`，使工作区默认门禁层在 Desktop、API、CLI 与 MCP 工具中一致生效；未提供 `workspace_id` 时 MUST 保持原有兼容行为。Desktop 已有工作区上下文的调用（工作区门禁管理、工作区概览运行门禁、需求生命周期、工作区看板）MUST 传入当前 `workspace_id`。

#### Scenario: API overview and run accept workspace id
- **WHEN** 调用 `gates.overview`、`gates.status`、`gates.run` 或 `gates.watch` 时传入 `workspace_id`
- **THEN** 解析/运行使用该工作区默认门禁层并按合并优先级生效，返回结果与诊断反映工作区层来源；不传 `workspace_id` 时返回与现状一致

#### Scenario: CLI and MCP pass workspace context
- **WHEN** 使用 `hek gates run|status --workspace <workspace_id>` 或通过 MCP 工具 `hek_gates_status`/`hek_gates_run` 传入可选 `workspace_id`
- **THEN** 工作区默认门禁层生效且不改变未传参时的既有工具签名兼容性；MCP 仍不提供门禁配置写入工具

#### Scenario: Workspace gates CRUD response shapes
- **WHEN** Desktop 调用 `gates.workspace.get/plan/apply` 与工作区审批入口
- **THEN** `gates.workspace.get` 返回当前工作区配置、是否已存在与摘要；`plan` 返回 `plan_id`、`config_digest`、差异/诊断与 `high_risk`；`apply` 返回回执与备份信息；审批入口仅接受 `desktop-gui` channel 并返回成功/阻塞结构

#### Scenario: Workspace gates config path isolation
- **WHEN** 对任意 `workspace_id` 读写工作区门禁配置
- **THEN** 路径限制在 `<global HEK dir>/gates-config/workspaces/` 之下并校验 `workspace_id` 格式，非法 ID 或越界路径被拒绝；不写入任何项目仓库目录
