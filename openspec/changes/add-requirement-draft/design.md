# Design

## Design Summary

在需求创建前增加 HEK 侧的“需求澄清 / 需求草案（requirement draft）”阶段：用户在新建需求页与 Desktop 托管的 Agent 多轮讨论，Agent 通过会话绑定 MCP 工具提交结构化 `requirement-draft.v1` 草案；Desktop 只读校验、让用户编辑并由用户确认后，仍由现有 `create_requirement`（Desktop 通道、档位 `selected_by: desktop-gui`）在仓库创建 OpenSpec 脚手架与治理旁路。确认前草案与对话只存在全局请求队列与 Desktop 本地状态，仓库零写入；Agent 失去直接创建需求的 MCP 写入工具。创建成功后把确认摘要作为 handoff 交给需求详情 `AgentDock`，由 Agent 按已生效档位与 OpenSpec 产物依赖图补齐 `proposal.md` 等产物。

核心原则：**Agent 只提案、用户只确认、Core 只创建**；OpenSpec 继续是需求生命周期唯一权威，创建前讨论不生成任何 `openspec/changes/<id>`。

## Scope and Constraints

- In scope：`requirement-draft.v1` 契约与只读校验/预览、`desktop_requests` 的会话绑定 `requirement.draft` 操作、MCP `hek_requirement_propose`、移除 MCP `hek_requirement_create` 与 `lifecycle.requirement.create` 无条件 Desktop 通道校验、`create_requirement` 透传 `goal`、Desktop 独立创建页与可编辑草案表单、参数化 `AgentDock` 讨论模式、共享 Agent 会话控制器抽取与多轮上下文、Desktop 本地草稿存储、创建成功 handoff、诊断码/i18n/Agent 指引/文档/测试与双版本 bump。
- Out of scope：修改 `check_phase`/governance 的产物判定或把 `EXPLORE` 出口改为草案记录；创建时预写 `proposal.md`/`tasks.md`/`design.md`/`specs/`；长驻交互 PTY 会话或各 CLI 的 `--resume/--continue` 适配；项目级默认档位；跨设备草稿同步；多 Agent 编排；审批、门禁、反思语义变更；把 `create_requirement` 改造成 Plan → Apply 事务。
- Constraints：Desktop 分层规则（page 只定义 Page、component 只发 intent、controller 管异步与序号令牌、services Qt-free）；Agent-facing 文档只指向 HEK v2 MCP；`hek-core` 零第三方依赖；Core/Desktop 独立 `2.0.X` 版本；OpenSpec 产物图由 OpenSpec schema 管理；Agent 不能选择/放宽档位；`governance.json`/`.openspec.yaml` 保持受保护控制面。
- Assumptions：Desktop `LifecycleService` 直接进程内调用 Core service，MCP 工具经 Core JSON-RPC handlers 分发；Desktop 托管的 Agent 会话已注入 `HEK_DESKTOP_SESSION_ID/TOKEN` 且 `hek_ask_user`/`user.prompt` 可用；真实 OpenSpec 1.12 `new change` 只创建 `.openspec.yaml` 与 `README.md`；`AgentDock` 可参数化复用而不破坏需求详情行为；用户接受“创建后仍需 Agent 补齐 proposal/tasks”的既有阶段语义。

## Current State

