# 门禁管理功能（add-gates-management）

## Why

HEK v2 已经具备门禁目录、预设解析、`gates.plan/apply/run`、门禁报告与高风险 `gate_config` 审批基础（见 `docs/refactor-baseline.zh.md` §18、§19.1、§19.2、§20.3、§20.4），但 Desktop 端目前只有在需求生命周期中“运行 review 门禁”以及看板中的只读门禁摘要：

- 用户无法在 GUI 中开启/禁用门禁、调整 tier/hard_gate/参数，也无法完整新增/编辑/删除项目自定义门禁；
- `gates.status` 仅返回摘要，未返回有效门禁明细，Desktop 缺少可用的 overview 数据源；
- 手工修改 `.hek/project/gates.yaml` 绕过了 Plan → Confirm → Apply 与高风险审批流程，既不符合项目事实保护约束，也无法产生回执和备份；
- 门禁运行缺少实时进度、取消、逐门禁诊断和历史报告查看能力。

因此需要新增完整的「门禁管理」能力：设置窗口提供「通用门禁」入口管理内置门禁的全局默认策略，项目详情页提供「项目自定义门禁」入口管理项目级门禁配置与自定义门禁；配置修改保持 Desktop GUI only，并复用 Core 的事务化写入、审批、事件流与报告机制。

## What Changes

- **BREAKING**：无对外协议破坏性变更；MCP 工具面保持只读/运行（不新增配置写入），Core 既有 `gates.status/plan/apply/run` 调用方保持兼容。
- 新增 Core 全局通用门禁配置层：`<global HEK dir>/gates-config/gates.yaml`（不含 `custom_gates`），在 `resolve_effective` 中按「manifest/preset 默认 → 全局通用门禁 → 项目 gates.yaml 覆盖（含 custom_gates）」合并，生效结果标注来源；全局变更同样走 Plan → Confirm → Apply → Receipt 与高风险 `gate_config` 审批（Desktop GUI 确认 + 摘要绑定记录）。
- 新增只读门禁概览方法 `gates.overview`（Core service/API），返回全局与项目配置、有效门禁明细（含来源）、检测 stacks、缺失工具、诊断、高风险项、配置摘要与最近报告摘要；`gates.apply`/全局应用成功后发出刷新事件。
- 扩展 Desktop `DesktopRequestService` 与 `approval` 集成，支持对**拟议配置摘要**（`config_digest`）进行 `gate_config` 审批，支持全局与项目两个作用域。
- 完善内置门禁的开启/禁用覆盖与依赖校验（禁用依赖项时给出阻塞诊断；禁用默认硬门禁/放宽 hard_gate/放宽阈值维持高风险审批）。
- Desktop 新增：
  - 设置窗口导航第 3 项「通用门禁」：内置门禁（通用/前端/后端分组）全局默认配置的查看、搜索、筛选、启用/禁用、tier、hard_gate、参数编辑、恢复默认、差异预览、应用与高风险审批；
  - Project Detail 门禁入口与「项目自定义门禁」管理对话框：项目级门禁覆盖、自定义门禁完整增删改（含启用/禁用开关）、有效门禁总览、差异预览、应用与高风险审批；
  - 运行与报告：stage/tier/change_id 选择、实时进度、取消、逐门禁结果/诊断/修复建议、最近报告与证据路径查看。
- 新增 `gates.*` 中英文文案、README 说明与完整 Core/Desktop 测试。

## Capabilities

### New Capabilities

- `gates-management`：设置「通用门禁」与项目详情「项目自定义门禁」两个 GUI 入口的配置管理、启停、完整增删改、事务化保存、高风险审批以及门禁运行/进度/取消/报告历史行为。

### Modified Capabilities

- `gates-engine`：新增全局通用门禁配置层与合并优先级、门禁启用/禁用覆盖与依赖校验、`gates.overview` 明细与事件、拟议配置摘要审批；既有目录/预设/执行/报告契约保持兼容。

## Impact

- **受影响模块**：
  - Core：`hek-core/src/hek_core/config.py`、`engine/gates/{config,catalog,service,runner}.py`、`engine/approval/center.py`、`engine/events.py`、`api/server.py`、`mcp/tools.py`（仅文档/只读兼容检查）、`engine/onboarding/service.py`、`engine/repair/{service,uninstall}.py`、`engine/migration/service.py`、`engine/lifecycle/*`、`engine/federation/board.py`；
  - Desktop：`services/gates_service.py`（新增）、`services/desktop_request_service.py`、`components/settings/*`、`components/gates/*`（新增）、`components/window_title_bar.py`（入口按钮如涉及）、`pages/gates_controller.py`（新增）、`pages/project_detail_page.py`、`windows/settings_window.py`、`windows/main_window.py`、`i18n.py`、`ui/style.py`、`ui/project_events.py`、`async_task.py`；
  - 测试：`hek-core/tests/unit/test_gates.py`、`test_api.py`、`test_mcp.py`、`test_lifecycle_service.py`、`test_onboarding.py`、`test_versioning.py`；`hek-desktop/tests/test_gui_offscreen.py`。
- **数据与事实保护**：`.hek/project/gates.yaml` 仍为项目事实文件且属于 governance 受保护控制路径（`engine/governance.py`），只能由 Core 计划写入，不可被 Agent 直接修改；全局配置位于用户级全局目录，不写入任何项目仓库。初始化/升级/修复/卸载/迁移仍保留或按既定事实规则处理 `gates.yaml`。
- **用户影响**：Desktop 用户可在设置与项目详情中管理门禁；Agent 仍只能通过 MCP 只读查询与运行门禁，不能修改配置。
- **依赖与兼容**：无新增第三方运行时依赖；保持 Python 3.11+ / PySide6 约束；所有改动需按仓库规则递增 `2.0.X` 版本。
