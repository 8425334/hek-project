## 1. OpenSpec 极简 schema 与实测

- [x] 1.1 先用 OpenSpec 1.12 CLI 在临时仓库实测自定义 `harness-quick` schema（`openspec/schemas/harness-quick/schema.yaml`，artifacts `proposal`→`tasks`，`apply.requires: [tasks]`，`tracks: tasks.md`）：验证 `openspec new change <id> --schema harness-quick`、`openspec validate <id> --strict --no-interactive`、`openspec archive <id> --yes` 的通过与缺失 `proposal.md`/`tasks.md` 时的失败行为；若不支持则停止并回到设计。验证：已实测 new/validate/archive 均成功并在 `hek-core/assets/openspec/schema/harness-quick/` 落地 schema 与模板

- [x] 1.2 在 `hek-core/assets/openspec/schema/harness-quick/` 新增 `schema.yaml` 与 `templates/proposal.md`、`templates/tasks.md`；更新 `engine/onboarding/platform_skills.py` 及升级/修复安装路径，把 `harness-quick` 与 `harness-engineering` 一并复制到项目 `openspec/schemas/`，不覆盖项目事实与既有 schema 内容；补充安装/升级/修复测试。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "onboarding or platform_skills or repair" -v`

## 2. Core 契约、档位解析与反思校验

- [x] 2.1 新增 `hek-core/src/hek_core/contracts/schemas/workflow.v1.json`（`workflow` 对象：`profile` 枚举 `simple|standard|strict`、`selected_at`、`selected_by: desktop-gui`、`history[]`），扩展 `governance.v2.json` 可选 `workflow` 并在 `governance.workspace.v2.json`（`additionalProperties:false`）补充 `workflow` 字段；注册契约并更新契约测试。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "Contract or contract" -v`

- [x] 2.2 新增 `engine/workflow/`（profiles + resolution）：三档预设表（schema、active_phases、artifact/reflection/gate/approval 要求、最低 tier）、`resolve_workflow(root, change_id)` 解析 pinned profile 与 legacy（缺失）、非法值返回 `workflow.profile-invalid` 阻塞；提供只读规则摘要结构；写单测覆盖三档、legacy、非法/篡改、simple 多仓限制。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "workflow" -v`

- [x] 2.3 新增 `contracts/schemas/reflection.v1.json` 与 `engine/workflow/reflection.py`：契约固定字段校验、`reflection_digest(root, change_id, stage)`（design = proposal + 排序后的 specs/**/*.md + design.md，排除 tasks.md/反思/审批/evidence；review = 上述 + `evidence/gates-review.json` 原文）、路径常量（设计 `requirement-reflection.json`、review `review-reflection.json`）、诊断 `reflection.missing|invalid|stale`；用固定向量测试摘要不随 tasks.md 勾选变化、随 design.md 与 gate 报告变化。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "reflection" -v`

## 3. 阶段检查、门禁最低 tier、治理与 hooks 按档位生效

- [x] 3.1 参数化 `engine/lifecycle/checks.py`：`check_phase` 读取 `resolve_workflow`，按档位决定激活阶段、proposal/tasks、design/specs、审批（strict/legacy）、门禁证据（standard/strict 的 review+sync、legacy 保持原语义、simple 不要求）、反思（standard/strict 的 DESIGN/REVIEW）；非激活阶段返回 `ok:true` + `workflow.phase-inactive` 信息诊断；结果包含 `profile`；保持 legacy 行为与现有测试不变（仅补充断言）。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "lifecycle" -v`

- [x] 3.2 修改 `check_gate_evidence` 与门禁执行入口：`standard`/`strict` 强制报告 `tier >= normal`（`TIER_RANK` 比较，诊断 `gates.tier-below-profile`），不因 `check_phase(tier=...)` 传低值而放过；`run_gates`/`run_requirement_gates` 缺省 tier 取档位最低值；`simple` 不要求门禁证据；补测试覆盖 fast 报告被拒、normal/deep 报告通过、legacy 不变。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "gates" -v`

- [x] 3.3 更新 `engine/governance.py` 与 `engine/hooks.py`：`evaluate_requirement_governance` 与 `run_claude_pre_tool`/`run_claude_stop` 按覆盖该源码的活跃 change 的档位决定是否要求审批与需要的产物（simple：proposal+tasks；standard：沿用产物完整度检查但不要求审批；strict/legacy：要求审批）；扩展 `is_agent_protected_control_path` 保护 `openspec/changes/*/governance.json` 与 `.openspec.yaml` 不被 Agent 直接编辑；受保护控制面路径在所有档位继续阻断；补充 hooks/治理测试。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "agent_hooks or governance" -v`

## 4. 需求创建、归档与档位升级事务

- [x] 4.1 扩展 `engine/lifecycle/service.py`：`create_change`/`create_requirement` 接受可选 `profile`（`None`=legacy 不写 workflow）；显式 `profile` 时按档位选择 OpenSpec schema（`simple`→`harness-quick`，其余 `harness-engineering`）、拒绝 `simple` 多仓（`workflow.simple-multi-repo-unsupported`）、为单项目与多仓所有 change 写入/传播 `governance.json` 的 `workflow`（含初始 history）；`describe_change`/`_describe_requirement`/`requirement_overview`/`check_requirement_phase` 返回 `workflow`、`active_phases`、`reflections`、`next_action`；向外暴露反思状态与档位字段。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "lifecycle or requirement" -v`

