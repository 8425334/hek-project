## 1. Core 草案契约、只读校验与创建通道边界

- [x] 1.1 新增 `hek-core/src/hek_core/contracts/schemas/requirement-draft.v1.json`（`schema_version`/`kind`/`change_id`/`description`/`summary` 必填，可选 `goal`/`profile`/`workspace_id`/`member_paths`，`additionalProperties: false`）并在 `contracts/diagnostics.yaml` 增加 `requirement.draft-invalid`、`requirement.draft-conflict`、`requirement.create-forbidden`；更新 `hek-core/tests/unit/test_contracts.py` 必需 schema 列表与诊断目录覆盖测试。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "contracts" -v` 通过。

- [x] 1.2 新增 `hek-core/src/hek_core/engine/lifecycle/draft.py` 的 `validate_requirement_draft(project_root, draft, *, workspace_id=None)`：复用 `validate_change_id`、profile 规则、`resolve_workspace_context`/`load_identity`/`membership_for`、adapter 就绪与 `spec.exists` 冲突检查，执行 Python 侧长度/路径边界校验，返回规范化字段、effective schema、member change 预览与诊断；纯只读不写任何文件、事件或请求。扩展 `engine/lifecycle/service.py` 的 `create_requirement` 接受并透传 `goal` 到 `create_change`（单仓与多仓 coordinator）。补充 `test_requirement.py`/`test_workflow_profiles.py` 覆盖合法单仓/多仓、`simple` 多仓、无效 id/profile/字段长度、成员缺失/非成员/重复、目录冲突、未初始化/OpenSpec 不可用，并断言调用前后项目树无新增文件。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "requirement or lifecycle" -v`。

- [x] 1.3 更新 `api/server.py`：新增只读 `lifecycle.requirement.draft` 方法（`path` + 草案字段 + 可选 `workspace_id`，走 envelope）；`lifecycle.requirement.create` 无条件调用 `_require_desktop`（含无 `profile` 的 legacy 调用）并接受可选 `goal` 透传；`mcp/tools.py` 移除 `hek_requirement_create` 注册，更新 `mcp/server.py` `INSTRUCTIONS` 与相关工具描述；同步 `test_api.py`/`test_requirement.py`/`test_workflow_profiles.py`（断言无 channel 返回 -32001、Desktop channel 创建成功、MCP 工具面不含 `hek_requirement_create`）。验证：`python -m unittest hek-core/tests/unit/test_api.py hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_workflow_profiles.py -v`。

## 2. Core 会话绑定草案队列与 MCP 提案工具

- [x] 2.1 扩展 `hek-core/src/hek_core/engine/desktop_requests.py`：`OPERATIONS` 增加 `requirement.draft`；新增 `_validate_requirement_draft`（白名单字段、`requirement-draft.v1` 校验、长度/路径基础检查）；`create_request` 对该操作校验 `validate_desktop_session`、同会话 pending 去重（`desktop.draft-busy`）、记录 `session_id`；`decide_request` 支持 `approved`/`rejected`/`failed` 并校验 approved 结果字段；`end_desktop_session` 取消该会话 pending 的 `requirement.draft`；保持 `desktop_request` created/decided 事件与全局目录隔离。补充 `hek-core/tests/unit/test_desktop_requests.py` 表驱动参数校验、会话缺失/token 错误、去重、状态流转、结果校验、会话结束清理、事件断言与“不写项目仓库”断言。验证：`python -m unittest hek-core/tests/unit/test_desktop_requests.py -v`。

- [x] 2.2 在 `hek-core/src/hek_core/mcp/tools.py` 注册 `hek_requirement_propose`：参数含 `path` 与草案字段；handler 先通过 `lifecycle.requirement.draft`/`validate_requirement_draft` 校验，失败返回 blocked 诊断且不入队；通过后读取 `HEK_DESKTOP_SESSION_ID/TOKEN` 调用 `desktop_requests.create_request(operation="requirement.draft", ...)`，返回 `request_id`、`status: pending` 与确认指引；在核 `test_mcp.py` 工具清单/schema 测试加入新工具并确认旧创建工具不存在、手动 CLI 返回 `desktop.channel-unavailable`。验证：`python -m unittest hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_desktop_requests.py -v`。

## 3. Desktop 共享 Agent 会话、可参数化 Dock 与服务

- [x] 3.1 抽取 `hek-desktop/src/hek_desktop/pages/agent_session_controller.py`：承接 `RequirementDetailController` 中的 Agent 选择、终端对话框、一次性 CLI 启动、流式事件/输出、`user.prompt` 轮询与内联问题、终端提示解析、停止/清理逻辑；支持注入 prompt builder、会话 kind、初始上下文、快捷提示、对话历史与发送忙保护；保持需求详情提示语义与现有行为，`RequirementDetailController` 改为组合使用该控制器。回归验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "agent_dock" -v` 与 `-k "requirement_detail" -v`。

- [x] 3.2 扩展 `hek-desktop/src/hek_desktop/components/lifecycle/agent_dock.py`：支持讨论模式/文案与快捷提示配置（标题、空态、footer、quick prompts key、context 标签），保留默认需求模式行为且避免 `set_context` 误清讨论上下文；补充 `i18n.py` 讨论相关中英文 key（草案提案卡、form 标签、快捷提示、页面标题/提示/错误、handoff 文本）。验证：离屏 Dock 单测与 i18n parity 测试（`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "agent_dock or i18n" -v`）。

- [x] 3.3 扩展 Desktop 服务：`services/lifecycle_service.py` 增加 `validate_requirement_draft` 包装与 `create_requirement(..., goal=...)`；`services/desktop_request_service.py` 增加 `list_requirement_drafts(root, session_id=..., status=...)`（过滤 `requirement.draft`）与决策调用封装（复用 `decide` 支持 `approved/rejected/failed` 与结果）；新增 Qt-free `services/requirement_draft_store.py`（按 workspace key 存 `~/.hek-desktop/v2/requirement-drafts/<key>.json`，0600、原子写、有界事件、`load/save/clear`，可注入 base dir）。补充对应离屏/服务单测。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "lifecycle_service or desktop_request or requirement_draft_store" -v`。

