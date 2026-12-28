# Design

## Design Summary

在保持 OpenSpec 为生命周期唯一权威、HEK 治理旁路不变的前提下，引入 Core 持有的三档流程档位预设（`simple` / `standard` / `strict`），在需求创建时由 Desktop GUI 选择并钉住到该需求各 change 的 `governance.json` `workflow` 字段。档位只决定 HEK 侧的要求集合：选用的 OpenSpec schema（`simple` 用新增极简 schema `harness-quick`，其余用 `harness-engineering`）、激活阶段、门禁最低 tier、反思产物要求和是否要求设计/协调者审批。`standard` 与 `strict` 均在 `DESIGN` 与 `REVIEW` 强制要求结构化反思产物（`reflection.v1`，带摘要绑定，产物变更即过期）；`strict` 额外保留现有 GUI 审批。未钉档位的存量 change 保持 legacy 行为；门禁配置、Fitness、审批配置等受保护控制面在所有档位继续要求审批。档位只能通过 Desktop channel 选择/升级（Plan → Confirm → Apply → Receipt，仅允许升级），Agent 通过 MCP 只能读取有效档位与出口条件，不能自行选择放宽档位。

## Scope and Constraints

- In scope: Core 档位模型/解析/契约、`harness-quick` schema 资产与下发、`check_phase`/`check_requirement_phase`/`archive*`/`evaluate_requirement_governance`/Claude hooks 的档位感知、`check_gate_evidence` 最低 tier、`reflection.v1` 契约与设计/review 反思校验、档位升级 plan/apply、创建需求参数与 Desktop channel 限制、API/MCP 档位只读暴露与 `hek_workflow_profile`、Desktop 创建档位选择/阶段 stepper/反思面板/升档确认/审批与门禁按钮可见性、Skill/引导/模板/MCP 指令更新、i18n 与测试、版本 bump。
- Out of scope: 项目级默认档位文件（本变更不新增项目事实文件，新建需求在 UI 中显式选择，默认高亮 `standard`）、自定义档位编辑器、档位降级、Agent 自主选择/升级档位、反思内容的语义质量评审（仅做结构化校验与摘要绑定）、终端对话 dock、第二套任务图或 OpenSpec schema 重写。
- Constraints: OpenSpec 继续拥有 change 产物/任务进度/归档；HEK 不复制 `.hek/kit/**` 到项目；所有写操作遵循 Plan → Confirm → Apply → Receipt 与备份回滚；受保护控制面与审批 GUI-only 边界不变；Core 零第三方依赖；Desktop 遵循 `docs/desktop-v2-ui.md` 分层/信号/异步序号/i18n 规则；未知档位或无效反思 fail-closed（退出码 `2`）；不自动迁移或放宽存量 change。
- Assumptions: OpenSpec 1.12 支持按 change 的 `.openspec.yaml` 选择 `openspec/schemas/<name>` 中已安装的自定义 schema，且 `openspec validate --strict` / `openspec archive` 对 `harness-quick` 按 proposal+tasks 校验（实现前先用 CLI 实测，失败则停止并回到设计）；`governance.json` 是 Core 拥有的旁路文件，可安全承载 `workflow` 字段；单项目新建需求也会写入含 `workflow` 的 `governance.json`（存量测试需相应更新）。

## Current State

生命周期阶段与规则目前是模块常量与硬编码分支：`PHASES = ("EXPLORE","PROPOSE","DESIGN","EXECUTE","REVIEW","SYNC","ARCHIVE")`；`check_phase` 对所有阶段要求 `proposal.md`+`tasks.md`，`DESIGN` 起要求 `design.md`+`specs/**`（除非 `skip_specs`），`EXECUTE` 起无条件调用 `verify_approval`（scope `design`/`coordinator`），`REVIEW`/`SYNC` 调用 `check_gate_evidence` 要求 `evidence/gates-<stage>.json`，`ARCHIVE` 调用 `check_coordinator_archive`。`check_gate_evidence` 只校验报告自身 `tier` 与调用方传入的可选 `tier`，没有档位最低值；`_find_gate_report` 会把 `evidence/` 下非 `gates-*` 的 JSON 当作 legacy report 拒绝，因此反思文件不能放在 `evidence/`。`evaluate_requirement_governance(..., require_approval=True)` 被 `common.requirement-governance` 门禁与 Claude `PreToolUse`/`Stop` hooks 直接调用；`approval/center.py` 的 `DESIGN_ARTIFACTS` 已包含 `requirement-reflection.json`（若存在则纳入审批摘要），但不校验其内容，也不存在 `review-reflection.json`。`create_change` 以 `--schema harness-engineering` 创建 OpenSpec change，`skip_specs` 写入 `.openspec.yaml`；单项目 `create_requirement` 目前不写 `governance.json`，多仓会写。Desktop 创建需求仅有名称/描述/成员；详情页只有静态阶段列表与固定 review 门禁按钮。

