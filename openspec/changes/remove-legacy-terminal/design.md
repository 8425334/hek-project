# Design

## Design Summary

采用“以只读输出查看器替代终端模拟器”的方案完成 ACP/结构化运行时后的旧终端清理：Desktop 新增与 Agent/进程解耦的 `OutputLogView`（只读 `QPlainTextEdit` 日志视图）和 `OutputLogPanel`（带可选标题/副标题/展开按钮的容器），工作区的 `AgentTerminalDialog` 替换为 `AgentOutputDialog`，onboarding 的 `IntegratingStep`/`CompleteStep` 与 upgrade 结果页改用 `OutputLogPanel`。`AgentRunMonitor` 与 `AgentSessionController` 不再向 `TerminalWidget.feed_data()` 写入，而是向 `OutputLogPanel.append_text()` 追加解释后的结构化事件文本，并彻底删除 `components/terminal/`、`services/terminal_session.py`、`AgentTerminalDialog`、`pyte`/`pywinpty` 依赖、`terminal_session_factory` 注入链路与 PTY/宽字符终端测试。

该方案保留当前所有用户可见能力（工作区查看 Agent 原始输出、onboarding/upgrade 日志保留与展开、AgentDock 内联权限/选择卡片），同时移除已经无生产调用方的 PTY 进程启动、按键输入、终端屏幕模拟与屏幕解析路径。

## Scope and Constraints

- In scope: Desktop 只读输出组件与替换接入、工作区/onboarding/upgrade 输出展示迁移、旧终端模块与依赖删除、`terminal_session_factory` 参数链路删除、i18n 与文档更新、离屏测试替换与回归。
- Out of scope: Core `agent_runtime` 驱动实现、ACP/Claude Agent SDK 协议适配、MCP 工具与 `desktop_requests` 队列协议、`PromptHost`/`ChoiceDialog` 行为、权限模型、Core API 或仓库持久化变更。
- Constraints: Desktop 遵循 `docs/desktop-v2-ui.md` 的 `theme/` → `ui/` → `components/` → `pages/` → `windows/` 分层；组件只暴露意图信号，不直接调用服务或启动进程；所有用户可见文案经 i18n `retranslate()` 支持中英文；不新增第三方依赖；不修改 Core 版本与 `hek-core>=` floor。
- Assumptions: 结构化运行时事件已包含 message/tool/status/error 等可读文本，`OutputLogView` 只需按文本顺序展示，不需要 ANSI 转义序列解析或终端光标控制；onboarding/upgrade 仅需要保留日志文本与展开能力，不需要终端输入交互。

## Current State

当前 Desktop 的 Agent 执行已通过 Core 结构化运行时完成，但输出展示仍复用旧 PTY 终端组件作为只读日志查看器。

- Entry points: `hek-desktop/src/hek_desktop/pages/agent_session_controller.py`、`components/onboarding/wizard.py`、`components/upgrade/dialog.py`、`components/onboarding/agent_monitor.py`
- Current owners: `components/terminal/widget.py`（`TerminalWidget`，pyte 屏幕模拟 + PTY 输入）、`components/terminal/panel.py`（`TerminalPanel`，标题/展开 + `start()`/`stop()`）、`components/lifecycle/agent_terminal_dialog.py`（`AgentTerminalDialog`）、`services/terminal_session.py`（`TerminalSession`/`WindowsPtySession`/`PosixPtySession`/`create_pty_session`）
- Evidence: `hek-desktop/src/hek_desktop/pages/agent_session_controller.py` 通过 `agent_runtime.create_agent_turn()` 驱动 Agent，仅在 `_ensure_terminal()` 与 `_feed_raw()` 中调用 `panel.terminal.feed_data()`；`components/onboarding/agent_monitor.py::_feed_terminal()` 与 `components/upgrade/dialog.py` 同样只调用 `feed_data()`/`stop()`；`TerminalPanel.start()` 与 `TerminalWidget.start_process()` 在生产代码中无调用方；`hek-desktop/pyproject.toml` 仍声明 `pyte>=0.8` 与 `pywinpty>=2.0; sys_platform == 'win32'`；`terminal_session_factory` 仍贯穿 `main_window.py`、`project_hub_controller.py`、`workspace_chat_controller.py`、`agent_session_controller.py`、`wizard.py`、`upgrade/dialog.py`。

现存问题：`TerminalWidget` 携带 `pyte` 屏幕模拟、PTY 进程启动、键盘输入转发等死代码与依赖；`AgentTerminalDialog.closeEvent()` 仍检查 `terminal.running`；i18n 与文档仍称“终端输出”，容易误导 Agent 仍由 PTY 驱动；`hek-desktop/tests/test_gui_offscreen.py` 中大量 `FakePtySession`/`FakeSessionFactory` 终端用例维护着不再使用的能力。

