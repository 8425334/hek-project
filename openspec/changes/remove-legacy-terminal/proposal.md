## Why

Desktop 的 Agent 执行已经迁移到 Core 结构化运行时（Claude Code 使用 `claude-agent-sdk`，Gemini CLI/OpenCode 使用 `agent-client-protocol`/ACP）：`AgentSessionController`、onboarding `OnboardingWizard` 与 `UpgradeDialog` 都通过 `agent_runtime.create_agent_turn()` 运行 Agent，权限与选择通过 `user.prompt`/`agent.permission` 结构化请求和 `AgentDock` 内联卡片处理，不再解析终端屏幕或向 PTY 注入按键。

但仓库仍保留完整的旧 PTY 终端实现（`components/terminal/`、`services/terminal_session.py`、`pyte`/`pywinpty` 依赖及 `terminal_session_factory` 参数链路）。当前生产代码仅把这些组件的 `TerminalWidget.feed_data()` 当作原始输出查看器使用，从未在生产路径调用 `TerminalPanel.start()`/`TerminalWidget.start_process()`。继续保留旧终端会带来误以为 Agent 仍由 PTY 驱动的认知成本、无效依赖与打包体积、以及误调用进程启动/按键转发 API 的风险，因此需要把“原始输出查看器”从“终端模拟器”中拆分出来并删除旧终端。

## What Changes

- 新增轻量只读输出组件 `OutputLogView` / `OutputLogPanel`（基于 `QPlainTextEdit` 的只读等宽日志视图，支持追加、清空、复制、可选展开），替代 `TerminalWidget`/`TerminalPanel` 仅用于展示结构化运行时原始输出的职责。
- Desktop 工作区 Agent 原始输出入口改为 `AgentOutputDialog`（取代 `AgentTerminalDialog`），信号、i18n 文案与测试相应从 “terminal output” 改为 “agent output”；onboarding 的 `IntegratingStep`/`CompleteStep` 与 upgrade 结果页改用 `OutputLogPanel`。
- `AgentRunMonitor`、`AgentSessionController`、`OnboardingWizard`、`UpgradeDialog` 不再依赖终端面板或 PTY 会话，改为向 `OutputLogPanel` 追加解释后的结构化事件文本；权限与选择继续只使用既有的 `AgentDock` 内联卡片和 `PromptHost`/`ChoiceDialog`，不恢复任何终端屏幕解析或弹窗确认。
- **BREAKING** 删除旧终端实现与依赖：`components/terminal/`、`services/terminal_session.py`、`components/lifecycle/agent_terminal_dialog.py`、`pyte` 与 `pywinpty` 依赖，以及 `terminal_session_factory` 在所有构造器/控制器/窗口中的参数与注入链路。任何外部代码若直接导入 `TerminalWidget`/`TerminalPanel`/`TerminalSession`/`AgentTerminalDialog` 将失效。
- 更新 `docs/desktop-v2-ui.md`、`README.md`、`hek-desktop/packaging/runtime/README.md` 与相关测试：删除 PTY 终端渲染/进程/宽字符 pyte 用例，新增 `OutputLogView`/`OutputLogPanel` 与 `AgentOutputDialog` 的离屏测试，并保留工作区、onboarding、upgrade 原始输出展示回归覆盖。
- 本变更不修改 Core 的 Agent 运行时、MCP 协议、权限队列或 `PromptHost`/`ChoiceDialog` 行为，仅清理 Desktop 的旧终端外壳与依赖。

## Capabilities

### New Capabilities

- `agent-output-viewer`: 定义旧 PTY 终端的移除边界、结构化 Agent 运行时的只读原始输出查看器、工作区/onboarding/upgrade 的输出集成，以及依赖与测试清理要求。

### Modified Capabilities

- `onboarding-migration-desktop`: 明确 onboarding 集成页与 upgrade 验证页的 Agent 输出仅通过只读输出查看器展示，不再依赖 PTY 终端组件或会话工厂。

## Impact

- Desktop 组件：删除 `hek-desktop/src/hek_desktop/components/terminal/`、`services/terminal_session.py`、`components/lifecycle/agent_terminal_dialog.py`；新增 `components/output_log.py`、`components/lifecycle/agent_output_dialog.py`；修改 `components/lifecycle/agent_dock.py`、`components/onboarding/{wizard,integrating_step,complete_step,agent_monitor}.py`、`components/upgrade/dialog.py`。
- Desktop 控制器/窗口：修改 `pages/agent_session_controller.py`、`pages/workspace_chat_controller.py`、`pages/project_hub_controller.py`、`windows/main_window.py`，移除 `terminal_session_factory` 参数与传递。
- Desktop 依赖与打包：`hek-desktop/pyproject.toml` 移除 `pyte>=0.8` 与 `pywinpty>=2.0; sys_platform == 'win32'`；同步 `hek-desktop/packaging/runtime/README.md`。
- Desktop 测试：`hek-desktop/tests/test_gui_offscreen.py` 删除终端 PTY/屏幕用例，更新工作区/onboarding/upgrade 测试与 i18n 断言；新增输出查看器与 `AgentOutputDialog` 用例。
- 文档与 i18n：更新 `docs/desktop-v2-ui.md`、`README.md`、`hek-desktop/src/hek_desktop/i18n.py` 中英文文案，移除不再使用的 terminal 相关 key 或改为 output 语义。
- 兼容性：**BREAKING**（Desktop 内部组件/构造器 API）删除终端组件、`TerminalSession`、`AgentTerminalDialog` 与 `terminal_session_factory`；无项目仓库数据迁移，Core/API/MCP 契约不变。
