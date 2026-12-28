## Why

HEK 目前的变更生命周期是单一强度的：`check_phase` 对 `DESIGN` 以后一律要求 `design.md` 与 specs，对 `EXECUTE` 以后一律要求审批，对 `REVIEW`/`SYNC` 一律要求门禁证据，且没有可选的反思产物；`common.requirement-governance` 门禁与 Claude hooks 同样硬编码要求审批。用户实际处理的需求强度差异很大：简单改代码不需要 OpenSpec 全套产物与审批，常规需求需要 OpenSpec 与门禁，高风险需求还需要设计与 review 反思与审批。

Desktop 创建需求对话框（`CreateChangeDialog`）目前只有名称/描述/成员，需求详情页（`RequirementDetailView`）只有静态 7 阶段列表和固定的“运行 review 门禁”按钮，无法让用户选择流程档位，也无法根据档位调整阶段、产物、门禁、反思与审批要求。用户已确认：新增 UI 可选三档流程（简易/标准/严格）；存量未标档位的 change 保持现有检查行为；门禁配置、Fitness 等受保护控制面在所有档位下仍保留审批；标准与严格档都需要在设计与 review 两处产出结构化反思；允许通过计划确认把档位升级（不允许降级）。

## What Changes

- 新增 Core 流程档位模型：`simple`（简易）、`standard`（标准）、`strict`（严格），作为 Core 内置策略预设决定激活阶段、各阶段出口条件（OpenSpec 产物、门禁最低 tier、反思、审批）以及选用的 OpenSpec schema；档位在需求创建时钉住（pin）到 `openspec/changes/<id>/governance.json` 的 `workflow` 字段（扩展 `governance.v2` / `governance.workspace.v2` 契约）。
- 新增 OpenSpec 极简 schema `harness-quick`（仅 `proposal` + `tasks` 产物），随 Core assets 下发并由 onboarding/upgrade/repair 安装；简单档需求使用该 schema 创建，仍由 OpenSpec 负责校验与归档。
- 参数化阶段检查与治理：
  - `simple`：激活阶段 `PROPOSE → EXECUTE → ARCHIVE`，不要求 design/specs、门禁证据、反思与审批；
  - `standard`：沿用完整 7 阶段与 `harness-engineering`，`REVIEW`/`SYNC` 要求最低 `normal` tier 门禁证据，`DESIGN` 与 `REVIEW` 要求反思产物，不要求设计审批；
  - `strict`：同标准档并额外要求 `EXECUTE` 起的 GUI 审批（现有 `design`/`coordinator` 审批流程）；
  - 未钉档位（legacy）的存量 change 完全保持现有检查语义；门禁配置、Fitness、审批配置等受保护控制面审批在所有档位保持不变。
- 新增结构化反思契约与校验：`reflection.v1` 契约，设计反思 `requirement-reflection.json` 与 review 反思 `review-reflection.json`，Core 校验字段完整性与 `reviewed_digest` 绑定（设计反思绑定 proposal/specs/design；review 反思额外绑定 `evidence/gates-review.json`），产物变更导致反思过期即阻塞。
- 新增门禁最低 tier 强制校验：`check_gate_evidence` 按档位最低 tier 阻塞低于要求的报告（防止调用方自行传低 tier 绕过）；`run_requirement_gates` 缺省 tier 取档位最低值。
- 新增档位升级 Plan → Confirm → Apply 流程（仅 `simple → standard`、`standard → strict`，禁止降级）；`simple → standard` 同步把 change 的 `.openspec.yaml` schema 切回 `harness-engineering`；升级历史写入 `governance.json` `workflow.history`。
- 档位选择与升级仅限 Desktop GUI / Desktop channel：MCP `hek_requirement_create` 不暴露档位参数并保持 legacy 语义，Agent 不能自行选择放宽档位；新增只读 MCP 工具/响应字段向 Agent 暴露当前有效档位、激活阶段、出口条件与下一步动作。
- Desktop：创建需求对话框增加三档选择；需求列表显示档位与下一阶段；新增参数化阶段 stepper、反思状态面板与升档确认对话框；按档位显示/隐藏审批与门禁操作；补齐中英文 i18n 与离屏测试。
- 更新 Core-hosted engineering Skill（新增 `references/workflow-profiles.md`）、onboarding guide、MCP 指令、根模板与 hook 阻断提示，使 Agent 能查询当前档位与反思产物格式。

## Capabilities

### New Capabilities

- `workflow-profiles`: Core 流程档位定义与解析、OpenSpec 极简 schema、档位钉住与创建、门禁最低 tier 与治理/审批按档位生效、档位升级计划、Desktop 选择与 stepper 展示、MCP/API 档位只读暴露。
- `lifecycle-reflection`: 标准/严格档在设计与 review 阶段的结构化反思产物契约、摘要绑定、过期阻塞、Desktop 反思面板与 Agent 指引。

### Modified Capabilities

- `gates-engine`: 门禁证据校验与需求门禁运行入口增加按流程档位最低 tier 约束，禁止低于档位要求的报告满足阶段检查。
- `workspace-scope`: 工作区需求生命周期增加档位选择、钉住、按档位展示与升档操作，并保持 `workspace_id` 透传与现有请求/事件流程兼容。

## Impact

- Core：`hek-core/src/hek_core/engine/lifecycle/checks.py`、`service.py`、`service` 的创建/检查/归档入口，`engine/governance.py`、`engine/hooks.py`、`engine/gates/runner.py`、新增 workflow/reflection 相关模块，`contracts/schemas/`（新增 `workflow.v1.json`、`reflection.v1.json`，扩展 `governance.v2.json`、`governance.workspace.v2.json`），`assets/openspec/schema/harness-quick/**`、`assets/engineering/**`、`assets/guides/**`、`assets/templates/root/**`，`mcp/tools.py`、`api/server.py`，`engine/onboarding/**` 的 schema 下发与项目检查。
- Desktop：`components/lifecycle/create_dialog.py`、`detail_view.py`、新增 `stage_stepper.py`、`reflection_panel.py`、`workflow_profile_selector.py`、`upgrade_profile_dialog.py`，`pages/lifecycle_controller.py`、`pages/requirement_detail_page.py`、`services/lifecycle_service.py`、`i18n.py`，`tests/test_gui_offscreen.py`。
- 数据：新需求在 `openspec/changes/<id>/governance.json` 增加 `workflow` 字段；标准/严格需求新增 `openspec/changes/<id>/requirement-reflection.json` 与 `review-reflection.json`；已有未标档位 change 不迁移、行为不变。
- 测试与文档：Core 单元/集成测试、Desktop 离屏测试、`docs/desktop-v2-ui.md`、`docs/refactor-baseline.zh.md` 相关说明；Core 与 Desktop 均需 bump 版本。
