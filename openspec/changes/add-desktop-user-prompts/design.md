# Design

## Design Summary

采用“Core 持久化请求队列 + Desktop 会话绑定 + Desktop 原生选择弹窗”的方案解决终端 Agent 需要用户确认/单选/多选时只能回到终端操作的问题。Core 在现有 `desktop_requests` 队列中增加通用 `user.prompt` 操作，通过 `kind` 区分 `confirm`、`single`、`multi` 并为未来 `text`、`form` 等类型保留扩展点；Desktop 在启动嵌入式终端时创建短期会话记录并向 PTY 注入会话环境变量，终端运行窗口（onboarding wizard、upgrade dialog 及未来终端页）挂载可复用的用户提示宿主，弹出原生选择对话框并把结构化结果写回请求。手动 CLI 会话默认没有有效 Desktop 会话，调用 `hek_ask_user` 时返回 `desktop.channel-unavailable` 并回退，不受弹窗打扰。

## Scope and Constraints

- In scope: Core `desktop_requests` 的 `user.prompt` 契约与 Desktop 会话注册/校验/清理、MCP `hek_ask_user` 与现有 desktop request 工具的状态兼容、Desktop 可复用选择弹窗与终端宿主、onboarding/upgrade 终端接入、Agent 指引更新、中英文案与测试。
- Out of scope: 终端屏幕解析与按键注入、Agent CLI 内置权限菜单接管、文本输入/表单弹窗的实际实现、工程设置中可写的手动 CLI 启用开关（本次只保留扩展点）、审批/初始化 apply 的权限模型变更。
- Constraints: Core 保持零第三方运行时依赖；Desktop 遵循 `docs/desktop-v2-ui.md` 的页面/组件分层、`async_task.submit` 与单调序号、全量 i18n `retranslate()`；所有持久化写入位于全局 HEK 目录或项目 `.hek` 既有位置，不向未初始化项目写入请求文件；手动 CLI 默认禁用，未知字段/未知 `kind` fail-closed。
- Assumptions: 当前只有 `OnboardingWizard` 与 `UpgradeDialog` 使用嵌入式终端；桌面有一个活动会话宿主的限制为同一会话同时只处理一个待处理 `user.prompt`；默认超时 600 秒；用户取消/关闭弹窗、会话结束均产生 `cancelled`，超时产生 `expired`，且不自动选择任何选项；工程设置扩展点后续由独立变更实现并复用当前会话校验入口。

## Current State

当前 Desktop 的嵌入式终端由 `components/terminal/panel.py` 与 `components/terminal/widget.py` 提供 PTY；onboarding wizard 与 upgrade dialog 启动 Agent CLI 后只能通过 `services/terminal_prompt.py` 的屏幕正则检测“等待权限”，由 `AgentRunMonitor.permission_changed` 驱动状态文本并聚焦终端，没有选项结构和原生选择界面。现有 `desktop_requests.py` 仅支持 `onboarding.install` 与 `approval.apply`，`PendingRequestFlow` 只挂载在 `WorkspaceOverviewPage`，无法在模态 wizard/upgrade 对话框之上消费新请求。

- Entry points: `hek-core/src/hek_core/engine/desktop_requests.py`、`hek-core/src/hek_core/mcp/tools.py`、`hek-desktop/src/hek_desktop/services/desktop_request_service.py`、`hek-desktop/src/hek_desktop/pages/request_flow.py`、`hek-desktop/src/hek_desktop/components/onboarding/wizard.py`、`hek-desktop/src/hek_desktop/components/upgrade/dialog.py`
- Current owners: Core 负责队列与 MCP 契约；Desktop `PendingRequestFlow` 与 `RequestDialog` 负责现有桌面请求；`TerminalPanel`/`AgentRunMonitor` 负责终端进程与权限状态检测。
- Evidence: `hek-core/src/hek_core/engine/desktop_requests.py`、`hek-core/tests/unit/test_desktop_requests.py`、`hek-desktop/src/hek_desktop/pages/request_flow.py`、`hek-desktop/src/hek_desktop/services/terminal_prompt.py`、`hek-desktop/tests/test_gui_offscreen.py`。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    Wizard[OnboardingWizard / UpgradeDialog] --> Host[PromptHost]
    Wizard --> Terminal[TerminalPanel / PTY]
    Terminal --> Agent[Agent CLI]
    Agent --> MCP[HEK MCP hek_ask_user]
    Host --> Service[DesktopRequestService]
    MCP --> Queue[Core desktop_requests user.prompt]
    Service --> Queue
    Host --> Dialog[ChoiceDialog confirm/single/multi]
    Dialog --> Host
    MCP --> Sessions[Core Desktop session registry]
    Wizard --> Sessions
    Service --> Sessions
