## 1. Core 全局通用门禁配置层与合并

- [x] 1.1 新增全局通用门禁配置读写与校验：在 `hek-core/src/hek_core/engine/gates/config.py`（或同包新模块）实现 `<global HEK dir>/gates-config/gates.yaml` 的加载、默认值、`validate_global_config`（复用 `validate_config`，拒绝非空 `custom_gates`）、配置摘要；保持无全局文件时解析结果与现状一致。验收：全局文件存在时返回配置，不存在时返回兼容空层，`custom_gates` 被拒绝；验证：`cd hek-core && python -m unittest tests.unit.test_gates -v`。
- [x] 1.2 实现 `resolve_effective` 全局层合并与来源元数据：按「manifest/preset 默认 < 全局通用门禁 < 项目 `gates.yaml` 覆盖」合并 `preset/auto_detect/domains/gates`，字段级合并 `params`；有效门禁记录 `source`/覆盖来源；`custom_gates` 仅项目生效；确保 `effective_config_digest` 随合并结果变化且无全局层时摘要不变。验收：新增单测覆盖全局生效、项目覆盖优先、依赖校验、无全局层兼容；验证：`cd hek-core && python -m unittest tests.unit.test_gates -v`。
- [x] 1.3 实现全局通用门禁事务化 plan/apply：复用 kernel `Plan`/`save_plan`/`apply_stored_plan`（事务根为全局 gates config root），支持高风险阻塞、`config_digest`、备份/回执/回滚路径；新增全局高风险审批记录写入/验证辅助（仅 `desktop-gui` channel，绑定拟议配置 digest）。验收：普通全局变更可 plan/apply 并生成备份/回执，高风险无审批 blocked、GUI 审批后可 apply、失败可回滚；验证：`cd hek-core && python -m unittest tests.unit.test_gates -v`。
- [x] 1.4 实现项目/全局高风险审批的拟议摘要支持：扩展 `engine/approval/center.py` 与 Desktop `services/desktop_request_service.py` 的 preview/approve 显式 `subject_id`/`digest` 传递（项目 `gate_config` 使用拟议项目配置 digest；全局使用全局 digest），保持现有 scopes/design/coordinator 行为兼容。验收：审批预览显示拟议 digest、非 `desktop-gui` 拒绝、draft 变化后旧审批失效；验证：`cd hek-core && python -m unittest tests.unit.test_gates tests.unit.test_api tests.unit.test_approval -v`。

## 2. Core Overview、报告历史、事件与 API/兼容性

- [x] 2.1 新增只读 `gates_overview(root)` 与 API `gates.overview`：返回 `project_config`、`global_config`、`effective` 明细（含 source）、`detected`、`active_domains`、`missing_tools`、`diagnostics`、`high_risk`、`blocked`、`config_digest`、`global_config_digest`、`latest_reports`；不写盘、不改变 `gates.status` 现有返回契约。验收：overview 与 plan/run 使用同一解析结果，未初始化/配置损坏路径返回诊断；验证：`cd hek-core && python -m unittest tests.unit.test_api tests.unit.test_gates -v`。
- [x] 2.2 新增报告历史/读取 helper 与 API：列出最近 review/sync 报告（`.hek/state/gates/reports`、`latest-*.json`）与 change evidence 报告（`openspec/changes/*/evidence/gates-*.json`），读取时做项目根路径包含校验与 `gate-report.v1` 校验；API 新增 `gates.reports`/`gates.report.read`（如采用该接口形态）。验收：越界路径被拒绝，损坏/非 v1 报告被拒绝，正常报告可读取；验证：`cd hek-core && python -m unittest tests.unit.test_gates tests.unit.test_api -v`。
- [x] 2.3 项目 gates apply 成功后发出 `gates.updated` 事件（`engine/events.py`），并确保 `onboarding` 创建/保留 `gates.yaml`、`governance` 受保护路径、`repair`/`upgrade`/`migration` 逻辑不回归；新增 API `gates.global.get/plan/apply`（plan/apply 受 desktop channel 约束）或等价 Desktop 调用入口；MCP 工具面保持不变（无配置写入工具）。验收：apply 后项目事件日志出现 `gates.updated`；MCP 工具列表仍仅含 `hek_gates_catalog/status/explain/run`；既有 onboarding/upgrade/API 测试通过；验证：`cd hek-core && python -m unittest tests.unit.test_events tests.unit.test_mcp tests.unit.test_onboarding tests.unit.test_upgrade tests.unit.test_api -v`。

