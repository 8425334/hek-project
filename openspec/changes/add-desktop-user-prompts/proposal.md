## Why

Desktop 的 onboarding 与 upgrade 流程会在嵌入式终端内启动 Agent CLI。Agent 需要用户确认、选择单选项或多选项时，只能通过 PTY 交互式提示等待用户操作；Desktop 目前只显示“等待权限/确认”，用户必须切换焦点到终端手动按方向键、空格或回车。并且这些终端运行窗口是模态对话框，现有工作区概览页的 `PendingRequestFlow` 无法可靠接管其中的交互请求。

同时，用户手动在终端启动 Agent CLI 开发时，不应被 Desktop 弹窗打扰或阻塞等待。因此需要一套结构化的 Desktop 用户选择协议：由 Desktop 启动的终端会话绑定到当前会话宿主，Agent 通过 HEK MCP 发起确认/单选/多选请求，Desktop 使用原生选择弹窗收集结果；手动 CLI 会话默认禁用该通道，但保留后续在工程设置中配置启用的扩展点。

## What Changes

- 在 Core `desktop_requests` 队列中新增通用 `user.prompt` 操作，首期支持 `confirm`、`single`、`multi` 三种 `kind`，包含选项校验、默认选中、多选最少/最多数量约束、超时过期、取消与会话结束清理。
- 新增 Desktop 会话注册与校验能力：Desktop 启动终端会话时生成会话标识与令牌并写入全局会话记录，通过终端环境变量注入给 Agent；MCP 工具仅在有效 Desktop 会话中创建 `user.prompt`，手动 CLI 会话返回 `desktop.channel-unavailable`。
- 新增 MCP 工具 `hek_ask_user`，并扩展 `hek_desktop_request_status/list/cancel` 契约以支持 `user.prompt` 及其 `answered / cancelled / expired` 状态。
- 新增可复用 Desktop 用户选择弹窗组件，支持确认、单选、多选（含最少/最多选择数校验）、取消与超时关闭；将可复用请求宿主挂载到 onboarding、upgrade 以及后续终端页面。
- 保留扩展点：协议按 `kind` 分发，未来可扩展文本输入、表单等交互类型；结果结构预留扩展字段；后续可在工程设置中配置允许手动 CLI 使用 Desktop 选择通道（本次仅保留扩展点，不实现配置项）。
- 明确 `user.prompt` 仅承载业务选择，不替代审批、初始化 apply 等受保护操作。
- 非破坏性变更：现有 `onboarding.install`、`approval.apply` 请求与 `PendingRequestFlow` 行为保持兼容；工作区概览页忽略由其他终端宿主按会话接管的 `user.prompt` 请求。

## Capabilities

### New Capabilities

- `desktop-user-prompts`: Desktop 用户选择请求的 Core 队列契约、会话绑定、MCP 工具、Desktop 原生选择弹窗、扩展点与受保护操作隔离。

### Modified Capabilities

- `workspace-scope`: 修改“待确认请求与事件聚合”要求：工作区概览页继续处理通用 `onboarding.install` / `approval.apply` 请求，会话绑定的 `user.prompt` 由所属终端宿主处理，不混入概览页队列。

## Impact

- Core：`hek-core/src/hek_core/engine/desktop_requests.py`、`hek-core/src/hek_core/mcp/tools.py`、MCP 工具列表与指南/工程 Skill 提示词、`hek-core/tests/unit/test_desktop_requests.py`、相关 MCP/事件测试。
- Desktop：`hek-desktop/src/hek_desktop/services/desktop_request_service.py`、新增会话/请求宿主与选择弹窗组件、`pages/request_flow.py`、`components/onboarding/wizard.py`、`components/upgrade/dialog.py`、`components/terminal/panel.py`、`i18n.py` 与离屏测试。
- 数据：全局 HEK 目录新增 `desktop-sessions/<session_id>.json`（短期会话记录，会话结束移除）与现有 `requests/<project-key>/req-*.json` 中的 `user.prompt` 记录；不写入项目仓库。
- 用户与运营：Desktop 启动的终端 Agent 可将确认/单选/多选迁移到 Desktop 原生弹窗；手动 CLI 默认行为不变，保持可预测与可控制。