```

`PromptHost` 只负责拉取/接收属于当前会话的 `user.prompt` 并驱动 `ChoiceDialog`；`DesktopRequestService` 封装 Core 调用；`ChoiceDialog` 只渲染确认/单选/多选并发出结果或取消意图；Core 队列与会话注册是唯一持久化权威。现有 `PendingRequestFlow` 继续处理通用 `onboarding.install` / `approval.apply`，并忽略 session 绑定的 `user.prompt`。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `engine/desktop_requests.py` | `user.prompt` 参数校验、会话注册/校验/清理、过期与状态流转、事件 | `global_dir`、`events`、`kernel.versioning` | Desktop UI、终端按键 | modify |
| `mcp/tools.py` | `hek_ask_user` 工具、桌面请求状态/列表/取消契约与错误码 | `desktop_requests` | UI 决策、审批权限 | modify |
| `services/desktop_request_service.py` | Desktop 侧会话创建/结束与 `user.prompt` 列表/应答/过期封装 | Core `desktop_requests` | 弹窗渲染、终端生命周期 | modify |
| `components/desktop_requests/choice_dialog.py` | 原生 `ChoiceDialog`，按 `kind` 渲染确认/单选/多选并校验选择约束 | Qt、i18n、style | Core 队列、会话管理 | add |
| `components/desktop_requests/prompt_host.py` | 可复用终端选择宿主：轮询/事件、单会话串行、超时关闭、写回结果 | `DesktopRequestService`、dialog | 业务审批、终端屏幕解析 | add |
| `pages/request_flow.py` | 忽略 session 绑定的 `user.prompt`，保持现有通用请求流程 | `DesktopRequestService` | 终端宿主会话弹窗 | modify |
| `components/onboarding/wizard.py`、`components/upgrade/dialog.py` | 启动终端时创建会话、注入环境变量、挂载/清理提示宿主 | `PromptHost`、`DesktopRequestService` | 选择语义与队列校验 | modify |
| `components/terminal/panel.py` | 透传环境变量给 PTY 进程 | `TerminalWidget` | 会话注册规则 | modify |

## Runtime Flows

```mermaid
sequenceDiagram
    participant U as User
    participant D as OnboardingWizard / UpgradeDialog
    participant H as PromptHost
    participant S as DesktopRequestService
    participant Q as Core desktop_requests
    participant A as Agent CLI
    participant M as HEK MCP
    D->>S: create_session(project_root, kind, workspace_id)
    S->>Q: write desktop-sessions/session.json
    D->>D: start PTY with HEK_DESKTOP_SESSION_ID/TOKEN
    A->>M: hek_ask_user(kind, title, message, options, min/max)
    M->>Q: validate session + create user.prompt
    Q-->>H: desktop_request event / pending list
    H->>S: list pending user.prompt filtered by session_id
    H->>U: ChoiceDialog (confirm/single/multi)
    U->>H: submit selection or cancel
    H->>S: answer_user_prompt(request_id, result) / cancel
    S->>Q: decide_request -> answered/cancelled
    A->>M: hek_desktop_request_status(request_id)
    M-->>A: status + result
    D->>S: end_session(session_id)
    S->>Q: cancel remaining pending prompts + remove session file