## 3. Desktop GatesService 与异步运行基础

- [x] 3.1 新增 `hek-desktop/src/hek_desktop/services/gates_service.py`（Qt-free）：封装 `overview`、`catalog`、`explain`、`plan`、`apply`、`run(on_progress, cancel_check)`、`reports`、`read_report`、`global_get/plan/apply`、`approve_project_gate_config`、`approve_global_gate_config`；提供可注入 core fake 的构造方式与错误包装。验收：服务单测使用 fake core 覆盖成功/阻塞/异常；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates_service -v`。
- [x] 3.2 扩展异步任务支持可选进度信号与取消：在 `hek-desktop/src/hek_desktop/async_task.py` 增加向后兼容的 `progress` 信号（或 `ProgressTaskSignals`），控制器用 `threading.Event` 传递 `cancel_check`，按单调 token 丢弃过期响应；不引入轮询定时器。验收：进度回调经 queued signal 到达 UI 线程，取消后结果为 cancelled 且旧 token 响应被忽略；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_async -v`。
- [x] 3.3 新增门禁共享 UI 组件基础：`components/gates/` 下创建门禁表格/搜索筛选（含 source/状态展示）、参数编辑对话框（按 manifest 参数类型 min/max/default 校验与恢复默认）、差异/诊断/高风险预览组件、自定义门禁编辑对话框（`custom.*` 校验与字段编辑）；组件仅发 intent signals，不调用服务/不导航。验收：组件离屏测试覆盖筛选、参数校验、恢复默认、custom id 校验、禁用/启用开关；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates -v`。

## 4. Settings「通用门禁」完整配置与审批

- [x] 4.1 设置导航新增第 3 项「通用门禁」：扩展 `components/settings/nav.py` 的 `SECTION_KEYS` 之一（新增 `settings.section_gates` i18n）、`windows/settings_window.py` 接入 `GatesSettingsSection` 与 `GatesGlobalController`；保留现有全局/工作区页与语言/主题/agent 语言逻辑。验收：设置窗口显示 3 个导航项并可切换，`SettingsWindow` 现有测试不回归；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k "test_i18n_default_english_and_switchable_in_settings or test_theme" -v`。
- [x] 4.2 实现设置「通用门禁」视图与控制器：加载 `GatesService.global_get/overview`、内置门禁目录分组（通用/前端/后端）与筛选/搜索、说明查看、全局默认 preset/auto_detect、启停开关、tier/hard_gate/参数编辑、恢复默认、草稿 dirty 状态与差异预览；选择应用后调用 `global_plan → global_apply`。验收：加载/空态/错误/预览/应用/无变更状态完整，UI 不直接写配置文件；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates_settings -v`。
- [x] 4.3 实现全局高风险审批与错误处理：当 `global_plan` 返回 `gates.approval-required` 时展示高风险原因与受影响门禁，提供 GUI 确认/审批入口（`desktop-gui`、拟议全局 digest、本地审批人），审批成功后自动重规划并可应用；审批拒绝/取消/失败保持阻塞并显示原因；配置摘要变化令旧审批不满足。验收：fake core 覆盖普通应用、高风险审批通过/拒绝、过期计划冲突、错误回滚提示；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates_settings -v`。

## 5. Project Detail「项目自定义门禁」完整增删改、启停与审批

