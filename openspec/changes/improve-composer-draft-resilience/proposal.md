## Why

HEK Desktop 的 AgentDock 输入区、ChoiceDialog、SessionWorkspacePanel 待处理卡片、Skills 凭据/更新/配置表单各自处理提交、焦点、草稿与错误，行为不一致且存在常见桌面交互问题：

- 提交时把输入框设为 `disabled` 容易丢焦点、打断连续输入，也可能影响中文输入法（IME）组合输入。
- 缺少按会话/目标隔离的草稿恢复：切换会话/页面/关闭重开可能丢失输入；延迟响应可能误清用户之后写入的新草稿。
- 提交失败/服务异常后用户最新输入可能被重置；嵌入对话框/表单错误可能跳转父页面或重置无关状态。
- 长选段/代码/批注回填可能受问题长度限制静默截断，用户难以确认尾部内容是否保留。
- 组件各自实现 loading/error/disabled/异步结果处理，导致重复提交、异步完成抢焦点、陈旧响应覆盖新状态和 i18n/可访问性不一致。

`D:\project-personal\linksense` 的侧聊/输入审查与输入性能文档提供了可借鉴的微交互规则：提交期间使用 readOnly 保焦点、显式发送后回焦、异步完成不抢焦点、IME 保护、失败保留最新输入、延迟响应按请求匹配清理草稿、长内容回填不截断、局部错误不跳转父页。本变更为独立 P3 基础体验变更，统一这些规则到 HEK 的各输入/表单 surface。

## What Changes

- 新增共享草稿/提交状态辅助（Qt-free 或 UI-independent，例如 `ui/composer_state.py` 或 services helper）：
  - 按 target key 管理草稿：会话主输入 `conversation:<id>`、待处理 prompt/form `<request_id>`、审查/更新/配置目标按 review/draft/skill+key；非敏感草稿可持久化到 Desktop 本地状态，**凭据 Secret 字段仅内存、关闭即丢弃，绝不落盘/会话事件/日志**。
  - 草稿保存/恢复/清除/大小上限/目标清理；单调序列/请求 token 匹配；延迟响应仅能清除匹配当前 target/request 的旧草稿/旧状态，不能删除用户之后写入的新草稿。
  - 失败保留最新输入与局部错误上下文；陈旧异步结果丢弃；长内容回填完整保留/滚动/复制策略。
- 统一输入/表单微交互规则并接入 AgentDock 主输入、ChoiceDialog、SessionWorkspacePanel 待处理表单、Skills 凭据表单/配置向导、Skill 更新对话框：
  - 提交期间通过 `readOnly`/等价锁定保持聚焦输入焦点/选区，不因 busy 禁用聚焦控件；显式发送/提交后回焦输入；异步完成/进度/状态更新不抢焦点。
  - 中文/日文输入法组合输入保护：组合期间不提交、不清空、不重设内容；Enter/按钮/点击行为一致；提交中/重复提交被阻止。
  - 失败（校验/权限/写/网络/服务不可用/超时）保留用户最新输入并在当前组件内显示本地化错误与重试/关闭，不跳转父页面/重置无关草稿。
  - 延迟成功仅清理匹配请求的旧草稿；陈旧响应按单调序号丢弃；嵌入目标 403/404/过期/关闭仅局部错误/重试，父会话/页面草稿保留。
  - 长选段/代码/批注回填完整保留（仅问题长度限制应用于问题本身），展示可滚动/折叠，复制保留完整可读文本。
  - 加载/提交/禁用/错误/成功、键盘焦点可见/键盘可达、长译文换行、减少动画降级、中英文 i18n + `retranslate()` 统一。
- 保持组件分层：组件持有局部草稿/UI 状态与发出意图信号，控制器/services 负责持久化、异步提交、序列匹配、错误映射；不直接把业务逻辑写进组件；不引入第三方依赖；不新增 Desktop UI 测试套件（纯逻辑测试 + `compileall` + 临时离屏脚本/人工冒烟）。

## Capabilities

### New Capabilities

- `composer-draft-resilience`: Desktop 各输入/表单共享的焦点保持/IME 安全/防重复提交、按目标草稿隔离恢复与 secret 内存例外、失败/延迟/陈旧响应安全、长内容回填完整性及统一状态/可访问性/i18n 规则。

### Modified Capabilities

- 无。现有 AgentDock/ChoiceDialog/SessionWorkspacePanel/Skills/更新/向导流程保持兼容；本变更新增/统一输入草稿与提交交互规则。

## Impact

- Core：
  - 本变更主要位于 Desktop；若为纯逻辑测试/状态辅助需要 Core 无改动或仅复用现有 request/API 状态字段；不新增 Core 持久化协议/数据库迁移（若提取纯 Python helper 放 Desktop 且使用 `compileall`/临时脚本验证，不改变 Core 行为）。
  - 可选补充 `hek-core/tests/unit` 中无 UI 依赖的状态/序列辅助测试（如逻辑放在共享 Python 模块）；核心 prompt/approval/凭据/Skill 行为不变。
- Desktop：
  - 新增共享草稿/提交 helper（`ui/composer_state.py` 或 services/state helper）；
  - 修改 `components/lifecycle/agent_dock.py`、`components/desktop_requests/choice_dialog.py`、`components/session_workspace.py`、`components/skills/skill_draft_card.py`/`skill_update_dialog.py`/`skill_setup_wizard.py`（后续）、`pages/{agent_session_controller,workspace_chat_controller,skills_controller,conversation_runtime}.py`、services/ConversationStore 集成、`i18n.py`、`ui/style.py`。
- 数据与存储：
  - 非敏感草稿可保存到现有 Desktop 本地工作台状态/ConversationStore 或专用本地草稿存储（有界、可清理）；凭据 Secret 字段仅组件/控制器内存，关闭丢弃，不写入项目/Skill/日志/审计/会话事件；不新增数据库/项目事实。
- 用户与运营：
  - 各输入/表单在提交/失败/延迟/切换/关闭重开/中文输入法场景下表现一致：不丢稿/不误清/不抢焦点/不误提交/不截断长内容；现有 Skills/会话/提示/更新/配置行为保持兼容，现有 UI 无强制迁移；不新增 UI 测试套件。