- 创建入口：`WorkspaceOverviewPage` 的 `LifecycleView` 触发 `create_requested`，`LifecycleController._open_create_dialog` 打开单步模态 `CreateChangeDialog`（名称 `QLineEdit`、单行描述、`WorkflowProfileSelector`、成员多选），`_create_change` 调用 `LifecycleService.create_requirement` → Core `create_requirement`；成功后刷新 overview。
- 创建语义：`create_requirement`（`engine/lifecycle/service.py`）校验 `validate_change_id`、`profile`、`simple` 多仓限制、成员身份与 membership、目录冲突，调用 `create_change`（`openspec new change <id> --schema ... --description ...`）写脚手架并按需写 `governance.json`（`_workflow_pin` 固定 `selected_by: desktop-gui`），多仓失败时尽力 `shutil.rmtree` 回滚；没有草案/预览状态；不支持 `goal` 透传。
- 通道边界：`api/server.py` 的 `lifecycle.requirement.create` 仅在 `profile is not None` 时调用 `_require_desktop`；MCP `hek_requirement_create` 不暴露 `profile`、不带 channel/session，任何 Agent 会话都能经 API handler 直接创建 legacy 需求并写治理控制面；hooks 只检查文件编辑工具，无法阻止 Bash 调用 `openspec new change`。
- Agent 会话：`RequirementDetailController` 内嵌全部 Agent 逻辑；`_agent_send` 每次结束旧 Desktop 会话、创建新 `kind="requirement"` 会话并启动一次性 CLI（`agent_argv`：`claude "<prompt>"`、`opencode run "<prompt>"` 等），prompt 只含本条消息与需求元数据，**无历史记录、无忙保护**；`AgentDock` 文案与快捷提示写死为需求阶段（`workflow.agent.*`）；`PromptHost`/`ChoiceDialog` 可用于原生提问，但需求 dock 走自己的内联问题卡与轮询。
- 现有草案/本地状态先例：onboarding 草稿只存桌面本地；`desktop_requests` 在 `<global>/requests/<project-key>/` 保存跨会话请求（`onboarding.install`、`approval.apply`、`user.prompt`），`user.prompt` 已具备会话校验/清理/过期机制，但尚无需求草案操作；Desktop 工作区存储位于 `~/.hek-desktop/v2/`。
- 阶段/治理现状：`check_phase` 对 `EXPLORE`/`PROPOSE` 等所有激活阶段要求 `proposal.md` + `tasks.md`；`governance.inspect_changes` 对缺失产物记 blocked 诊断；真实新建 change 只有脚手架，因此“先创建再讨论”会立刻进入阻塞态、写入活跃 change 目录并在取消时留下残留。
- 入口证据：`hek-desktop/src/hek_desktop/components/lifecycle/create_dialog.py`、`pages/lifecycle_controller.py`、`pages/workspace_overview_page.py`、`pages/requirement_detail_page.py`、`components/lifecycle/agent_dock.py`、`services/lifecycle_service.py`、`services/desktop_request_service.py`、`services/agent_cli.py`；`hek-core/src/hek_core/engine/lifecycle/service.py`、`engine/desktop_requests.py`、`mcp/tools.py`、`api/server.py`、`engine/workflow/profiles.py`、`engine/lifecycle/checks.py`、`engine/governance.py`、`contracts/schemas/*.json`、`contracts/diagnostics.yaml`。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    User[用户] --> Page[RequirementCreatePage / Controller]
    Page --> Form[可编辑草案表单 + 提案卡]
    Page --> Dock[参数化 AgentDock 讨论区]
    Page --> Local[(Desktop 本地草稿<br/>~/.hek-desktop/v2/requirement-drafts)]
    Page --> ReqSvc[DesktopRequestService]
    Page --> LifeSvc[Desktop LifecycleService]

    Dock --> SessionCtrl[共享 AgentSessionController]
    SessionCtrl -->|env: HEK_DESKTOP_SESSION_ID/TOKEN| Agent[Agent CLI 一次性进程]
    SessionCtrl --> Session[Core Desktop 会话记录]

    Agent -->|MCP hek_requirement_propose / hek_ask_user| Tools[Core MCP tools]
    Tools --> Validate[Core validate_requirement_draft 只读]
    Tools --> Queue[(Core desktop_requests 全局队列<br/>requirement.draft / user.prompt)]
    ReqSvc --> Queue

    Page -->|apply proposal| Form
    Form -->|确认创建：先只读校验| LifeSvc
    LifeSvc --> Create[Core create_requirement]
    Create --> OpenSpec[openspec new change + governance.json]
    LifeSvc -->|approved / rejected| Queue
    Page -->|handoff summary| Detail[RequirementDetailPage AgentDock]