```

失败分支：无效/缺失会话或无会话文件返回 `desktop.channel-unavailable`；请求非法参数返回 `request.params-invalid` 且不落盘；用户取消写 `cancelled`；超时写 `expired`；会话结束取消未决请求并移除会话记录；写回失败保留 pending，宿主在下次事件/轮询中重试或显示错误，不伪造选择。

## Interfaces and Data

- `user.prompt` 参数对象（`desktop_requests.create_request` 的 `params`）：
  - `kind`: required，首期枚举 `confirm` / `single` / `multi`，未来扩展为注册表。
  - `title`: required，非空字符串，最大 200 字符；`message`: optional，最大 2000 字符。
  - `options`: `single`/`multi` required，非空数组最多 50 项；每项 `{id, label, description?, default?}`，`id` 匹配 `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$` 且唯一，`label` 非空 ≤200，`description` ≤500，`default` 布尔；`confirm` 不允许 `options`。
  - `min_selected` / `max_selected`: 仅 `multi` 允许，整数，`0 <= min_selected <= max_selected <= len(options)`，缺省为 `0` 和 `len(options)`。
  - `timeout_seconds`: optional，整数 10–3600，默认 600。
- 请求记录顶层字段：复用现有 `schema_version / request_id / operation / status / project_root / requester / params / created_at / updated_at / decided_at / decided_by / result / error`，`user.prompt` 增加 `session_id` 与 `expires_at`。
- 结果对象：`confirm` 为 `{"kind":"confirm","confirmed":true}`；`single` 为 `{"kind":"single","selected":["option-id"]}`；`multi` 为 `{"kind":"multi","selected":["a","b"]}`。结果结构允许未来增加 `values`、`form_data` 等字段。
- 状态与错误：现有 `onboarding.install` / `approval.apply` 继续使用 `pending / approved / rejected / failed / cancelled`；`user.prompt` 使用 `pending / answered / cancelled / expired / failed`；未知或跨操作状态返回 `request.status-invalid`；手动 CLI/过期会话返回 `desktop.channel-unavailable`。
- Desktop 会话：`<global>/desktop-sessions/<session_id>.json` 保存 `schema_version`、`session_id`、`token`、`project_root`、`workspace_id`、`kind`、`created_at`；会话 ID 形如 `ds-...`；PTY 环境变量为 `HEK_DESKTOP_SESSION_ID`、`HEK_DESKTOP_SESSION_TOKEN`，Desktop 启动子进程时与 `os.environ` 合并，不替换基础环境。
- MCP：新增 `hek_ask_user`，参数包含 `path`、`kind`、`title`、`message`、`options`、`min_selected`、`max_selected`、`timeout_seconds`、`requester`；session/token 由工具进程环境读取而非 Agent 参数传入。返回现有 `api-envelope.v1` 包装的请求记录，附下一步轮询提示；`hek_desktop_request_status/list/cancel` 增加 `user.prompt` 状态/操作支持。
- 持久化/版本：全局请求记录沿用 `REQUEST_SCHEMA_VERSION=1` 的向后兼容增量（新增 operation、顶层可选字段）；`_read_record` 接受 `user.prompt`；不迁移既有记录，历史记录无 `session_id`/`expires_at` 时按旧语义处理。
- 兼容性：现有 `PendingRequestFlow`、`RequestDialog` 与测试保持兼容；`PendingRequestFlow` 在过滤/打开请求时跳过 `user.prompt`，由终端宿主处理。

## Quality and Operations

- Security and permissions：session token 仅注入 PTY 并由 MCP 校验，手动 CLI 无有效会话返回 unavailable；`user.prompt` 仅承载业务选择，不改变 `approval.apply` / `onboarding.install` 的 GUI-only 通道与保护规则；输入字段长度/选项 ID 严格校验，请求文件位于全局目录，不向项目根写入。
- Reliability：每次会话只允许一个活动 `user.prompt` 展示（队列中多余的 pending 保持在队列中，按创建时间串行弹出或由 Core 拒绝同会话第二个 pending）；会话结束/超时/关闭弹窗均确定性收口；事件驱动主路径 + 启动时主动轮询作为兜底，不新增轮询定时器；过期判断按 UTC `expires_at` 幂等执行。
- Observability：沿用 `desktop_request` 事件（创建、decision、状态）并在记录中保存 `requester`、`session_id`、`decided_by`、`error`；测试断言状态流转与事件。
- Performance and capacity：请求记录沿用 `MAX_REQUEST_FILES=200` 上限；`list_requests` 按 session/status 过滤，单次请求选项最多 50 项，弹窗按需创建。
- UX / accessibility：弹窗展示标题/说明/选项描述，单选默认无选择，多选显示已选数量，提交按钮受最少/最多选择数约束；取消按钮始终可用；中英文 `retranslate()`；长选项列表可滚动；错误/超时给出可读提示且不自动选择。

## Delivery and Rollback

- Implementation order: Core `desktop_requests` + session registry（含单元测试）→ MCP `hek_ask_user`/状态契约（含 MCP 测试）→ Desktop `ChoiceDialog`/`PromptHost` 与会话服务（含离屏测试）→ OnboardingWizard/UpgradeDialog 接入与 `PendingRequestFlow` 过滤 → Agent 指引/文档/全量验证。
- Migration / rollout：无数据迁移；旧记录与旧客户端按原 operation 继续工作；新增 operation 在旧记录解析中不存在冲突；功能无独立 feature flag，手动 CLI 默认关闭即为安全默认。
- Rollback：回滚 Core `desktop_requests` 新 operation/会话注册与 MCP 工具，回滚 Desktop 弹窗/宿主接入及向导环境注入；已写入的全局请求记录可保留但不被新代码消费；无项目仓库持久化变更需迁移。
- Stop conditions: Core 单元测试或 MCP 测试失败、Desktop 弹窗测试失败、既有 `PendingRequestFlow`/onboarding/upgrade 回归失败、手动 CLI 会话意外获得 Desktop 弹窗或阻塞时停止交付。

## Decisions and Alternatives

### D1: 通用 `user.prompt` + `kind` 分发而非独立操作

- Choice: Core 使用单个 `user.prompt` 操作与可扩展 `kind`（首期 `confirm/single/multi`），校验/渲染/结果按 `kind` 分发，保留 `text/form` 扩展位。
- Reason: 复用会话绑定、超时、取消、事件、MCP 状态/取消与弹窗宿主，不重复造队列；未来扩展只增分支和内容组件。
- Alternatives: 为 confirm/single/multi 分别建 operation（队列与宿主逻辑重复，扩展成本高）；直接让 Agent 在终端读取（无法满足 Desktop 原生交互）。
- Consequences: 新 kind 需要更新校验与 UI 渲染注册，但协议与迁移边界稳定。
- Owner: `hek-core/engine/desktop_requests.py`、`hek-desktop/components/desktop_requests/`。

### D2: Desktop 终端会话绑定与环境变量注入

- Choice: 仅在 Desktop 启动的 PTY 会话创建短期会话记录并注入 `HEK_DESKTOP_SESSION_ID/TOKEN`；MCP 从环境读取并校验；手动 CLI 无有效会话返回 `desktop.channel-unavailable`；工程设置开关作为未来扩展点。
- Reason: 避免手动 CLI 被弹窗打断或阻塞；会话令牌由 Desktop 生成并仅在 PTY 环境可见，能区分多会话并支持会话结束清理。
- Alternatives: 只要 Desktop 开着就允许任意 CLI（无法控制手动开发场景）；在 MCP 工具参数里显式传 session id（Agent 可能伪造/误配）；直接跳过会话校验（风险高）。
- Consequences: 手动 CLI 默认不能使用 Desktop 选择；后续工程设置需在会话校验入口增加项目级策略解析。
- Owner: `desktop_requests.py` 会话注册、`desktop_request_service.py`、`wizard.py/upgrade/dialog.py`。

### D3: 可复用 `PromptHost` 挂载到终端运行窗口

- Choice: 新增 `PromptHost` 组件随 `OnboardingWizard` 与 `UpgradeDialog` 生命周期启停，按 `session_id` 过滤/消费 `user.prompt`；`PendingRequestFlow` 忽略 `user.prompt`；后续终端页面复用同一组件。
- Reason: 现有 wizard/upgrade 是模态 QDialog，依赖工作区概览页的 `PendingRequestFlow` 无法可靠显示确认框；按会话路由避免重复弹窗。
- Alternatives: 把所有请求都集中到主窗口全局队列（模态窗口遮挡和焦点处理复杂）；让 wizard 直接复用 `PendingRequestFlow`（会混入 approval/install 语义）。
- Consequences: 每个终端宿主需要显式 start/stop 与清理，但边界清晰且可测试。
- Owner: `hek-desktop/components/desktop_requests/prompt_host.py`、`wizard.py`、`upgrade/dialog.py`、`pages/request_flow.py`。

### D4: `user.prompt` 使用独立状态语义

- Choice: `user.prompt` 使用 `pending / answered / cancelled / expired / failed`，与 `onboarding.install` / `approval.apply` 的 `approved / rejected / failed` 通过 operation 区分校验；保留取消/超时不自动选择。
- Reason: “选择答案”不等于“批准操作”，独立状态更清晰且不改变现有审批语义。
- Alternatives: 复用 approved 表示已答（语义混淆）；只用 cancelled/rejected（无法区分超时与用户取消）。
- Consequences: MCP 状态枚举与测试需覆盖新状态；旧 operation 行为不变。
- Owner: `desktop_requests.py`、`mcp/tools.py`。

### D5: 受保护操作与普通选择隔离

- Choice: `user.prompt` 只允许业务性确认/选项，不用于 `approval.apply`、onboarding apply、Fitness/门禁等受保护决定。
- Reason: 保持审批中心与 GUI-only 安全边界，避免通过普通弹窗绕过审批/ Plan-Apply 流程。
- Alternatives: 用 user.prompt 统一所有确认（会削弱审批保护语义）。
- Consequences: 受保护操作继续走专用流程，Agent 指引需显式区分。
- Owner: `mcp/tools.py`、`assets/engineering/`、Core 文档与测试。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| Core `user.prompt` 校验、状态、超时、取消与会话清理 | unit | `cd hek-core && python -m unittest tests.unit.test_desktop_requests -v` | 新增 confirm/single/multi、无效参数、会话绑定、过期/取消测试全部通过 |
| MCP `hek_ask_user` 与状态/取消兼容 | unit | `cd hek-core && python -m unittest tests.unit.test_mcp tests.unit.test_events -v` | 工具暴露、手动 CLI 返回 `desktop.channel-unavailable`、事件流转通过 |
| Desktop 选择弹窗与 PromptHost 串行/超时/取消 | integration offscreen | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k desktop_user_prompt -v` | 单选/多选/确认、约束、超时、取消、宿主清理测试通过 |
| Onboarding/upgrade 模态终端接入与现有流程回归 | integration offscreen | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -v` | 全量离屏测试通过，现有请求流程不回归 |
| 综合分析 | manual / integration | `openspec validate add-desktop-user-prompts --strict --no-interactive` | change 校验通过，任务清单全部完成 |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 某些 Agent CLI 仍然通过自身 TUI 权限提示等待用户，不调用 MCP 工具 | 方案 A 无法覆盖 CLI 内置权限菜单 | 明确本变更范围仅覆盖 Agent 主动调用的结构化选择；后续以终端提示解析/原生 Hook 作为补充方案 | no |
| R2 | 模态向导关闭或崩溃时遗留 pending 请求 | Agent 永久等待或后续错误弹窗 | 会话结束/停止时自动取消未决请求；超时兜底过期；请求状态不可重复决定 | no |
| R3 | 多选列表很长或选项描述超出弹窗 | 可读性与可用性下降 | 弹窗内可滚动列表、限制字段长度并保留标题/说明/选项文本；离屏测试覆盖长列表 | no |
| R4 | 后续工程设置允许手动 CLI 时需要重新定义信任边界 | 需要新增配置项与文档 | 保持会话校验入口独立，未来只增加项目级策略解析，不改队列/工具/弹窗协议 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [x] C1 Confirm the recommended architecture and component boundaries in D1.
- [x] C2 Confirm interface, data, compatibility, and migration choices.
- [x] C3 Confirm delivery, rollback, verification, and accepted residual risks.
- [x] C4 Resolve every item marked as blocking in Risks and Open Questions.
