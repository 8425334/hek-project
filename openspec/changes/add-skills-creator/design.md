# Design

## Design Summary

采用“**内置 Skills Creator Skill 引导对话 + Core 草案校验/事务安装 + 环境安全策略运行时执行 + Desktop Draft 卡片审查**”的分层方案。Skills Creator 不新建 Skill 运行时，也不让 Agent 直接写文件：Agent 通过内置 `skills-creator` Skill 引导用户把测试/生产运维等场景抽象为 Skill 草案，调用新增 MCP `hek_skill_propose` 提交受控草案；Core 执行结构校验、`skill-safety.v1` 生产安全策略校验与脚本静态风险检查，并在全局草稿区保存草案、创建会话绑定的 `skill.create` Desktop 待确认请求；Desktop 在工作台对话中展示 `skill_draft` 卡片（环境安全矩阵、动作、脚本风险、环境变量名、文件树/文件预览、诊断与安装/继续修改/取消操作），用户确认后通过 `skill.create.plan/apply` 复用现有 `Plan → Confirm → Apply → Receipt` 事务安装到全局或项目 Skill 目录，并刷新 `+` 菜单与设置页列表。对于带 `safety.yaml` 的 Skill，Core `runner.py` 在 `hek_skill_run` 时强制校验环境选择、只读限制、生产审批、按环境隔离环境变量、限制超时/输出并记录带环境信息的审计。现有 `skill-pack.v1`、`workspace-actions`、`engineering`、`hek_skill_list`/`hek_skill_read`/`hek_skill_run` 与无安全策略包保持兼容。

## Scope and Constraints

- In scope: 内置 `skills-creator` Skill 资产与 `create_skill` 动作；`skill-safety.v1` 契约与包内可选 `safety.yaml`；`skill-draft.v1` 草案模型与 `<global>/v2/skill-drafts/` 存储；`engine/skills/creator.py`（草案校验、静态安全扫描、`skill.create.plan/apply`）；`desktop_requests` 新增会话绑定 `skill.create` 请求；MCP `hek_skill_propose`；API `skill.draft.validate`/`skill.create.plan`/`skill.create.apply`；`runner.py` 对 `safety.yaml` 的环境/审批/隔离/限制执行；Desktop `+` 操作栏与设置页入口、tag 模式、`skill_draft` 卡片、文件只读预览、安装进度与刷新；i18n、文档、测试与版本快照收口。
- Out of scope: 不做通用 Agent 执行沙箱（生产安全以策略校验、Read-only 凭据、受控脚本、审批与静态检查的组合防线实现，不声称隔离恶意同用户进程）；不创建独立 Skills Creator 页面/对话框（MVP 复用工作台对话 + Draft 卡片）；不允许 Agent 直接编辑已安装 Skill（MVP 仅创建新 Skill；更新已有 Skill 的 diff/版本递增流程留待后续变更）；不自动执行生成的脚本做“测试”；不扩展 `runtime` 白名单（仍仅 `python`）；不把 Skill 写入任何 Agent Skill root；不修改现有 `workspace-actions`/`engineering` 行为；不提供 `hek init` 或无头初始化。
- Constraints: Core 保持零第三方运行时依赖，复用 `contracts/validate.py`、`kernel/yaml.py`、`kernel/process.py`、`kernel/redact.py`、`kernel/apply.py`、`kernel/plan_store.py`、`kernel/operation.py`、`engine/desktop_requests.py`、`engine/skill_audit.py`；所有 Skill 写入走 `Plan → Confirm → Apply → Receipt`，`plan_id` 绑定目标快照、失败回滚；草案与目标状态不透支大小/路径/文件类型/凭据禁令；不静默覆盖项目事实；Desktop 遵守 `docs/desktop-v2-ui.md` 分层（组件只发意图信号、页面/控制器编排、服务 Qt-free、`async_task.submit` + 单调序号、无硬编码文案、`retranslate()`）与 `ui/metrics`、`theme` 缩放规则；UI 测试套件已移除，验证以 Core 单测、编译、离屏人工/临时冒烟为准。
- Assumptions: `skill-pack.v1` 与 Skill 导入/启停/移除、MCP/API 基础行为来自当前工作树中的既有实现（`engine/skills/*`、`docs/skill-packs.md`、`openspec/changes/add-skill-pack-import`）；`safety.yaml` 作为可选包内文件不会破坏既有 `validate_pack_files` 对 `.yaml` 的允许与 manifest 校验；Desktop 会话具备 `HEK_DESKTOP_SESSION_ID/TOKEN` 以支持 `skill.create` 审批绑定；草稿与 `skill.create` 请求中的 `files` 文本内容在合理大小上限内（受现有 Skill 包 2 MiB/200 文件/512 KiB 单文件边界约束，Desktop 请求载荷与草稿存储还需单独设置更小的边界以防单请求过大）。

## Current State

当前已有声明式 Skill 包、受控执行与 Desktop 管理界面，但缺少创建引导、草案模型与生产环境级安全策略：

