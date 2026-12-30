## Why

HEK 的 `user.prompt` 已支持 `confirm/single/multi/text/form` 以及单选/多选/自定义内容，Desktop 也能通过 `ChoiceDialog` 或 `SessionWorkspacePanel` 待处理卡片收集答案。但当前缺少更成熟的交互语义：

- 每个问题都需要用户从零填写；对于可以合理默认的调研/配置问题，无法给出明确、可编辑的**推荐答案**。
- 只有必答/取消/过期，没有“可选 + 推荐 + 固定超时自动采用”的等待策略；用户暂时离线时 Agent 可能一直等或直接失败。
- 没有区分 `input` 与 `approval` 目的，审批/确认类交互容易与普通可跳过问题混淆；默认/推荐/超时/取消的授权语义没有统一保证。
- 超时与用户提交的竞争、重复提交、投递丢失/重试缺少明确的幂等与 `response_source` 记录，审计也难以区分“用户提交”与“超时采用推荐”。

`D:\project-personal\linksense` 的 `request_user_form` / 交互表单等待与推荐答案机制（`docs/development/interactive-form-waiting.md`）提供了可借鉴模式：`waiting_policy`、`recommendation`、服务端固定截止、推荐可编辑/一键采用、超时来源记录、审批不可自动通过、首答事务固定与幂等投递。本变更把它作为独立可交付的 P2 交互协议扩展到 HEK 的 `user.prompt` 与 Desktop 表单。

## What Changes

- Core `user.prompt` 扩展可选字段：
  - `purpose: "input" | "approval"`（默认 `input`）；`approval` 仅允许 `waiting_policy: required`，拒绝默认值/推荐答案/超时自动处理，取消/拒绝/超时/会话结束永不算批准；受保护的 Desktop-GUI-only 流程（`skill.create`/`skill.update`/onboarding/upgrade apply 等）仍不得用 `user.prompt` 替代。
  - `waiting_policy: "required" | {"kind":"optional","recommendation":...}`（默认 required）；optional 必须为整个表单/每个字段提供满足 kind/字段/选项/长度/custom/数量约束的 `recommendation`。
  - 服务端在创建时计算并固定有界 `expires_at`；客户端/UI/重开/焦点/草稿不得延长；required 永不自动采用答案。
  - 到期解析（通过 status/list/session polling 等 Core 确定性入口可重入触发）：optional 到期待回答时事务固定推荐答案并记录 `response_source: timeout_recommendation`；用户截止前有效提交优先并记录 `response_source: user`；重复提交/重复扫描/迟到提交不覆盖首次答案；投递失败保留答案并用同一 request id 重试且不重复推进/重放 Agent turn；取消/过期/停止不投递。
  - 审计/decision/request 记录 `purpose`、`waiting_policy`、固定 deadline、`response_source`、状态/时间戳，不含无关 secret；登记新诊断/remedy；旧请求默认 `purpose: input`/`waiting_policy: required`，完全兼容。
- MCP `hek_ask_user`/Desktop request API 允许可选新字段增量传入/envelope 返回（如当前暴露），旧调用无需改变；不改变 session/project root 绑定与旧枚举/错误码语义。
- Desktop `ChoiceDialog` 与 `SessionWorkspacePanel` 待处理表单：
  - 显示 optional 推荐答案说明与预填可编辑控件，提供“使用推荐答案”操作，用户仍可修改后再提交；
  - 显示倒计时/固定截止；到期后显示超时采用推荐的状态与来源并禁用迟到的本地覆盖/提交；
  - `purpose: approval` 明确为必答、无跳过/自动通过/推荐默认；
  - 加载/提交/错误状态保留草稿，关闭/重开 pending 表单恢复当前状态且不自动提交，解决后显示 `response_source`（用户提交/超时推荐）与解析值；
  - 组件只发意图信号，控制器/services 异步调用 Core，中英文 i18n + `retranslate()`；旧 confirm/single/multi/text/form 与自定义输入保持兼容；不新增 UI 测试套件。

## Capabilities

### New Capabilities

- `prompt-recommendations`: `user.prompt` 的 purpose/审批边界、waiting_policy/推荐答案校验、服务端固定超时与自动采用、首答竞争/幂等投递/response_source 审计，以及 Desktop 推荐/倒计时/来源表单交互。

### Modified Capabilities

- 无。现有 `desktop-user-prompts`/`skills-creator`/受保护审批流程保持兼容；本变更新增交互协议能力并在其上扩展。

## Impact

- Core：
  - 修改 `hek-core/src/hek_core/engine/desktop_requests.py`（prompt 参数/结果校验、purpose/waiting_policy/recommendation、固定 deadline、到期解析、幂等/来源/decision/audit）、`contracts/schemas`（如需 prompt 相关契约，兼容增量）、`contracts/diagnostics.yaml`、`engine/skill_audit.py`、`mcp/tools.py`/`api/server.py`（可选字段/envelope 返回兼容）。
  - 新增/更新测试：`tests/unit/test_prompt_recommendations.py`、`test_desktop_requests.py`、`test_mcp.py`、`test_api.py`、`test_contracts.py`。
- Desktop：
  - 修改 `components/desktop_requests/choice_dialog.py`、`components/session_workspace.py`、`pages/agent_session_controller.py`、`pages/workspace_chat_controller.py`、`pages/conversation_runtime.py`、`services/desktop_request_service.py`、`i18n.py`、`ui/style.py`（推荐预填/采用、倒计时/到期、来源/审批展示、关闭重开状态、错误/草稿保留；按 P3 独立变更共用输入规则时保持兼容）。
- 数据与存储：
  - 请求记录增加向后兼容可选字段（purpose/waiting_policy/recommendation/固定 expires_at/response_source/来源元数据）；不新增数据库迁移；旧请求记录默认 required/input；不保存无关 secret/凭据值；不改变项目事实/Skill 包/Agent Skill root。
- 用户与运营：
  - 用户对可跳过问题看到明确推荐并可编辑/一键采用，Agent 在用户离线时可按固定策略收到标注来源的推荐答案；审批始终需要显式用户动作；旧提示/表单行为兼容；响应/审计无敏感信息泄露。