## Architecture and Relationship Topology

目标边界：结构化运行时负责产生事件；Desktop 控制器/监控器只把事件文本转换为可读日志并写入输出组件；输出组件不依赖任何服务、不启动进程、不保存 Agent 状态。组件分层保持 `ui/` → `components/` → `pages/` → `windows/`，`pages/` 负责编排，`components/` 只渲染与发射意图信号。

```mermaid
flowchart LR
    Core["Core agent_runtime / ACP / Claude SDK"] --> Turn["DesktopAgentTurn (worker thread + queue)"]
    Turn --> Controller["AgentSessionController / AgentRunMonitor"]
    Controller -->|"structured message/tool/status/error"| OutputPanel["OutputLogPanel"]
    OutputPanel --> OutputView["OutputLogView (read-only QPlainTextEdit)"]
    Controller --> Dock["AgentDock (inline events/questions)"]
    Dock -->|"output_toggle_requested"| Dialog["AgentOutputDialog"]
    Dialog --> OutputPanel
    PromptHost["PromptHost / ChoiceDialog"] --> RequestService["DesktopRequestService"]
    RequestService --> Core
```

`OutputLogPanel` 只拥有标题、副标题、展开信号和 `OutputLogView`；`AgentOutputDialog` 只作为非模态承载窗口；`AgentRunMonitor`/`AgentSessionController` 拥有事件到文本的映射与日志生命周期；Core 结构化运行时仍是 Agent 执行、权限与选择的唯一权威。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `components/output_log.py`（`OutputLogView`/`OutputLogPanel`） | 只读日志渲染、追加/清空/复制文本、可选标题与展开态 | PySide6、`theme`、`i18n`、`ui.style` | 进程启动、PTY、终端模拟、服务调用 | add |
| `components/lifecycle/agent_output_dialog.py`（`AgentOutputDialog`） | 非模态承载 `OutputLogPanel`，忙碌时隐藏而不销毁 | `OutputLogPanel`、`ui.style` | 运行 Agent、保存 turn 状态 | add |
| `components/lifecycle/agent_dock.py` | 对话/权限/问题内联卡片与底部输入；输出入口按钮发出 `output_toggle_requested` | Qt、i18n、style | 输出日志渲染、进程启动 | modify |
| `services/agent_runtime.py` | 结构化运行时线程适配、事件队列与权限 broker | Core `agent_runtime`、`DesktopRequestService` | UI 输出展示 | unchanged |
| `pages/agent_session_controller.py` | 运行结构化 turn、把事件写入 `AgentDock` 与 `AgentOutputDialog` 输出面板、处理内联问题/权限 | `agent_runtime`、`AgentDock`、`AgentOutputDialog`、`DesktopRequestService` | PTY、终端屏幕解析、按键注入 | modify |
| `components/onboarding/agent_monitor.py` | 轮询结构化 turn、向 `OutputLogPanel` 追加事件文本、状态机与完成信号 | `ProjectEventWatcher`、`OutputLogPanel` | 终端、屏幕解析、进程 | modify |
| `components/onboarding/wizard.py`、`integrating_step.py`、`complete_step.py` | 初始化向导编排、内嵌输出面板展示与完成页保留日志 | `OutputLogPanel`、`AgentRunMonitor`、Core 服务 | PTY/会话工厂 | modify |
| `components/upgrade/dialog.py` | 升级/重装流程编排、验证输出与结果页日志保留 | `OutputLogPanel`、`AgentRunMonitor`、Core 服务 | PTY/会话工厂、终端输入 | modify |
| `windows/main_window.py`、`pages/project_hub_controller.py`、`pages/workspace_chat_controller.py` | 组装工作区与维护对话框 | 控制器、服务 | `terminal_session_factory` 注入 | modify |
| `components/terminal/`、`services/terminal_session.py`、`components/lifecycle/agent_terminal_dialog.py` | 旧 PTY 终端与对话框实现 | — | 任何生产职责 | remove |
| `components/desktop_requests/prompt_host.py`、`choice_dialog.py` | 会话绑定用户提示弹窗 | `DesktopRequestService` | 终端/PTY 生命周期 | unchanged |

## Runtime Flows

主成功路径（工作区/onboarding/upgrade 共用结构）：

