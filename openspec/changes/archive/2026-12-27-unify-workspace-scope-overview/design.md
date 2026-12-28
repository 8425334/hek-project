# Design

## Design Summary

引入统一作用域模型 `WorkspaceScope`（`hek-desktop/src/hek_desktop/services/scope_service.py`），把工作区始终当作 scope 处理：单仓即 `projects` 长度为 1 的 scope。桌面路由统一为 `工作区列表 → 工作区概览 → 工程详情`，需求生命周期中心与待确认请求流程挂在工作区概览，工程详情只保留工程级信息与 HEK 操作；工作区/工程元数据收进页头信息入口打开的 `DetailsDialog`。

## Scope and Constraints

- In scope: 桌面端页面/控制器/服务/事件与文档、测试。
- Out of scope: Core 需求服务语义与多仓治理协议变更（仅透传 `workspace_id`）；Desktop 审批中心/看板等未实现能力。
- Constraints: 页面文件只定义 `Page` 子类；组件通过 intent signal 暴露交互；异步使用 `submit` + 单调序号；不硬编码文案，中英文 `retranslate()`。
- Assumptions: 无需兼容旧导航参数（`auto_forward`、`from_workspace_detail` 已删除）；`workspace_overview_page.py` 取代 `workspace_detail_page.py`。

## Current State

- 旧：`workspace_detail_page.py` 在 `len(projects) == 1` 时自动转发到 `PROJECT_DETAIL`；`project_detail_page.py` 内嵌 `LifecycleController` 与 `PendingRequestFlow`；绑定同步分别发生在两个页面。
- 证据：旧测试 `test_single_project_workspace_opens_project_directly`、`test_single_repo_root_workspace_opens_project_directly`、`test_project_lifecycle_*`。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    Pages[WorkspaceOverviewPage / ProjectDetailPage] --> Scope[WorkspaceScopeService]
    Scope --> Bind[WorkspaceBindingService]
    Scope --> Proj[project_service.scan_projects]
    Pages --> LC[LifecycleController]
    LC --> LS[LifecycleService]
    LS --> Core[hek_core lifecycle.service]
    Pages --> RF[PendingRequestFlow]
    RF --> DRS[DesktopRequestService]
    Pages --> Hub[ProjectEventHub / ProjectEventWatcher]
```

## Responsibilities

| Component | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `WorkspaceScopeService` | 解析 workspace/projects/primary/core_workspace_id，唯一执行绑定同步 | workspace_service、binding_service、project_service | 页面状态、Qt 控件 | add |
| `WorkspaceOverviewPage` | 工作区概览：工程列表、生命周期中心、待确认请求、信息入口 | scope_service、lifecycle_service、desktop_request_service | 工程级安装操作 | add |
| `ProjectDetailPage` | 工程信息/HEK 状态/接入升级卸载、详情入口 | scope_service、onboarding/upgrade/uninstall service | 工作区级需求、待确认请求 | modify |
| `LifecycleController` | 按 scope primary + workspace_id 驱动需求生命周期 | lifecycle_service | 路由导航 | modify |
| `PendingRequestFlow` | 聚合工作区所有工程根的待确认请求 | desktop_request_service | 审批策略决策 | modify |
| `ProjectEventWatcher` | 多根事件日志监听 | hek_core events | 业务刷新策略 | modify |
| `DetailsDialog` | 只读元数据详情弹窗 | i18n、ui/style | 数据加载 | add |

## Runtime Flows

```mermaid
sequenceDiagram
    participant User as 用户
    participant List as WorkspaceListPage
    participant Overview as WorkspaceOverviewPage
    participant Scope as WorkspaceScopeService
    participant LC as LifecycleController
    User->>List: 点击进入工作区
    List->>Overview: go(WORKSPACE_OVERVIEW, workspace_id)
    Overview->>Scope: load(workspace_id)
    Scope-->>Overview: WorkspaceScope(projects, primary, core_workspace_id)
    Overview->>LC: start(scope)
    LC->>LC: requirement_overview(primary, workspace_id)
    User->>Overview: 点击工程行
    Overview->>Overview: go(PROJECT_DETAIL, workspace_id, project_path)
