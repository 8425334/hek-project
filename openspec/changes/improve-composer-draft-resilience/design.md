# Design

## Design Summary

本设计为 `improve-composer-draft-resilience` 创建独立 P3 基础体验变更：提取轻量的**草稿/提交状态辅助**，并统一接入 Desktop 各输入/表单 surface（AgentDock 主输入、ChoiceDialog、SessionWorkspacePanel 待处理表单、Skills 凭据/配置表单、Skill 更新对话框等），实现：

- 提交中 readOnly/锁定保持焦点（不 disabled 丢焦点）、显式发送回焦、异步完成不抢焦点；
- IME 组合输入保护、防重复提交、Enter/按钮一致；
- 按 target key 隔离/恢复草稿（会话/request/review/skill），非敏感草稿可本地持久化，**凭据 secret 输入仅内存、关闭即弃、不落盘/事件/日志**；
- 失败保留用户最新输入+局部错误/重试；延迟/陈旧响应按单调序列/request token 丢弃且只清匹配旧草稿，不误删新草稿；嵌入 403/404/过期/关闭仅局部错误不跳转/重置父页面；
- 长选段/代码/批注回填完整保留（不被问题长度限制截断），展示滚动/折叠、复制完整；
- 统一 loading/disabled/error/success/焦点可见/键盘/减少动画/长译文/中英文 i18n + `retranslate()` 状态；组件仅局部状态/意图信号，控制器/services 负责持久化/异步/错误映射。

只借鉴 `D:\project-personal\linksense` 的输入/草稿微交互经验（不复制 CPAL-1.0 代码或 React/Tailwind 架构），不新增第三方依赖，不新增 Desktop UI 测试套件；以纯逻辑测试 + `compileall` + 临时离屏脚本/人工冒烟验证。

## Scope and Constraints

- In scope:
  - 草稿/提交辅助（Qt-free/UI-independent）：target-key 草稿状态、保存/恢复/清除/大小有界/secret 仅内存、请求 token/单调序列匹配、stale 判定、长内容回填策略。
  - 接入 AgentDock 主 composer、ChoiceDialog、SessionWorkspacePanel 待处理表单、Skills 凭据/配置向导表单、Skill 更新/审查表单；控制器/services 异步提交、失败/延迟/陈旧错误处理与刷新。
  - 统一焦点/IME/readOnly/去重/局部错误/可访问性/长译文/i18n 状态规则。
- Out of scope:
  - 不实现 P0 配置向导逻辑/步骤、P1 审查工作台/批注、P2 推荐答案/等待策略/超时协议（独立变更）；本变更只统一其表单/输入微交互（若相应 surface 尚未落地则以现有输入/表单为基线，避免重复实现）。
  - 不引入第三方 UI/状态库、不把 secret 草稿/凭据值存到磁盘/ConversationStore/QSettings/日志、不改变 Core prompt/Skill/凭据/审批/事务协议；不新增 UI 测试套件；不实现 Web/侧聊/富输出组件。
- Constraints:
  - Desktop 遵守 `docs/desktop-v2-ui.md`：组件只发意图信号/持有局部 UI 状态，控制器/services 拥有持久化/异步/匹配/错误映射；Qt-free services；`async_task.submit` + 单调序号；中英文 i18n + `retranslate()`；无硬编码用户文案。
  - Core 零第三方依赖；纯逻辑 helper 可放 Desktop `ui/` 或 services 模块（无 PySide6 导入优先以便纯测试）；若需测试放 `hek-core/tests` 需避免把 Desktop 代码反向依赖 Core；不修改 Core API envelope/持久化语义。
  - Secret 安全底线：Skills 凭据/任何敏感字段绝不进入持久化草稿、会话事件、日志、审计、QSettings；仅当前组件/控制器内存，关闭/提交后丢弃（提交成功也不保留）；已保存值永不由草稿恢复回显。
  - 旧输入/表单/会话/Skills/更新/向导流程行为兼容；不改变显式确认/审批引用/事务/proposal 边界；不新增 UI 测试套件。