- Entry points: `hek-core/src/hek_core/engine/lifecycle/checks.py`、`hek-core/src/hek_core/engine/lifecycle/service.py`、`hek-core/src/hek_core/engine/governance.py`、`hek-core/src/hek_core/engine/hooks.py`、`hek-core/src/hek_core/engine/gates/runner.py`、`hek-core/src/hek_core/engine/onboarding/platform_skills.py`、`hek-core/src/hek_core/mcp/tools.py`、`hek-core/src/hek_core/api/server.py`、`hek-desktop/src/hek_desktop/components/lifecycle/create_dialog.py`、`detail_view.py`、`pages/lifecycle_controller.py`、`pages/requirement_detail_page.py`、`services/lifecycle_service.py`
- Current owners: Core 生命周期/门禁/审批/治理校验拥有全部裁决权；Desktop 只负责展示、选择与触发；Agent 通过 MCP/文件读写参与流程。
- Evidence: `hek-core/src/hek_core/engine/lifecycle/checks.py`（`PHASES` 14、`check_gate_evidence` 70、`check_phase` 204）、`engine/lifecycle/service.py`（`create_change` 292、`create_requirement` 967、`check_requirement_phase` 1308、`archive_requirement` 1539）、`engine/gates/runner.py`（`VALID_TIERS` 21）、`engine/approval/center.py`（`DESIGN_ARTIFACTS` 25）、`engine/governance.py`（`evaluate_requirement_governance` 290）、`hek-core/tests/unit/test_lifecycle_service.py`、`test_requirement.py`、`test_gates.py`、`test_agent_hooks.py`、`hek-desktop/tests/test_gui_offscreen.py`。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    UI[Desktop Create Dialog / Detail Page] --> RPC[Core JSON-RPC Desktop channel]
    UI --> Svc[LifecycleService]
    Svc --> Life[engine/lifecycle]
    RPC --> Life
    Life --> WF[engine/workflow profiles + reflection resolver]
    Life --> GateChecks[check_gate_evidence]
    Life --> Gov[governance + hooks]
    Life --> Appr[approval center]
    Life --> OS[OpenSpec CLI adapter]
    WF --> GovFiles[governance.json / reflection.json / .openspec.yaml]
    OS --> Schemas[openspec/schemas harness-engineering + harness-quick]
    Agent[Agent via MCP] --> MCP[mcp/tools hek_lifecycle_* / hek_workflow_profile]
    MCP --> Life
    Agent --> Gov
