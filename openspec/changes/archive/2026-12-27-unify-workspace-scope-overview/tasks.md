## 1. 统一作用域与页面重构

- [x] 1.1 新增 `WorkspaceScope` / `WorkspaceScopeService`，一次加载完成项目扫描、绑定同步与 primary 解析；验证：`test_single_and_multi_workspace_use_same_overview_model` 通过。
- [x] 1.2 新增 `WorkspaceOverviewPage`（`PageKey.WORKSPACE_OVERVIEW`），删除 `WorkspaceDetailPage`/`PageKey.WORKSPACE_DETAIL` 与单仓自动跳转；验证：桌面全量离屏测试通过。
- [x] 1.3 重写 `ProjectDetailPage` 为纯工程视图（无生命周期/请求流程、返回按钮常显），`OnboardingWizard` 统一接收 scope 全部工程；验证：`test_single_and_multi_workspace_use_same_overview_model` 通过。
- [x] 1.4 `LifecycleController` 改为 `scope_provider`，默认工作区作用域过滤，生命周期服务透传 `workspace_id`；验证：`test_lifecycle_service_forwards_workspace_id_to_core`、`test_workspace_overview_lifecycle_covers_all_projects` 通过。
- [x] 1.5 `PendingRequestFlow` 与 `ProjectEventWatcher` 支持多工程根聚合；验证：`test_project_detail_confirms_approval_request`、`test_workspace_overview_uses_single_page_event_hub` 通过。
- [x] 1.6 新增 `DetailsDialog`，工作区/工程元数据收敛到页头 `info` 入口，更新 i18n 与 `docs/desktop-v2-ui.md`；验证：`test_workspace_and_project_info_live_behind_info_entries` 与全量桌面测试通过。
