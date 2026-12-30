# Design

## Design Summary

本设计为 `add-prompt-recommendations` 创建独立 P2 交互协议能力：在现有 `engine/desktop_requests.py` 的会话绑定 `user.prompt` 队列、`ChoiceDialog`、`SessionWorkspacePanel` 待处理表单及 `single/multi/text/form/confirm` + 自定义输入基础上，增加 **`purpose` 审批边界、`waiting_policy`（required / optional+recommendation）、服务端固定截止时间、用户提交优先/超时采用推荐、`response_source` 审计、首答幂等投递**。

借鉴 `D:\project-personal\linksense` 的 `docs/development/interactive-form-waiting.md`（`waiting_policy`、推荐答案、必答/可选、审批不能自动通过、超时来源、幂等投递）但独立实现 Python/PySide6 文件队列，不复制 CPAL-1.0 源码或 Web 技术栈。所有校验/超时/答案固定/来源/幂等由 Core 权威；Desktop 只展示推荐/倒计时/来源并提交用户意图。

## Scope and Constraints

- In scope:
  - Core `user.prompt` 可选 `purpose`（`input|approval` 默认 input）、`waiting_policy`（required 默认，或 optional + mandatory `recommendation`）、按 kind 校验推荐值、服务端固定有界 `expires_at`、拒绝 approval 与 optional/推荐/default 混用、保护受保护操作不由 `user.prompt` 替代。
  - 到期解析/超时自动采用推荐、用户先答优先、首答事务固定、`response_source`（`user|timeout_recommendation`）、重复/延迟提交/重复扫描/投递失败重试幂等、取消/过期/停止不投递、decision/audit/status 字段。
  - Desktop ChoiceDialog/SessionWorkspacePanel 推荐展示/预填可编辑/`使用推荐答案`/倒计时/到期后禁用/来源显示/审批不可跳过/关闭重开 pending 状态/错误与草稿保留/异步 Controller。
  - MCP/API/contracts/diagnostics 兼容与测试。
- Out of scope:
  - 不实现 P0 配置向导、P1 审查工作台/批注、P3 全量输入草稿/IME 统一规则（独立变更）；不新增外部服务调用、真实后台队列/数据库/多租户、不改变受保护 Desktop-GUI-only 流程（`skill.create`/`skill.update`/onboarding/upgrade 等仍用专用请求）；不新增 UI 测试套件。
- Constraints:
  - Core Python 3.11+ 零第三方依赖；复用现有 request 队列/文件原子写/锁/`utc` 时间/`contracts.validate`/事件/审计；不新增数据库迁移。
  - Desktop 遵守 `docs/desktop-v2-ui.md` 分层：组件只发意图信号、控制器/services 异步语义、Qt-free `DesktopRequestService` 懒调用 Core；无硬编码文案、中英文 i18n + `retranslate()`；组件不直接改请求文件/自行超时。
  - 审批/受保护操作边界严格：`purpose: approval` 仅适用于允许通用提示确认的非受保护交互；受保护操作不得用 `user.prompt` 作为替代；可选/推荐/超时/取消/系统事件永不算审批。
  - 推荐值必须满足现有 kind 字段/选项/数量/`custom`/长度约束；服务端 deadline 固定且客户端无法延长；超时/用户竞争/重复提交/投递失败不产生双答案/重复推进。
  - 旧请求（无新字段）默认 `purpose: input`、`waiting_policy: required`，旧结果/status/envelope/MCP/API 语义不变；不保存无关 Secret。
- Assumptions:
  - `add-desktop-user-prompts` 的 `user.prompt` 队列/session 绑定/kind 校验/Desktop 展示/ChoiceDialog/SessionWorkspacePanel 已存在；`single/multi` 已支持自定义内容（见最近实现）。
  - HEK 本地无独立 daemon，默认通过 Core 在 `list_requests`/`get_request`/`list_session_prompts`/status/API 等确定性读取入口触发到期解析（可重入、低开销、幂等），保证 Desktop 轮询或 Agent/MCP 查询时完成超时处理；如未来有后台调度只调用同一解析函数，不改协议。

