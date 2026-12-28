## ADDED Requirements

### Requirement: Workspace Settings Entry and Scope Reload
工作区概览页 SHALL 在标题栏提供可写的工作区设置入口，并与只读信息入口职责分离；工作区设置中的任何写操作完成后，概览页 MUST 重新加载 scope、项目列表、需求生命周期上下文与绑定状态。

#### Scenario: Settings entry separated from info entry
- **WHEN** 用户在工作区概览页标题栏分别点击信息入口与设置入口
- **THEN** 信息入口继续打开只读 `DetailsDialog` 展示工作区元数据，设置入口打开可写的 `WorkspaceSettingsDialog`，两者互不替代

#### Scenario: Overview reloads after settings write
- **WHEN** 用户在工作区设置中保存基本信息、成员变更、路径重定位或工作区偏好
- **THEN** 概览页重新加载 `WorkspaceScope`，更新标题中的工作区名称、项目列表、主仓库映射与需求生命周期上下文，并刷新绑定同步状态

#### Scenario: Overview remains single-repo and multi-repo consistent
- **WHEN** 单仓工作区或多仓工作区通过设置修改成员或路径
- **THEN** 概览页仍按统一 scope 模型渲染，不因项目数量变化引入自动跳转或隐藏区块