- Entry points:
  - `hek-core/src/hek_core/engine/skills/store.py`：`validate_pack_files`、`validate_manifest`、`parse_skill_md`、`collect_*`、`file_digests`/`pack_digest`、全局/项目目录与状态文件路径辅助。
  - `hek-core/src/hek_core/engine/skills/catalog.py`：`list_skills`、`read_skill_file`、`get_skill_record` 合并 builtin/global/project 并核对 digest/state。
  - `hek-core/src/hek_core/engine/skills/service.py`：`skill_import_plan/apply`、`skill_set_enabled_plan/apply`、`skill_remove_plan/apply` 使用 `kernel.apply`/`plan_store`/`operation` 完成事务。
  - `hek-core/src/hek_core/engine/skills/runner.py`：`run_skill_script` 校验 `args_schema`/`env_required`、无 shell Python 执行、超时/截断/脱敏、`risk: write` 两段式 `user.prompt` 审批与单次消费；当前仅有脚本级 `risk`，无环境策略。
  - `hek-core/src/hek_core/engine/chat_actions/__init__.py`：把有效 Skill 的 `actions` 聚合为 Desktop `+` 操作栏动作目录。
  - `hek-core/src/hek_core/mcp/tools.py`/`resources.py`/`server.py`：`hek_skill_list`、`hek_skill_read`、`hek_skill_run`、`hek://skill/<name>/*` 资源与 `INSTRUCTIONS`。
  - `hek-core/src/hek_core/engine/desktop_requests.py`：会话绑定请求创建/校验队列（`user.prompt`、`agent.permission`、`agent.normalize` 等 operation 校验路径）。
  - `hek-core/src/hek_core/api/server.py`、`cli/main.py`：`skill.catalog`、`skill.import.*`、`skill.set-enabled.*`、`skill.remove.*` 与 `hek skills ...`。
  - `hek-desktop/src/hek_desktop/components/lifecycle/agent_dock.py`：`+` 操作栏（Skills/HEK/权限模式分类与展开行）、tag 模式选择与发送、进度/思考/结果展示、`skill_draft` 等事件渲染入口。
  - `hek-desktop/src/hek_desktop/pages/workspace_chat_controller.py`：会话/项目/Agent/权限/辅助动作刷新、`skill.create` 请求消费与事件持久化（`ConversationDock`/`ConversationStore`）。
  - `hek-desktop/src/hek_desktop/components/settings/skills_section.py`、`pages/skills_controller.py`、`services/skills_service.py`：设置页 Skills 列表/导入/启停/移除与 Core 惰性适配。
  - `hek-core/assets/skills/workspace-actions/**`：现有内置 Skill 行动作示例；`docs/skill-packs.md` 记录 `skill-pack.v1` 字段、脚本协议、审批与作用域。
  - `openspec/changes/add-skill-pack-import/**`：Skill 包导入既有变更规范与设计（含审批/审计/安全边界）。
- Current owners: Core 拥有 Skill 契约/存储/目录/事务/运行器/MCP/API/Desktop 请求队列与审计；Desktop 拥有工作台对话、`+` 操作栏、设置页技能管理与 i18n/主题；Agent 只通过 MCP 发现/读取/执行 Skill，不直接写入 Skill 目录。
- Evidence: `hek-core/tests/unit/test_skills.py`、`test_chat_actions.py`、`test_mcp.py`、`test_api.py`、`test_cli.py`、`test_desktop_requests.py`、`test_contracts.py`、`test_versioning.py`；`docs/skill-packs.md`；`docs/desktop-v2-ui.md`；`hek-core/assets/skills/workspace-actions/manifest.yaml`。

现有局限：用户必须手写 manifest/SKILL.md/references/scripts；没有引导式需求澄清与安全清单；没有草案区/审批卡片/安装流转；没有生产/测试环境策略矩阵与按环境隔离凭据；当前静态校验不检查脚本危险操作模式；Agent 无法安全地“提议创建 Skill”。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    subgraph Desktop
        Dock[AgentDock + action bar / tag mode]
        DraftCard[SkillDraftCard / preview]
        ChatCtl[WorkspaceChatController]
        SkillsCtl[SkillsController + Settings]
        SkillsSvc[SkillsService / Draft service]
        Dock -->|skills-creator tag + user question| ChatCtl
        ChatCtl --> DraftCard
        DraftCard -->|install / edit / cancel intents| ChatCtl
        SkillsCtl --> SkillsSvc
        ChatCtl --> SkillsSvc
    end
    subgraph Core
        Creator[engine.skills.creator + static_safety]
        Store[engine.skills.store + catalog]
        Svc[engine.skills.service create/import]
        Runner[engine.skills.runner safety policy]
        Requests[engine.desktop_requests skill.create]
        Mcp[mcp.tools hek_skill_propose]
        Api[api.server skill.draft/create + cli]
        Audit[engine.skill_audit]
        Creator --> Store
        Creator --> Svc
        Creator --> Requests
        Mcp --> Creator
        Api --> Creator
        Runner --> Store
        Runner --> Requests
        Runner --> Audit
        Svc --> Store
    end
    Agent[Agent runtime via MCP] -->|hek_skill_list/read/propose/run| Mcp
    Mcp -->|skill.create pending request| Requests
    Requests -->|poll pending requests| ChatCtl
    Creator --> Drafts[(global v2/skill-drafts)]
    Svc --> Installed[(global/plugins/skills + project .hek/plugins/skills + skill state)]
    Runner --> Installed
    subgraph Assets
        Builtin[assets/skills/skills-creator + workspace-actions]
    end
    Store --> Builtin