## Current State

- Entry points:
  - `hek-core/src/hek_core/engine/desktop_requests.py`：`OPERATIONS`/`SESSION_BOUND_PROMPT_OPERATIONS`、`_validate_user_prompt`、`USER_PROMPT_KINDS`、`_validate_user_prompt_options`、`_validate_prompt_form_fields`、`_validate_user_prompt_result`、`create_request`/`list_requests`/`get_request`/`decide_request`/`_transition`、session 绑定与过期逻辑（`_utc_after`/`_is_expired`），当前已有 `allow_custom`/`custom` 结果支持；无 purpose/waiting_policy/recommendation/response_source/到期自动采用。
  - `hek-core/src/hek_core/mcp/tools.py`：`hek_ask_user` / `hek_desktop_request_status/list/cancel` 等提示/MCP 表面；`api/server.py`：WebSocket/RPC 访问请求/Desktop 方法。
  - `hek-desktop/src/hek_desktop/components/desktop_requests/choice_dialog.py`：`confirm/single/multi/text/form` 原生对话框（单选/多选/自定义输入、表单字段校验、提交/取消）；`components/session_workspace.py`：待处理 `single/multi` 卡片+提交；`pages/agent_session_controller.py` 轮询/回答/解决事件；`services/desktop_request_service.py` 列表/回答/取消/过期调用；`pages/conversation_runtime.py` question 事件/已解决展示。
  - `hek-core/tests/unit/test_desktop_requests.py`、`test_agent_protocol.py`、`test_mcp.py`、`test_api.py` 覆盖现有 prompt 生命周期/结果校验/取消/过期。
- Current owners: Core `desktop_requests` 拥有 prompt 参数/结果校验、队列持久化、session 绑定、状态转换/过期/事件；Core MCP/API 负责协议适配；Desktop 组件拥有展示/用户意图；`AgentSessionController`/`WorkspaceChatController`/`DesktopRequestService` 拥有轮询/回答/取消/事件展示。
- Evidence: `openspec/changes/add-desktop-user-prompts/**`、`docs/desktop-v2-ui.md`、`hek-core/src/hek_core/engine/desktop_requests.py`、`hek-desktop/src/hek_desktop/components/desktop_requests/choice_dialog.py`、`components/session_workspace.py`、`pages/agent_session_controller.py`、`tests/unit/test_desktop_requests.py`。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    subgraph Agent
        MCP[hek_ask_user / helper]
    end
    subgraph Core
        Req[desktop_requests.py\nvalidate purpose/waiting_policy/recommendation\nfixed expires_at]
        Resolver[due optional prompt resolver\nlock + first-answer freeze + source]
        Store[(global request queue\nreq JSON + events)]
        Audit[skill_audit / decision events]
        MCP --> Req
        Req --> Store
        Req --> Resolver
        Resolver --> Store
        Resolver --> Audit
    end
    subgraph Desktop
        Svc[DesktopRequestService\nlist/answer/cancel/expire]
        Poll[AgentSessionController / SessionWorkspacePanel\npoll + pending forms]
        Choice[ChoiceDialog]
        Canvas[SessionWorkspacePanel]
        Svc --> Req
        Poll --> Svc
        Choice --> Svc
        Canvas --> Svc
        Poll --> Choice
        Poll --> Canvas
    end