- [x] 4.2 新增档位升级 plan/apply（`plan_workflow_upgrade` / `apply_workflow_upgrade` 及 API `lifecycle.requirement.workflow-plan|workflow-apply`）：仅允许 `simple→standard`、`standard→strict`；拒绝降级/同档/legacy/非 Desktop channel；plan 返回 `plan_id`、目标档位、新增要求摘要与待改文件；apply 通过 `kernel.plan_store`/操作锁/备份/失败回滚更新 `governance.json`（profile + history + receipt_id），`simple→standard` 同时把 `.openspec.yaml` schema 切为 `harness-engineering`；归档入口 `archive_change`/`archive_requirement` 按档位检查。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "workflow or archive" -v`

- [x] 4.3 更新 `api/server.py` 与 `mcp/tools.py`：`lifecycle.requirement.create` 对显式 `profile` 执行 Desktop channel 校验；`hek_requirement_create` 不新增 `profile` 参数并保持 legacy；新增只读 MCP 工具 `hek_workflow_profile`；生命周期/需求工具响应包含 `workflow`/`active_phases`/`reflections`/`next_action`；诊断 remedy 按档位给出下一步。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "mcp or api" -v`

## 5. Agent 指引与资源

- [x] 5.1 新增 `hek-core/assets/engineering/references/workflow-profiles.md`（三档表、schema、激活阶段、门禁最低 tier、反思文件格式/路径/digest 规则、审批边界、只读 MCP 查询方式、不得自行选档/改治理文件）；更新 `assets/engineering/SKILL.md` 路由与 `engine/onboarding/engineering_skill.py` 的 `SKILL_REQUIRED_FILES`、`manifest.yaml` 能力声明；更新 `assets/guides/agent-onboarding.md.tmpl`、`assets/templates/root/*.md.tmpl`、`mcp/server.py` 指令、`hooks.py` 阻断提示与 handoff 提示，说明查询有效档位与反思要求。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "engineering or agent_state or mcp" -v`

## 6. Desktop 创建选择、阶段 stepper、反思面板与升档

- [x] 6.1 扩展 `hek-desktop/src/hek_desktop/services/lifecycle_service.py` 与 `pages/lifecycle_controller.py`：`create_requirement(..., profile=...)` 透传档位；新增 `check_requirement_phase`、档位升级 plan/apply、`hek_workflow_profile` 读取封装；控制器按异步序号发起创建/检查/门禁/升档并刷新 overview/detail；保持 `workspace_id` 透传。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "lifecycle_service_forwards or lifecycle" -v`

- [x] 6.2 更新 `components/lifecycle/create_dialog.py`（新增档位单选与说明，默认 `standard`，simple 限制单项目并禁用多仓成员选择，信号携带 profile）与新增 `components/lifecycle/workflow_profile_selector.py`（若需复用）；补充中英文 i18n 键与 `retranslate()`。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "lifecycle" -v`

- [x] 6.3 新增 `components/lifecycle/stage_stepper.py`（参考 `OnboardingStepper`，按激活阶段显示通过/阻塞/当前与诊断提示）与 `components/lifecycle/reflection_panel.py`（显示设计/review 反思状态：缺失/无效/过期/通过及路径与说明）；改造 `components/lifecycle/detail_view.py` 使用 stepper 与档位徽标/请求面板，按档位显示/隐藏审批（仅 strict/legacy）与门禁/反思操作，保留 `validate`/`archive` 及现有意图信号；更新 `pages/requirement_detail_page.py` 组合与 `retranslate()`。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "requirement or lifecycle" -v`

- [x] 6.4 新增 `components/lifecycle/upgrade_profile_dialog.py`：展示当前/目标档位、新增要求、不可降级说明，发出 `confirm_requested`/`cancel_requested`；控制器调用 Core plan→confirm→apply，失败展示诊断且不改变当前显示，成功后刷新需求；仅在 simple/standard 显示升档入口。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "workflow or upgrade_profile or lifecycle" -v`

- [x] 6.5 新增 `components/lifecycle/agent_dock.py` 与 `agent_terminal_dialog.py`：需求详情页右侧 Agent 协作面板展示结构化反馈（用户消息、Agent 回复、活动记录、提问选项、审批请求、门禁结果、错误/运行状态）；`RequirementDetailController` 绑定 Desktop 需求终端会话（`kind="requirement"`）、启动 Agent CLI、轮询会话 `user.prompt` 以选项卡片回复、将校验/门禁结果写入反馈流并支持终端/停止控制。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "agent_dock or workflow_profile_create or upgrade_profile_dialog" -v`

- [x] 6.6 更新 `docs/desktop-v2-ui.md`（创建档位选择、stage stepper、反思面板、升档对话框与 Agent 协作面板分层与规则）并完成全量离屏回归。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -v`

## 7. 文档、回归与交付收尾

- [x] 7.1 检查新增 i18n 文案中英文齐全并核对文档与代码路径一致。验证：人工检查

- [x] 7.2 运行 Core 全量测试 `python -m unittest discover -s hek-core/tests -t hek-core -v` 与 Desktop 全量离屏测试 `cd hek-desktop && python -m unittest tests.test_gui_offscreen -v`，修复所有回归（特别是 legacy 行为、hooks、审批摘要、既有需求流程）。验证：两条命令全部通过

- [x] 7.3 运行 `openspec validate add-workflow-profiles --strict --no-interactive`，确认 change 与全部 delta specs 通过；按规则执行 `python scripts/bump_version.py --core`（Core 改动）与 `python scripts/bump_version.py --desktop`（Desktop 改动），检查版本一致性测试通过。验证：`openspec validate add-workflow-profiles --strict --no-interactive` 与 `python -m unittest discover -s hek-core/tests -t hek-core -k versioning -v`