```

依赖方向：Desktop 组件只依赖 Qt/theme/i18n/metrics 并发出意图信号；`WorkspaceChatController`/`SkillsController` 通过 Qt-free `services/skills_service.py`（惰性导入 `hek_core`）调用 Core；Core `engine/skills/creator.py` 复用 `store/catalog/service/kernel` 但不依赖 Desktop/Qt；`static_safety.py` 仅做文本/AST 静态分析，不执行代码；`runner.py` 只依赖 kernel 进程/脱敏/审计/desktop_requests；MCP/API 只做协议适配和 envelope 包装。保持不变的边界：`engineering_skill.py`、`platform_skills.py`、`agent_management` 归一化/repair、现有 `skill-pack.v1` 包校验兼容与无 `safety.yaml` 包的 runner 行为、Desktop 现有 tag 模式与进度/思考/结果展示。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `assets/skills/skills-creator/**` | 内置引导 Skill：`create_skill` 动作、`SKILL.md` 安全清单与 references（pack-format/safety-guide/ops-runbook/script-guide/examples） | `skill-pack.v1` 校验与 Core 资产托管 | 生成/安装草案、执行脚本 | add |
| `contracts/schemas/skill-safety.v1.json` | `safety.yaml` 结构约束（environments/actions/scripts/limits/operations/approval/read_only） | `contracts/validate.py` 子集 | 语义校验、执行策略 | add |
| `engine/skills/creator.py` | `skill-draft.v1` 模型与受控草稿存储、`validate_skill_draft`（结构 + 安全 + 静态风险）、`skill.create.plan/apply` 事务（复用现有 Skill 安装/备份/digest/状态）、草案清理 | `store`/`catalog`/`service`/`kernel.apply`/`plan_store`/`operation`、`static_safety` | 执行生成脚本、渲染 UI | add |
| `engine/skills/static_safety.py` | 扫描草案脚本危险模式与生产参数违规（DDL/DML 写、restart/kill、删除/shell、任意 SQL/shell 输入），返回结构化诊断 | 纯 Python 文本/AST 标准库 | 运行代码、替代只读凭据/运行时策略 | add |
| `engine/skills/store.py` / `catalog.py` | 兼容 `safety.yaml` 校验/摘要加载与安全元数据暴露；保持 `skill-pack.v1` 文件收集、digest、目录/状态行为 | `contracts.validate`、kernel | 创建草案、UI 审查 | modify |
| `engine/skills/service.py` | 被 `creator.py` 复用的安装事务辅助；创建计划与现有 import/remove 使用相同备份/回滚/回执规则；保持旧 API 语义 | `store`/`catalog`/kernel | 草案内容生成、环境策略执行 | modify |
| `engine/skills/runner.py` | 有 `safety.yaml` 时执行环境策略：`env` 选择器校验、只读/禁止操作、按环境 `env_required` 隔离注入、审批绑定环境/脚本 digest/参数/session、超时/输出/并发限制、审计 environment/policy 字段；无策略包保持旧行为 | `store`/`catalog`、`kernel.process`/`redact`、`desktop_requests`、`skill_audit` | 草案校验、安装事务 | modify |
| `engine/desktop_requests.py` | 注册/校验会话绑定 `skill.create` operation 载荷（draft id/scope/files 边界/摘要/诊断/安全摘要）；保持现有 operation 兼容 | 现有队列/session 校验 | 草案校验逻辑重复实现、写 Skill 文件 | modify |
| `mcp/tools.py` / `mcp/server.py` | 注册 `hek_skill_propose`（要求有效 Desktop session；调用 creator 校验/存草稿/建请求；返回 pending 或 blocked envelope）；更新 INSTRUCTIONS | `engine.skills.creator`、`desktop_requests` | 直接写安装目录、执行脚本 | modify |
| `api/server.py` / `cli/main.py` | 注册 `skill.draft.validate`、`skill.create.plan`、`skill.create.apply`（Desktop channel/confirm 约束、envelope 一致）；既有 skill 命令与接口兼容 | `creator.py`/`service.py` | 独立校验分支、桌面 UI 逻辑 | modify |
| `engine/skill_audit.py` / diagnostics | 审计事件新增 `environment`、`policy` 结果等元数据（无明文输出/凭据）；诊断目录新增 skills-creator 错误码与 remedy | 现有审计与 `contracts/diagnostics.yaml` | 保存完整输出/凭据 | modify |
| `services/skills_service.py` / `components/skills/skill_draft_card.py` / `pages/workspace_chat_controller.py` / `components/lifecycle/agent_dock.py` | Desktop 的 `创建技能` 入口、tag 模式、`skill.create` 待确认轮询、Draft 卡片/文件只读预览/安装进度、失败/取消/继续修改；安装后刷新 Skills 与 `+` 菜单；组件只发意图信号 | Qt/theme/i18n/metrics、`skills_service`、`async_task` | 直接写 Core 文件/直接调用引擎、硬编码用户文案 | add/modify |
| `components/settings/skills_section.py` / `pages/skills_controller.py` / `settings_dialog*` | 设置页新增 `创建技能` 入口与全局/项目作用域选择、刷新与错误展示；保持现有列表/导入/启停/移除 | `skills_service`、`ConfirmDialog`、i18n | Skill 校验/安装策略 | modify |
| `i18n.py` / `ui/style.py` / `docs/*` | skills-creator 菜单/标签/卡片/进度/错误中英文文案、样式、文档同步 | `language_manager`、theme | 外部 Skill 文案 | modify |

## Runtime Flows

### 1. 用户通过 `+` 菜单发起创建并获得草案

```mermaid
sequenceDiagram
    participant U as User
    participant Dock as AgentDock
    participant W as WorkspaceChatController
    participant A as Agent
    participant M as HEK MCP
    participant C as engine.skills.creator
    participant D as desktop_requests
    participant Card as SkillDraftCard
    participant Svc as engine.skills.service
    U->>Dock: 打开 + → Skills → 创建技能，输入场景并发送
    Dock->>W: action_send_requested(action_id, label, icon, user_text, prompt)
    W->>A: 会话消息（显示 tag + 用户问题；后台注入完整提示词）
    A->>M: hek_skill_read(skill="skills-creator", path="SKILL.md")
    A->>U: 追问环境/资源/禁止操作/凭据名/限制（经对话/tag 卡片）
    A->>M: hek_skill_propose(scope, project_root?, files, summary)
    M->>C: validate_skill_draft(...) + 保存草稿
    C-->>M: draft_id + validation/safety summary 或 blocked diagnostics
    M->>D: create_request("skill.create", payload, session_id/token)
    D-->>M: request_id pending
    M-->>A: pending envelope（draft_id/request_id）
    W->>D: 轮询会话绑定的 skill.create 请求
    W->>Card: append skill_draft 事件/渲染卡片
    U->>Card: 查看环境矩阵/脚本风险/文件预览，点击安装/继续修改/取消
```

失败分支：`skills-creator` 未包含/禁用、Agent 未先澄清、草案格式/路径/安全策略/静态检查失败、缺少有效 Desktop 会话、项目根不存在、同名冲突均在创建目标前返回 blocked envelope 与诊断；取消/过期清理 pending 请求与 draft 状态。

### 2. 用户确认安装（Plan → Confirm → Apply → Receipt）

```mermaid
sequenceDiagram
    participant U as User
    participant Card as SkillDraftCard
    participant W as WorkspaceChatController
    participant Svc as SkillsService
    participant C as engine.skills.creator
    participant K as kernel.apply / plan_store
    participant Fs as Storage
    U->>Card: 点击安装技能
    Card->>W: install_requested(draft_id/request_id)
    W->>Svc: skill_create_plan(draft_id, scope, project_root)
    Svc->>C: run create plan（重校验 + 冲突检查 + safety summary）
    C->>K: save_plan（plan_id 绑定快照）
    C-->>W: plan_id + 文件/摘要/诊断
    W->>Card: 显示确认/计划摘要（处理中 spinner）
    U->>Card: 确认安装
    Card->>W: confirm_install(plan_id)
    W->>Svc: skill_create_apply(plan_id, confirm=true)
    Svc->>C: 校验会话/请求/计划快照，apply_stored_plan
    C->>K: 备份旧包（若允许更新）、原子写入目标目录与 state
    K->>Fs: plugins/skills 或 project .hek/plugins/skills + skills.json/skills.yaml
    C-->>W: receipt + 状态消费
    W->>Card: 展示最终结果
    W->>W: 发出 skills_changed，刷新 Skill 列表与 + 动作目录
```

失败分支：缺少/错误/过期 `plan_id`、未确认、跨会话请求、草案已被取消/消费、目标快照变化返回 `plan.changed`/`skill.approval-invalid`；apply 异常由 `apply_plan` 回滚文件与状态并返回备份/诊断，草案保留可重试或取消。

### 3. 生产环境 Skill 运行（`hek_skill_run` + safety policy）

```mermaid
sequenceDiagram
    participant A as Agent
    participant M as HEK MCP
    participant R as engine.skills.runner
    participant P as kernel.process / redact
    participant D as desktop_requests / Desktop session
    participant S as skill_audit
    A->>M: hek_skill_run(skill, script, arguments={"env":"prod", ...}, path)
    M->>R: run_skill_script(...)
    R->>R: 加载 safety.yaml；校验 env 枚举与 action/script 环境绑定
    alt read_only 且 script risk=write 或 forbidden operation
        R-->>M: blocked skill.safety-denied（不 spawn/不建审批）
    else requires_approval 环境（如 prod）
        R->>D: create user.prompt confirm（绑定 session/env/args/digest/skill/script）
        D-->>R: request_id pending
        R-->>M: pending requires_approval=true
        A->>M: 轮询 hek_desktop_request_status 后凭 approval_request_id 重试
        R->>D: 校验 answered/confirmed/指纹/单次消费
        R->>P: 仅注入选中环境 env_required，超时=min(script,env limit)，无 shell
        P-->>R: stdout/stderr/exit_code/truncated/redacted
        R->>S: run/run-failed + environment/policy 元数据
        R-->>M: 结果 envelope
    else test 等非审批环境
        R->>P: 仅注入 test 环境变量执行
        P-->>R: 结果（截断/脱敏）
        R->>S: 记录 environment 审计
        R-->>M: ok/blocked envelope
    end
```

失败分支：缺少 `env`、未知环境、动作/脚本不允许的环境、跨环境环境变量请求、缺失环境变量（仅列名称）、超时/非零退出、审批拒绝/过期/重放/指纹不符均在结果中返回对应错误且不泄露凭据或输出明文；无 `safety.yaml` 的旧 Skill 走原有 `run_skill_script` 路径。

## Interfaces and Data

- Inputs and outputs:
  - `hek_skill_propose(scope, project_root?, files, summary?, conversation_id?)`：`scope` 为 `global|project`；`files` 为相对路径→文本内容映射；校验成功返回 pending envelope（`draft_id`、`request_id`、`validation`/`safety_summary`），不返回已安装状态。
  - `skill.draft.validate(draft/scope/files...)`：只校验返回诊断/摘要；`skill.create.plan(draft_id, scope, project_root?)`：返回 `plan_id` 及文件清单、digest、actions、scripts、`env_required`、安全矩阵、冲突/更新预览；`skill.create.apply(plan_id, confirm=true)`：返回 receipt/summary/错误。
  - `safety.yaml`（`skill-safety.v1`）：`schema_version: 1`、`environments`（id → `level`, `read_only`, `requires_approval`, `allowed_operations`, `forbidden_operations`, `limits{timeout_seconds,max_rows,max_time_range_minutes,max_output_chars,max_concurrency}`, `target_requirements`）、`actions[]`（`id`, `environments`, `risk`, `requires_approval`）、`scripts[]`（`id`, `environments`, `env_required` per environment）。生产级环境必须 `read_only: true`、`requires_approval: true` 且包含写入/DDL/DML/restart/kill/shell 禁止类别和全套限制。
  - 草案 JSON：`schema_version: 1`、`draft_id`、`scope`、`project_root`、`session_id`、`conversation_id`、`name`、`version`、`description`、`files`、`summary`、`safety_policy`（可选摘要）、`status`（pending/installed/cancelled/expired）。
  - Desktop events: `skill_draft`（draft_id、request_id、name/version/scope、description、environments/safety summary、actions、scripts 风险/env names、diagnostics、files metadata、live/status）；安装复用 `progress` 临时事件展示“处理中，请稍后”与思考/结果，不持久化临时进度。
- Validation and errors: 新增诊断码 `skill.safety-invalid`、`skill.static-risk`、`skill.draft-invalid`、`skill.draft-not-found`、`skill.environment-invalid`、`skill.safety-denied`、`skill.name-conflict`、`skill.approval-invalid`（复用现有），均为 blocked 退出码 2 且带 `api-envelope.v1` 与本地化 remedy；草案/安装/执行错误不泄露文件内容中的凭据或跨环境值。
- Persistence / schema: 目标安装沿用 `<global>/plugins/skills/<name>/`、`<project>/.hek/plugins/skills/<name>/`、`<global>/v2/skills.json`、`.hek/skills.yaml`；草稿存 `<global>/v2/skill-drafts/<draft_id>.json`（0600，限制单请求/文件数/总大小，确认/取消后清理或标记，不进入项目仓库）；`skill.create` 请求使用现有 `desktop_requests` 队列；`safety.yaml` 随包安装并纳入 digest；不新增数据库迁移，不改项目事实文件，不写 `.hek/kit/**` 或 Agent Skill root。
- Compatibility: 无 `safety.yaml` 的旧 `skill-pack.v1` 包、`workspace-actions`/`engineering`、现有 `skill.catalog/import/set-enabled/remove`、MCP `hek_skill_list/read/run`、`hek://skill/*` 资源与 CLI `hek skills` 保持原行为；新增 `hek_skill_propose` 仅在有效 Desktop 会话可用，手动 CLI 调用 fail-closed；草案/安全策略为可选扩展，不强制迁移已安装 Skill。

## Quality and Operations

- Security and permissions: 多层防线——内置 `skills-creator` 提示词强制安全澄清；草案校验禁止凭据文件/二进制/路径越界/保留名；`skill-safety.v1` 强制生产只读/审批/限制；静态安全扫描拒绝生产写/危险脚本；Core runner 在 spawn 前校验环境选择/只读/审批/环境变量隔离/超时；生产脚本仍要求只读数据库账号等外部约束；输出沿用 `kernel/redact.py` 并注入当前环境凭据脱敏；`skill.create` 与生产执行均绑定 Desktop session，审批单次消费、指纹绑定、跨会话失效；草案目录 0600 且不写入项目仓库。避免声称提供 OS 级沙箱，显式声明限制。
- Reliability: 草案创建/校验/计划/安装均可重试；apply 使用操作锁、快照绑定、备份与失败回滚；取消/过期清理请求与草案状态；Desktop 异步调用使用 `async_task.submit` + 单调序号丢弃过期结果；草稿与请求有大小/数量边界避免内存与磁盘滥用；进程超时杀进程树；错误映射为结构化 diagnostics。
- Observability: `skill_audit` 记录草案提交/创建/安装/运行等事件（沿用 `skill-events.jsonl` 扩展字段：`draft_id`/`environment`/`policy`/`script`/`ok`/`error_code`，不记录明文输出与凭据）；operation log/receipt 记录安装事务；Desktop 状态栏/卡片展示可操作诊断；MCP/API envelope 带 `data`/`diagnostics`/`error_code` 便于排查。
- Performance and capacity: 草案校验只读文本/AST，设置严格文件数（≤200）、单文件（≤512 KiB）、总大小（≤2 MiB）并建议对单次 `skill.create` 请求载荷另设更小上限（如 ≤1 MiB）以防桌面队列膨胀；安装与静态检查同步/短任务在线程池执行；Runner 继承现有超时与输出截断（65536 字符/流）并受安全策略上限约束；不引入额外运行时依赖。
- UX / accessibility: `+` 操作栏新增 `创建技能` 遵循现有手风琴/tag 模式，选中后输入框显示标签、发送后对话只显示 tag+用户问题；Draft 卡片展示清晰环境安全矩阵与风险标签，文件预览只读可复制，安装按钮在处理中禁用并展示 spinner/处理中，结果/错误可读；所有新文案英文默认 + 简体中文，`retranslate()` 同步，控件支持键盘焦点/可访问名称，长文本可换行/预览不撑破布局；缺少项目时禁用项目级创建并提示选择项目。

## Delivery and Rollback

- Implementation order:
  1. Core 契约与内置 `skills-creator` 资产（`skill-safety.v1` schema/校验、`skills-creator` SKILL/manifest/references）。
  2. Core 草案与静态安全模块（`creator.py`、`static_safety.py`、草稿区、`skill.create.plan/apply` 事务、diagnostics）。
  3. Core MCP/API/desktop_requests 接入（`hek_skill_propose`、`skill.create` 请求、`skill.draft.validate`/`skill.create.plan/apply`）。
  4. Runner 安全策略执行与审计（`safety.yaml` 环境选择/只读/审批/变量隔离/限制/审计，旧包兼容）。
  5. Desktop 服务/入口/Draft 卡片/设置页刷新/i18n/style；复用现有 tag 与进度/思考/结果 UI。
  6. 文档、版本递增与测试/验证收口。
- Migration / rollout: 无既有数据迁移；`safety.yaml` 和 `skill-draft` 均为可选新增能力；内置 `skills-creator` 随 Core assets 发布；旧包与旧 MCP/API/CLI 调用保持原行为；建议先发布 Core 能力与内置 Skill，再发布 Desktop 入口和 Draft 卡片。
- Rollback: Desktop 回滚后旧 UI 不显示 `创建技能` 与 Draft 卡片，已安装的普通 Skill 保持有效；Core 回滚需删除新增 schema/内置 Skill/draft store/请求类型/API/MCP 工具并恢复 runner 旧行为。注意旧版 runner 会忽略未知的 `safety.yaml` 而不会执行新策略，因此存在依赖安全策略的生产 Skill 时应先禁用/移除这些 Skill，或保留新版 Core runner，避免回滚导致生产安全边界下降。
- Stop conditions: 若 `skill-safety.v1` 不能在不破坏 `skill-pack.v1` 旧包校验的前提下工作、`desktop_requests` 无法安全隔离 `skill.create` 会话绑定、runner 无法在 spawn 前完成环境策略校验、或任何生产草案可绕过只读/审批/变量隔离，则停止交付并回到设计评审。

## Decisions and Alternatives

### D1: 以独立可选 `safety.yaml` 承载环境安全策略，而不是改写 `skill-pack.v1` manifest
- Choice: 新增 `skill-safety.v1` 契约与包内可选 `safety.yaml`，manifest 保持 `schema_version: 1` 兼容。
- Reason: 现有 `skill-pack.v1` 对未知字段严格拒绝，独立文件避免破坏已安装/已导入包与 `workspace-actions`；`validate_pack_files` 已允许 `.yaml`，可自然地进入 digest、备份、catalog 和 runner；也便于未来演进 `skill-safety.v2`。
- Alternatives: 直接扩展 `manifest.yaml` 增加 `safety` 块（会破坏旧校验器/未知字段语义）；仅在 `SKILL.md` 写安全文字（无法被 Core 强制执行）；在 prompt 里约束 Agent（不能防误操作）。
- Consequences: 包内多一个文件，需要 catalog/runner 读取并校验；旧包无需迁移；本变更需在 `validate_pack_files` 允许列表中确认 `.yaml`（已允许但需补充 schema 校验）。
- Owner: `engine/skills/store.py`、`catalog.py`、`runner.py`、`contracts/schemas/skill-safety.v1.json`。

### D2: Agent 只提交草案，MCP `hek_skill_propose` 校验并存草稿 + 创建 Desktop `skill.create` 请求
- Choice: 新增 `skill-draft.v1` 草稿区与 `hek_skill_propose`，不新增允许 Agent 直接写 Skill 目录的工具；草案安装必须经 Desktop 确认与 `skill.create.plan/apply`。
- Reason: 遵循现有 `skill-pack` 事务、Desktop 请求队列与“Agent 不得直接写受控路径”的治理边界；保留用户在对话中审查/取消/继续修改的机会；跨会话通过 session 绑定与 pending 请求可见。
- Alternatives: 直接让 Agent 写 `<project>/.hek/plugins/skills`（绕过审批/事务/审计）；让 Agent 输出 markdown 由 Desktop 解析（格式脆弱、无法保证结构与安全策略）；只在设置页导入 zip（缺少对话引导与安全清单）。
- Consequences: 需要草稿存储/清理、`desktop_requests` 新 operation 校验、Desktop 轮询/Review UI；MCP 在无 Desktop session 时失败关闭。
- Owner: `engine/skills/creator.py`、`mcp/tools.py`、`desktop_requests.py`、`pages/workspace_chat_controller.py`。

### D3: 复用工作台对话 + `skill_draft` 卡片，不新增独立 Skills Creator 页面
- Choice: 从 `+` 操作栏 Skills 分类与设置页入口进入同一对话/草案卡片流程，标签与用户问题沿用现有 tag 模式，文件预览以只读对话框/展开区呈现。
- Reason: 工作台已具备 Agent 会话、权限、tag、思考/结果、请求轮询与刷新基础设施；避免复制 Agent 会话控制与流式 UI；符合用户此前“技能/HEK 操作均采用 tag 模式”的交互习惯。
- Alternatives: 独立两栏 Skills Creator 对话框/页面（成本高、重复会话控制器，可作为后续 Phase 3）；纯设置页 wizard（缺少 Agent 自由对话澄清）。
- Consequences: Draft 卡片需在 `AgentDock` 支持 `skill_draft` 事件与只读文件预览；安装进度复用现有 `progress` 事件；设置页提供同一入口与作用域选择。
- Owner: `components/lifecycle/agent_dock.py`、`components/skills/skill_draft_card.py`、`pages/workspace_chat_controller.py`、`components/settings/skills_section.py`。

### D4: 生产安全采用声明策略 + 静态分析 + 运行时强制 + 外部只读凭据的多层防线
- Choice: `safety.yaml` 声明生产 read_only/approval/forbidden/limits；静态扫描阻断明显危险脚本与任意 SQL/shell；runner 在 spawn 前强制环境选择、变量隔离、超时/输出限制与审批；生产数据库只读账号仍是操作前提。
- Reason: 仅靠提示词或单层静态检查无法保证生产不被查崩；复用现有 `kernel.process`/`redact`/`user.prompt` 可落地可测试的策略执行；明确不宣称 OS 沙箱，避免虚假安全承诺。
- Alternatives: 仅写 SKILL.md 安全规则（不可验证）；禁止所有脚本只允许 prompt（运维场景价值不足）；引入第三方沙箱/容器运行时（超出 Core 零依赖且部署复杂）。
- Consequences: 需要新增 `safety.yaml` schema/校验、静态分析规则、runner 参数 `env` 约定、审批指纹扩展与审计字段；旧包无策略保持旧行为；需要在 docs/creator 指南中明确生产只读账号与固定检查项要求。
- Owner: `engine/skills/static_safety.py`、`runner.py`、`assets/skills/skills-creator/references/safety-guide.md`。

### D5: 安装事务复用现有 Skill 服务，MVP 默认禁止同名覆盖
- Choice: `skill.create.plan/apply` 内部复用 `service.py` 的备份/回滚/回执/状态更新；默认同名同名包在目标作用域冲突时阻断，避免隐式覆盖；更新已有 Skill 的 diff/版本递增留待后续。
- Reason: 降低事务分叉与回归风险，保护已有 Skill 与用户配置；创建模式聚焦新 Skill 创建与生产安全基线。
- Alternatives: MVP 直接支持覆盖（需复杂 diff/版本/保留状态交互）；新写一套安装逻辑（与 import 重复且易漂移）。
- Consequences: 用户需要先在设置页移除旧 Skill 或换名；后续变更可在同一 plan/apply 扩展 diff 确认；需保证新建/更新与现有 import 不冲突。
- Owner: `engine/skills/creator.py`、`engine/skills/service.py`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| 内置 `skills-creator` 资产有效、动作可被目录聚合、受保护不可移除 | unit | `python -m unittest hek-core/tests/unit/test_skill_creator.py hek-core/tests/unit/test_skills.py -v` | `skills-creator` 在 catalog、`skills-creator.create_skill` 在 chat actions，保留名/内置保护诊断正确 |
| `skill-safety.v1` 生产策略校验（read_only/approval/limits/forbidden/未知字段/旧包兼容） | unit/contract | `python -m unittest hek-core/tests/unit/test_skill_creator.py hek-core/tests/unit/test_contracts.py -v` | 合法策略接受；缺生产约束/未知字段/悬空行动作脚本被拒；无 `safety.yaml` 旧包仍通过 |
| 草案大小/路径/扩展名/凭据/冲突/作用域校验与零目标写入 | unit | `python -m unittest hek-core/tests/unit/test_skill_creator.py -k Draft -v` | 非法草案返回对应 `skill.*` 诊断；草稿区外无目标文件写入；旧数据不变 |
| 静态安全扫描不执行代码并阻断生产写/危险脚本/任意 SQL-shell 参数 | unit | `python -m unittest hek-core/tests/unit/test_skill_creator.py -k Static -v` | `skill.static-risk` 精确定位，脚本未执行，生产草案被阻断 |
| `hek_skill_propose`/`skill.create` 请求与取消/会话/过期语义 | unit | `python -m unittest hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_desktop_requests.py -v` | 无会话 fail-closed；有效草案生成 pending 请求；取消/过期/跨会话不可安装 |
| `skill.create.plan/apply` 事务、确认/快照/回滚/回执/刷新 | unit | `python -m unittest hek-core/tests/unit/test_skill_creator.py -k Transaction -v` | 无确认/过期/错误 plan 被拒且无写入；成功安装出现在 catalog 与 actions；失败回滚并可重试 |
| 运行时生产策略：只读拒绝 write、审批单次、环境变量隔离、超时/输出限制、审计 | unit | `python -m unittest hek-core/tests/unit/test_skills.py hek-core/tests/unit/test_skill_creator.py -k Policy -v` | 生产 write/未知 env/缺 env fail-closed；prod 审批后仅注入 prod 变量；test 不泄露 prod；超时取 min；审计含 environment |
| 旧 `skill-pack`/MCP/API/CLI 行为兼容 | unit | `python -m unittest hek-core/tests/unit/test_skills.py hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_api.py hek-core/tests/unit/test_cli.py -v` | 既有用例全部通过，无策略旧包无需 env 参数 |
| API envelope/诊断目录与 CLI 兼容 | unit/contract | `python -m unittest hek-core/tests/unit/test_api.py hek-core/tests/unit/test_contracts.py -v` | 新 API 返回标准 envelope；新诊断码在目录中存在且有 remedy |
| Desktop 编译与临时离屏验证（入口/tag/Draft 卡片/安装进度/刷新） | build/manual | `python -m compileall -q hek-desktop/src/hek_desktop` + `QT_QPA_PLATFORM=offscreen` 临时脚本构造 `MainWindow`/`AgentDock`/`SkillDraftCard` 冒烟 | 编译退出 0；离屏创建成功；菜单含 `创建技能`；tag/卡片/进度/刷新信号断言通过（Desktop UI 单测已移除，不新增 UI 单测套件） |
| 版本与资产快照一致 | unit | `python scripts/bump_version.py --core`（仅 Core 变更时）后 `python -m unittest hek-core/tests/unit/test_versioning.py -v` | Core 版本/快照/assets 清单一致；Desktop 仅在修改时按 `--desktop` 递增 |
| OpenSpec 结构与规范完整 | contract | `openspec validate add-skills-creator --strict --no-interactive` | 返回 valid |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | 生产安全不能仅靠静态扫描，恶意/复杂 Python 脚本仍可能绕过模式匹配 | 生产资源被误操作或压力过大 | 明确定位为多层防线：生产只读账号/最小权限凭据、固定检查项、参数 schema、超时/行数/时间范围、审批、输出脱敏与审计；docs 与 SKILL.md 明确不提供 OS 沙箱并建议只读副本/只读账号；静态扫描阻断明显危险模式 | no |
| R2 | 跨环境凭据泄露（test/prod 变量同时注入或错误环境） | 泄漏生产凭据或误连生产 | `safety.yaml` 按环境声明 `env_required`，runner 只解析/注入 `env` 选中环境变量；环境选择必须显式参数并校验枚举；测试覆盖跨环境不注入 | no |
| R3 | 草案/`skill.create` 载荷过大拖慢 Desktop 队列或占满磁盘 | UI 卡顿/存储滥用 | 沿用 pack 限制并给草稿/请求设置更小的总载荷上限；草稿 0600、有限草案数/过期清理；Desktop 预览按需读取；拒绝二进制/符号链接 | no |
| R4 | 同名 Skill 覆盖策略不明确导致误覆盖 | 已有 Skill/配置被破坏 | MVP 默认 `skill.name-conflict` 阻断；更新已有 Skill 作为后续变更（diff/版本/保留启用状态）；用户在设置页显式移除后再创建 | no |
| R5 | `safety.yaml` 引入前旧 Core 回滚后忽略该文件，生产 Skill 失去策略约束 | 回滚期间安全边界下降 | 发布/回滚说明要求存在生产安全 Skill 时不回退 Core runner；Desktop 入口回滚不影响已安装包；后续可考虑在 manifest 标记最低 runner 能力 | no |
| R6 | `skill.create` 请求与草稿跨会话/跨项目绑定复杂，可能重放或错装 | 越权安装/竞态 | 请求/计划/apply 全部校验 session/root/draft/plan 快照绑定与一次性消费；Desktop 异步单调序号；核心测试覆盖 cancel/expired/cross-session/stale plan | no |
| R7 | 静态规则误报合法运维脚本（例如注释/变量名出现 delete） | 创建失败挫败感 | 诊断给出精确文件/行号/pattern；规则基于 AST/受限模式优先，明确诊断与继续修改流程；后续可放开经确认的例外但 MVP 保持 fail-closed 更安全 | no |
| R8 | `+` 操作栏与设置页双入口的 tag/卡片交互复杂度 | UX 不一致/重复实现 | 共用 `SkillsService`/`SkillDraftCard` 与同一 `skill.create` 流程；`+` 使用 tag 模式，设置页复用同一控制器与作用域参数；temp offscreen 冒烟验证 | no |
| R9 | Desktop UI 单测套件已移除，Draft 卡片/入口回归风险 | UI 回归发现较晚 | 组件保持简单组合、Draft 卡片逻辑容器状态有限；用纯 Python/临时离屏冒烟脚本与真实窗口手工检查；Core 侧严格单测覆盖协议/安全/事务 | no |
| R10 | 是否在 MVP 支持“继续修改”导致草案版本迭代复杂 | 流程实现膨胀 | MVP 的“继续修改”定义为关闭/释放当前 pending 请求并回到对话让 Agent 重新 `hek_skill_propose` 生成新草案（新 draft id），不做原地持久化编辑/版本树；历史草案可清理 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [x] C1 Confirm the recommended architecture and component boundaries in D1/D2/D3.
- [x] C2 Confirm interface, data, compatibility, and migration choices in D2/D5（含 `safety.yaml` 可选扩展、草稿存储与 MVP 禁止同名覆盖）.
- [x] C3 Confirm delivery, rollback, verification, and accepted residual risks in D4/D5 与 Risks R1/R5/R9.
- [x] C4 Resolve every item marked as blocking in Risks and Open Questions（当前无阻断项）.
