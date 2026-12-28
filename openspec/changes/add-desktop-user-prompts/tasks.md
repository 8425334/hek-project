## 1. Core 队列与会话契约

- [x] 1.1 扩展 `hek-core/src/hek_core/engine/desktop_requests.py`：新增 `user.prompt` 操作、`confirm/single/multi` 参数校验与扩展注册入口，支持 title/message/options/default/min_selected/max_selected/timeout_seconds；实现 `answered/cancelled/expired/failed` 状态流转、`session_id`/`expires_at` 字段与 operation 特定状态校验。验证：`cd hek-core && python -m unittest tests.unit.test_desktop_requests -v`。
- [x] 1.2 在 `desktop_requests.py` 增加短期 Desktop 会话注册表（`<global>/desktop-sessions/<session_id>.json`、token 校验、会话创建/校验/结束与未决 prompt 清理）并更新 `list_requests` 支持按 `session_id` 过滤。验证：`cd hek-core && python -m unittest tests.unit.test_desktop_requests -v`，覆盖手动 CLI 无会话返回 `desktop.channel-unavailable`、会话结束取消 pending、过期返回 `expired`。
- [x] 1.3 在 `hek-core/src/hek_core/mcp/tools.py` 注册 `hek_ask_user`，从 MCP 进程环境读取会话 ID/token 并调用 Core；扩展 `hek_desktop_request_status/list/cancel` 对 `user.prompt` 状态的支持，并更新 MCP 工具描述与工具清单测试。验证：`cd hek-core && python -m unittest tests.unit.test_mcp tests.unit.test_events -v`。

## 2. Desktop 会话、选择弹窗与宿主

- [x] 2.1 扩展 `hek-desktop/src/hek_desktop/services/desktop_request_service.py`：新增 `create_session` / `end_session`、按会话列取 `user.prompt`、`answer_user_prompt` / `cancel_user_prompt` / 过期处理封装，保持 Qt-free 与 Core 模块延迟导入。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k desktop_request -v`。
- [x] 2.2 新增 `components/desktop_requests/choice_dialog.py` 与 `prompt_body` 扩展分发：支持 `confirm`、`single` radio、`multi` checkbox、选项描述/滚动、最少/最多选择约束、取消与超时展示、中英 `retranslate()`；仅发出结果/取消意图，不访问 Core。验证：新增离屏测试 `desktop_user_prompt_dialog_*`。
- [x] 2.3 新增 `components/desktop_requests/prompt_host.py`：按 `session_id` 接收事件/启动轮询串行消费 `user.prompt`，将结果或取消写回 `DesktopRequestService`，处理超时/会话停止清理；同会话同时只展示一个弹窗。验证：新增离屏测试 `desktop_user_prompt_host_*`。
- [x] 2.4 更新 `pages/request_flow.py`：跳过 `user.prompt` 请求并保持现有 `onboarding.install` / `approval.apply` 行为与 `PendingRequestFlow` 回归测试。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k request -v`。

## 3. 终端宿主接入与指引

- [x] 3.1 更新 `components/terminal/panel.py` 与会话注入路径：支持合并额外环境变量并传入 PTY；在 `components/onboarding/wizard.py` 和 `components/upgrade/dialog.py` 启动 Agent 终端前创建 Desktop 会话、注入 `HEK_DESKTOP_SESSION_ID`/`HEK_DESKTOP_SESSION_TOKEN`、启动 `PromptHost`，停止/关闭/失败时结束会话并清理宿主。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k desktop_user_prompt -v` 与相关 onboarding/upgrade 测试通过。
- [x] 3.2 更新 Agent 侧指引与文案（`hek-core/assets/engineering/SKILL.md`、onboarding handoff/prompt、`i18n.py` 中英文）说明：在有效 Desktop 会话需要用户选择时使用 `hek_ask_user`，手动 CLI/不可用通道回退，不把 `user.prompt` 用于审批/初始化等受保护操作；为 Desktop 选择弹窗补齐 i18n。验证：相关 i18n/提示词测试与 `python -m unittest tests.unit.test_mcp` 通过。
- [x] 3.3 补充/更新 `docs/desktop-v2-ui.md` 或相关设计文档，记录终端宿主、PromptHost/ChoiceDialog 分层与手动 CLI 默认禁用及工程设置扩展点。验证：人工检查文档与代码路径一致。

## 4. 回归与收口

- [x] 4.1 运行 Core 全量测试 `python -m unittest discover -s hek-core/tests -t hek-core`，确保无回归并修复失败。
- [x] 4.2 运行 Desktop 全量离屏测试 `cd hek-desktop && python -m unittest tests.test_gui_offscreen`，确保新弹窗/宿主/onboarding/upgrade/request-flow 测试全部通过。
- [x] 4.3 运行 `openspec validate add-desktop-user-prompts --strict --no-interactive`，确认变更与 specs 校验通过，将本任务清单勾选完成并同步版本号（Core/Desktop 按规则）。
- [x] 4.4 修复终端空闲提示误判导致 OpenCode 等 Agent 输出期间提前结束终端的问题：仅将底部裸输入框识别为 idle，排除 `> build · model` 回合头，并在 upgrade 检查成功但终端仍运行时等待屏幕稳定后再结束。验证：`cd hek-desktop && python -m unittest tests.test_gui_offscreen -k terminal_prompt -v`、`-k upgrade_opencode -v`、`-k upgrade_idle_check_waits -v` 通过。