```

档位策略与反思解析归 Core 的 workflow 模块所有；`engine/lifecycle`、gate 证据校验、治理/hooks 只消费解析结果，不各自硬编码档位分支；Desktop 不推导出口条件，只渲染 Core 返回的 `workflow`/阶段/反思状态；OpenSpec 继续拥有 change 产物与归档，`harness-quick` 只是 OpenSpec schema 资产。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `engine/workflow/`（新增：profiles、resolution、reflection） | 三档预设表、档位解析（pinned/legacy/invalid）、激活阶段与出口条件、反思 digest 计算与校验、升级合法性 | contracts、kernel | OpenSpec 产物内容、Desktop 渲染 | add |
| `engine/lifecycle/checks.py` / `service.py` | `check_phase` 按档位执行；`create_requirement`/`create_change` 接受 profile 并钉住；升级 plan/apply；归档沿用档位规则；overview/describe 暴露档位字段 | workflow、governance、gates、approval、OpenSpec adapter | 档位预设定义、GUI 选择 | modify |
| `engine/governance.py` / `engine/hooks.py` | 按活动 change 档位决定审批/产物要求，保护控制面不变 | workflow、approval | 档位选择入口、UI | modify |
| `contracts/schemas/` + `contracts/registry.py` | `workflow.v1.json`、`reflection.v1.json`；扩展 `governance.v2.json`/`governance.workspace.v2.json` 可选 `workflow` | — | 业务校验逻辑 | modify/add |
| `assets/openspec/schema/harness-quick/**` + onboarding/repair | 极简 OpenSpec schema 与模板；随安装/升级/修复下发到 `openspec/schemas/harness-quick` | OpenSpec CLI | 修改 `harness-engineering` 语义 | add/modify |
| `engine/gates/runner.py` / `checks.py` | 档位最低 tier 校验、默认 tier 解析、阶段证据要求 | workflow | 门禁 catalog/执行逻辑 | modify |
| `mcp/tools.py` / `api/server.py` | 创建 profile 仅 Desktop channel；新增只读 `hek_workflow_profile`；生命周期响应含 `workflow`/`next_action`；MCP 创建保持 legacy | lifecycle/workflow | 档位策略定义 | modify |
| `assets/engineering/**`、`assets/guides/**`、`assets/templates/root/**` | `references/workflow-profiles.md`、Skill/guide/handoff 指引 | — | 强制裁决（仅指引） | modify/add |
| Desktop `components/lifecycle/*` | 档位选择器、stepper、反思面板、升档对话框、详情视图；仅发意图信号 | Qt/i18n/style | 调用 Core、推导档位规则 | add/modify |
| Desktop `pages/lifecycle_controller.py`、`services/lifecycle_service.py` | 异步调用创建/升级/检查并刷新；透传 profile 与 workspace_id | async_task、Core RPC/服务 | UI 布局与规则推导 | modify |

## Runtime Flows

```mermaid
sequenceDiagram
    participant U as User
    participant D as Desktop Create Dialog / Detail
    participant C as Core Lifecycle + Workflow
    participant OS as OpenSpec CLI
    participant FS as Repo files
    U->>D: 选择档位 simple/standard/strict 并创建
    D->>C: requirement.create(profile, change_id, members, workspace_id)
    C->>C: validate profile；simple 仅单仓
    C->>OS: new change --schema harness-quick|harness-engineering
    C->>FS: 写 governance.json workflow(profile, history)
    C-->>D: requirement overview(workflow, active_phases, next_phase)
    Note over U,FS: Agent 在会话中通过 MCP 查询 hek_workflow_profile/check_phase
    U->>D: 打开需求详情并检查/运行门禁/反思/审批/归档
    D->>C: check_phase / run_gates / approve / archive
    C->>C: 按 profile 校验产物、反思 digest、门禁最低 tier、审批（仅 strict/legacy）
    C-->>D: phases + workflow + reflection 状态 + 诊断
    U->>D: 确认升档 simple→standard / standard→strict
    D->>C: workflow.upgrade.plan → confirm → apply(plan_id)
    C->>FS: 事务更新 governance.json（+ .openspec.yaml schema）
    C-->>D: 回执 + 刷新后的档位/阶段要求
```

失败分支：未知档位/非法治理文件 → `workflow.profile-invalid` 阻塞；`simple` 多仓 → 创建被拒且不落盘；反思缺失/非法/摘要不匹配 → `reflection.missing|invalid|stale`；门禁报告 tier 低于档位最低 → `gates.tier-below-profile`；`strict` 缺审批 → 既有 `approval.*` 诊断；升档降级/同档/legacy/非 Desktop 通道 → 阻塞且不改文件；升档 apply 写入失败 → 备份回滚恢复 `governance.json` 与 `.openspec.yaml`。

## Interfaces and Data

- 档位枚举与预设（Core 内建，不可由项目/Agent 自定义）：`simple`、`standard`、`strict`；legacy 由缺失 `workflow.profile` 派生，不是可选值。
  - `simple`: `schema="harness-quick"`；`active_phases=["PROPOSE","EXECUTE","ARCHIVE"]`；需要 `proposal.md`+`tasks.md`；不要求 `design.md`/specs、门禁证据、反思、设计审批。
  - `standard`: `schema="harness-engineering"`；全部 7 阶段；`DESIGN`/`EXECUTE`/`REVIEW`/`SYNC`/`ARCHIVE` 要求 `design.md`+`specs/**`（沿用 `skip_specs` 例外）；`REVIEW`/`SYNC` 要求 `gates-review.json`/`gates-sync.json` 且 `tier >= normal`；`DESIGN` 要求设计反思、`REVIEW` 要求 review 反思；不要求设计审批。
  - `strict`: 同 `standard`，并在 `EXECUTE` 起要求现有摘要绑定 GUI 审批（scope `design`/`coordinator`）。
- `governance.json` 增量（`governance.v2` 与 `governance.workspace.v2` 增加可选 `workflow`）：
  `workflow = {profile, selected_at, selected_by, history:[{from, to, at, actor, receipt_id?}]}`；由 `workflow.v1.json` 约束（`profile` 枚举 `simple|standard|strict`，`selected_by` 枚举 `desktop-gui`，history 项含 `from: "simple"|"standard"|null`、`to`、`at`、`actor`、可选 `receipt_id`）。
- 反思契约 `reflection.v1.json`：`schema_version:1`、`kind:"reflection"`、`stage:"design"|"review"`、`change_id`、`summary`、`findings:[{id, category:"assumption"|"alternative"|"risk"|"open_question", summary, disposition:"resolved"|"accepted"|"deferred", note}]`、`acceptance_mapping:[{criterion, verification}]`、`reviewed_digest:"sha256:<64hex>"`、可选 `created_at`/`actor`。`requirements: minItems>=1` 对 `findings` 与 `acceptance_mapping`；所有字符串非空。
  - 路径：设计反思 `openspec/changes/<id>/requirement-reflection.json`（沿用 `DESIGN_ARTIFACTS` 现有文件名，使 strict 审批摘要自动绑定）；review 反思 `openspec/changes/<id>/review-reflection.json`（放 change 根目录，避免 `_find_gate_report` 对 `evidence/*.json` 的非 gate-report 拒绝）。不把 `review-reflection.json` 加入 `DESIGN_ARTIFACTS`（它在审批之后才产生，加入会导致审批立即失效）。
  - `reviewed_digest` 输入：设计反思 = 对 `proposal.md`、按路径排序的 `specs/**/*.md`、`design.md` 的存在内容按规范序列（路径 + sha256）计算，不含 `tasks.md`（避免勾选任务导致反思过期）；review 反思 = 上述集合 + `evidence/gates-review.json` 原文摘要。摘要算法与序列化格式在 `engine/workflow/reflection.py` 单点实现并测试固定向量。
- 创建接口：`create_requirement(root, change_id, member_paths, ..., profile: str | None = None, workspace_id=None)`；`profile=None` 保持 legacy（不写 `workflow`，MCP 默认路径）；`profile` 非空时仅允许来自 Desktop channel（JSON-RPC `lifecycle.requirement.create` 对带 `profile` 的调用执行 `_require_desktop`），写入 `governance.json`（单项目也写）并传播到多仓全部 change。`hek_requirement_create` MCP 工具不新增 `profile` 参数。
- 升级接口：`workflow.plan` / `workflow.apply`（API 名称以 `lifecycle.requirement.workflow-plan|workflow-apply` 暴露，MCP 不提供写工具）：plan 输入 `{path, requirement_id, target_profile, workspace_id?}`，返回 `plan_id`、当前/目标档位、将新增的要求摘要、将修改文件列表（`governance.json`，simple→standard 时含 `.openspec.yaml`）、诊断；apply 输入 `plan_id`，走 `kernel.plan_store` 快照绑定、操作锁、备份、失败回滚与回执，仅在 Desktop channel 可用。
- 响应字段：`describe_change` / `_describe_requirement` / `requirement_overview` 增加 `workflow: {profile, active_phases, min_gate_tier, reflection_stages, approval_required, legacy: bool}`、`reflections: {design: {...状态/诊断}, review: {...}}`、`next_action`（含 OpenSpec 动作/工具名）；`check_phase` 结果包含 `profile` 与按档位的诊断，非激活阶段返回 `ok:true` + 信息级 `workflow.phase-inactive`。新增 MCP `hek_workflow_profile(path, change_id?)` 只读返回解析结果与规则摘要。
- 兼容性：无 `workflow` 字段的 `governance.json`/缺失 `governance.json` 的 change = legacy，检查语义与改动前完全一致；`simple`/`standard` 不要求也不写入 `approval.json`；现有审批/门禁/归档 API 签名保持向后兼容（新参数可选）。

## Quality and Operations

- Security and permissions：档位选择/升级只允许 Desktop channel，Agent MCP 调用无法指定档位，避免自选宽松档绕过治理；将 `openspec/changes/<id>/governance.json` 与 `.openspec.yaml` 纳入 Agent 受保护控制路径（Core 通过 plan/apply 写入，Agent 直接编辑被 hook 阻断或校验拒绝）；观测到的未知档位/篡改治理文件 fail-closed；受保护控制面审批逻辑不改动。
- Reliability：档位解析为纯函数、确定性；升级走单事务（备份 + 回滚），计划快照绑定目标文件；反思校验确定性且仅依赖文件内容；`check_phase` 无副作用；OpenSpec 自定义 schema 的 validate/archive 行为在实现前用 CLI 实测，失败即停止并按设计回退。
- Observability：`governance.json` `workflow.history` 记录档位来源与升级；升级回执/备份走现有 kernel receipt；诊断码稳定可测试（`workflow.*`、`reflection.*`、`gates.tier-below-profile`）；事件通过现有 `lifecycle.updated` 刷新 Desktop。
- Performance and capacity：档位表与 schema 校验常驻内存；反思/摘要按文件大小线性哈希，变更目录通常很小；无新增轮询。
- UX / accessibility：创建对话框三档单选带说明并默认 `standard`；`simple` 多仓时禁用成员多选并说明；详情页 stepper 仅显示激活阶段且标记通过/阻塞/当前，阻塞项可查看诊断；反思面板显示缺失/无效/过期/通过及路径/提示；升档对话框明确列出新增要求与不可降级；所有新增文案中英文 i18n + `retranslate()`；按钮隐藏或禁用时给出原因提示。

## Delivery and Rollback

- Implementation order: (1) 先用 OpenSpec CLI 实测 `harness-quick` schema 的 new/validate/archive 行为并落资产与下发；(2) Core 契约/档位模块/反思校验与 digest；(3) `check_phase`/gate 最低 tier/治理/hooks 参数化（含 legacy 回归测试）；(4) 创建与升级 plan/apply、API/MCP 暴露；(5) Skill/guide/模板/handoff 指引；(6) Desktop 服务/控制器/组件/i18n/离屏测试；(7) 全量测试、文档、版本 bump 与 `openspec validate`。
- Migration / rollout：无存量数据迁移；未标档位 change 自动 legacy；新项目/升级项目仅补装 `harness-quick` schema 资产，不改写项目事实；新需求由 Desktop 创建时选择档位；MCP 创建保持旧行为。若需快速收缩可只开放 Desktop 入口而不影响 Core 兼容性。
- Rollback：回退 Core 档位字段/校验/资产与 API、回退 Desktop UI 组件与服务方法；已写入的 `workflow` 字段会被旧代码忽略（旧 `governance.v2` 校验可能因未知字段失败时需回退 `governance.json` 或保留字段），`harness-quick` 目录可保留无副作用；`requirement-reflection.json` 原本已在 `DESIGN_ARTIFACTS`，旧代码忽略其内容；升级已修改 `.openspec.yaml` 的 change 如需回退需人工/计划把 schema 改回并保留产物。
- Stop conditions: `harness-quick` 的 OpenSpec 校验/归档不可用；legacy 回归测试变化；受保护控制面出现任何绕过审批路径；Desktop 离屏测试或 Core 全量测试失败；已钉档位 change 的行为与规格不一致。

## Decisions and Alternatives

### D1: 档位是 Core 预设 + 钉在 `governance.json`，而不是改 `profile.yaml` 或 `.openspec.yaml` 业务字段

- Choice: 三档预设硬编码在 Core `engine/workflow`；每个 change 在 Core 拥有的 `governance.json` `workflow.profile` 钉档，legacy 以缺失表示。
- Reason: `profile.yaml` 是 Agent 可在初始化期间填写的项目事实且 `tier` 已有其它含义；`.openspec.yaml` 属 OpenSpec 元数据；把档位放在已提交的 HEK 旁路文件可随仓库共享、被 Core 校验与受保护，不引入第二套状态机。
- Alternatives: 项目级 `workflow.yaml` 默认档（本次不做，后续可加且不影响解析优先级）；在每条诊断里隐式推断档位（不可审计）。
- Consequences: 新建需求即使单仓也会生成 `governance.json`；需扩展 governance 契约并保护该文件与 `.openspec.yaml` 不被 Agent 直接改。
- Owner: `engine/workflow`、`contracts/schemas`、`engine/lifecycle/service.py`。

### D2: 简单档使用新的 OpenSpec 极简 schema `harness-quick`，而不是绕过 OpenSpec

- Choice: 新增 `proposal` + `tasks` 两产物的 OpenSpec schema 资产，simple change 用该 schema 创建/校验/归档。
- Reason: 保持“OpenSpec 是生命周期唯一所有者”原则，`openspec validate`/`archive` 与现有工具链继续工作；无需在 HEK 中发明另一套变更记录。
- Alternatives: 复用 `harness-engineering` 加 `skip_specs` 并跳过 design（OpenSpec schema 仍声明 specs/design 依赖，`validate --strict` 与归档可能要求它们）；纯 HEK 轻量记录（违背 OpenSpec 权威）。
- Consequences: 需要安装/下发/校验新 schema 资产并验证 CLI 1.12 行为；升级 `simple→standard` 需切换 `.openspec.yaml` schema 并补齐产物。
- Owner: `assets/openspec/schema/harness-quick`、`engine/onboarding/platform_skills.py`、`adapters/openspec`。

### D3: 标准档纳入反思、严格档 = 标准档 + 审批；反思文件与摘要绑定

- Choice: `standard` 与 `strict` 都需要设计反思 `requirement-reflection.json` 与 review 反思 `review-reflection.json`；strict 额外保留 `EXECUTE` 起的 GUI 审批。反思文件带 `reviewed_digest`，分别绑定设计产物集合与设计产物 + `gates-review.json`。
- Reason: 用户明确要求反思纳入标准流程；反思在设计与 review 两处；摘要绑定能防止产物变更后反思过期。review 反思放 change 根目录，避免 `_find_gate_report` 把 `evidence/` 下非 `gates-*` JSON 判为 legacy report；设计反思沿用已有文件名以自动进入 strict 审批摘要，review 反思不加入 `DESIGN_ARTIFACTS` 以免审批后创建 review 反思使审批失效。设计反思摘要排除 `tasks.md` 以免勾选任务导致过期。
- Alternatives: review 反思放 `evidence/`（与 gate-report 发现逻辑冲突）；反思只做存在性检查（无法发现过期/敷衍）；把 review 反思纳入审批摘要（审批在 EXECUTE 前完成，后续必然失效）。
- Consequences: 需新增 reflection 契约与摘要实现/测试向量；标准档反思无人工审批，存在 Agent 自评流于形式的风险（见 R2，靠结构化字段/证据映射与 Desktop 可见性缓解，严格档由审批兜底）。
- Owner: `engine/workflow/reflection.py`、`contracts/schemas/reflection.v1.json`、`engine/lifecycle/checks.py`。

### D4: 档位选择与升级只在 Desktop GUI，MCP 创建保持 legacy

- Choice: `profile` 作为 Desktop channel 限定参数；MCP `hek_requirement_create` 不暴露档位并维持原语义；升级只提供 Desktop plan/apply 接口，无 MCP 写工具。
- Reason: 用户要求“UI 选择流程”；如果 Agent 能自行选择 `simple`/`standard` 就能绕过门禁/反思/审批，治理决策必须由用户在 GUI 做出。
- Alternatives: MCP 允许传档位（可被 Agent 滥用）；要求 Agent 通过 `hek_ask_user` 征求档位（可在后续迭代扩展，但不作为权威来源）。
- Consequences: Agent 创建的需求为 legacy；Agent 通过只读 MCP 查询当前档位与要求；契约测试需断言 MCP schema 无 profile 参数。
- Owner: `mcp/tools.py`、`api/server.py`、`engine/lifecycle/service.py`。

### D5: 门禁最低 tier 在证据校验处强制，不能由调用方参数降低

- Choice: `standard`/`strict` 在 `check_gate_evidence` 强制报告 `tier` 不低于 `normal`，即便 `check_phase` 调用方传入更低的 `tier`；`run_requirement_gates` 缺省使用档位最低 tier。
- Reason: 现有 `tier` 是可选参数，若只按调用方传入值比较，Agent 可用 `fast` 报告通过检查。
- Alternatives: 仅在 `run_gates` 阻止低 tier（已有历史报告仍可绕过）；在 UI 隐藏低 tier 选项（非桌面调用仍可绕过）。
- Consequences: `simple` 不需要门禁证据；legacy 保持现状（现有报告行为不变）；诊断码 `gates.tier-below-profile`。
- Owner: `engine/lifecycle/checks.py`、`engine/gates/runner.py`。

### D6: 档位升级走现有 Plan/Apply 事务，仅允许升档并切换 simple schema

- Choice: 升级仅 `simple→standard`、`standard→strict`；plan 输出新增要求与文件变更，apply 使用 kernel 快照/锁/备份/回滚/回执更新 `governance.json`（含 history），`simple→standard` 同步将 `.openspec.yaml` schema 改为 `harness-engineering`（复用 Core 写 `.openspec.yaml` 的既有做法）。
- Reason: 不降档保证治理不被追溯削弱；事务化满足仓库写操作规则；保留既有 `proposal.md`/`tasks.md`，只补齐新档要求。
- Alternatives: 创建后完全锁定（用户已选择允许升档）；直接编辑 JSON 不透明（违反 Plan/Apply）；降档允许（破坏已产生证据的可信度）。
- Consequences: 升档到 standard 后原 simple change 会立即在 `DESIGN` 阻塞，需要补齐 design/specs 与反思；升级历史进仓库。
- Owner: `engine/lifecycle/service.py`、`kernel/plan_store.py`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| OpenSpec `harness-quick` schema 可创建/校验/归档且按 proposal+tasks 检查 | integration (manual/CLI + unit adapter) | 在临时仓库安装 `harness-quick` 后执行 `openspec new change demo --schema harness-quick`、`openspec validate demo --strict --no-interactive`、`openspec archive demo --yes`；随后在 Core 资产/安装测试中断言 schema 与模板存在并下发 | 创建/校验/归档成功；缺 proposal 或 tasks 时校验失败 |
| 档位预设与解析（pinned/legacy/invalid/多仓限制） | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "workflow" -v` | 三档规则表、legacy 缺省、非法值 fail-closed、simple 多仓拒绝、多仓档位传播全部通过 |
| 档位化阶段检查与门禁最低 tier | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "lifecycle or gates or requirement" -v` | simple 不要求 design/specs/门禁/审批；standard 不要求审批但要求反思与 normal 以上门禁报告；fast 报告被 `gates.tier-below-profile` 阻塞；strict 缺审批阻塞；legacy 行为不变 |
| 反思契约、摘要绑定与过期 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "reflection" -v` | 缺失/非法/错误 change_id/错误 stage/过期 digest 阻塞；design 产物变化只使 design 反思过期；tasks 勾选不使 design 反思过期；gates 报告变化使 review 反思过期 |
| 治理与 Claude hooks 按档位放行/保护 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "agent_hooks or governance" -v` | simple/standard 活跃 change 放行受治理源码编辑（standard 仍需完整产物）；strict/legacy 要求审批；受保护控制面（gates/fitness/approval/governance 元数据）在所有档位被阻断 |
| 档位升级 plan/apply、回滚与 Desktop-only 限制 | unit/contract | `python -m unittest discover -s hek-core/tests -t hek-core -k "workflow or requirement or approval" -v` | simple→standard 改 schema+governance+history；standard→strict 仅改 governance；降级/同档/legacy/非 Desktop 通道被拒；写失败回滚双文件 |
| MCP/API 档位暴露且 MCP 不能选档 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "mcp" -v` | `hek_workflow_profile` 与 lifecycle 响应含 workflow 字段；`hek_requirement_create` 工具 schema 无 profile 参数且创建 legacy；非 Desktop 传 profile 被拒 |
| Desktop 创建档位选择、stepper、反思面板、升档与操作可见性 | integration offscreen | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "workflow or lifecycle or requirement" -v` | 三档选择/默认 standard/simple 多仓限制、stepper 激活阶段、反思状态渲染、simple 隐藏门禁、simple/standard 隐藏审批、升档确认/失败保持、中英文与 `retranslate()` 通过 |
| 全量回归与仓库校验 | full suite | `python -m unittest discover -s hek-core/tests -t hek-core`；`cd hek-desktop && python -m unittest tests.test_gui_offscreen`；`openspec validate add-workflow-profiles --strict --no-interactive` | 全部通过；change 校验通过；按规则完成 Core/Desktop 版本 bump |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | OpenSpec 1.12 对自定义 `harness-quick` schema 的 validate/archive 行为可能与预期不同（例如 archive 需要 spec deltas） | 简单档无法走 OpenSpec 校验/归档，需调整 schema 或流程 | 第一步用 CLI 在临时仓库实测 new/validate/archive 并检查 schema 继承/命令；若不支持，停止后续开发并回到设计选择备选（例如 simple 沿用 harness-engineering+skip_specs 并放宽 HEK 检查） | yes |
| R2 | 标准档反思无人工审批，Agent 可能写敷衍反思 | 反思流于形式 | 契约强制非空 findings（含 disposition/note）与 acceptance_mapping；Desktop 展示反思内容与摘要状态；严格档由 GUI 审批兜底；后续可在 UI 增加反思确认动作而不改变契约 | no |
| R3 | 单项目新建需求开始写 `governance.json` 可能影响现有测试或下游读取 `governance: null` 的客户端 | 兼容性回归 | 仅当显式传入 `profile`（Desktop 路径）时写入；`profile=None`（MCP 及旧调用）保持不写；更新/补充契约与回归测试 | no |
| R4 | `governance.json`/`.openspec.yaml` 受保护模式匹配可能需要适配现有 `is_agent_protected_control_path` 实现（当前为路径前缀/固定列表） | Agent 可能直接改写档位字段 | 实现时扩展路径匹配（按 change 目录下精确文件名）并补充 hook 测试；若路径函数不支持通配则在 `evaluate_requirement_governance` 中额外检查治理文件未被直接篡改（结合审批/校验诊断） | no |
| R5 | 现有审批摘要包含 `tasks.md`，与勾选任务进度存在既有潜在过期问题（本变更不改审批语义） | 严格档/legacy 审批可能因任务勾选失效 | 本变更不扩大问题：反思摘要排除 `tasks.md`；保持 `approval/center.py` 现有摘要集合不变，如出现问题另开变更处理 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [x] C1 确认推荐架构与组件边界（D1：档位预设 + `governance.json` 钉档；D2：`harness-quick` schema；D3：标准/严格的设计与 review 反思及摘要绑定）。
- [x] C2 确认接口、数据、兼容与迁移选择（D4：仅 Desktop 选择/升级，MCP 创建 legacy；D5：最低 tier 强制；D6：仅升档事务；存量 legacy 行为不变）。
- [x] C3 确认交付、回滚、验证与残余风险（R2 标准档反思无人工审批、R5 既有审批摘要问题不在本变更加剧，均接受）。
- [x] C4 无未决阻塞项；R1 由实现第一步的 CLI 实测门禁覆盖，若失败则停止并回到设计。