```mermaid
sequenceDiagram
    participant U as User
    participant C as AgentSessionController / AgentRunMonitor
    participant T as DesktopAgentTurn
    participant R as Core structured runtime
    participant O as OutputLogPanel / OutputLogView
    participant D as AgentDock / AgentOutputDialog
    C->>T: create_agent_turn(root, agent_id, prompt, session_env, request_service)
    T->>R: run structured turn (ACP / Claude Agent SDK)
    R-->>T: typed events (message/tool/status/error) + permission requests
    T-->>C: queue items ("event", payload)
    C->>O: append_text(rendered event text)
    C->>D: set_agent_output / append_event / inline question card
    R-->>T: result (text, is_error, session_id, stop_reason)
    T-->>C: queue item ("done", result)
    C->>D: finish turn, append final answer / activity
    U->>D: click output toggle
    D->>D: show AgentOutputDialog with OutputLogPanel
```

失败与分支：
- 结构化运行时不可用或 turn 启动失败：控制器在 `AgentDock` 追加错误事件并结束 busy 状态，不创建输出窗口也可工作；若输出面板已存在则保持已有日志。
- `OutputLogView` 不存在或已销毁：控制器/监控器以 `RuntimeError`/`AttributeError` 容错，仅记录状态，不中断 Agent turn 或状态机轮询。
- onboarding/upgrade 的 `PromptHost` 仍只处理会话绑定的 `user.prompt`，与输出面板无耦合；Agent 权限仍走 `AgentDock` 内联卡片/`PromptHost`，无终端按键回退。
- 关闭工作区/停止 turn/结束会话：控制器隐藏/销毁输出对话框并清理引用；onboarding 完成时把同一个 `OutputLogPanel` 从 integrate 视图迁移到 complete 视图；升级完成时迁移到 result 页。

## Interfaces and Data

- `OutputLogView(QPlainTextEdit)`：只读、等宽字体、禁用输入焦点/编辑，方法 `append_text(text: str)`、`set_text(text: str)`、`clear()`、`text() -> str`；设置 `maximumBlockCount` 有界滚动缓存（与当前 turn 日志规模一致）；暴露 `copy` 行为与可访问名称。
- `OutputLogPanel(QWidget)`：持有 `view: OutputLogView`；信号 `expand_toggled(bool)`；方法 `set_header(title: str|None, subtitle: str|None)`、`set_header_visible(bool)`、`set_expand_visible(bool)`、`set_expanded(bool)`、`append_text(text)`、`clear()`；保留 `expanded` 属性。
- `AgentOutputDialog(QDialog)`：非模态、`panel: OutputLogPanel`；标题/副标题由控制器设置；关闭行为只隐藏不销毁（无 PTY running 检查）；`AgentDock` 信号从 `terminal_toggle_requested` 重命名为 `output_toggle_requested`（或保留兼容别名一个版本后移除，按任务确定）。
- `AgentRunMonitor`：构造参数从 `terminal_panel` 改为 `output_panel: OutputLogPanel | None`；信号 `terminal_finished` 改为 `turn_finished`（或保留别名，任务中明确）；事件映射 `message`→原文、`tool`→`[tool] {name}`、`error`→`[error] {text}`、`status`→`[status] {text}`，通过 `append_text()` 写入。
- `AgentSessionController`：删除 `terminal_session_factory` 参数、`_terminal_dialog` 改 `_output_dialog: AgentOutputDialog | None`、`_raw_output`/`_feed_raw()` 写入 `OutputLogPanel`；`send_stream`/`stop`/`shutdown` 只隐藏/清理输出对话框；不改变 `DesktopAgentTurn` 与 `desktop_requests` 契约。
- `OnboardingWizard`/`UpgradeDialog`/`IntegratingStep`/`CompleteStep`：删除 `terminal_session_factory` 参数与 `SessionFactory` 导入；`IntegratingStep` 暴露 `output_panel`；`CompleteStep.set_output_panel(panel)` 与 upgrade `_attach_output_to_result()` 使用同一面板。
- 依赖/打包：`hek-desktop/pyproject.toml` 删除 `pyte>=0.8`、`pywinpty>=2.0; sys_platform == 'win32'`；`hek-desktop/packaging/runtime/README.md` 删除对应描述；不新增依赖，`PySide6-Essentials` 已提供 `QPlainTextEdit`。
- 兼容性：**BREAKING** 删除 `TerminalWidget`/`TerminalPanel`/`TerminalSession`/`AgentTerminalDialog` 与 `terminal_session_factory` 构造参数；不兼容任何直接导入这些旧组件的 Desktop 插件/外部脚本；Core API/MCP 与项目数据保持兼容，无迁移。

## Quality and Operations