```

依赖方向：Desktop page/controller 只通过 services 调用 Core；component 只发 intent；Core 的队列/校验/创建互不绕过通道规则；OpenSpec 仅由 Core `create_change` 调用。`RequirementDetailController` 与 `RequirementCreateController` 共享 `AgentSessionController`，但各自提供 prompt 构造与业务动作。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `contracts/schemas/requirement-draft.v1.json` | 草案结构契约（版本、字段、枚举、必填、额外字段拒绝） | `contracts/validate.py` | 路径/成员/工作区语义、档位钉住 | add |
| `engine/lifecycle/draft.py` / `service.py` (`validate_requirement_draft`) | 只读复用 change_id/档位/成员/OpenSpec/冲突校验并返回预览与诊断 | profiles、workspace context、adapter、`validate_change_id` | 任何写盘、请求队列、会话 | add / modify |
| `engine/desktop_requests.py` (`requirement.draft`) | 会话绑定草案请求校验、存储、去重、决策状态、会话结束清理、事件 | desktop session、contract validate、events | 创建需求、写项目文件 | modify |
| `mcp/tools.py` / `mcp/server.py` | `hek_requirement_propose` 校验后入队；移除 `hek_requirement_create`；更新 INSTRUCTIONS/描述 | API handlers、session env | 直接创建需求、文件写入 | modify |
| `api/server.py` | `lifecycle.requirement.draft` 只读方法；`lifecycle.requirement.create` 无条件 Desktop 通道校验；透传 `goal` | lifecycle service | 草案存储、Agent 逻辑 | modify |
| `engine/lifecycle/service.py` (`create_requirement`) | 唯一仓库创建写路径；接收 `goal`，钉住用户选定 profile | OpenSpec adapter、workspace、governance | 草案/对话状态、猜测档位 | modify |
| `engine/governance.py` / `hooks.py` / assets 指引 | 说明创建前不得自行创建需求、改为提交草案；remedy 文案更新 | Engineering Skill/templates | 新增工具权限 | modify |
| Desktop `services/requirement_draft_store.py` | 本地草稿读写（事件/表单/摘要，0600，按 workspace key）、清除 | Desktop 本地目录 | 仓库写入、Core 业务规则 | add |
| Desktop `services/lifecycle_service.py` / `desktop_request_service.py` | 暴露 `validate_requirement_draft`/`create_requirement(goal)`、`list_requirement_drafts`/决策封装 | Core modules | UI 状态、Agent 进程 | modify |
| Desktop `pages/agent_session_controller.py` | 共享讨论/需求 Agent 会话：稳定会话、消息历史、prompt 构造钩子、终端、提问轮询、停止清理 | terminal factory、request service、agent_cli | 创建需求、草案持久化、页面导航 | add（抽取） |
| Desktop `pages/requirement_create_controller.py` | 创建页编排：scope/成员、草稿加载保存、讨论发送、草案请求消费、校验/创建/决策、导航与 handoff | 上述 services、AgentSessionController | 直接读写仓库、绕过 Core 校验 | add |
| Desktop `pages/requirement_create_page.py` + components | 页面组合：草案表单/提案卡/参数化 AgentDock/终端；纯 UI 与 intent | controller、components | 业务调用、硬编码文案 | add |
| Desktop `pages/workspace_overview_page.py` / `lifecycle_view` / `navigation.py` / `main_window.py` | 新建需求入口导航到 `PageKey.REQUIREMENT_CREATE`；页面注册；传递服务依赖 | controller、services | 创建逻辑 | modify |
| Desktop `components/lifecycle/agent_dock.py` | 参数化标题/空态/快捷提示/上下文/模式；兼容需求详情 | — | 进程启动、服务调用 | modify |
| Desktop `pages/lifecycle_controller.py` / `requirement_detail_page.py` | 复用共享会话控制器；接收 handoff 摘要展示活动卡与预填继续 prompt | AgentSessionController、store 等 | 讨论页逻辑 | modify |
| Desktop `components/lifecycle/create_dialog.py` | 退役主入口（无引用或删除）；表单组件复用或由页面实现 | — | 新流程逻辑 | remove / modify |
| `i18n.py`、docs、assets | 中英文文案、交互文档、Agent 指引与 Skill reference | — | 运行时逻辑 | modify |

## Runtime Flows

### 讨论与草案提案

```mermaid
sequenceDiagram
    participant U as 用户
    participant P as RequirementCreatePage/Controller
    participant S as AgentSessionController
    participant A as Agent CLI
    participant M as MCP/API
    participant Q as desktop_requests
    participant L as LocalDraftStore
    U->>P: 进入新建需求页（workspace_id）
    P->>L: 恢复本地草稿（若有）
    P->>S: 启动讨论会话（kind=requirement-draft，稳定 session env）
    U->>P: 输入意图/问题
    P->>L: 保存用户消息与表单状态
    P->>S: send(text, transcript, workspace context)
    S->>A: 一次性 CLI：prompt 含约束+有界历史+本轮输入
    A->>M: 读取项目/档位（只读工具）或 hek_ask_user
    M->>Q: user.prompt（若需要结构化澄清）
    P->>Q: 轮询会话 pending user.prompt / requirement.draft
    Q-->>P: user.prompt
    P->>U: AgentDock 内联问题卡
    A->>M: hek_requirement_propose(draft)
    M->>M: validate_requirement_draft（只读）
    alt 校验失败
        M-->>A: blocked + 诊断（不入队）
    else 校验通过
        M->>Q: create_request(requirement.draft, session_id/token)
        Q-->>M: pending request_id
        M-->>A: pending，等待 Desktop 用户确认
    end
    A-->>S: 流式输出结束
    S-->>P: turn done；P 保存助手输出与状态
    P->>Q: 发现 pending requirement.draft
    P->>U: 展示提案卡（摘要/字段/档位建议/成员建议）
```

### 确认创建与交接

```mermaid
sequenceDiagram
    participant U as 用户
    participant P as RequirementCreatePage/Controller
    participant C as Core lifecycle
    participant Q as desktop_requests
    participant R as RequirementDetailPage
    U->>P: 采用建议并编辑表单，点击创建
    P->>C: validate_requirement_draft(最终字段)
    alt 校验 blocked
        C-->>P: 诊断
        P->>U: 保留草稿并可编辑重试
    else 校验 ok
        P->>C: create_requirement(change_id, member_paths, description, goal, workspace_id, profile)
        C->>C: create_change(OpenSpec CLI) + governance.json(workflow pin)
        alt 创建成功
            C-->>P: requirement_id/members
            P->>Q: decide_request(approved, result)
            P->>P: 清除本地草稿
            P->>C: 结束/清理讨论会话
            P->>R: navigate(workspace_id, requirement_id, handoff_summary)
            R->>U: AgentDock 显示交接摘要并预填继续 prompt
        else 创建失败/阻塞
            C-->>P: blocked/error
            P->>U: 显示诊断，请求保持 pending 可重试或拒绝
        end
    end
    U->>P: 丢弃/返回
    P->>Q: decide_request(rejected)（若存在 pending draft）
    P->>P: 结束会话并清理本地草稿
    P->>U: 返回工作区概览（仓库无变化）