- Assumptions:
  - Desktop 当前主会话以 `ConversationDock`/`AgentDock`/`WorkspaceChatController`/`AgentSessionController` 承载，输入草稿可按 conversation id 管理并可复用/扩展 ConversationStore 本地状态；ChoiceDialog/SessionWorkspacePanel/SkillsController/SkillsSettingsSection 为现有表单 surface。
  - Qt 的 `inputMethodEvent`/`QInputMethod`/焦点事件可用于 IME/焦点保护；具体 API 在实现阶段按 PySide6 版本验证。如某些 surface 暂未实现 P0/P1/P2 新组件，按现有组件行为应用同等规则，不阻塞独立交付。

## Current State

- Entry points:
  - `hek-desktop/src/hek_desktop/components/lifecycle/agent_dock.py`：`_ChatInputEdit`/`_try_send`/`action_send_requested`/`send_requested`、进度/typewriter、busy/send blocked、`set_messages`/events 重建；当前无统一按会话草稿持久化/IME/readOnly 提交规范。
  - `hek-desktop/src/hek_desktop/pages/agent_session_controller.py`：`send`/`send_action`、`_tick`/poll、turn 同步/取消/错误、`self._busy`；`pages/workspace_chat_controller.py`：每会话 `ConversationDock`/`AgentSessionController`、`_on_session_changed` 持久化 events、输入转发/选项/安装/更新/反馈；`pages/conversation_runtime.py`：`ConversationDock` events/status/busy/UI attach。
  - `hek-desktop/src/hek_desktop/components/desktop_requests/choice_dialog.py`：form controls/selected_result/`set_request`/`set_error`/`_submit`/`cancel`/`retranslate`；`components/session_workspace.py`：pending question cards/option/custom input + submit/`question_answered`/events rebuild；`components/skills/skill_update_dialog.py`（内容/源/预览/确认/错误/取消）、`components/settings/skills_section.py`（环境变量掩码输入/保存/禁用启用/更新入口）；`pages/skills_controller.py` 异步 flows。
  - `hek-desktop/src/hek_desktop/services/skills_service.py`/`desktop_request_service.py`/`chat_actions_service.py`：Qt-free Core 适配；`async_task.py`：`AsyncTaskSignals`/`submit`；`services/conversation_store.py`：Desktop 本地会话状态持久化。
- Current owners: `WorkspaceChatController`/`AgentSessionController` 拥有会话 turn/输入/事件编排与草稿相关状态；各组件拥有局部 UI/表单状态与意图信号；Qt-free services 负责 Core 调用；`ConversationStore` 负责本地工作台状态持久化。目前没有统一草稿 helper/焦点/IME/stale 响应匹配规范。
- Evidence: `docs/desktop-v2-ui.md`、`hek-desktop/src/hek_desktop/components/lifecycle/agent_dock.py`、`components/desktop_requests/choice_dialog.py`、`components/session_workspace.py`、`components/skills/skill_update_dialog.py`、`components/settings/skills_section.py`、`pages/{agent_session_controller,workspace_chat_controller,skills_controller,conversation_runtime}.py`、`services/{conversation_store,desktop_request_service,skills_service}.py`；LinkSense 借鉴文档（只读参考）：`docs/reviews/side-chat-review-2026-10-21.md`、`docs/development/conversation-composer-performance.md`。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    subgraph Desktop
        Inputs[AgentDock composer\nChoiceDialog\nSessionWorkspacePanel\nSkills credential/update/setup forms]
        Draft[ComposerDraftState / Draft helper\nQt-free target-key drafts\ntoken/seq + secret-memory flag]
        ChatCtl[WorkspaceChatController\n+ AgentSessionController]
        SkillsCtl[SkillsController]
        Store[(ConversationStore/local\nnon-secret drafts only)]
        Async[async_task.submit\nmonotonic seq]
        Inputs --> Draft
        Inputs --> ChatCtl
        Inputs --> SkillsCtl
        ChatCtl --> Draft
        SkillsCtl --> Draft
        Draft --> Store
        ChatCtl --> Async
        SkillsCtl --> Async
    end
    subgraph Core
        Services[Qt-free Desktop services]
        CoreApis[Core APIs/requests/skills\nunchanged protocol]
        Async --> Services
        Services --> CoreApis
    end