- Security and permissions：删除旧终端的键盘输入转发/进程启动 API，减少可被误用的攻击面；输出查看器只渲染结构化事件文本，不执行文本内容、不解释终端控制序列；Agent 权限继续经 Core `agent.permission` 队列与 `AgentDock` 内联卡片，`PromptHost`/`ChoiceDialog` 边界不变。
- Reliability：输出追加采用 Qt 主线程调用，保留 `RuntimeError` 容错；日志文本有界（复用当前 turn 生命周期，切换/新 turn 清空），不阻塞 turn 与状态机；删除 `terminal.running` 关闭判断后，输出窗口关闭只影响可见性不影响 turn 生命周期。
- Observability：沿用既有 `AgentDock` 活动事件与 `AgentRunMonitor` turn 完成信号；输出面板内容来自同一结构化事件流，便于测试断言；不新增日志协议或持久化。
- Performance and capacity：`QPlainTextEdit` 仅追加文本并设置块数上限，避免 pyte 全屏重绘与流式刷新开销；不再加载 `pyte`/`pywinpty` 模块，降低安装体积与启动成本。
- UX / accessibility：输出面板保持等宽字体、只读可复制、自动滚动到底部；标题/副标题/展开按钮与 i18n `retranslate()` 保持中英文；工作区按钮文案改为“查看 Agent 输出”/“Show agent output”，对话框标题与空态清晰说明是原始输出日志；onboarding/upgrade 布局与展开行为不回归。

## Delivery and Rollback

- Implementation order: 新增 `OutputLogView`/`OutputLogPanel` 与测试 → 新增 `AgentOutputDialog` 并迁移工作区 `AgentSessionController`/`AgentDock`/i18n → 迁移 onboarding `AgentRunMonitor`/`IntegratingStep`/`CompleteStep`/`Wizard` → 迁移 upgrade 对话框 → 删除旧终端模块与 `terminal_session_factory` 参数链路 → 清理依赖/文档/旧测试并全量验证。
- Migration / rollout：无持久化数据迁移、无 feature flag；变更仅影响 Desktop 组件与构造器，随 Desktop 版本发布生效；旧项目数据与 Agent 运行时会话记录不变。
- Rollback: 回退本次 Desktop 提交即可恢复旧终端组件、依赖与测试；不涉及 Core 契约或仓库数据，回滚无数据清理成本；若已发布且需要恢复旧终端，重新引入对应组件与 `pyte`/`pywinpty` 依赖即可。
- Stop conditions: 任一工作区/onboarding/upgrade 输出展示或日志保留回归失败；Desktop 全量离屏测试失败；删除模块后仍有 `TerminalWidget`/`TerminalPanel`/`TerminalSession`/`AgentTerminalDialog`/`terminal_session_factory`/`pyte`/`pywinpty` 残留引用；Core 测试因误改失败时停止并回退。

## Decisions and Alternatives

### D1: 用只读输出日志组件替代终端模拟器，而非保留 TerminalWidget 并删除 PTY 方法

- Choice: 新增 `OutputLogView`/`OutputLogPanel`（`QPlainTextEdit`）承载原始输出，完全删除 `TerminalWidget` 与 pyte/pywinpty。
- Reason: 生产路径只用到 `feed_data()` 的纯文本追加；保留终端组件会继续携带 ANSI 屏幕模型、键盘事件处理与测试负担，且容易让人误以为仍支持终端交互。纯日志组件更小、更安全、更符合结构化运行时边界。
- Alternatives: (a) 只删除 `TerminalSession`/`start_process` 保留 `TerminalWidget`；(b) 继续使用 pyte 渲染 ANSI。两者都保留不必要依赖/复杂度，且无法消除旧 API 误用风险。
- Consequences: 失去终端 ANSI 颜色/光标渲染能力，但当前结构化事件输出不依赖这些特性；测试需替换旧终端用例，文档/i18n 同步改名。
- Owner: `hek-desktop/components/output_log.py` 与 `pages/agent_session_controller.py`。

### D2: 工作区输出入口改为独立 `AgentOutputDialog`/`OutputLogPanel`，保留现有交互习惯

- Choice: 保留 `AgentDock` 头部输出按钮与非模态查看窗口，内部改为 `OutputLogPanel`；信号与文案改为 output 语义，onboarding/upgrade 内嵌同一个面板组件。
- Reason: 用户已在工作区/onboarding/upgrade 熟悉“查看日志并展开”的交互；统一组件减少三套重复实现，同时不改动 AgentDock 主对话流。
- Alternatives: (a) 把原始输出直接并入 `AgentDock` 流式卡片（信息过密且 onboarding/upgrade 无法复用）；(b) 保留三套独立实现（重复维护）。
- Consequences: 需要同步更新 `AgentDock` 信号、i18n 与相关测试；窗口类名变为 `AgentOutputDialog`，旧导入不兼容。
- Owner: `components/lifecycle/agent_output_dialog.py` 与 `components/lifecycle/agent_dock.py`。