```

失败分支：Agent CLI 缺失/启动失败时显示本地化提示，表单仍可手动填写创建；Agent 输出/解析失败保留用户输入；`desktop_request` 查询失败不阻塞手动创建；页面离开/切换工作区通过序号令牌丢弃过期异步结果。

## Interfaces and Data

- `requirement-draft.v1`（`hek-core/src/hek_core/contracts/schemas/requirement-draft.v1.json`）：`schema_version: const 1`，`kind: const "requirement-draft"`，必填 `change_id`（pattern 同 `validate_change_id`）、`description`（`minLength 1`）、`summary`（`minLength 1`）；可选 `goal`（string）、`profile`（enum `simple|standard|strict`，仅建议）、`workspace_id`（workspace id pattern）、`member_paths`（string 数组，绝对路径在 Python 校验）；`additionalProperties: false`。长度上限在 Python 校验器执行（对齐 `desktop_requests._bounded_text` 风格：`change_id <= 64`、`description <= 2000`、`goal <= 1000`、`summary <= 4000`、`member_paths <= 32` 项且路径非空），超出返回 `requirement.draft-invalid`。
- `validate_requirement_draft(project_root, draft, *, workspace_id=None) -> dict`（`engine/lifecycle/draft.py`，经 API `lifecycle.requirement.draft` 与 Desktop service 暴露）：输入原始草案字段 + 可选覆盖 `workspace_id`；流程为契约校验 → `validate_change_id` → `normalize_profile`/`profile_rules` → 单仓/多仓成员解析（复用 `resolve_workspace_context`、`load_identity`、`membership_for`、`_derive_member_change_id`）→ OpenSpec 就绪（`openspec/config.yaml`、adapter diagnostics）→ 目标目录 `spec.exists` 冲突预检。返回 `{status: "ok"|"blocked", change_id, effective_schema, profile?, profile_rules, member_changes: [{unit_id, change_id, path}], workspace_id, diagnostics: [...]}`；**纯只读**，不写任何文件/请求/事件。诊断复用既有码（`spec.exists`、`workflow.profile-invalid`、`workflow.simple-multi-repo-unsupported`、`workspace.*`、`environment.openspec-unavailable`）并新增 `requirement.draft-invalid`（blocked，字段/形状）、`requirement.draft-conflict`（blocked，目标已存在/冲突）；`contracts/diagnostics.yaml` 增加对应 level/message/remedy。
- `create_requirement(..., goal: str | None = None)`：把 `goal` 透传 `create_change`（单仓与多仓 coordinator；成员仓沿用现有 description）；API `lifecycle.requirement.create` 接受 `goal`；不改动档位 schema 选择或 `_workflow_pin` 语义。
- `desktop_requests`：`OPERATIONS += "requirement.draft"`；`create_request` 对该操作校验 `_validate_params`（白名单键 + `requirement-draft.v1` + 长度/路径基础校验），并调用 `validate_desktop_session(root, session_id, token)`；同会话已有 pending `requirement.draft` 时抛 `desktop.draft-busy`；记录增加 `session_id`（无过期时间，随会话结束清理）；`end_desktop_session` 取消该会话 pending 的 `user.prompt` 与 `requirement.draft`（状态 `cancelled`）；`decide_request` 对 `requirement.draft` 允许 `approved`/`rejected`/`failed`，`approved` 结果必须为 dict 且含 `requirement_id`/`change_id`（或 `status=="ok"`），非法结果 `request.result-invalid`；复用现有 `desktop_request` 事件。
- MCP：注册 `hek_requirement_propose`（operation 先用只读校验，再创建请求；参数 `path` + 草案字段；handler 读取 `HEK_DESKTOP_SESSION_ID/TOKEN`，校验失败返回 blocked 诊断不入队；成功返回 `request_id`/`status: pending`/`next` 指引）；**移除** `hek_requirement_create` 注册；更新 `INSTRUCTIONS` 与相关工具描述（说明创建需求必须由 Desktop 用户确认）。MCP 工具列表测试同步。
- API：新增只读 `lifecycle.requirement.draft`（入参 `path`、草案字段、可选 `workspace_id`，返回 envelope）；`lifecycle.requirement.create` 在任何调用下都 `_require_desktop(params, "lifecycle.requirement.create")`；新增诊断码 `requirement.create-forbidden` 用于引擎层/服务层拒绝提示（可选：`create_requirement` 接受内部 `channel` 参数并校验，但 Desktop 直接进程内调用视为受信；至少在 API 层强制）。Desktop `LifecycleService` 增加 `validate_requirement_draft` 与 `create_requirement(..., goal=...)`；`DesktopRequestService` 增加 `list_requirement_drafts(root, session_id=..., status=...)`（过滤 `operation == "requirement.draft"`）。
- Desktop 本地草稿：`services/requirement_draft_store.py`（Qt-free），文件路径 `~/.hek-desktop/v2/requirement-drafts/<workspace-key>.json`（`workspace-key` 由 workspace_id 或归一化根路径 sha256 前 16 位；测试可注入 base dir），权限 `0o600`（Windows 尽力而为），内容 `{version, workspace_id, primary_root, events: [...]（有界，最多保留最近 N 条或字符上限）, form: {change_id, description, goal, profile, member_paths, summary}, updated_at}`；写入采用临时文件 + `os.replace`；`clear(workspace_key)` 在创建成功/显式丢弃后删除。
- Desktop 页面/组件：`PageKey.REQUIREMENT_CREATE = 5`（`navigation.py`），`main_window.py` 注册页面并注入 `lifecycle_service`、`desktop_request_service`、`scope_service`、`terminal_session_factory`、本地草稿 store；`WorkspaceOverviewPage`/`LifecycleView` 的 `create_requested` 改为 `navigator.go(PageKey.REQUIREMENT_CREATE, workspace_id=...)`。`RequirementCreatePage.on_enter(workspace_id=...)` 加载 scope（异步、序号令牌），页面包含 `PageHeader`（返回/标题）、两栏内容（左：`RequirementDraftForm` + 提案卡/诊断 + 创建/丢弃；右：参数化 `AgentDock` + 终端按钮）、非模态 `AgentTerminalDialog`。`AgentDock` 增加模式/文案配置 API（标题、空态、footer、quick prompts key、context 字段），不改变需求详情默认行为；`set_context` 保留 phase 语义（讨论模式显式传参避免被清空）。原 `CreateChangeDialog` 移除主入口并删除/回收（相关控制器与测试迁移到页面；页内直接填写表单取代“跳过讨论”）。
- 草案请求消费：`RequirementCreateController` 轮询 `list_requirement_drafts(root, session_id, status="pending")`（并订阅 `desktop_request` 事件刷新），将新请求展示为提案卡；字段应用到表单前检测用户是否已编辑（dirty），未编辑可直接填充，已编辑时仅显示“采用建议”按钮由用户触发；请求去重用 `request_id`。确认创建：先以当前表单值调用 `validate_requirement_draft`（显示预览/诊断），通过后调用 `create_requirement`；成功 `decide(..., "approved", result=create_result)`、清除本地草稿、结束会话、导航需求详情并携带 `handoff_summary`；拒绝/丢弃 `decide(..., "rejected")`；创建失败保持请求 pending 与草稿、显示 `localize_diagnostic` 错误；用户改字段重试。
- Handoff：`RequirementDetailPage.on_enter(..., handoff_summary: str | None = None)` 或 controller 方法接收摘要；`RequirementDetailController` 在 dock 初始追加 `activity`/`summary` 卡（i18n 文案 + 摘要）并通过 `dock.set_draft(...)` 预填继续 prompt（如“根据已确认草案继续生成 proposal”），不自动启动 Agent 进程；用户发送或点击继续后才启动。摘要不写入仓库（仍可保存在本地草稿直到被消费，或在导航参数中传递；MVP 以导航参数为准）。
- 对话 prompt 与历史：`AgentSessionController` 为每轮构造 prompt：上下文头（`[HEK requirement draft] workspace_root=...; workspace_id=...; projects=...`）+ 只读/禁止创建约束（不得 `openspec new change`/`openspec-propose`/`hek_requirement_create`/写 `openspec/changes` 或治理文件；使用 `hek_ask_user` 提问、使用 `hek_requirement_propose` 提交草案）+ 有界对话记录（保留最近 N 轮/字符上限，超出时注明截断）+ `User request: ...` + `agent_language_instruction(...)`；需求详情的 prompt 保持现有语义并由同一控制器调用其 prompt builder。
- 兼容性：`create_requirement(profile=None)` 仍保留 Desktop 直接创建 legacy 行为；`operator`/CLI/API 无 Desktop channel 创建路径关闭（BREAKING，需在变更说明与指引中标注）；`governance.json`、`.openspec.yaml` 不变；已存在 change/需求无迁移。

## Quality and Operations

- Security and permissions：草案入队强制有效 Desktop 会话 token 且 root 匹配；MCP 工具不再提供需求创建/治理写入口，Agent 只能提交草案，最终创建由 Desktop channel 的用户确认触发；`profile` 权威来源仍是 Desktop 选择并固定 `selected_by: desktop-gui`；草案建议 `profile` 不被信任；本地草稿含用户输入，权限 `0600` 且不写仓库；草稿字段长度有界防滥用；保持受保护控制面路径与 hooks 阻断。
- Reliability：请求队列沿用临时文件 + `os.replace` 原子写；重复提交返回 `desktop.draft-busy`；创建前只读校验 + `create_requirement` 权威复核处理竞态（目标目录被占用时 `spec.exists` 失败保留草稿可重试）；异步使用 `async_task.submit` + 单调序号丢弃过期结果；页面离开/切换/成功/丢弃时停止终端、结束会话、清理 pending 状态；多仓创建失败沿用 Core 回滚。
- Observability：复用 `desktop_request` 事件（created/decided）与 `lifecycle.updated`（created/requirement-created）及现有 oplog 操作日志；不在日志/事件/请求记录中保存终端全文或敏感输入，仅保存草案结构化字段与状态/错误摘要。
- Performance and capacity：对话历史有界截断，避免 prompt 无限增长；草稿/提案字段长度有界；请求文件沿用最多 200 份修剪；轮询沿用现有间隔（用户提示 900ms 级），事件与轮询去重；讨论页 scope 加载一次异步完成。
- UX / accessibility：讨论页支持直接填表创建；Agent CLI 缺失显示提示表单仍可用；提案卡不静默覆盖用户编辑；草案采纳/丢弃/创建/失败/重试/加载/空态齐全；按钮、输入框、问题卡有 accessibleName/tooltip；中英文 `retranslate()` 保留草稿与对话；键盘可操作；错误使用 `localize_diagnostic` 本地化展示。

## Delivery and Rollback

- Implementation order：1) Core 契约/只读校验/diagnostics/API 通道与 `goal`；2) `desktop_requests` `requirement.draft` 与 MCP 提案工具、移除旧工具；3) Desktop 服务与共享 `AgentSessionController` 抽取（先保证需求详情回归通过）；4) `AgentDock` 参数化 + 本地草稿 store；5) 创建页/控制器/表单/提案卡与导航接入、handoff；6) i18n、Agent 指引、文档与全量测试、版本 bump。
- Migration / rollout：无存量数据迁移；新增契约与请求操作向后兼容队列读取（旧记录无该 operation）；移除 MCP `hek_requirement_create` 是显式 BREAKING，需同步更新 Agent 指引/模板并在未安装新模板的项目中由 Skill/INSTRUCTIONS 引导；本地草稿目录首次使用时惰性创建；功能无开关，失败可回退代码。
- Rollback：回退 Core 契约/校验/队列操作/MCP 与 API 边界改动（恢复 `hek_requirement_create` 与旧通道行为）、回退 Desktop 页面/控制器/共享会话抽取与本地 store、恢复旧 `CreateChangeDialog` 入口；未创建成功的本地草稿与请求文件可残留但不影响项目仓库，用户可手动清理 `~/.hek-desktop/v2/requirement-drafts/` 与 `<global>/requests/`；已在旧流程创建的需求不受影响；已移除 MCP 工具回退后恢复 legacy 行为。
- Stop conditions：若 `AgentSessionController` 抽取导致需求详情 AgentDock 既有测试/交互回归且无法小范围修复；若 OpenSpec 模板/去重校验或真实 CLI `new change` 行为与假设不符；若移除 `hek_requirement_create` 被发现仍有内部受信任调用依赖且无法迁移；若多轮 prompt 注入导致不可接受的上下文/时延且无法通过截断解决。

## Decisions and Alternatives

### D1: 创建前澄清作为 pre-lifecycle 草案，不在仓库中建空壳需求

- Choice：讨论、提案、编辑阶段不写 `openspec/changes/`，草案仅存在 Core 全局请求队列与 Desktop 本地草稿；用户确认后才调用 `create_requirement`。
- Reason：避免未确认的 `change_id`/档位被提前钉死（档位只能升级）、避免真实 CLI 脚手架立即产生缺 proposal/tasks 的阻塞活跃 change 与 governance 诊断、取消零残留；符合 onboarding“草稿仅本地”的先例。
- Alternatives：先创建空壳需求再在详情页讨论（残留、阻塞态、不可降档，拒绝）；仅做聊天不产出结构化草案（无法校验/审计，拒绝）；把草案写进项目 `.hek/state`（污染仓库，拒绝）。
- Consequences：需要新增 Core 只读校验与队列操作；确认创建后 Agent 仍需补齐 OpenSpec 产物（由 handoff 承接）。
- Owner：Core lifecycle / Desktop creation page。

### D2: Agent 只提案，创建通道仅 Desktop 用户确认可触发

- Choice：新增 `hek_requirement_propose`（仅入队草案），移除 MCP `hek_requirement_create`，`lifecycle.requirement.create` 无条件要求 Desktop channel；`profile` 仍由 Desktop 选择并钉住 `selected_by: desktop-gui`，草案 profile 仅建议。
- Reason：现有 `hek_requirement_create` 允许任意 Agent 绕过 Desktop 直接创建 legacy 需求并写治理控制面；permission/审批/档位边界要求创建是用户确认的 Desktop 操作。
- Alternatives：保留 MCP 创建仅在讨论会话中禁用（依赖会话 kind，易绕过）；只靠 prompt 劝阻（不可靠）；让草案直接携带并钉住档位（违反档位 Desktop-only 决策）。
- Consequences：**BREAKING** 移除既有 MCP 写工具，需更新文档/测试；外部脚本若用该工具需迁移到 Desktop 确认流程。
- Owner：Core api/mcp/lifecycle 边界。

### D3: 草案协议复用 `desktop_requests` 队列并新增 `requirement-draft.v1` 契约

- Choice：Agent 通过 `hek_requirement_propose` 先调用只读 `validate_requirement_draft`，通过后以会话绑定 `requirement.draft` 请求入全局队列；Desktop 轮询/事件消费并决策 `approved/rejected/failed`。
- Reason：复用既有会话校验、原子存储、事件、清理与 `PendingRequestFlow` 模式；结构化契约可校验、可测试、可审计；Provider 队列已有 `user.prompt` 等先例。
- Alternatives：解析 Agent 自由聊天文本（脆弱、不可测试）；仅 Desktop 内部内存结构（Agent 无法结构化提交）；新增独立 Core 草案存储模块（重复队列基础设施）。
- Consequences：`desktop_requests` 新增操作、校验与清理分支；请求记录存结构化草案而非长对话。
- Owner：Core desktop_requests / MCP；Desktop request service。

### D4: 多轮讨论用稳定单会话 + 每轮一次性 CLI + Desktop 有界对话记录注入

- Choice：讨论开始时创建一次 `kind="requirement-draft"` 会话并保持至页面离开/创建/丢弃；每轮仍通过 `agent_argv` 启动一次性 CLI，prompt 注入有界历史与上下文；增加忙保护；后续可替换为长驻 PTY。
- Reason：与现有 Agent CLI 调用方式和测试基础设施（FakeSessionFactory/FakePtySession）一致，跨 Agent CLI 可移植、可预测、无需依赖 `--resume` 等差异参数；稳定会话保证 `user.prompt` 与环境变量在整段讨论中有效。
- Alternatives：长驻交互 PTY + `write_input`（空闲判定/TUI 差异风险高）；各 CLI resume flags（不统一、不可稳定离屏测试）；不注入历史（无法讨论）。
- Consequences：prompt 长度受截断上限约束，Agent 仍可能有少量上下文丢失；每轮重启进程略增时延。
- Owner：Desktop shared AgentSessionController。

### D5: 独立 `PageKey.REQUIREMENT_CREATE` 页面 + 共享 Agent 会话控制器；退役单步创建对话框

- Choice：创建入口导航到新页面，页面左侧可编辑表单、右侧参数化 `AgentDock` 与终端；抽取需求详情中的 Agent 会话逻辑供两处复用；`CreateChangeDialog` 主入口退役，直接填写由页内表单承担。
- Reason：模态框空间不足且 `ChoiceDialog`/`AgentPromptDialog` 模态叠加脆弱；独立页面与需求详情页先例一致，能承载长讨论、提案卡、表单、终端和返回导航；显式分层便于离屏测试与状态恢复。
- Alternatives：扩展现有模态对话框（窄、模态叠加风险）；保留对话框为主入口、新流程藏二级入口（不符合用户诉求）；复制一份 Agent 会话逻辑到新控制器（维护负担与行为漂移）。
- Consequences：需更新 `PageKey`、`main_window`、概览路由、page 测试列表；抽取回归风险由先迁移需求详情并跑既有测试控制；与进行中的 `add-workflow-profiles` 创建对话框场景文案需在归档顺序上协调（见 R1）。
- Owner：Desktop pages/components/navigation。

### D6: 创建时不预写 OpenSpec 产物，确认摘要 handoff 到需求详情 AgentDock

- Choice：`create_requirement` 只传 `description`（+新增 `goal`）给 `create_change`，不写 `proposal.md`/`tasks.md`/`specs/`；创建成功导航需求详情并展示交接摘要、预填继续 prompt，由 Agent 按档位/OpenSpec 产物图生成产物；`check_phase` 与 governance 语义保持不变。
- Reason：`harness-engineering` 中 `tasks` 依赖 `specs` 与 `design`，预写 tasks 违反产物图；避免 HEK 伪造 OpenSpec 产物与状态；保持 legacy/阶段语义兼容，不扩大范围去重写阶段判定。
- Alternatives：创建时写入完整/部分产物（违反 schema 依赖、双源）；修改 `EXPLORE`/`PROPOSE` 出口接受草案记录（需治理/阶段契约大改，另开变更）；创建后不交接（用户需重复说明意图）。
- Consequences：创建后需求仍按现状从缺失 proposal/tasks 的阻塞态开始，Agent 需先补齐产物；`summary` 仅用于 handoff，不自动落盘。
- Owner：Core lifecycle / Desktop requirement detail。

### D7: 本地草稿存 Desktop 状态并可恢复，成功/丢弃即清除

- Choice：`services/requirement_draft_store.py` 在 `~/.hek-desktop/v2/requirement-drafts/<key>.json` 保存有界事件与表单值，权限 `0600`，创建成功/显式丢弃删除，重新进入同工作区可恢复。
- Reason：长讨论不可因误返回丢失；不写仓库，符合草稿仅本地先例；Qt-free 服务便于单测与离屏测试注入路径。
- Alternatives：仅内存（离开即丢）；存项目 `.hek/state`（仓库污染/受保护路径冲突）；存 Core 队列（长文本不适合请求记录、跨项目目录语义不符）。
- Consequences：需要按工作区 key 管理与清理陈旧草稿（MVP 不自动过期，显式丢弃/创建成功清理）。

### D8: 只读校验与创建校验复用同一套规则，前端二次确认 + 后端权威复核

- Choice：`validate_requirement_draft` 复用 `create_requirement` 的 id/档位/成员/目录/OpenSpec 检查用于预览与表单确认前检查；真正创建仍由 `create_requirement` 重新校验；草案 profile 仅预览并作为选择器初始建议，用户选择后才进入创建参数。
- Reason：提前暴露冲突与映射（如派生 member change id）减少失败往返，同时不会让预览成为写权限或绕过权威校验；保持 Core 单一真相。
- Alternatives：创建时才首次校验（用户体验差）；前端自行复制校验规则（漂移且可绕过）。
- Consequences：两处需共享辅助函数（抽取 `engine/lifecycle/draft.py` 复用 service 内部 helper，避免逻辑重复）。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| 草案契约与诊断码可校验 | unit/contract | `python -m unittest hek-core/tests/unit/test_contracts.py -v`（或 `python -m unittest discover -s hek-core/tests -t hek-core -k "contracts" -v`） | 新 schema 在必需列表、合法/非法样例、新诊断码在 `diagnostics.yaml` 且 level/message/remedy 齐全 |
| 只读校验不写盘、复用创建规则并检测冲突 | unit | `python -m unittest discover -s hek-core/tests -t hek-core -k "requirement or lifecycle" -v` | 单仓/多仓/成员错误/冲突/`simple` 多仓/未初始化项目均正确；调用前后 `openspec/changes` 无新增目录 |
| 草案入队会话校验、去重、决策与会话清理 | unit | `python -m unittest hek-core/tests/unit/test_desktop_requests.py -v` | 有效 Desktop 会话入队 pending；手动 CLI `desktop.channel-unavailable`；重复 `desktop.draft-busy`；非法决策/结果拒绝；`end_session` 取消 pending；事件发出；仅写全局目录不触碰 `.hek`/仓库 |
| MCP 工具面与创建通道收紧 | unit | `python -m unittest hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_workflow_profiles.py hek-core/tests/unit/test_api.py -v` | 工具清单含 `hek_requirement_propose` 且无 `hek_requirement_create`；无 channel 创建 API 返回 -32001（含无 profile）；Desktop channel 创建成功；草案 profile 不影响实际 pin |
| 共享 Agent 会话抽取不回归需求详情 | integration(offscreen) | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "agent_dock" -v` | 既有 dock 启动/流式/提问/停止测试全部通过 |
| 多轮讨论保持会话、上下文注入与忙保护 | integration(offscreen) | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "requirement_discuss or agent_session" -v` | 同 session id 跨两轮；第二轮 prompt 含首轮内容；busy 时二次发送被忽略；stop/leave 清理进程与会话 |
| 创建页流程：提案卡、编辑确认、失败保留、本地草稿恢复/清除、无仓库写入 | integration(offscreen) | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "requirement_create or requirement_draft" -v` | 提案不自动创建不覆盖用户编辑；校验/创建失败可重试；成功清除草稿并导航带 handoff；取消/丢弃后无 `openspec/changes` 写入 |
| handoff 与 Agent 指引/文档/i18n 完整 | unit/integration/manual | `cd hek-desktop && python -m unittest tests.test_gui_offscreen -k "i18n or requirement_detail" -v`、`python -m unittest hek-core/tests/unit/test_mcp.py -v`、人工核对 `docs/desktop-v2-ui.md`/`README.md`/`docs/refactor-baseline.zh.md`/Skill 参考 | 中英文 key 对齐；详情 AgentDock 展示摘要并预填 prompt 不自动运行；Skill/模板/文档描述“只提案不创建” |
| 全量回归与 OpenSpec 校验 | build/integration | `python -m unittest discover -s hek-core/tests -t hek-core -v`、`cd hek-desktop && python -m unittest tests.test_gui_offscreen -v`、`openspec validate add-requirement-draft --strict --no-interactive` | Core/Desktop 全量通过；变更与 specs 严格校验通过；Core/Desktop 各自版本按规则 bump |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 进行中的 `add-workflow-profiles` 规格场景仍写“创建对话框选择档位”，本变更退役 `CreateChangeDialog` 主入口并改为创建页 | 归档顺序冲突/规格文案不一致 | 先归档或同步修订 `add-workflow-profiles` 的 workspace-scope 场景为创建页；实现时保留档位选择逻辑复用，创建页场景作为新规范 | no |
| R2 | Agent 仍可能通过 Bash 直接执行 `openspec new change` 绕过 MCP 工具面限制 | 产生未治理/legacy 活跃 change 残留 | 工具面移除创建工具 + Skill/模板/INSTRUCTIONS 明确禁止 + governance/hooks 现有未治理诊断与受保护控制面阻断；如需硬阻断可在后续变更给 hooks 增加 shell 命令检查 | no |
| R3 | 各 Agent CLI 一次性调用输出格式/TUI 行为差异导致“讨论”体验或完成判定不稳定 | 轮次判定延迟/输出截断 | 复用现有终端解析与完成检测，为讨论设置超时与停止；离屏测试基于 FakePtySession 覆盖不依赖真实 CLI | no |
| R4 | 长对话历史截断丢失早期细节或 prompt 过长 | 草稿质量下降/成本上升 | 保留最近 N 轮/字符上限并在 prompt 标注截断；结构化摘要 `summary` 与表单字段持久化，必要时提示用户确认 | no |
| R5 | 真实 OpenSpec `new change` 只生成脚手架，创建后阶段仍显示缺少 proposal/tasks | 用户初看阻塞态 | 交接 prompt 明确下一步为生成 `proposal.md` 等；保留现有阶段语义并在 UX 说明；不预写产物（见 D6） | no |
| R6 | `create_requirement` 多仓创建非 Plan/Apply 事务，部分失败依赖尽力回滚；确认页与创建间存在竞态 | 残留目录或创建失败 | 草案预览提前提示冲突；创建失败保持草稿可重试；沿用现有回滚；后续可另立变更纳入 Plan/Apply | no |
| R7 | 移除 MCP `hek_requirement_create` 影响现有测试/外部调用方 | 兼容性破坏 | 标记 BREAKING、更新测试与文档/模板指引；保留 Desktop 直接创建 legacy 能力；迁移外部调用到草案确认流程 | yes（需在 C2 确认接受） |
| R8 | 创建页需要 scope 加载、终端 factory 注入与新 page 路由，测试面扩大 | 回归/返工 | 先在共享 `AgentSessionController` 抽取阶段跑通需求详情既有测试；页面注册同步更新 page-class/import 测试；Fake 服务覆盖离屏流程 | no |
| R9 | 本地草稿含用户意图文本，权限/残留生命周期需明确 | 隐私/磁盘残留 | 放在 Desktop 本地目录并限制 `0600`、有界事件；创建成功/显式丢弃清除；文档说明本地可手动清理 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [x] C1 Confirm the recommended architecture and component boundaries in D1–D3, D5–D7.
- [x] C2 Confirm the breaking boundary changes: remove MCP `hek_requirement_create`, require Desktop channel for all `lifecycle.requirement.create` calls, and resolve R7.
- [x] C3 Confirm interface, data, compatibility, and migration choices (contract shape, `requirement.draft` request/decision semantics, local draft store, `goal` pass-through, no phase/artifact pre-seeding).
- [x] C4 Confirm delivery order, rollback, verification commands, accepted residual risks (R1–R6, R8–R9), and dual-version bump.