- [x] 5.1 Project Detail 入口与 `GatesManagerDialog`/`GatesController`：在 `pages/project_detail_page.py` 添加门禁图标按钮（仅 initialized 项目可见）、注入 `GatesService`、打开对话框、`on_leave` 关闭清理、订阅 `ProjectEventHub` 的 `gates.updated`/`project.updated` 刷新；实现 dialog 的加载/overview/有效门禁列表（含来源与项目覆盖区）。验收：未初始化项目不显示入口；初始化后可打开并展示合并后的有效门禁；事件到达后 overview 自动刷新且无新增 watcher；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates_project -v`。
- [x] 5.2 实现自定义门禁完整增删改与启停：新增/编辑/删除/启用禁用 `custom_gates`（id、title、command、pattern、stages、tier、hard_gate、path_scope、params），字段级校验（`custom.*` 唯一、参数类型、空命令/非法 pattern 等），预览差异并走 `plan → confirm → apply`；失败回显诊断且不落盘/可回滚。验收：CRUD 与启停状态在 overview 与下次运行中生效；非法输入被拦截；删除/修改经确认；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates_project -v`。
- [x] 5.3 实现项目级内置门禁覆盖与高风险审批：在项目门禁对话框中支持项目级 enabled/tier/hard_gate/params 覆盖（仅可配置门禁），与全局层来源区分；`gates.approval-required` 时复用 `RequestDialog` 展示拟议项目 digest/审批人选择，调用 `DesktopRequestService` 以 `desktop-gui` 审批后自动重规划并应用；审批取消/拒绝/摘要变化处理完整。验收：普通项目配置可应用、高风险禁用硬门禁必须先审批、审批记录绑定拟议 digest、过期 plan 冲突显示错误；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates_project -v`。

## 6. 门禁运行、进度、取消与报告历史

- [x] 6.1 实现项目门禁运行控制与实时进度：运行区选择 stage（review/sync）、tier（fast/normal/deep）与可选 change_id；通过 `GatesService.run` 在 worker 线程执行，显示运行中状态、当前门禁/步骤进度、禁用重复运行与对话框关闭/切换时的清理；支持取消按钮（`threading.Event` → `cancel_check`）。验收：进度按事件顺序更新、取消后显示 cancelled 且不标记 passed、并发/过期 token 被丢弃；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates_run -v`。
- [x] 6.2 实现运行结果与报告历史视图：展示汇总状态/退出码/耗时/通过失败跳过数量、逐门禁结果与诊断/修复建议（本地化）、失败硬门禁高亮与报告路径；列出并查看最近 review/sync 报告与 change evidence 报告（含时间戳、摘要、路径，非法路径被拒绝）。验收：hard gate 失败显示 `blocked`/退出码 2 与诊断，报告读取/历史切换正常，空历史显示空态；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k test_gates_run -v`。

## 7. 本地化、文档、版本与全量验证

- [x] 7.1 补齐 i18n 中英文文案与主题样式：新增 `settings.section_gates`、`gates.*`（设置/项目/门禁目录/参数编辑/自定义门禁/差异/审批/运行/报告/错误/空态）全部键，中英文键集合一致；门禁表格/对话框/按钮遵循 M3 明暗主题与 tooltip/accessibleName；语言切换保留草稿并 retranslate。验收：i18n parity 无缺键、离屏切换中英文/主题测试通过；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -k "test_i18n or test_theme or test_gates" -v`。
- [x] 7.2 更新 `README.md` 记录两个入口、启停/自定义门禁 CRUD、全局/项目配置合并、高风险审批与运行报告能力；确认 Desktop 分层测试（pages 仅 Page 子类）、无硬编码文案、无轮询定时器。验收：README 与实际行为一致，分层/边界测试通过；验证：`python -m unittest discover -s hek-desktop/tests -t hek-desktop -v`。
- [x] 7.3 全量定向验证与版本 bump：运行 Core 相关套件、Desktop 全量离线测试，执行 `python scripts/bump_version.py` 并验证 `tests.unit.test_versioning`；确认无旧 gate API/MCP 破坏、无全局/项目文件直写路径。验收：全部命令通过、版本四处一致；验证：`cd hek-core && python -m unittest tests.unit.test_gates tests.unit.test_api tests.unit.test_mcp tests.unit.test_events tests.unit.test_approval tests.unit.test_onboarding tests.unit.test_upgrade tests.unit.test_lifecycle_service tests.unit.test_versioning -v && cd .. && python -m unittest discover -s hek-desktop/tests -t hek-desktop -v`。
