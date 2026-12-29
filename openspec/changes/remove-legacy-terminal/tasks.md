## 1. 只读输出组件与契约

- [x] 1.1 新增 `hek-desktop/src/hek_desktop/components/output_log.py`：实现只读 `OutputLogView(QPlainTextEdit)`（等宽字体、禁止编辑/输入、`append_text`/`set_text`/`clear`/`text`、自动滚动到底部、有界块数、可复制与可访问名称）和 `OutputLogPanel(QWidget)`（持有 `view`、`expand_toggled` 信号、`set_header`/`set_header_visible`/`set_expand_visible`/`set_expanded`/`append_text`/`clear`、`retranslate`）。验收：组件不导入任何服务/进程/终端模块，可独立在离屏创建。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "output_log" -v`。

- [x] 1.2 在 `hek-desktop/tests/test_gui_offscreen.py` 新增 `OutputLogView`/`OutputLogPanel` 离屏测试：追加多行文本后内容与滚动正确、文本只读不可编辑、清空生效、展开按钮切换发出 `expand_toggled(true/false)`、中英文 `retranslate()` 后标题/提示更新、面板不包含任何进程启动或会话工厂参数。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "output_log" -v`。

## 2. 工作区 Agent 输出入口迁移

- [x] 2.1 新增 `hek-desktop/src/hek_desktop/components/lifecycle/agent_output_dialog.py` 的 `AgentOutputDialog`（非模态、持有 `OutputLogPanel`、`closeEvent` 只隐藏不销毁、提供 `panel` 与标题/副标题透传），并在 `components/lifecycle/__init__.py` 导出。删除 `components/lifecycle/agent_terminal_dialog.py` 与对应旧导出。验收：工作区可打开/隐藏输出对话框且无终端类引用。验证：`cd hek-desktop && rg -n "AgentTerminalDialog|agent_terminal_dialog" src tests` 无生产命中，且 `python -m unittest tests.test_gui_offscreen -k "agent_output" -v` 通过。

- [x] 2.2 修改 `components/lifecycle/agent_dock.py`：将输出按钮信号/文案由 terminal 语义改为 output 语义（`terminal_toggle_requested` → `output_toggle_requested`，相关 tooltip/accessibleName 与 `i18n.py` 中英文 key 改为“查看 Agent 输出 / Show agent output”等），保持对话、权限问题卡片与输入区行为不变；同步更新引用该信号的控制器与测试。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "agent_dock or workspace_chat" -v`。

- [x] 2.3 修改 `pages/agent_session_controller.py`：移除 `terminal_session_factory` 参数与 `AgentTerminalDialog` 导入，`_terminal_dialog` 改为 `_output_dialog: AgentOutputDialog | None`，`_ensure_terminal` 改为 `_ensure_output_dialog` 并创建 `OutputLogPanel` 承载的对话框，`_feed_raw()`/清屏逻辑改为向 `OutputLogPanel.append_text()/clear()` 写入，`send`/`stop`/`shutdown` 只隐藏或销毁输出对话框；保持 `DesktopAgentTurn`、`poll_prompts`、`on_option`、`agent.reply` 处理与内联权限/问题卡片不变。验收：控制器源码不再包含终端/PTY/会话工厂引用，工作区发送与权限问答回归通过。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "workspace_chat or desktop_user_prompt or agent_dock" -v`。

- [x] 2.4 更新工作区与窗口组装链路：从 `windows/main_window.py`、`pages/project_hub_controller.py`、`pages/workspace_chat_controller.py` 删除 `terminal_session_factory` 参数、字段与透传，调整相关调用与离屏测试中的 `_make_window`/工厂参数。验收：整条工作区创建链路不再出现 `terminal_session_factory`。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "workspace or project_hub or workspace_chat" -v`。

## 3. Onboarding 集成与完成页输出迁移

- [x] 3.1 修改 `components/onboarding/agent_monitor.py`：构造参数 `terminal_panel` 改为 `output_panel: OutputLogPanel | None`，`_feed_terminal()` 改为 `_append_output()` 调用 `output_panel.append_text()`，事件映射保留 `message` 原文与 `[tool]/[error]/[status]` 文本格式；完成信号改为 `turn_finished`（如有兼容需要可在同一任务内保留临时别名并更新全部引用）；删除终端/屏幕相关注释与字段。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "onboarding" -v`。

- [x] 3.2 修改 `components/onboarding/integrating_step.py` 与 `complete_step.py`：用 `OutputLogPanel` 替换 `TerminalPanel`/`TerminalWidget`/`SessionFactory`，保留标题/副标题、展开/收起状态与信号、完成页 `set_terminal_panel` → `set_output_panel` 的面板迁移与显示逻辑，删除 `terminal` 属性或替换为 `output_panel` 访问器并更新调用。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "onboarding" -v`。

- [x] 3.3 修改 `components/onboarding/wizard.py`：移除 `terminal_session_factory` 参数与 `SessionFactory` 导入，改用 `OutputLogPanel` 与 `AgentRunMonitor` 的新参数/信号，把 `_terminal_panel`/`_terminal_expanded` 等命名与逻辑改为 output 语义，清屏调用改为 `OutputLogPanel.clear()`，保持向导步骤、失败/重试/回滚与完成迁移流程不变。验收：向导源码无 terminal/PTY/会话工厂残留，onboarding 离屏测试通过。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "onboarding" -v`。