```

边界：Core 是 prompt/等待策略/deadline/超时答案/首答/来源/幂等的唯一权威；Desktop 只展示推荐/倒计时/来源并提交用户选择/自定义内容，不自行计时写入答案/不修改 deadline；受保护操作专用请求（`skill.create`/`skill.update`/onboarding/upgrade）与通用 `user.prompt` 保持隔离。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `engine/desktop_requests.py` | `user.prompt` 参数校验 purpose/waiting_policy/recommendation、固定 deadline、结果校验含 source、到期解析、锁/首答事务、幂等投递状态、取消/过期/审计事件、旧请求兼容 | `kernel.versioning`、`contracts.validate`、events、`skill_audit`? | Desktop 显示/计时器提交、直接执行外部调用 | modify |
| `contracts/schemas/*` / `contracts/diagnostics.yaml` | 如新增/扩展 prompt 契约/诊断（approval optional/default/推荐无效、policy 非法、source 等）并登记 remedy；兼容旧契约 | 现有 validate | 协议外行为 | modify（如需） |
| `mcp/tools.py` / `api/server.py` | `hek_ask_user`/request status/list 及 API 对可选 purpose/waiting_policy/recommendation/response_source 的接收/返回增量；触发到期解析/兼容旧 envelope | `desktop_requests` | 绕过 session/校验/审批边界直接写结果 | modify |
| `skill_audit.py` / events | 记录 prompt 创建/回答/超时来源/决定/投递结果审计元数据（request/kind/purpose/status/source/deadline/timestamps，无无关 secret） | 现有事件/审计 | 保存完整表单敏感数据/无关 secret | modify |
| Desktop `components/desktop_requests/choice_dialog.py` | 推荐 banner/预填可编辑/使用推荐答案/倒计时/超时后禁用/来源显示/审批必答/错误保留/键盘/`retranslate()`；只发 `answer_submitted`/取消等意图信号 | Qt/theme/i18n/metrics | 调服务、自己定时采用、改 Core deadline | modify |
| Desktop `components/session_workspace.py` | 待处理 `single/multi/text/form`/optional 推荐/倒计时/来源/审批展示与提交意图；已解决事件显示来源/推荐值；只发信号 | Qt/theme/i18n/metrics | 调服务/写 Core、自己自动超时 | modify |
| Desktop `pages/agent_session_controller.py` / `services/desktop_request_service.py` / `pages/workspace_chat_controller.py` | 轮询 pending（触发 Core due 解析）、展示/回答/取消/过期、source/status 事件、关闭重开恢复 pending、异步序号/错误 | `DesktopRequestService`、async_task、i18n | 自行计算 deadline 答案/篡改请求 | modify |
| `i18n.py` / `ui/style.py` | 推荐/倒计时/来源/审批/超时/错误等中英文文案与状态样式、`retranslate()` | language/theme | 外部 Skill 文案 | modify |

## Runtime Flows

```mermaid
sequenceDiagram
    participant A as Agent/MCP
    participant R as desktop_requests (Core)
    participant T as Due Resolver (Core)
    participant S as DesktopRequestService
    participant D as ChoiceDialog / SessionWorkspacePanel
    participant U as User

    A->>R: create user.prompt(kind, purpose, waiting_policy, recommendation, fields/options)
    R->>R: validate purpose/policy/recommendation + fixed expires_at
    alt invalid/approval+optional/etc
        R-->>A: request.params-invalid (no record)
    else valid
        R-->>A: pending request with deadline/recommendation/source defaults
        D->>S: poll pending (also calls list/get => resolves due optional)
        S->>R: list/get pending prompts for session
        R->>T: process due optional prompts (if any)
        R-->>S: pending with recommendation/deadline/purpose
        S-->>D: show prefilled/editable recommendation + countdown
        alt user submits before deadline
            U->>D: edit/accept recommendation -> submit
            D->>S: submit(answer, request id)
            S->>R: decide_request answered(status, result, actor)
            R->>R: lock + freeze first answer/source=user
            T->>R: later timeout pass
            R-->>T: already resolved -> no-op
        else deadline expires unanswered (optional)
            T->>R: resolve due optional with persisted recommendation
            R->>R: freeze answer/source=timeout_recommendation + event/audit
            R-->>T: resolved once
            D->>S: next poll sees answered/source
            S-->>D: show timeout-recommended resolved state, disable late submit
        end
        R-->>A: status/list returns result + response_source; delivery retries idempotent
    end
```

失败分支：invalid/incomplete recommendation 创建前拒绝；approval/required 永不自动超时采用；迟到/重复提交不覆盖首答；投递失败保留答案并用原 request id 重试且不重放 turn；取消/过期/停止不投递；关闭/重开 UI 恢复 pending/已解决状态不自动提交。

## Interfaces and Data

- Inputs / outputs:
  - `user.prompt` 可选参数（旧调用无需提供）：
    - `purpose: "input" | "approval"`（默认 `"input"`）。
    - `waiting_policy`: `"required"`（默认）或 `{"kind":"optional","recommendation": <recommendation>}`（可规范化存储；必要时兼容顶层 `recommendation` 但规范输出统一结构）。
    - `recommendation` 按 kind 结构：
      - `confirm`: `{"confirmed": true|false}`（`approval` 禁止）
      - `single`: `{"selected":[option_id]}` 或 `{"selected":[],"custom":"..."}` / 合法 selected+custom 组合（遵循 `allow_custom`/existing result validation）
      - `multi`: `{"selected":[...], "custom"?: "..."}` 满足 `min_selected/max_selected`（有 custom 可按既有规则放宽 min）/唯一/选项合法
      - `text`: `{"text":"..."}` 非空且 ≤ `max_length`
      - `form`: `{"values": {field_id: value...}}` 满足全部字段 required/选项/类型/长度/数字范围（可复用 `_validate_form_result`/字段校验）
    - 可选服务端 `expires_at` 仅创建时计算：optional 默认 180s（可配置有界如 30–3600 秒，记录规范化）、required 沿用既有 prompt timeout/会话规则；客户端不可传入延长/修改 deadline（如接受 timeout_seconds 仅创建时校验上限）。
  - 结果/状态新增：
    - 结果对象在现有 `kind`/`selected`/`custom`/`confirmed`/`text`/`values` 基础上记录 `response_source: "user" | "timeout_recommendation"`（或作为 request/decision 顶层字段，兼容旧结果无该字段视为 legacy/user）；`decided_by`/source/audit 区分用户与 timeout system actor。
    - 请求/decision/status/audit 新增 `purpose`、`waiting_policy`（含 recommendation 或摘要）、`response_source`、固定 `expires_at`、answered_at/source metadata；不保存无关 secret。
    - `list_requests`/`get_request`/`list_session_prompts`/status 接口返回兼容字段（可选），命中 pending optional 到期时先执行 one-time resolution 再返回 resolved answer/source。
  - 到期解析函数（例如 `resolve_due_prompt_timeouts(root: Path | str | None = None) -> dict/...`）：可重入/幂等；锁住单请求/目录；选择 `status=pending`、purpose!=approval、waiting_policy.kind==optional、`expires_at<=now` 的请求；用既有校验确认 recommendation 仍合法；事务写 answered + result+response_source=timeout_recommendation + decision/event/audit；重复调用 no-op；与用户 `decide_request` 竞争时锁后只允许首个转换成功（另一侧返回 request.not-pending/expired）。
- Validation and errors:
  - 创建校验：未知参数拒绝；policy/purpose 非法、approval+optional/default/推荐组合、recommendation 缺失/缺失字段/非法选项/越界/超长/违反 allow_custom 等返回 `request.params-invalid` 且不创建记录。
  - 回答校验：沿用 `request.result-invalid`/`request.status-invalid`；超时/迟到/重复回答返回 `request.not-pending`/`request.expired` 不覆盖；投递失败记录/保留已固定答案（可重试元数据），不把失败伪装成未回答；取消/过期无自动答案。
  - 诊断/审计复用现有 code/level 格式，新增 code（如需）登记 `contracts/diagnostics.yaml` 与 remedy；无 stack trace/secret。
- Persistence / schema:
  - 请求记录 JSON 扩展可选字段（purpose/waiting_policy/recommendation/response_source/source/delivery 状态等），向后兼容旧记录读取（缺省 input/required，旧无 source 视为 legacy/user）；原子写沿用 `_write_record`/临时替换/路径校验；不新增数据库迁移、不写项目事实/Skill 包。
  - 到期解析只依赖请求记录持久化，不依赖 Desktop 页面内存；桌面关闭后重新 poll/status 仍能得到 resolved/source。
- Compatibility:
  - 旧 `user.prompt` 请求（无新字段）/旧 result/旧 status/MCP/API/CLI/ChoiceDialog/SessionWorkspacePanel 行为保持兼容；`allow_custom`/custom、单选多选、confirm/expired/cancel 语义不变；受保护 `skill.create/update`/onboarding/upgrade 专用流程不被 `user.prompt` 替代。

## Quality and Operations

- Security and permissions:
  - `purpose=approval` 仅允许 required、无推荐/默认/跳过/超时自动；受保护操作边界不变；推荐值经严格 schema/字段校验；session/project root 绑定保持；取消/拒绝/过期/会话结束不得被解释为批准；响应/审计不回显无关 secret；不把表单敏感数据写入额外日志。
  - Timeout resolver 仅执行 Core 内部受控答案固定；不接受分布式/伪造 actor 覆盖已固定答案；迟到提交 fail-closed。
- Reliability:
  - 首答事务固定 + 锁；password 无；重复 `decide_request`/timeout scan/投递重试幂等，使用同 request id，不重复推进/重放 Agent turn；关闭/重开 UI 恢复 pending/answered 状态；required 不因 deadline 生成答案；optional recommendation 固定持久化；页面重载不清状态；无 UI/heartbeat 时 status/list 触发解析；旧 pending 请求过期/取消语义不变。
- Observability:
  - request/decision/audit 记录 request id、kind/purpose/status/source、policy kind、deadline、answered_at、delivery attempt/result（无 secret/无关内容）；诊断可定位参数/字段/超时/原因；旧 event 格式增量兼容。
- Performance and capacity:
  - 推荐/表单大小沿用现有边界（options ≤50、fields ≤20、text ≤4000、`MAX_PROMPT_*`），到期扫描只在读取/轮询入口限量处理 pending 请求（如单次限制/索引按 expires_at 过滤）；不新增后台常驻进程；Desktop 倒计时基于服务端 deadline 本地显示，不频繁重写请求。
- UX / accessibility:
  - 推荐明确展示（banner/说明/预填）且可编辑，提供“使用推荐答案”；optional 显示倒计时，到期后禁用输入并显示超时采用来源；approval 强调必须显式确认、无跳过/推荐默认；错误/加载/提交状态保留草稿；关闭/重开恢复；键盘/焦点/窄屏/长译文换行/`retranslate()`；组件只发意图信号。

## Delivery and Rollback

- Implementation order:
  1. Core prompt 参数/purpose/waiting_policy/recommendation/deadline 校验 + 兼容字段/诊断（`contracts/schemas` 按需） + `desktop_requests` 结果/source/到期解析/事务幂等 + audit/events。
  2. MCP `hek_ask_user` / API/status/list 增量兼容字段与触发到期解析；引入 `tests/unit/test_prompt_recommendations.py` 及更新 `test_desktop_requests/test_mcp/test_api/test_contracts`。
  3. Desktop ChoiceDialog/SessionWorkspacePanel 推荐/倒计时/使用推荐/审批/来源/关闭重开/错误保留 + controller/service 轮询/状态/异步/i18n/style。
  4. 文档、版本递增、Core 全量测试 + Desktop compileall/离屏冒烟 + OpenSpec 校验。
- Migration / rollout:
  - 无数据库/项目事实迁移；请求记录新字段可选，旧记录默认 input/required、旧无 source 视为 legacy/user；Core 先发布（新参数可选、旧调用兼容、仅新 optional 请求启用到期解析），Desktop 后发布推荐/倒计时 UI；旧 Desktop 忽略新字段、旧 Core 回滚前需清理带新字段的 pending prompt 或保留新 Core 直至无 pending 新格式请求（旧 Core `_validate_user_prompt` 可能拒绝未知字段）。
- Rollback:
  - Desktop 回滚隐藏推荐/倒计时/来源 UI，旧 ChoiceDialog/待处理卡片继续处理旧字段；已 resolved 的推荐答案/来源记录保留为历史结果；Core 回滚删除/忽略新增可选字段与到期解析、恢复旧校验/文案/诊断，保留旧请求结果/审计，不修改已安装 Skill/项目事实；回滚前清理 pending 新字段请求/取消到安全状态。
- Stop conditions:
  - 若 approval 可被 optional/推荐/默认/超时/取消/系统触发视为批准，或 `user.prompt` 可替代受保护操作 → 停止发布。
  - 若 optional 到期/用户提交/重复/投递重试可产生覆盖首答、双答案、重复推进 Agent turn、延长期限或返回无效推荐 → 停止发布。
  - 若旧 prompt 请求/结果校验/取消过期/MCP/API 行为回归，或推荐/审计泄露无关 secret/内部数据 → 停止发布。

## Decisions and Alternatives

### D1: `purpose`/`waiting_policy`/`recommendation` 作为 Core 校验的可选扩展，保持旧 prompt 默认 required/input
- Choice: 在 `desktop_requests._validate_user_prompt` 中增量接受可选字段；approval 仅允许 required 且拒绝 defaults/recommendation/optional；optional 必须有按 kind/schema 完整合法的 recommendation；旧请求缺省 input/required。
- Reason: 兼容现有大量 `user.prompt` 调用/结果/状态；把审批/推荐约束放 Core 避免 UI 绕过；推荐答案复用现有 kind/form 校验，减少第二套规则。
- Alternatives: 新增独立 prompt 类型/接口（碎片化/迁移成本）；只在 Desktop 校验推荐/审批（不可信/易绕过）；允许 approval optional（授权语义危险）。
- Consequences: 需要 kind-specific recommendation 校验/错误码；旧结果无 source 兼容；受保护流程边界需在 spec/测试明确。
- Owner: `engine/desktop_requests.py`、Desktop ChoiceDialog/SessionWorkspacePanel。

### D2: 服务端固定 deadline + 确定性入口触发到期解析，不依赖独立 daemon
- Choice: optional prompt 创建时由 Core 生成固定有界 `expires_at`；`list_requests`/`get_request`/`list_session_prompts`/status 等读取入口可重入触发 `resolve_due_prompt_timeouts`，在锁/事务中固定推荐答案/来源。
- Reason: HEK 本地无后台服务进程；Desktop 轮询 + Agent/MCP status 查询已覆盖用户等待与离线场景；核心逻辑可被未来调度器复用，协议不变；不能依赖关闭页面/本地计时器自动提交。
- Alternatives: Desktop 端 timer 超时本地提交推荐（关闭/崩溃即失效且可被篡改）；引入新 daemon/队列（违反本地零依赖/复杂度）；required 也超时自动采用（审批/必答语义错误）。
- Consequences: 若完全没有读取/轮询，超时落盘延迟到下一次读取（文档/语义明确）；需要多次调用幂等/无副作用测试；deadline 不可由读取/重开延长。
- Owner: `engine/desktop_requests.py`、`services/desktop_request_service.py`、MCP/API 读取路径。

### D3: 首答事务固定 + `response_source` 记录 + 投递幂等，不重放 turn
- Choice: 用户提交与超时解析竞争时用 Core 锁/状态转换保证仅首个合法答案成功；结果/请求/决定/审计记录 `response_source`（user/timeout_recommendation）与来源时间戳；投递失败保留答案、用同一 request id/投递记录重试，不重新开始/重放 Agent turn。
- Reason: 防止双答案/覆盖用户/超时重试重复推进；来源让 UI/审计可区分用户与系统行为；与现有 desktop request 队列/回答方法兼容。
- Alternatives: 无条件覆盖最后写入（用户/超时竞争错误）；超时失败重新生成答案/请求（时序/审计混乱）；不记录 source（无法审计/UI 无法解释来源）。
- Consequences: 请求记录/decision/event 增加字段；需要幂等投递状态/锁；旧记录缺 source 视为 legacy/user；调用方需按 status/source 解释。
- Owner: `engine/desktop_requests.py`、events/`skill_audit.py`、Desktop request 展示。

### D4: Desktop 推荐/倒计时只做展示与意图，审批/超时禁用迟到交互，关闭重开依赖 Core 状态
- Choice: ChoiceDialog/SessionWorkspacePanel 按 Core 返回的 recommendation/deadline/purpose/status/source 展示与收集答案；`使用推荐答案` 是显式用户提交（source=user）；到期后显示超时采用结果/来源并禁用迟到覆盖；关闭/重开重新读取 pending/answered 状态，不自动提交草稿。
- Reason: 避免 UI 成为第二个超时/答案权威；用户明确采用推荐与系统超时采用在来源上区分；关闭/重开与后台 Agent 等待解耦；旧对话框/卡片行为可渐进增强。
- Alternatives: UI 到点自动提交推荐（source/安全/关闭失效问题）；审批也允许“使用推荐/跳过”（授权漏洞）；把表单状态只放组件内存（关闭丢失/与后台不一致）。
- Consequences: 组件需处理倒计时/到期/来源/审批/推荐预填/草稿保留/错误与 `retranslate()`；控制器轮询/回答/序列匹配；P3 的输入草稿规则后续复用但不阻塞本变更。
- Owner: `components/desktop_requests/choice_dialog.py`、`components/session_workspace.py`、`pages/agent_session_controller.py`、`services/desktop_request_service.py`。

### D5: 不新增 Desktop UI 测试套件，Core 状态/竞争/幂等 + compileall + 临时离屏脚本
- Choice: Core prompt 校验/推荐/审批/到期/竞争/重复/投递幂等/审计用 `test_prompt_recommendations.py` + 既有 request/MCP/API/contract tests；Desktop 用 `compileall` 与 `QT_QPA_PLATFORM=offscreen` 临时脚本构造 `ChoiceDialog`/`SessionWorkspacePanel`/控制器验证推荐/倒计时/来源/审批/关闭重开；人工冒烟。
- Reason: 遵循已移除 Desktop UI 测试目录的约定；把关键状态/约束放 Core 提高覆盖率；离屏脚本验证交互信号。
- Alternatives: 新增 Desktop UI 测试套件（违反约定）；只编译不验证（推荐/倒计时/来源/兼容回归）。
- Consequences: 需维护临时脚本/验证记录；组件保持简单/状态外置。
- Owner: Core tests、Desktop components/controllers、docs/desktop-v2-ui.md。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| purpose/approval 规则与受保护边界 | unit/contract | `python -m unittest hek-core/tests/unit/test_prompt_recommendations.py hek-core/tests/unit/test_desktop_requests.py hek-core/tests/unit/test_contracts.py -v` | approval 拒绝 optional/default/推荐；取消/超时/拒绝非批准；受保护操作不可替代 |
| recommendation 校验/固定 deadline/旧请求兼容 | unit | `python -m unittest hek-core/tests/unit/test_prompt_recommendations.py hek-core/tests/unit/test_desktop_requests.py -v` | 各 kind 合法推荐通过、非法/缺失/越界拒绝；deadline 固定不可延长；旧请求默认 required/input |
| 超时采用/用户先答/重复与迟到/投递幂等/source | unit | `python -m unittest hek-core/tests/unit/test_prompt_recommendations.py hek-core/tests/unit/test_desktop_requests.py hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_api.py -v` | 用户先答优先 source=user；超时采用 source=timeout_recommendation；重复/迟到不覆盖；只推进一次；投递失败保留答案可重试 |
| Desktop 推荐/倒计时/使用推荐/来源/审批/关闭重开 | build/manual | `python -m compileall -q hek-desktop/src/hek_desktop` + `QT_QPA_PLATFORM=offscreen` 临时脚本构造 `ChoiceDialog`/`SessionWorkspacePanel`/控制器 | 编译 0；推荐预填可改/一键采用；倒计时/到期禁用；来源/审批显示；关闭重开恢复；中英文 |
| 旧 prompt/confirm/single/multi/text/form/custom/取消过期/MCP/API 兼容 | unit | `python -m unittest hek-core/tests/unit/test_desktop_requests.py hek-core/tests/unit/test_agent_protocol.py hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_api.py -v` | 既有测试通过，旧字段/结果/状态无回归 |
| 审计/诊断无 secret/字段完整 | unit/contract | `python -m unittest hek-core/tests/unit/test_prompt_recommendations.py hek-core/tests/unit/test_contracts.py -v` | audit/status/event 记录 source/purpose/status/deadline 无无关 secret；诊断有 remedy |
| 版本/快照/OpenSpec | unit/contract | 按改动 `python scripts/bump_version.py --core`/`--desktop`（或 `--all`）后 `python -m unittest hek-core/tests/unit/test_versioning.py hek-core/tests/unit/test_version_snapshot.py -v`；`openspec validate add-prompt-recommendations --strict --no-interactive` | 版本一致、快照同步、OpenSpec valid |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | LinkSense 为 CPAL-1.0；复制源码/文案/测试有许可证/归属风险 | 法律/合规 | 只借鉴交互协议/状态模型并独立 Python/PySide6 实现，不复制源码/文案/测试 | no |
| R2 | `purpose: approval` 与现有 `user.prompt` 不可替代受保护操作的边界被误解/放宽 | 权限绕过风险 | Spec/design/tests 明确仅用于允许通用提示确认的非受保护场景；`skill.create/update`/onboarding/upgrade 等专用流程不可用 user.prompt 替代；approval 参数校验严格 | no |
| R3 | 无后台 daemon 时 optional 超时仅在读取/轮询入口触发，可能延迟落盘或用户误以为已超时 | 等待体验/时序争议 | Desktop 轮询 + Agent status/list/MCP/API 读取触发可重入解析；文档/UI 以服务端 `expires_at` 为准；测试多次触发幂等；不依赖本地 timer 写答案 | no |
| R4 | 用户提交与超时解析/重复投递/网络重试竞争可能产生覆盖或重复推进 | 数据错误/重复执行 | Core 锁+事务固定首答与 source；重复/迟到 fail-closed；投递用同一 request id、失败保留答案不重放 turn；覆盖竞争/重复/失败测试 | no |
| R5 | 推荐答案校验遗漏某 kind/字段/custom/约束，导致非法自动答案 | 错误答案/字段约束冲突 | 复用现有 `_validate_user_prompt`/form/custom 校验与边界；各 kind 合法/非法用例；optional 创建前与到期执行前校验 | no |
| R6 | 旧请求缺省/旧记录缺 source/回滚到旧 Core 拒绝新字段 | 兼容/升级风险 | 新字段可选、旧记录兼容；Core 先发/旧 Desktop 忽略；回滚前清理 pending 新格式请求或保留新 Core；测试旧/新互操作 | no |
| R7 | Desktop 推荐/倒计时/来源/审批/关闭重开交互复杂且无 UI 测试套件 | UI 回归风险 | 组件只展示/发意图，状态/校验/到期在 Core；controller 序列/轮询；compileall+离屏脚本+人工冒烟；文案 i18n/retranslate | no |
| R8 | 推荐/表单/审计可能意外记录无关敏感内容或推荐文本过长 | 数据暴露/容量 | 推荐/表单沿用大小/数量上限；audit/status 只记录 source/kind/purpose/status/deadline/ids/结果摘要，不存无关 secret/完整敏感内容；测试检查 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [ ] C1 Confirm the recommended architecture and component boundaries in D1/D2/D3.
- [ ] C2 Confirm interface, data, compatibility, and migration choices in D1/D2/D3/D4（含 purpose/approval 边界、recommendation 结构、固定 deadline/到期触发、首答 source/兼容旧请求）.
- [ ] C3 Confirm delivery, rollback, verification, and accepted residual risks in D2/D3/D5/R1/R2/R3/R4/R5/R6/R7/R8.
- [ ] C4 Resolve every item marked as blocking in Risks and Open Questions（当前无阻断项）.