```

## Interfaces and Data

- `WorkspaceScope`: `workspace`, `projects: tuple[Project,...]`, `primary: Project|None`, `core_workspace_id: str|None`, `binding`; 派生 `is_single`、`project_paths`、`member_projects`、`lifecycle_root`。
- `LifecycleService` 方法新增可选 `workspace_id` 并透传 Core。
- `PendingRequestFlow` root_provider 支持 `str | list[str] | None`；`ProjectEventWatcher` 同理。
- 校验与错误：`WorkspaceNotFound`/`_ProjectNotFound` 行为保持；详情弹窗值缺失显示 `-`。
- 兼容性：BREAKING，无旧导航分支需兼容。

## Quality and Operations

- Security: 详情弹窗只读，值标签可选中复制；无新增写路径。
- Reliability: 页面加载使用 `request_seq` 丢弃过期响应；弹窗随 `_clear`/切换工作区关闭。
- Observability: 复用既有事件流（`lifecycle.updated`、`desktop_request`、`project.updated`、`onboarding.applied`）。
- Performance: scope 加载一次扫描；事件监听 offset 递增读取。
- UX: 加载/空/错误三态保留；单仓/多仓区块一致；中英文 i18n 全程 `retranslate()`。

## Delivery and Rollback

- Implementation order: ScopeService → 页面/控制器迁移 → 事件与请求聚合 → 测试与文档 → 信息展示入口化。
- Migration: 无数据迁移；删除 `PageKey.WORKSPACE_DETAIL` 与 `workspace_detail_page.py`。
- Rollback: 代码回滚到旧页面实现与路由键即可，无持久状态变更。
- Stop conditions: 桌面测试失败或单/多仓结构不一致。

## Decisions and Alternatives

### D1: Workspace-first unified scope page

- Choice: 所有工作区进入同一个 `WorkspaceOverviewPage`，工程详情统一由工程行进入。
- Reason: 消除 `len(projects)==1` 对导航/入口/生命周期的扩散；单仓=多仓 N=1。
- Alternatives: 保留单仓直达工程页并在工程页模拟工作区操作（入口重复、状态难以一致）。
- Consequences: 单仓用户多一次工程行点击，但操作层级与多仓一致；工程详情职责更清晰。
- Owner: hek-desktop pages.

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| 单仓/多仓入口与结构一致 | integration | `python -m unittest tests.test_gui_offscreen.V2DesktopTests.test_single_and_multi_workspace_use_same_overview_model` (cwd `hek-desktop`) | OK |
| 生命周期作用域与 workspace_id 透传 | unit | `test_lifecycle_service_forwards_workspace_id_to_core`、`test_workspace_overview_lifecycle_covers_all_projects` | OK |
| 请求聚合与事件 hub | integration | `test_project_detail_confirms_approval_request`、`test_workspace_overview_uses_single_page_event_hub` | OK |
| 信息入口与 i18n | integration | `test_workspace_and_project_info_live_behind_info_entries` | OK |
| 全量桌面回归 | integration | `python -m unittest tests.test_gui_offscreen` | 100 tests OK |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 旧测试/文档引用已删除的自动跳转行为 | 回归基线混淆 | 已重写相关测试并更新 docs/desktop-v2-ui.md；README 待同步 | no |

## Developer Confirmation

- [ ] C1 Confirm the recommended architecture and component boundaries in D1.
- [ ] C2 Confirm interface, data, compatibility, and migration choices.
- [ ] C3 Confirm delivery, rollback, verification, and accepted residual risks.
- [ ] C4 Resolve every item marked as blocking in Risks and Open Questions.