### D3: `terminal_session_factory` 与旧模块一次删除，不保留兼容包装

- Choice: 从 `MainWindow`、`ProjectHubController`、`WorkspaceChatController`、`AgentSessionController`、`OnboardingWizard`、`UpgradeDialog`、`IntegratingStep` 构造链中一次移除 `terminal_session_factory`，并删除旧模块与依赖。
- Reason: 这些参数只为旧 PTY 会话存在，生产路径无启动调用；保留废弃参数会让测试继续伪造 PTY 会话，掩盖清理不彻底。
- Alternatives: 保留 `terminal_session_factory` 作为 `None` 兼容参数一个版本。考虑 Desktop 是内部应用且变更范围可控，直接删除更干净；在发布说明标注 BREAKING。
- Consequences: 依赖旧构造器签名的测试/外部脚本需同步更新；无运行时数据影响。
- Owner: `windows/main_window.py`、`pages/*_controller.py`、`components/onboarding/*`、`components/upgrade/dialog.py`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| 旧终端模块、依赖与引用彻底移除 | unit/static | `rg -n "TerminalWidget|TerminalPanel|TerminalSession|AgentTerminalDialog|terminal_session_factory|pyte|pywinpty" hek-desktop/src hek-desktop/pyproject.toml hek-desktop/packaging` | 无生产代码/依赖命中（仅历史文档或测试断言可保留 no-match 断言） |
| OutputLogView/OutputLogPanel 只读追加与展开 | unit (Qt offscreen) | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "output_log" -v` | 追加/清空/只读/展开信号测试通过 |
| 工作区 AgentOutputDialog 输出与开关 | unit (Qt offscreen) | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "workspace_chat or agent_output or agent_dock" -v` | 输出按钮打开对话框、显示结构化事件文本、关闭只隐藏 |
| Onboarding integrate/complete 保留日志 | unit (Qt offscreen) | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "onboarding" -v` | 集成页输出追加、完成后日志保留与展开正常 |
| Upgrade 验证/结果页保留日志 | unit (Qt offscreen) | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "upgrade" -v` | 验证页追加输出、结果页保留输出面板 |
| 权限仍走内联卡片/PromptHost | unit (Qt offscreen) | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "desktop_user_prompt or agent_permission or question" -v` | 权限/选择测试通过，无终端相关依赖 |
| Desktop 全量回归 | integration | `cd hek-desktop && python -m unittest discover -s tests -t . -v` | 全部通过 |
| 文档与版本一致 | manual/version | `rg -n "terminal|终端|pyte|pywinpty" docs/desktop-v2-ui.md README.md hek-desktop/packaging/runtime/README.md` 与 `python scripts/bump_version.py --show` | 文档描述新输出查看器；仅 Desktop 版本 bump，Core 不变 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | `AgentRunMonitor.terminal_finished`、`AgentDock.terminal_toggle_requested` 等信号/属性被隐藏测试或调用方依赖 | 现有离屏测试或外部调用失败 | 在任务中搜索全仓引用并同步改名；必要时内部保留临时兼容别名，发布后再移除 | no |
| R2 | 删除旧终端测试会减少对 pyte 宽字符/PTY 的回归覆盖 | 旧功能相关风险下降，但需确认没有其他 UI 依赖终端 | 当前生产无终端进程调用；在任务中核对所有 UI 入口与 `PromptHost` 仍覆盖权限场景 | no |
| R3 | 日志输出从 ANSI 终端改为纯文本后，事件文本排版/截断体验变化 | 用户阅读体验变化 | 保持逐事件换行与 `[tool]/[status]/[error]` 前缀，日志视图只读可复制、自动滚动并设块数上限 | no |
| R4 | `PromptHost`/`ChoiceDialog` 仍用于 onboarding/upgrade 的 MCP `user.prompt`，可能被误认为旧终端残留 | 清理边界误解 | 在 proposal/design/spec 明确其属于会话提示宿主、与 PTY 终端无关，保留不改 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [ ] C1 Confirm the recommended architecture and component boundaries in D1.
- [ ] C2 Confirm interface, data, compatibility, and migration choices.
- [ ] C3 Confirm delivery, rollback, verification, and accepted residual risks.
- [ ] C4 Resolve every item marked as blocking in Risks and Open Questions.