```

依赖方向：组件只依赖 Qt/theme/i18n/metrics + Draft helper 局部 API，不直接调用 Core/服务/持久化；控制器/services 调用 helper 做目标草稿读写/持久化标记/序列匹配/长内容策略，调用 async/services 后把结果映射回局部 UI；helper 不导入 PySide6 核心（可纯 Python 测试），不接触 Secret 落盘；Core 不依赖 Desktop helper。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `ui/composer_state.py`（或 `services/draft_state.py`，Qt-free） | 按 target key 管理草稿（内存/可持久化标记/secret-memory-only/有界/清理）、请求 token/单调序列匹配、stale 判定、长内容回填完整性/复制策略、结果映射辅助；提供纯逻辑测试 | 标准库/typing/dataclasses（无 PySide6） | Core 调用/UI 控件/持久化 Secret/业务/审批 | add |
| `services/conversation_store.py`（或现有状态） | 按 conversation/非敏感 target 保存/加载/清理有界草稿；不保存 secret/凭据字段；兼容旧状态结构 | `Draft helper`、现有 JSON 存储 | Secret 草稿、事件/turn 业务 | modify |
| `components/lifecycle/agent_dock.py` | 主 composer 焦点/readOnly/IME/防重复/失败保留/长回填展示/局部错误；只发 intent signals；与 ConversationDock/Controller 同步草稿 | Qt/theme/i18n/metrics、Draft helper | 持久化/服务调用/异步匹配/Core | modify |
| `components/desktop_requests/choice_dialog.py` / `components/session_workspace.py` | 表单/待处理卡片提交中 readOnly/焦点/IME/草稿（非 secret）/错误保留/局部重试/长文本展示；只发信号 | Qt/theme/i18n/metrics、Draft helper | 服务调用/持久化/独立超时答案/Core | modify |
| `components/skills/{skill_update_dialog,skill_draft_card,skill_setup_wizard}.py`、`components/settings/skills_section.py` | 各 Skill 表单草稿/错误/焦点/IME/readOnly/长文本/secret 仅内存策略；只发信号 | Qt/theme/i18n/metrics、Draft helper | 调 Core/写文件/持久化 secret | modify |
| `pages/agent_session_controller.py` / `pages/workspace_chat_controller.py` / `pages/skills_controller.py` / `pages/conversation_runtime.py` | 按 target key 读写/恢复草稿、异步提交 token/seq 匹配、失败/延迟/陈旧处理、错误映射、局部错误/刷新、同样的 focus/readOnly 行为协调 | Draft helper、services、async_task、ConversationStore | 组件渲染细节/Core 协议变更/持久化 secret | modify |
| `i18n.py` / `ui/style.py` | 输入/错误/加载/草稿相关新文案中英文、焦点/错误/忙碌/readOnly/长文本/减少动画样式、`retranslate()` | language/theme | 业务状态 | modify |

## Runtime Flows

```mermaid
sequenceDiagram
    participant U as User
    participant I as Input/Form widget
    participant D as Draft helper (target key)
    participant C as Controller async
    participant S as Qt-free Service/Core

    U->>I: type / IME compose
    I->>D: update draft (non-secret persisted; secret memory-only)
    U->>I: Enter/click Send (not composing)
    I->>I: guard duplicate; lock readOnly, keep focus
    I->>C: submit(payload, target key, request token/seq)
    C->>S: async call (existing protocol)
    alt success matches current draft/request
        S-->>C: ok result
        C->>D: clear only matching request/target draft (never newer draft)
        C->>I: update success; explicit send refocus policy; async completion does not steal focus
    else failure/validation/service unavailable/timeout
        S-->>C: blocked/error
        C->>I: inline localized error + retry/close
        C->>D: retain latest user input/annotations/error target-scoped
    else stale/late response
        S-->>C: success/error for old seq/target
        C->>D: discard stale; do not overwrite newer draft/error/status
        C->>I: no focus change/no page reset
    end