## 4. Upgrade 验证与结果页输出迁移

- [x] 4.1 修改 `components/upgrade/dialog.py`：移除 `terminal_session_factory`/`SessionFactory`/`TerminalPanel` 导入与参数，使用 `OutputLogPanel` 与 `AgentRunMonitor` 新接口，把 `_dispose_terminal`/`_terminal_alive`/`_attach_terminal_to_result`/`_on_terminal_expand_toggled` 等迁移为 output 语义并保持结果页日志保留与展开行为；同步更新 `_result_terminal_*` 属性/i18n key（如改为 output 文案）。验收：升级/重装流程源码无终端/PTY/会话工厂残留，结果页仍可查看保留日志。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "upgrade" -v`。

- [x] 4.2 更新升级/重装离屏测试与 `i18n.py`：所有“终端日志/terminal logs”文案改为“Agent 输出/Agent output”语义并保持中英文 parity，测试断言使用新属性名与 `OutputLogPanel`；覆盖验证 Agent turn 期间追加输出、完成页/结果页保留同一输出面板。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "upgrade or i18n" -v`。

## 5. 删除旧终端、依赖与文档

- [x] 5.1 删除旧终端目录与模块：移除 `hek-desktop/src/hek_desktop/components/terminal/`（`__init__.py`、`panel.py`、`widget.py`）、`hek-desktop/src/hek_desktop/services/terminal_session.py` 与残留的 `AgentTerminalDialog`；检查 `components/lifecycle/__init__.py`、`pages/*`、`windows/*`、`components/onboarding/*`、`components/upgrade/*` 无旧导入。验证：`cd hek-desktop && rg -n "TerminalWidget|TerminalPanel|TerminalSession|AgentTerminalDialog|create_pty_session|terminal_session_factory" src` 无命中。

- [x] 5.2 从 `hek-desktop/pyproject.toml` 删除 `pyte>=0.8` 与 `pywinpty>=2.0; sys_platform == 'win32'`，更新 `hek-desktop/packaging/runtime/README.md` 的 Desktop 依赖清单，确认安装/导入不依赖这两个包。验证：`rg -n "pyte|pywinpty" hek-desktop/pyproject.toml hek-desktop/packaging` 无命中，且 `cd hek-desktop && python -c "import hek_desktop; print(hek_desktop.__version__)"` 成功。

- [x] 5.3 清理 `hek-desktop/tests/test_gui_offscreen.py`：删除 `FakePtySession`/`FakeSessionFactory` 及终端 PTY、宽字符 pyte 渲染、真实 PTY 会话等旧终端用例；替换为 `OutputLogView`/`OutputLogPanel`/`AgentOutputDialog` 覆盖，保留并调整工作区、onboarding、upgrade 的原始输出展示测试与权限/内联卡片测试。验收：测试文件不再引用旧终端类或依赖。验证：`cd hek-desktop && rg -n "FakePtySession|FakeSessionFactory|TerminalWidget|TerminalPanel|AgentTerminalDialog|terminal_session_factory" tests` 无命中（如保留 no-match 静态断言除外）。

- [x] 5.4 更新文档与 i18n：修改 `docs/desktop-v2-ui.md`、`README.md` 中 Agent chat/terminal 章节与 onboarding/upgrade 流程描述，替换为 `OutputLogView`/`OutputLogPanel`/`AgentOutputDialog` 只读输出查看器与结构化运行时说明，删除“embedded PTY terminal / pyte + pywinpty”描述；核对 `i18n.py` 中不再使用的 terminal key 删除或改名并保持中英文一致。验证：`rg -n "TerminalWidget|TerminalPanel|AgentTerminalDialog|pyte|pywinpty|embedded PTY" docs/desktop-v2-ui.md README.md hek-desktop/src/hek_desktop/i18n.py` 无残留（历史文档除外）。

## 6. 回归、版本与 OpenSpec 校验

- [x] 6.1 运行 Desktop 全量离屏测试并修复所有回归（重点：workspace chat、onboarding、upgrade、desktop user prompts、i18n、页面/组件导入测试）。验证：`cd hek-desktop && python -m unittest discover -s tests -t . -v` 全部通过。

- [x] 6.2 运行静态清理核对与 i18n/版本检查：确认 Desktop 源码/测试/依赖中无旧终端与 `terminal_session_factory` 残留；仅修改 Desktop，不运行 `--core`。验证：`rg -n "TerminalWidget|TerminalPanel|TerminalSession|AgentTerminalDialog|create_pty_session|terminal_session_factory|\\b(pyte|pywinpty)\\b" hek-desktop/src hek-desktop/tests hek-desktop/pyproject.toml hek-desktop/packaging` 无命中。

- [x] 6.3 按 Desktop 规则 bump 版本：`python scripts/bump_version.py --desktop`，确认 Core 版本不变、Desktop 递增。验证：`python scripts/bump_version.py --show`。

- [x] 6.4 运行 `openspec validate remove-legacy-terminal --strict --no-interactive` 通过，并按实现结果同步勾选 `tasks.md`。验证：OpenSpec 校验通过、任务清单与实现一致。
