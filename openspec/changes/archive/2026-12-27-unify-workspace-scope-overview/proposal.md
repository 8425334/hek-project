## Why

桌面端此前把“工作区（Desktop 容器，含 1 或 N 个 Git 仓库）”与“工程（HEK harness 单元）”的差异用 `len(projects) == 1` 扩散到了信息架构：单仓工作区点击进入后自动跳过工作区页直达工程详情，无返回按钮、无工程列表；多仓工作区停在工程列表页。需求生命周期和待确认请求挂在工程详情页并按当前工程过滤，接入向导、绑定同步也在两处各自分支。结果是单仓与多仓的操作关系不一致，且工作区/工程元数据（路径、负责人、创建时间等）以整块信息卡占据主内容区。

## What Changes

- **BREAKING**：删除单仓工作区自动跳转工程详情的路由分支，删除 `PageKey.WORKSPACE_DETAIL` 与 `WorkspaceDetailPage`，统一为 `PageKey.WORKSPACE_OVERVIEW` / `WorkspaceOverviewPage`。
- 新增统一作用域模型 `WorkspaceScope` / `WorkspaceScopeService`：一次加载完成工程扫描、Core 工作区绑定同步与 primary 解析；单仓是 N=1 的 scope。
- 需求生命周期中心上移到工作区概览页，默认按整个工作区作用域过滤并透传 `workspace_id` 到 Core 统一需求服务；工程详情页成为纯工程视图。
- 待确认请求流程按工作区内全部工程根聚合轮询；事件监听 `ProjectEventWatcher` / `ProjectEventHub` 支持多根事件日志。
- 工作区信息与工程信息从主内容卡片收敛到页头 `info` 入口打开的只读详情弹窗（`DetailsDialog`），页面主体聚焦工程列表、需求生命周期与 HEK 状态/操作。
- 更新 i18n 中英文文案与 `docs/desktop-v2-ui.md` 的 workspace scope 规则，并重写/补充桌面离屏测试。

## Capabilities

### New Capabilities

- `workspace-scope`: 单仓与多仓工作区进入后统一的页面结构、需求生命周期作用域、待确认请求聚合与元数据详情入口。

### Modified Capabilities

无（`hek-core-p0-p1-implementation` 中既有能力行为不变；本变更只调整 Desktop 交互与作用域适配）。

## Impact

- 代码：`hek-desktop/src/hek_desktop/pages/workspace_overview_page.py`（新增）、`pages/project_detail_page.py`、`pages/lifecycle_controller.py`、`pages/request_flow.py`、`pages/workspace_list_page.py`、`navigation.py`、`windows/main_window.py`、`services/scope_service.py`（新增）、`services/lifecycle_service.py`、`services/workspace_binding_service.py`、`ui/project_events.py`、`components/details_dialog.py`（新增）、`i18n.py`；删除 `pages/workspace_detail_page.py`。
- 测试：`hek-desktop/tests/test_gui_offscreen.py`（100 tests）。
- 文档：`docs/desktop-v2-ui.md`、`README.md`。
- 用户可见变化：单仓与多仓工作区入口/返回/操作层级完全一致；工作区与工程元数据通过页头信息按钮查看。