```

失败分支：会话/目标切换按 target key 恢复各自草稿；关闭/重开仍有效的非敏感 pending prompt/update review 恢复草稿（secret 字段关闭丢弃）；嵌入 403/404/过期/关闭只在该目标显示局部错误/重试；长选段回填完整保留可滚动/复制；重复点击/Enter 被去重；IME 组合中不发送/不清空；父页面/其他草稿不重置。

## Interfaces and Data

- Inputs / outputs:
  - Target keys（约定稳定字符串/结构）：`conversation:<conversation_id>`（AgentDock 主输入）、`prompt:<request_id>`（ChoiceDialog/SessionWorkspacePanel 表单待处理草稿，非 secret）、`review:<review_key>`（草案/更新审查/批注本地状态，独立变更可复用）、`skill-env:<skill>:<env>:<env_key>`（**secret 仅内存，不可持久化**）、`skill-update:<skill>:<scope>:<base_revision>`（非敏感编辑草稿）、`skill-setup:<skill>`（非敏感步骤/选择状态，secret 字段例外）。
  - Draft helper API（Qt-free 纯 Python；具体命名实现定）：
    - `get/set/clear(target_key, *, sensitive=False, max_chars=...)`；`sensitive=True` 仅内存且不暴露持久化序列化；`snapshot/restore` 仅非敏感对应存储；`clear_for_target`/`clear_only_if(token)`。
    - request token/sequence：`begin_submit(target_key) -> token`、`is_current(target_key, token)`、`complete_if_current(target_key, token, clear=True)`；控制器结合现有 `async_task` seq 使用；迟到的旧 token 不可清更新后的草稿/状态。
    - 长内容/回填：`backfill_preserves_full(text)`/bounded render hints（不截断内容存储/复制；仅 UI 显示滚动/折叠）；输入长度上限仅在 Core/服务需要时校验并返回局部错误，不静默截断尾部。
  - UI 输入状态规则：提交期间聚焦控件使用 `setReadOnly(True)`/等价锁定而非 `setEnabled(False)`；显式发送/提交回调后将焦点还给输入（仅用户触发发送，不是异步回调）；IME 组合 active 时禁止 Enter/点击提交/清空；错误以当前组件 inline notice/label + 重试/关闭按钮呈现；所有文案经 i18n。
  - 存储：非敏感草稿通过 ConversationStore/本地草稿状态 JSON 存储（有界条目/字符/版本兼容，读写失败不破坏旧值；按 target/过期/完成清理）；Secret 字段仅内存且不序列化、不进事件、日志、QSettings；关闭/完成清理。若当前从不持久化草稿的 surface（如 ChoiceDialog）先保持内存生命周期并在 pending 仍有效时按 request 重载可恢复状态，不在本变更持久化敏感内容。
- Validation and errors:
  - 输入/提交校验错误由现有 Core/服务返回结构化 diagnostics/error_code；Desktop 组件/控制器映射为本地化 inline error + 重试/关闭；迟到的已接受响应仅按目标/请求 token 匹配清理；旧请求/旧响应/旧草稿格式容忍缺省/损坏（安全回退空状态，不崩溃/不泄露）。
- Persistence / schema:
  - 仅非敏感草稿有界本地持久化；schema/键向后兼容 ConversationStore 旧状态；不写项目事实、Skill 包、凭据文件、Agent Skill root、日志/审计原文；不新增数据库迁移；不改 Core 协议/approval/事务。
- Compatibility:
  - 现有 AgentDock/ChoiceDialog/SessionWorkspacePanel/Skills/更新/向导/会话流程保持旧行为与 envelope/status/审批/事务不变；旧草稿缺失/旧 state 文件可读取；不新增第三方依赖/UI 测试套件；Core/Desktop 版本独立递增。

## Quality and Operations

- Security and permissions:
  - Credential Secret/敏感表单字段仅内存、关闭即弃、不写 ConversationStore/QSettings/事件/日志/审计/网络摘要；不因草稿恢复回显已保存凭据值；错误/diagnostics 不包含 secret；输入/表单不改变 Skill/审批/凭据权限边界。
  - 异步结果按 target/seq 匹配，防止跨会话/跨目标错写/清稿；组件不直接执行 Core 写操作；嵌入错误不导致越权重定向/页面数据泄露。
- Reliability:
  - 提交去重、readOnly 保焦点、显式发送回焦、IME 保护、失败保留最新输入、迟到响应不覆盖/不清新草稿、序列丢弃陈旧结果、草稿有界恢复/清理、局部错误可重试/关闭、长文本完整回填；崩溃/重启后非敏感草稿（若持久化）恢复但不自动提交；pending 表单关闭重开按 Core 状态恢复、secret 丢弃。
- Observability:
  - 本地错误可定位 target/request/error code；避免把草稿/secret/完整输入写入日志/审计；必要时仅记录本地 UI 状态/异步 stale 丢弃计数或调试诊断（不含 secret/内容）；Core 既有 audit/receipt 不变。
- Performance and capacity:
  - 输入更新仅影响局部控件/草稿 helper，不触发整页历史重渲染；草稿条目/字符/生命周期有界并清理；延迟响应丢弃避免无谓 UI 更新；长文本滚动/折叠渲染不全部塞入标签；不新增常驻动画/轮询。
- UX / accessibility:
  - 焦点保持/可见，readOnly 不丢焦点/不打断 IME；显式发送回焦、异步不抢焦点；失败就近错误+重试/关闭；加载/禁用/成功/错误状态一致；键盘可操作（Enter/Tab/Esc/焦点顺序）、长译文换行、窄屏/可访问名称、reduced-motion 安全；中英文 i18n + `retranslate()` 保留输入/错误/选区。

## Delivery and Rollback

- Implementation order:
  1. 新增 Qt-free Draft/提交 helper（target key、secret 内存例外、token/seq、失败/延迟/长文本策略）与纯逻辑单元测试；设计 ConversationStore 非敏感草稿有界持久化/清理。
  2. 接入 AgentDock/AgentSession/WorkspaceChatController 主输入：readOnly/焦点/IME/去重/按会话草稿恢复/失败保留/延迟响应/错误局部/长文本。
  3. 接入 ChoiceDialog/SessionWorkspacePanel 与 Skills 凭据/更新/向导表单：相同微交互规则 + secret 仅内存/关闭丢弃；各 controller 异步 token/seq/错误映射；i18n/style。
  4. 文档、版本递增、Core/纯逻辑测试 + Desktop compileall/临时离屏冒烟 + OpenSpec 校验。
- Migration / rollout:
  - 无 Core/数据库/项目事实迁移；Desktop 旧 ConversationStore 状态兼容，未知/缺失草稿键回退空并可清理；secret 字段永无持久化迁移；行为规则为渐进增强，旧流程无强制变化；Core 无改动或仅纯测试辅助时无需变更 Core 版本（按实际改动 bump）。
- Rollback:
  - Desktop 回退 helper/接入改动：非敏感草稿旧状态可忽略/清理，不触及 Skill/项目/凭据值；旧输入/表单行为恢复，已安装 Skill/队列/草稿数据保持有效；Core 无协议变化。版本/快照按实际改动回退，不覆盖用户项目事实/既有用户改动。
- Stop conditions:
  - 若任何 Secret/凭据输入被写入磁盘/ConversationStore/QSettings/事件/日志/审计，或草稿恢复回显已保存凭据值 → 停止发布。
  - 若提交/失败/延迟响应会丢失用户最新输入、误清新草稿、跨目标串写、重复提交或异步抢焦点/IME 误提交，或组件直接调 Core/写文件/绕过既有审批事务 → 停止发布。
  - 若旧会话/提示/表单/Skills/更新/向导流程回归、引入第三方依赖或新增 UI 测试套件 → 停止发布。

## Decisions and Alternatives

### D1: 提取 Qt-free Draft/提交 helper，按 target key 管理草稿并显式区分 secret 仅内存
- Choice: 新建 Qt-free helper（`ui/composer_state.py` 或 services/state 模块）封装 target-key 草稿、内存/可持久化标记、token/seq 匹配、大小清理、长内容策略；非敏感主输入/表单可持久化，Secret 字段 `sensitive=True` 仅内存、不序列化、关闭即弃。
- Reason: 多 surface 共用规则避免行为漂移；Qt-free 便于纯逻辑测试；显式标记 secret 避免误把凭据写进本地草稿；不引入第三方状态库。
- Alternatives: 各组件各自实现草稿/去重（行为不一致/易漏安全）；统一持久化所有表单（Secret 泄露风险）；把业务逻辑塞进组件（违反分层）。
- Consequences: 需要控制器/ConversationStore 接入与旧状态兼容；helper API/测试需稳定；secret 例外需组件/控制器明确传 flag。
- Owner: `ui/composer_state.py`/`services/conversation_store.py`、各 controller。

### D2: 提交中 readOnly 保持焦点 + 发送后回焦 + IME/去重规则，而非禁用控件
- Choice: 聚焦输入在提交期间以 readOnly/等价锁定并保持焦点/选区；显式发送/提交后按用户动作回焦输入，异步完成/进度更新不改焦点；IME composition 期间阻止 Enter/点击提交/清空/覆盖；重复提交用 busy/token 忽略。
- Reason: 修复 disabled 丢焦点/无法连续输入、打断 IME/中文输入的问题；显式动作与异步完成焦点语义清晰；兼容不同 surface 的键盘使用。
- Alternatives: 继续 disabled 控件（丢焦点/输入法问题）；异步完成自动回焦（抢焦点）；只在主输入修复（其他表单仍不一致）。
- Consequences: 需验证 PySide6 IME/焦点事件、各控件 readOnly 行为、键盘/鼠标发送路径；可能需要小而明确的 UI 状态辅助。
- Owner: AgentDock/ChoiceDialog/SessionWorkspace/Skills 表单组件、controllers。

### D3: 失败保留最新输入 + 按 target/request seq 匹配延迟/陈旧响应，只清匹配旧草稿
- Choice: 提交失败/迟到/陈旧响应由控制器结合 target key + 单调 seq/request id 判定；失败保留用户最新输入/批注/错误在当前组件局部呈现可重试；仅当前 target/request 匹配且用户未写入新稿的已接受响应才允许清理草稿；嵌入目标 403/404/过期局部错误不跳父页/不清其他草稿。
- Reason: 防止旧响应误删新稿/覆盖错误/跳转页面；失败可重试不丢工作；与现有 `async_task` 单调 token 和桌面 request/skill 状态语义兼容。
- Alternatives: 响应返回就无条件清空 input（误删新输入）；失败清空/重载整页（丢失工作）；把草稿/请求匹配全放组件（难测/分散）。
- Consequences: 控制器需保存/比较 target/request token；错误/重试生命周期明确；测试需覆盖竞争/延迟/失败/跨目标。
- Owner: `pages/{agent_session,workspace_chat,skills}_controller.py`、Draft helper。

### D4: 长选段/代码/批注回填完整保留，仅显示层滚动/折叠；不做静默截断
- Choice: 选段/代码/批注/引用回填的文本完整保留在草稿/提交 payload（问题长度限制仅适用于用户问题字段或服务端显式校验错误）；UI 通过滚动/折叠展示，复制保留全文，不因原问题长度限制截断长回复/代码。
- Reason: 截断尾部会丢失关键代码/上下文并误导用户；显示层可控滚动比数据丢失更安全；与链接/侧聊审查经验一致。
- Alternatives: 按问题 4000 字限制截断回填（丢失内容）；不允许长回填（影响审查/代码引用）；仅在复制时截断（不可预期）。
- Consequences: 需 payload/服务边界校验（超限给出明确错误而非静默截断）与 UI 滚动/折叠性能；测试覆盖长内容完整回填/复制。
- Owner: `ui/composer_state.py`、AgentDock/ChoiceDialog/SessionWorkspace/Skills forms、controllers。

### D5: 不新增 Desktop UI 测试套件，采用纯逻辑 helper 测试 + compileall + 临时离屏脚本
- Choice: Qt-free helper/状态匹配/失败/延迟/长内容用纯 Python 单元测试；Desktop 接入通过 `python -m compileall -q hek-desktop/src/hek_desktop` 与 `QT_QPA_PLATFORM=offscreen` 临时脚本构造 `AgentDock`/`ChoiceDialog`/`SessionWorkspacePanel`/`SkillsSettingsSection`/`SkillUpdateDialog` 验证焦点/IME/readOnly/失败/延迟/草稿/语言切换；人工冒烟。
- Reason: 仓库已移除 Desktop UI 测试目录且约定不新增 UI 套件；关键逻辑 helper 化便于快速可靠测试；离屏脚本验证实际组件信号/焦点/布局回归。
- Alternatives: 重新引入 UI 单元测试套件（违反约定/维护成本高）；只编译不验证（交互回归难发现）。
- Consequences: 需维护临时脚本/验证记录；组件保持简单、状态/匹配外置；helper 需无 PySide6 依赖以便测试。
- Owner: Desktop helper/controllers、`docs/desktop-v2-ui.md`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| Draft helper target 隔离/恢复/secret 内存例外/大小清理 | unit | `python -m unittest hek-core/tests/unit/test_composer_draft.py -v`（若 helper 在 Core 侧可测；否则 Desktop 临时纯脚本） | 多目标草稿互不覆盖；恢复/清理正确；secret 不序列化/不落盘；有界清理 |
| 提交中 readOnly/焦点/发送回焦/异步不抢焦点/IME/去重 | offscreen | `python -m compileall -q hek-desktop/src/hek_desktop` + `QT_QPA_PLATFORM=offscreen` 临时脚本构造 AgentDock/ChoiceDialog/SessionWorkspacePanel 模拟提交/IME/焦点 | 提交期间焦点保持/输入不被禁用；发送后回焦；异步不改焦点；IME 不误发；重复提交忽略 |
| 失败保留最新输入/局部错误/重试、延迟响应不误清新草稿、陈旧丢弃 | unit + offscreen | helper 单元测试 + 临时脚本构造控制器/表单/会话模拟失败/延迟/竞争/403/404 | 失败保留输入；迟到旧响应只清匹配旧草稿；新草稿不被删；陈旧响应不覆盖新状态；嵌入错误不跳父页 |
| 多会话/表单草稿隔离恢复（非敏感）与关闭重开 | unit + offscreen | helper/ConversationStore 测试 + 临时脚本切换会话/关闭重开 ChoiceDialog/更新对话框 | A/B 会话独立恢复不自动发送；关闭重开非敏感表单恢复；凭据字段关闭丢弃/不落盘 |
| 长选段/代码/批注回填完整/复制/展示滚动 | offscreen | 临时脚本构造长文本回填/复制/展示验证 | 完整内容保留不被静默截断；滚动/折叠可读；复制一致 |
| 统一 loading/disabled/error/success/键盘/长译文/减少动画/i18n | offscreen/manual | `python -m compileall -q hek-desktop/src/hek_desktop` + 临时脚本/人工语言切换、键盘、窄窗/长译文 | 状态清晰；焦点可见/键盘可达；语言切换保留草稿/错误；布局不溢出 |
| 现有会话/提示/Skills/更新/向导流程兼容 | unit + offscreen | `python -m unittest hek-core/tests/unit/test_desktop_requests.py hek-core/tests/unit/test_skill_creator.py hek-core/tests/unit/test_skills.py -v` + 临时脚本旧流程回归 | 既有行为兼容，旧草稿/状态可回退，无协议/审批/事务回归 |
| 版本/快照/OpenSpec | unit/contract | 按改动 `python scripts/bump_version.py --core`/`--desktop`（或 `--all`）后 `python -m unittest hek-core/tests/unit/test_versioning.py hek-core/tests/unit/test_version_snapshot.py -v`；`openspec validate improve-composer-draft-resilience --strict --no-interactive` | 版本一致、快照同步、OpenSpec valid |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | LinkSense 为 CPAL-1.0；复制源码/测试/文案/样式有许可证/归属风险 | 法律/合规 | 只借鉴微交互规则并独立 PySide6/Python 实现，不复制源码/文案/测试 | no |
| R2 | 草稿辅助若默认持久化所有表单，可能把 Skills 凭据 Secret 写入磁盘/会话/日志 | 凭据泄露 | 显式 `sensitive`/memory-only 标记；Schema/控制器只持久化非敏感 target；任何 secret 值不序列化/不进事件/审计/日志；代码审查+测试/离屏脚本验证 | no |
| R3 | Qt 焦点/IME 行为因平台（Windows/macOS）与控件类型不同（QPlainTextEdit/QLineEdit/QDialog）差异 | 焦点/输入法回归 | 统一 readOnly/焦点规则并针对控件封装 helper；焦点事件/`inputMethodEvent` 在实现阶段验证；离屏/人工在目标平台冒烟 | no |
| R4 | 多目标/延迟响应/请求 token 匹配复杂，可能误清新草稿/串目标 | 丢稿/串写 | Helper 统一 target key+seq/token+clear-if-current；控制器只通过 helper 清稿；延迟/失败/陈旧/跨目标测试覆盖 | no |
| R5 | 非敏感草稿持久化可能带来格式/大小/隐私（用户输入文本）问题 | 本地存储/隐私/性能 | 仅本地工作台状态、有界字符/条目/过期清理；不写项目/Skill/日志；退出/删除/完成清理；旧 state 兼容；不持久化 secret/敏感表单 | no |
| R6 | 长文本完整回填/保留可能导致组件卡顿或布局撑破 | 性能/可用性 | 存储完整但 UI 滚动/折叠/虚拟/按需展示；限制总草稿/单值上限并给局部校验错误而非静默截断；测试长文本 | no |
| R7 | 无 Desktop UI 测试套件，焦点/IME/延迟/失败回归靠离屏脚本/人工 | 回归发现较晚 | Helper 纯逻辑单测覆盖核心；临时离屏脚本+人工冒烟覆盖焦点/IME/草稿/错误/语言；组件保持简单状态外置 | no |
| R8 | 不同 surface 实现进度/生命周期不同（如 P0/P1/P2 并行变更新增组件） | 规则漏接/重复 | Helper 稳定 API + 接入 checklist；对现有/新增表单提供统一小 API；后续 P0-P2 组件复用并补验证；文档记录 surface 清单/状态 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [ ] C1 Confirm the recommended architecture and component boundaries in D1/D2/D3/D4.
- [ ] C2 Confirm interface, data, compatibility, and migration choices in D1/D3/D4（含 target-key/secret memory-only、非敏感草稿持久化/清理、token/seq 匹配、长内容保留）.
- [ ] C3 Confirm delivery, rollback, verification, and accepted residual risks in D1/D2/D3/D4/D5/R1/R2/R3/R4/R5/R6/R7/R8.
- [ ] C4 Resolve every item marked as blocking in Risks and Open Questions（当前无阻断项）.