## 4. Desktop 创建前澄清页、确认创建与 handoff

- [x] 4.1 新增 `hek-desktop/src/hek_desktop/pages/requirement_create_page.py` 与 `pages/requirement_create_controller.py`：注册 `PageKey.REQUIREMENT_CREATE`（`navigation.py`、`windows/main_window.py` 注入 `lifecycle_service`、`desktop_request_service`、`scope_service`、`terminal_session_factory`、草稿 store）；`on_enter(workspace_id=...)` 异步加载 scope 与成员仓，恢复本地草稿；页面组合 `PageHeader`、可编辑草案表单（`change_id`、多行描述、`goal`、`WorkflowProfileSelector`、成员多选、摘要）、提案卡/诊断、参数化 `AgentDock` 与 `AgentTerminalDialog`；`WorkspaceOverviewPage`/`LifecycleView` 的 `create_requested` 改为导航到创建页并更新对应测试与 page-class/import 测试列表。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "requirement_create or page" -v`。

- [x] 4.2 实现讨论与提案消费：`RequirementCreateController` 在进入页面时启动/复用稳定 `kind="requirement-draft"` 会话，发送消息时保存事件、组合有界历史+只读/禁止创建约束+草案提交指引（含语言指令）交给共享控制器；轮询/事件消费会话 pending `requirement.draft` 与 `user.prompt`；提案到达时若表单未编辑则填充、已编辑则显示“采用建议”由用户触发，绝不自动创建或静默覆盖；支持 Agent CLI 缺失降级为纯表单创建。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "requirement_discuss or requirement_create" -v`。

- [x] 4.3 实现确认创建与结果处理：点击创建时以当前表单值调用 `validate_requirement_draft` 展示预览/诊断，通过后调用 `create_requirement(..., goal=..., profile=用户选择)`；成功时 `decide_request(approved, result)`、清除本地草稿、结束会话与会话清理、导航 `PageKey.REQUIREMENT_DETAIL` 携带 `handoff_summary`；失败保持请求 pending 与本地草稿并显示 `localize_diagnostic` 错误可重试；拒绝/丢弃调用 `decide_request(rejected)`、清草稿、结束会话、返回概览且仓库无变化；页面离开/切换工作区停止会话并丢弃过期异步结果。`RequirementDetailPage`/`RequirementDetailController` 支持 handoff 摘要：初始活动摘要卡 + `set_draft` 预填继续 prompt（不自动运行）。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "requirement_create or requirement_detail or handoff" -v`。

- [x] 4.4 退役 `components/lifecycle/create_dialog.py` 主入口（移除控制器引用与相关旧测试或迁移到创建页测试），确认直接填写路径由页内表单覆盖；更新 `docs/desktop-v2-ui.md` 新建需求/创建前讨论/本地草稿/共享 Agent 会话章节、`README.md` 需求创建流程说明。验证：离屏全量测试中相关创建用例通过，人工核对文档路径与组件名一致。

## 5. Agent 指引、治理提示与文档同步

- [x] 5.1 新增 `hek-core/assets/engineering/references/requirement-draft.md` 并更新 `assets/engineering/SKILL.md`（创建前只读澄清、`hek_requirement_propose` 提案、禁止自行创建/写 OpenSpec change、确认后由 Desktop 创建）、`assets/engineering/manifest.yaml`、`engine/onboarding/engineering_skill.py` 的 `SKILL_REQUIRED_FILES`；更新 `assets/guides/agent-onboarding.md.tmpl` 与 `assets/templates/root/{claude,agents,gemini}.md.tmpl` 增加“需求创建由 Desktop 用户确认，Agent 只提交需求草案”。补充/更新 `test_mcp.py`、`test_agent_state.py`、`test_engineering_skill` 相关断言。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "mcp or agent_state or engineering_skill" -v`。

- [x] 5.2 更新 `engine/governance.py` 的 remedy 文案与 `engine/hooks.py` 阻断提示，说明创建需求应走 Desktop 创建前澄清/草案确认流程而非 Agent 自行 `openspec new change`；更新 `docs/refactor-baseline.zh.md` 相关生命周期/创建流程章节与 MCP 工具列表。验证：`python -m unittest discover -s hek-core/tests -t hek-core -k "governance or hooks or agent_hooks" -v`，人工核对文档与代码一致。

## 6. 回归、OpenSpec 校验与版本

- [x] 6.1 运行 Core 全量测试 `python -m unittest discover -s hek-core/tests -t hek-core -v`，修复所有回归（特别是 legacy 创建、API/MCP、hooks、governance）。验证：全部通过。

- [x] 6.2 运行 Desktop 全量离屏测试 `cd hek-desktop && python -m unittest tests.test_gui_offscreen -v`，修复所有回归（特别是需求详情 AgentDock、i18n、页面路由测试）。验证：全部通过。

- [x] 6.3 运行 `openspec validate add-requirement-draft --strict --no-interactive` 通过；按规则分别 bump 受影响包版本（Core 改动用 `python scripts/bump_version.py --core`，Desktop 改动用 `python scripts/bump_version.py --desktop`），并同步任务勾选。验证：校验通过、`python scripts/bump_version.py --show` 显示 Core/Desktop 一致且 floor 正确。
