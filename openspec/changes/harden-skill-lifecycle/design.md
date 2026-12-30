# Design

## Design Summary

本设计按 **P0 → P1 → P2** 优先级补齐 HEK Skill 生命周期的三块能力，借鉴 `D:\project-personal\linksense` 中被验证过的协议与状态模型（只借鉴设计，不复制其 CPAL-1.0 源码或 Node/Postgres/Redis 架构）：

1. **P0 `skill-proposal-trust`**：把现有的草案校验 diagnostics 升级为统一的 `skill-risk.v1` 结构化风险摘要；在 `skill.create` 请求/草案/计划/apply 之间增加 `approval_reference`、`content_digest`、`expires_at` 绑定与一次性显式用户确认；高风险 Skill 必须由用户在 Desktop `skill_draft` 卡片明确确认，通用 `user.prompt` 不能替代受保护安装审批。
2. **P1 `skill-credential-bindings`**：把当前扁平的 `<global>/secrets/<skill>.env` 升级为“全局凭据值文件 + 结构化绑定元数据”的两层模型，支持 `env_key ↔ credential_key`、按环境映射、`configured/missing/disabled/conflict/invalid` 状态、按字段 patch/禁用/轮换、`last_used_at` 与 Desktop 低代码状态展示，同时保持旧密钥文件兼容。
3. **P2 `skill-update-lifecycle`**：在现有 create 事务之外增加显式更新事务，使用确定性 `base_revision` 做乐观锁、返回文件级 diff，支持 `edit`（仅更新 `SKILL.md`/描述并保留其他文件与元数据）与 `replace`（整包更新并删除多余文件），复用 `Plan → Confirm → Apply → Receipt`、备份/回滚、操作锁与 `skills_changed` 刷新。

三块能力均为增量扩展，不改变现有 `skill-pack.v1`、旧包运行、旧 `skill.create` 冲突规则与既有 MCP/API/CLI 行为；实现顺序按优先级逐块交付、逐块验证与版本递增。

## Scope and Constraints

- In scope:
  - P0：`skill-risk.v1` 契约/计算、草案/请求/计划/apply 的 `approval_reference`/`content_digest`/`expires_at` 绑定、Desktop `SkillDraftCard` 风险与审批引用展示、MCP/API 字段返回、显式确认与审计/诊断。
  - P1：全局凭据绑定元数据与值存储、状态枚举、按环境映射、patch/disable/rotation、`last_used_at`、catalog/runner 集成、Desktop 低代码状态与部分更新 UI、旧 `secrets/<skill>.env` 兼容。
  - P2：Skill `base_revision`、文件 diff、`skill.update.plan/apply`、`edit`/`replace`、staging/备份/回滚/冲突锁、Desktop 更新预览/编辑/确认/刷新、API 与诊断。
- Out of scope:
  - 不引入第三方加密库、数据库、Redis、Node 运行时或远程市场/多租户；不复制 LinkSense 源码；P1 的本地静态加密/OS keyring 集成留作后续变更，本变更先保证受控全局文件、`0600`、原子写入、拒绝符号链接与不回显明文。
  - 不开放 Agent/MCP 直接更新/写入已安装 Skill；不改变内置 Skill 只读性；不自动执行草案/更新脚本做“测试”；不提供 `hek init`。
  - 不实现 LinkSense 的远程来源 marketplace/clawhub 信任等级与组织记忆/隐私策略；它们仅在后续设计中复用本变更的 risk summary/binding 边界。
- Constraints:
  - Core 保持 Python 3.11+ 零第三方运行时依赖；复用 `contracts/validate.py`、`kernel/yaml.py`、`kernel/paths.py`、`kernel/apply.py`、`kernel/plan_store.py`、`kernel/operation.py`、`engine/desktop_requests.py`、`engine/skills/*`。
  - 所有 Skill 安装/更新继续遵守 `Plan → Confirm → Apply → Receipt`、`plan_id` 目标快照绑定、备份与失败回滚；凭据写入原子、`0600`、不进入项目仓库或 Skill 包。
  - Desktop 遵守 `docs/desktop-v2-ui.md` 分层：组件只发意图信号、页面/控制器编排、服务 Qt-free、`async_task.submit` + 单调序号、无硬编码文案、`retranslate()`；UI 测试套件不新增，采用 `compileall` + 临时离屏冒烟。
  - 新契约/诊断全部登记并纳入 Core 资产/版本快照；Core/Desktop 双版本独立递增。
- Assumptions:
  - 基于当前工作树中已实现的 `add-skills-creator` 与 Desktop 环境变量配置；`skills-creator` 以及现有 `skill.create.plan/apply`/`env_config.save_skill_env`/`catalog.list_skills` 是后续演进的起点。
  - 本地单用户场景不需要跨节点签名密钥服务；`approval_reference` 采用 Core 生成的不可猜测随机引用并保存在本地请求/计划/草案记录中即可完成一次性与篡改检测。若未来需要跨进程离线验证，可再升级为 HMAC 签名 token，不改协议字段。

## Current State

当前 Skill 创建与安全基线已经落地，但存在本次要解决的缺口：

- Entry points:
  - `hek-core/src/hek_core/engine/skills/creator.py`：`validate_skill_draft`、`create_draft`、`skill_create_plan`、`skill_create_apply`；草案 JSON 位于 `<global>/v2/skill-drafts/`，返回 safety 摘要与 diagnostics。
  - `hek-core/src/hek_core/engine/skills/static_safety.py`：生产草案静态风险扫描（`skill.static-risk`）。
  - `hek-core/src/hek_core/engine/skills/store.py`、`catalog.py`、`service.py`：`skill-pack.v1` 校验、`env_groups`/`missing_env`、导入/启停/移除事务、装配 `skill.create` 与 Desktop 卡片。
  - `hek-core/src/hek_core/engine/skills/env_config.py`：当前仅支持写入 `<global>/secrets/<skill>.env` 的扁平 `KEY=VALUE` 配置与简单状态（`missing_env`）。
  - `hek-core/src/hek_core/engine/desktop_requests.py`：`skill.create` 请求校验、session 绑定、过期与 approved/cancelled 状态；当前有 `expires_at` 与会话绑定，但无独立 `approval_reference`/`content_digest`/`risk_summary`。
  - `hek-core/src/hek_core/engine/skills/runner.py`：按 `safety.yaml` 校验 `env`、只读/审批、按环境注入变量并记录审计；`store.resolve_env_values` 当前仅区分找到/缺失。
  - `hek-desktop/src/hek_desktop/components/skills/skill_draft_card.py`、`components/settings/skills_section.py`、`pages/skills_controller.py`、`pages/workspace_chat_controller.py`、`services/{skills_service,desktop_request_service}.py`：Draft 卡片、技能设置、环境变量低代码配置与安装刷新。
  - `hek-core/src/hek_core/api/server.py`、`mcp/tools.py`：`hek_skill_propose`、`skill.draft.validate`、`skill.create.plan/apply`、`skill.env` 相关 Core 服务。
- Current owners: Core 拥有 Skills 契约/校验/草案/事务/凭据存储/runner/MCP/API/Desktop 请求队列与审计；Desktop 拥有工作台与设置页的展示/交互编排；`skills-creator` 只通过 `hek_skill_propose` 提案，不直接写目标目录。
- Evidence: `openspec/changes/add-skills-creator/**`、`docs/skill-packs.md`、`docs/desktop-v2-ui.md`、`hek-core/tests/unit/test_skill_creator.py`、`test_skills.py`、`test_desktop_requests.py`、`test_mcp.py`、`test_api.py`、`test_contracts.py`、`test_versioning.py`；当前实现已支持 Desktop 环境变量低代码配置但无绑定状态/更新 diff 模型。

## Architecture and Relationship Topology

目标边界：Core 继续作为 Skill 风险、审批引用、凭据绑定与更新 diff 的唯一权威；Desktop 只负责展示/收集意图并通过 Qt-free `SkillsService`/`DesktopRequestService` 调用；Skill 包本身仍不包含任何凭据值，内置 Skill 仍只读。

```mermaid
flowchart LR
    subgraph Desktop
        DraftCard[SkillDraftCard / risk summary]
        Settings[SkillsSettingsSection + update dialog]
        ChatCtl[WorkspaceChatController]
        SkillsCtl[SkillsController]
        Svc[SkillsService]
        ReqSvc[DesktopRequestService]
        DraftCard --> ChatCtl
        Settings --> SkillsCtl
        ChatCtl --> Svc
        ChatCtl --> ReqSvc
        SkillsCtl --> Svc
    end
    subgraph Core
        Risk[risk summary\nskill-risk.v1]
        Creator[creator.py\nproposal/plan/apply]
        Req[desktop_requests\nskill.create + approval_reference]
        Update[skill_update.py\nrevision/diff/edit/replace]
        Cred[credential store + bindings\nenv_config.py]
        Catalog[catalog/store]
        Runner[skills.runner]
        Audit[skill_audit / receipts]
        Creator --> Risk
        Creator --> Req
        Creator --> Catalog
        Update --> Catalog
        Update --> Risk
        Update --> Req
        Cred --> Catalog
        Runner --> Cred
        Runner --> Audit
        Svc --> Creator
        Svc --> Update
        Svc --> Cred
        ReqSvc --> Req
    end
    subgraph GlobalStorage
        Drafts[(v2/skill-drafts)]
        Requests[(desktop request queue)]
        CredMeta[(v2/skill-credentials.json)]
        Secrets[(secrets/skill.env 0600)]
        Installed[(plugins/skills + skills.json/.hek/skills.yaml)]
        Plans[(plan store + backups + receipts)]
    end
    Creator --> Drafts
    Creator --> Requests
    Update --> Plans
    Update --> Installed
    Cred --> CredMeta
    Cred --> Secrets
    Runner --> Secrets
    Installed --> Catalog
```

保持不变：`store.validate_pack`/`skill-pack.v1` 字段校验、内置 `engineering`/`workspace-actions`/`skills-creator` 只读保护、旧 `secrets/<skill>.env` 读取、`skill.create` 默认同名冲突阻断、`hek://skill/*` 资源与现有 MCP/API 接口 envelope。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `engine/skills/risk.py`（或 `creator.py` 内实现） | 计算 `skill-risk.v1` 结构化摘要（不含值/全文）、`content_digest`、`requires_explicit_approval` | `store`、`static_safety`、`contracts` | 审批状态转换、文件写入 | add |
| `engine/skills/creator.py` | 草案/请求/计划/apply 绑定 `approval_reference`/`content_digest`/`expires_at`，显式确认与一次性消费，风险摘要进入响应/计划 | `risk`、`desktop_requests`、`store`、`service`、kernel | 凭据值解析、更新 diff 策略 | modify |
| `engine/desktop_requests.py` | `skill.create` 载荷新增 `approval_reference`/`content_digest`/`risk_summary` 校验；过期/取消清理；禁止 generic user.prompt 授权 | 现有队列/会话 | 计算风险摘要、写 Skill 文件 | modify |
| `engine/skills/env_config.py`（可拆 `credentials.py`） | 凭据绑定元数据、全局值文件原子读写、状态枚举、patch/disable/rotation、`last_used_at`、旧 `.env` 兼容、拒绝符号链接/非法值 | `store`、`kernel.paths`、`config.global_dir` | Desktop 渲染、Skill 安装事务 | modify |
| `engine/skills/catalog.py` / `store.py` | 暴露 `env_groups`、每环境凭据状态、`missing_env`、风险摘要字段；保持旧包兼容 | `risk`、`env_config` | 持有 Secret 值到响应/日志 | modify |
| `engine/skills/runner.py` | 按选中环境解析 active 凭据；`disabled/conflict/invalid`/missing 在 spawn/审批前阻断；更新 `last_used_at` 与无明文审计 | `env_config`、`store`、`desktop_requests`、`skill_audit` | 创建/更新 Skill、UI 状态 | modify |
| `engine/skills/skill_update.py` 或 `service.py` | `base_revision` 计算、文件 diff、`edit`/`replace` 更新计划/应用、staging/原子替换/备份/回滚/冲突锁 | `store`、`service`、`risk`、kernel apply/plan_store/operation | 凭据管理、Desktop 交互 | add/modify |
| `api/server.py` / `mcp/tools.py` | 返回/校验风险摘要、审批引用、凭据元数据、更新 plan/apply；不暴露秘密值；不提供 MCP 直接更新写 | `creator`、`env_config`、`update` | 绕过 Desktop 确认或直接写文件 | modify |
| Desktop `skill_draft_card.py` | 展示风险摘要、环境矩阵、审批引用/有效期、安装禁用状态；只发意图信号 | Qt/theme/i18n/metrics | 调服务、写文件、计算风险 | modify |
| Desktop `skills_section.py` / `skills_controller.py` / `skills_service.py` | 凭据状态/掩码输入 patch/disable/enable/last-used；更新入口与 diff/风险预览/确认；异步单调序号与 `skills_changed` 刷新 | Qt-free services、i18n | 持有明文/直接调用 Core 引擎/写文件 | modify |
| Desktop `components/skills/skill_update_dialog.py` | 更新预览（zip/folder 或编辑 SKILL.md）、diff 展示、确认/取消意图信号 | Qt/theme/i18n/metrics | 计算 diff、写文件 | add |
| `engine/skill_audit.py` / `contracts/diagnostics.yaml` | 审计 `approval_reference`/`content_digest`/`risk_summary` 分类/凭据 `last_used_at` 与状态结果（无明文）；登记新诊断 | 现有审计 | 保存完整输出/凭据 | modify |

## Runtime Flows

### P0：提案 → 风险摘要/审批引用 → 明确确认 → 安装

```mermaid
sequenceDiagram
    participant A as Agent
    participant M as HEK MCP
    participant C as creator/risk
    participant R as desktop_requests
    participant D as Desktop SkillDraftCard
    participant U as User
    participant K as kernel apply/plan_store

    A->>M: hek_skill_propose(files/summary)
    M->>C: validate draft (+ risk summary, content_digest)
    C->>R: create skill.create(approval_reference, content_digest, risk_summary, expires_at)
    R-->>M: request_id + approval_reference
    M-->>A: pending envelope (draft/request/risk/expiry)
    D->>R: poll pending skill.create for session
    D-->>U: render risk summary/env matrix/approval_reference/expiry
    U->>D: explicit Install click
    D->>C: skill.create.plan(draft_id, session, approval_reference?)
    C->>R: verify pending/session/digest/reference/expiry
    C->>K: save snapshot-bound plan
    C-->>D: preview plan
    D->>C: skill.create.apply(plan_id, confirm=true, approval_reference)
    C->>R: verify single-use approval + digest + reference
    C->>K: apply_stored_plan (backup/rollback/receipt)
    C->>R: mark request approved (result source=user)
    C-->>D: receipt + skill installed -> skills_changed
```

失败分支：草案校验失败不创建请求；风险高但用户未明确确认、取消、超时、跨会话、引用/摘要不匹配、重复 apply 均 fail-closed 且目标零写入；过期请求在读取/轮询时转为 `expired` 并取消草案；新提案 supersede 旧 pending 请求，旧引用不可安装。

### P1：凭据绑定 patch/禁用/轮换与运行时解析

```mermaid
sequenceDiagram
    participant D as Desktop Skills card
    participant S as SkillsService
    participant E as env_config/credential store
    participant C as catalog
    participant R as runner
    participant A as skill_audit

    D->>S: save_env(skill, patch{set/remove/disable/enable})
    S->>E: validate + atomic write metadata/0600 value file
    E-->>S: redacted metadata/status (no values)
    S-->>D: refresh list -> per-env status badges
    A2[Agent] ->> R: hek_skill_run(env=prod, args)
    R->>E: resolve selected env bindings
    E-->>R: configured values or missing/disabled/conflict/invalid
    alt unavailable
        R-->>A2: blocked before spawn/approval (no value leak)
    else available
        R->>R: inject only selected env values + run
        R->>E: touch last_used_at
        R->>A: audit environment/outcome (no values)
        R-->>A2: bounded/redacted result
    end
```

失败分支：非法名称/值/符号链接路径返回 `skill.env-invalid` 且保留旧文件；冲突/禁用/缺失在 spawn 前阻断；写失败/轮换失败保留旧值与绑定；旧 `.env` 无结构化元数据时仍解析为 active 绑定。

### P2：已有 Skill 更新（revision + diff + edit/replace）

```mermaid
sequenceDiagram
    participant U as User
    participant D as Settings/Update dialog
    participant S as SkillsService
    participant U2 as skill_update/service
    participant K as kernel apply/plan_store
    participant C as catalog/actions

    U->>D: choose update (zip/folder or edit SKILL.md), mode edit/replace
    D->>S: skill.update.plan(skill, scope, mode, base_revision, candidate)
    S->>U2: validate pack/safety/static + compute revision/diff
    U2-->>D: preview {base_revision, changes, risk/safety, plan_id}
    U->>D: explicit Confirm
    D->>S: skill.update.apply(plan_id, confirm=true)
    S->>U2: verify snapshot/base_revision/confirm/operation lock
    U2->>K: apply_stored_plan (atomic files/state, backup, rollback, receipt)
    U2-->>D: receipt + updated skill
    D-->>C: skills_changed -> refresh list and + actions
```

失败分支：内置 Skill/空 diff/无效包/危险安全策略在计划前拒绝；`base_revision` 缺失/错误、预览后目标变化、并发 apply 以冲突/`plan.changed` 拒绝；apply 失败回滚所有文件/状态，旧 Skill 仍可用且可重新计划。

## Interfaces and Data

- P0 数据/字段：
  - `skill-risk.v1` schema/JSON 字段：`schema_version: 1`、`content_digest`（`sha256:...` 对 bounded pack files 的确定性摘要）、`source_type`（`draft`/`import`/`update`）、`files_count`、`scripts_count`、`script_risks: {read, write}`、`contains_scripts`、`contains_external_references`、`contains_dependency_download_commands`、`requires_environment_variables`、`declared_environment_keys`、`environment_groups`（id/level/names）、`production_governed`、`static_risk_count`、`requires_explicit_approval`、`warnings`；不得含值/全文。
  - 草案/请求/计划/apply 新增字段：`approval_reference`（`approval-[A-Za-z0-9_-]{16,80}` 或随机 128-bit 以上、请求记录中持久化）、`content_digest`、`risk_summary`、`expires_at`；`skill.create.apply` 接受可选 `approval_reference` 但必须与请求/计划/草案匹配（旧无字段请求沿用旧行为并继续受 session/draft/plan 校验）；`result_source`/`decided_by` 区分用户/超时/系统。
  - 错误码：`skill.approval-invalid`（复用）、`skill.draft-not-found`（复用）、`skill.draft-expired`（新增或沿用 expired 语义）、`skill.risk-invalid`（如需）；均由 blocked envelope 返回，exit_code=2，并登记 diagnostics/remedy。
- P1 数据/字段：
  - 凭据元数据（建议 `skill-credential-bindings.v1`，全局 `<global>/v2/skill-credentials.json`，`0600`）：每 Skill 条目含 `skill`、`bindings[]`（`environment`/`env_group`、`env_key`、`credential_key`、`status: active|disabled`、`created_at`、`updated_at`、`last_used_at`）、`updated_at`；值文件沿用 `<global>/secrets/<skill>.env`（key 为 `credential_key`；旧文件无元数据时自动推导 `credential_key = env_key` 的 active 绑定并兼容读取）。
  - API 状态字段：`env_groups[].names` 与每个 env_key 状态 `configured|missing|disabled|conflict|invalid`；`missing_env` 保留缺失（含 disabled/conflict/invalid? 明确：`missing_env` 表示不可用状态的 names，或新增 `env_status` 给精确状态，旧 `missing_env` 至少包含 missing/invalid/conflict/disabled 以保持 fail-closed UI 提示）。
  - 保存接口（Core 服务与可选 API）：`save_skill_env(skill, updates)` 兼容旧 dict 值（等价 `set`）并扩展结构 `{set?: {key: value}, remove?: [key], disable?: [key], enable?: [key]}`；返回 `status/ok/skill/configured/updated/removed/disabled/enabled/diagnostics`，绝不返回值或文件内容。
  - 诊断：`skill.env-invalid`（已有）、`skill.credential-conflict`、`skill.credential-disabled`、`skill.credential-invalid` 等登记 `diagnostics.yaml` 与本地化 remedy；runner 在 spawn/审批前返回 blocked。
- P2 数据/字段：
  - `skill.update.plan` 输入：`skill`、`scope`、`base_revision`、`mode: edit|replace`、`source`/`files`（zip/目录/结构化编辑 payload）；输出：`status: preview`、`plan_id`、`skill`、`scope`、`mode`、`base_revision`、`new_revision`、`changes: {added, modified, deleted, unchanged_count}`、`files`（path/bytes/sha256）、`preview`（含安全/风险摘要）和 `diagnostics`。
  - `skill.update.apply` 输入：`plan_id`、`confirm=true`、`scope`、`project_root`；输出：复用 `_apply_result` 的 receipt/backup/rolled_back/errors/preview 结构，成功时 `status: ok`、receipt id/path、`new_revision`。
  - `base_revision`：`sha256` 对规范 JSON（skill name、description/display metadata、按路径排序的文件 path+sha256+executable）计算；状态的 `enabled`/`disabled_actions` 不纳入 revision（单独操作可保持不变）。
  - 诊断：`skill.update-conflict`、`skill.update-unchanged`、`skill.revision-invalid`、`skill.builtin-readonly`（复用）、`skill.name-conflict`（create 仍用）等。
- Validation and errors:
  - 所有 risk/binding/update 输入按现有 `contracts/validate.py` schema + 语义校验；错误使用 `api-envelope.v1`、blocked exit_code=2、结构化 `diagnostics[]` 与 `error_code`；未知/非法/超限/路径越界/符号链接/重复条目拒绝且不写入。
  - 审批引用在 request/plan/draft 状态不一致、过期、跨 session/project、重复使用时全部 fail-closed。
- Persistence / schema:
  - P0：草案 JSON 与 `skill.create` 请求/计划 extra 增加字段；不新增数据库迁移；不写项目事实文件。
  - P1：全局 `<global>/v2/skill-credentials.json` + `<global>/secrets/<skill>.env`；原子写入/临时文件替换/`0600`/拒绝符号链接父目录与文件；旧 `.env` 保持可读，不写入 Skill 包或项目。
  - P2：沿用全局/项目 Skill 目录、`skills.json`/`.hek/skills.yaml`、plan store/backup/receipt；不新增数据库迁移，不修改内置 Skill 文件。
- Compatibility:
  - 旧 `skill-pack.v1` 无 `safety.yaml` 包、无凭据元数据包、旧 `skill.create` 请求/旧 API/MCP/CLI 调用保持向后兼容；新增字段为可选/默认值；不改变 `workspace-actions`/`engineering`/`skills-creator` 只读与 `skill.create` 同名冲突阻断。

## Quality and Operations

- Security and permissions:
  - P0：`approval_reference` 使用不可猜测随机值（secrets.token_urlsafe/hex >=128-bit）且只作引用不存秘密；永远不会把参考当作授权替代；generic `user.prompt`/MCP/CLI 不得替代 `skill.create` 的 Desktop 确认；请求/计划/apply 校验 session、project root、draft、digest、reference、expiry 与单次消费。
  - P1：凭据值只存在全局受控目录，`0600`、异步原子替换、拒绝符号链接、校验变量名/单行/长度；API/MCP/Desktop/audit/诊断绝不返回值或文件内容；runner 在 spawn/审批前完成状态校验，按选中环境隔离注入，沿用脱敏/截断；明确声明不是 OS 沙箱，生产仍要求只读账号。
  - P2：更新只允许非内置 Skill、仅显式更新模式、校验候选包与安全策略；staging/备份/回滚与操作锁，防止并发写坏；不提供 MCP 直接更新写。
- Reliability:
  - P0：草稿/请求/计划可重试，过期/取消清理；apply 幂等且单次消费；失败保留草案可重新计划或取消；新提案 supersede 旧 pending。
  - P1：部分更新/轮换原子性；写失败保留旧值/旧绑定；禁用不丢值；状态读取确定性；`last_used_at` 失败不阻断运行。
  - P2：`base_revision` 乐观锁 + plan snapshot + operation lock；apply 失败回滚文件/状态；空 diff/冲突/过期计划拒绝；重启后可从旧 revision 重新计划。
- Observability:
  - P0：草案/请求/审批/计划/apply 审计含 `draft_id`/`request_id`/`approval_reference`/`content_digest`/risk 分类/outcome/actor/source，无明文；API/MCP envelope 携带 diagnostics/error_code。
  - P1：凭据状态/保存/禁用/轮换/`last_used_at` 审计只记录 key 名称、环境、状态、时间、actor，不记录值；runner 审计继续记录 environment/policy/outcome。
  - P2：更新计划/apply/receipt/operation log 记录 skill、scope、`base_revision`/`new_revision`、diff 计数、backup_id、receipt_id、失败诊断。
- Performance and capacity:
  - P0 风险摘要遍历已校验的 bounded files（沿用 2 MiB/200 文件/512 KiB 单文件边界），无脚本执行；请求/计划载荷受限。
  - P1 凭据元数据/文件按 Skill 读写（key 数/值长度有界，沿用 ≤128 keys/8192 字符/值），Desktop 状态展示只传元数据；catalog 解析按需读取。
  - P2 diff 以文件 hash 比较，不读取未变化大文件内容之外内容；staging/备份并复用现有 limits；不新增常驻进程。
- UX / accessibility:
  - P0 `SkillDraftCard` 展示风险摘要、环境矩阵、审批引用、有效期；过期/不匹配禁用安装并显示本地化原因；按钮有明显焦点/禁用态；`retranslate()`。
  - P1 Skills 卡片展示每环境状态徽标/掩码输入/禁用启用/上次使用，提示不回显明文；保存只提交非空字段；错误可读且不覆盖已输入未保存内容（除非刷新重建）；中英文完整。
  - P2 更新对话框展示模式、revision、diff 计数/文件列表、风险与安全摘要、诊断；确认后进度/成功/失败可读；失败保留旧 Skill；中英文与 `retranslate()`。

## Delivery and Rollback

- Implementation order（严格按优先级）：
  1. **P0**：`skill-risk.v1` schema + 风险摘要计算/测试 → 草案/请求/计划/apply `approval_reference`/`content_digest`/`expires_at` 绑定与诊断 → MCP/API/Desktop `SkillDraftCard` 展示/显式确认 → Core/Desktop 测试与文档。
  2. **P1**：凭据绑定元数据/值存储/状态枚举/兼容旧 `.env`/patch/disable/rotation/`last_used_at` → catalog/runner/审计/诊断 → Desktop Skills 卡片状态与低代码编辑/禁用启用/刷新 → Core/Desktop 测试与文档。
  3. **P2**：`base_revision` + 文件 diff + `skill.update.plan/apply` + `edit`/`replace` + staging/备份/回滚/冲突锁 → API/诊断 → Desktop 更新对话框/预览/确认/刷新 → 测试/文档。
  4. 版本与资产快照：每次 Core/Desktop 改动按仓库规则分别 `bump_version.py`，契约/资产变更重建 Core snapshot；最终全量 Core 测试、Desktop `compileall` + 离屏冒烟、`openspec validate --strict --no-interactive`。
- Migration / rollout:
  - 无数据库/项目事实迁移；P0 旧请求/旧草案无新字段时按旧字段兼容处理；P1 旧 `secrets/<skill>.env` 自动作为 active 绑定读取，首次 Desktop 保存/禁用时才写 `v2/skill-credentials.json`；P2 只对显式调用更新流程的非内置 Skill 生效，旧 create/import 不变。
  - 建议先发 Core（P0/P1/P2 契约与默认行为兼容），再发 Desktop（卡片/设置/更新 UI）；Desktop 回滚后旧 UI 仍可管理已安装 Skill，但新风险摘要/凭据状态/更新入口不显示；Core 回滚时 P1 metadata 文件可被旧 Core 忽略、旧 `.env` 仍有效；P0 新增请求字段需确认旧 Core 不拒绝未知字段或在回滚前完成旧请求清理（旧 `desktop_requests` 对 params 白名单较严格，回滚方案要求先清理 pending `skill.create` 请求或保留新 Core 直到无 pending 请求）。P2 计划/状态沿用现有格式，旧 Core 可读取已更新 Skill；失败的 update 计划在新 Core 回滚前清理。
- Rollback:
  - 代码/数据：P0 请求/计划/草案是临时/可清理状态；回滚前取消 pending `skill.create` 并删除未消费草案；已安装 Skill 不受影响。P1 保留已写入的 `v2/skill-credentials.json`（旧 Core 忽略）与 `secrets/<skill>.env`（旧 Core 仍读），需要回滚到旧运行时旧文件仍可解析；P2 已更新 Skill 是正常 `skill-pack.v1` 包，可由旧 Core 继续读取/移除；未应用计划可由新 Core 清理。
  - Contract rollback 需同步删除新增 schema/诊断/测试断言并恢复版本快照；不得回滚用户项目事实或已安装 Skill。
- Stop conditions:
  - 若 P0 `approval_reference`/digest/expiry 无法在不破坏旧 `skill.create`/session 语义前提下强制绑定，或发现 generic prompt/MCP 可绕过显式审批，或任何生产方式能未确认安装 → 停止发布。
  - 若 P1 凭据值在任何响应/日志/诊断/Desktop 泄漏，或状态/符号链接/原子写无法在所有平台 fail-closed，或破坏旧 `.env` 兼容 → 停止发布。
  - 若 P2 更新事务不能在 `base_revision` 冲突/apply 失败时保证旧 Skill 完整回滚，或内置 Skill/跨作用域被更新，或 diff/安全校验可被绕过 → 停止发布。

## Decisions and Alternatives

### D1: 使用独立 `skill-risk.v1` 风险摘要，不改写 `skill-pack.v1`
- Choice: 新增版本化 `skill-risk.v1` schema 与确定性计算，作为 validation/draft/request/plan/update 预览的只读派生输出。
- Reason: 现有 `skill-pack.v1` 对未知字段严格拒绝且需兼容旧包；独立摘要可同时服务 MCP/API/Desktop/module，不污染包格式。
- Alternatives: 把 risk 字段塞进 manifest（破坏旧校验/兼容）；只在 Desktop 前端拼 diagnostics（不可复用、无法审计/比较）。
- Consequences: 新增 schema/资产/快照和重复测试；旧包无需迁移；`content_digest` 与现有 `pack_digest` 需明确同一/兼容算法（以现有 sha256 文件摘要为基础，包含规范路径/内容）。
- Owner: `engine/skills/risk.py`、`contracts/schemas/skill-risk.v1.json`。

### D2: `approval_reference` 存本地随机引用 + 记录校验，而非引入签名/外部服务
- Choice: Core 生成 >=128-bit 随机 `approval_reference` 写入 `skill.create` 请求/计划/草案关联记录，通过本地记录状态 + `content_digest` + session + expiry + 单次消费校验；不新增加密依赖。
- Reason: HEK 是本地单用户文件事务架构，随机引用 + 本地持久化已足够防止误用/重放/旧计划；签名 token 主要解决跨节点/无状态验证，当前无该需求。
- Alternatives: 直接复用 `draft_id`（可猜测性/不显式绑定审批语义弱）；引入 HMAC/JWT（增加密钥管理但不提升当前本地威胁模型）。
- Consequences: 请求/计划/草案之间需保存同一引用并处理过期/清理；未来可无痛升级为签名 token（字段不变）。
- Owner: `engine/desktop_requests.py`、`engine/skills/creator.py`。

### D3: `skill.create` 专用请求是唯一 Skill 安装审批通道
- Choice: 受保护 Skill 安装/更新/高风险草案只通过会话绑定的 `skill.create` 请求与 Desktop `SkillDraftCard` 显式点击确认；通用 `user.prompt`、`confirm` 默认值、超时、取消或系统事件永不算授权。
- Reason: 遵守既有 `add-desktop-user-prompts` 边界（`user.prompt` 不能授权受保护操作），保留现有 session/draft/plan 语义，减少双通道审批分叉。
- Alternatives: 允许 `user.prompt` 的 `purpose=approval` 授权（会与现有规范冲突且扩大攻击面）；仅靠命令行确认（无法保证 Desktop 可见/审计）。
- Consequences: Desktop 卡片必须展示足够风险与引用信息；API/CLI 调用不能绕过卡片审批，只能在有效 Desktop 会话/请求路径内执行。
- Owner: `components/skills/skill_draft_card.py`、`pages/workspace_chat_controller.py`、`desktop_requests.py`。

### D4: 凭据采用“值文件 + 绑定元数据”两层结构，保持旧 `.env` 兼容
- Choice: 元数据 `<global>/v2/skill-credentials.json`（skill/环境/env_key/credential_key/状态/时间），值仍放 `<global>/secrets/<skill>.env`（key 为 credential_key）；旧文件无元数据时自动推导 active 绑定。
- Reason: 既有 `.env` 已有用户/测试兼容，无需迁移；绑定元数据支持状态、禁用、按环境映射与 `last_used_at`，同时避免把值混入 JSON/日志/目录。
- Alternatives: 全部塞进单个 JSON（容易把值与元数据混在一起泄露/难以保持旧 `.env` 兼容）；只保留 `.env`（无法表达 disabled/conflict/last_used/多环境映射）。
- Consequences: 两文件需原子一致更新顺序（先写值后写 metadata? 需失败回滚/幂等重试策略）；值 key 可以是 credential_key，旧 `.env` 中 env_key 作为默认 credential_key 读取。
- Owner: `engine/skills/env_config.py`、`engine/skills/store.py`、`engine/skills/runner.py`。

### D5: 凭据写操作采用受控原子 patch，不进入 Skill 安装 Plan/Apply，但遵循安全/审计边界
- Choice: Desktop 保存 credential patch 通过 Core `save_skill_env` 原子写值文件 + metadata，返回无明文状态；runner 读时 touch `last_used_at`；不把它混入 Skill pack 的 Plan/Apply（凭据不是项目/Skill 文件）。
- Reason: 凭据更新频率高于 Skill 安装，且值不能进 plan 文件/receipt；保持既有 Skill 事务不受影响，同时仍做原子写/权限/合法校验/审计。
- Alternatives: 每次改密码都生成 Skill 安装计划（过度且会把值写入 plan 风险高）；直接前端写文件（违反分层/绕过校验）。
- Consequences: 需独立锁/原子写与失败保留；无法用 `plan_id` 预览凭据值（正确，值不该展示）。
- Owner: `engine/skills/env_config.py`、`pages/skills_controller.py`。

### D6: 更新使用 `skill.update.plan/apply` 独立操作，复用 kernel apply/backup/rollback
- Choice: 新增显式 update API/服务操作；`base_revision` 校验目标当前内容，计划输出文件 diff，apply 复用现有 `apply_stored_plan`/备份/回滚/操作锁/scoped state；`edit` 只生成 SKILL.md/描述动作，`replace` 生成 create/update/delete 动作。
- Reason: 与现有 create 同名冲突策略分离，避免 `skill.create` 行为回退；复用成熟事务内核，满足 Plan/Confirm/Apply/Receipt 约束。
- Alternatives: 在 create 中隐式允许覆盖（违背当前 MVP 保护）；重写 staging 目录替换引擎（增加分叉/回滚风险）。
- Consequences: update plan extra 需携带新 revision/diff/mode；apply 后 state 更新保留 enabled/disabled_actions；staging 失败需清理临时/备份。
- Owner: `engine/skills/skill_update.py`/`service.py`。

### D7: `base_revision` 基于包内容与受控元数据，排除启用状态
- Choice: revision 包含 skill name、description/display/label 等文件/元数据摘要，不包含 `enabled`/`disabled_actions` 状态。
- Reason: 启停/动作开关是独立操作，不应导致更新预览失效；而文件/描述变化必须让旧预览冲突拒绝。
- Alternatives: 包含状态（用户启停后无法应用已预览更新）；仅用文件 mtime（不可靠/不可跨平台）。
- Consequences: state 仍需 plan snapshot 校验防并发写；revision 字段进入 preview/plan/apply/审计。
- Owner: `engine/skills/skill_update.py`、`catalog.py`。

### D8: Desktop 低代码优先内联状态 + 独立更新预览对话框，保持分层与异步模式
- Choice: P1 在现有 Skills 卡片内渲染每环境凭据状态/掩码输入/禁用启用/保存意图；P2 新增 `SkillUpdateDialog` 展示更新模式/diff/风险预览，组件只发意图，控制器经 `SkillsService` 异步提交并使用单调序号丢弃过期结果、成功后 `skills_changed` 刷新。
- Reason: 延续现有设置页架构与 i18n/样式规则，避免新增独立页面和大范围导航；更新 diff 内容复杂，独立对话框比卡片内塞表单更清晰。
- Alternatives: 每个变量独立弹窗（操作碎片化）；把更新、创建、导入合并成单页向导（复杂且难复用现有设置卡片）。
- Consequences: 需要新增 i18n 文案、焦点/禁用/错误态与离屏冒烟；组件不调用 Core 引擎或写文件。
- Owner: `components/settings/skills_section.py`、`components/skills/skill_update_dialog.py`、`pages/skills_controller.py`、`services/skills_service.py`。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| P0 风险摘要字段/契约/旧包兼容 | unit/contract | `python -m unittest hek-core/tests/unit/test_skill_trust.py hek-core/tests/unit/test_contracts.py hek-core/tests/unit/test_skill_creator.py -v` | `skill-risk.v1` 可加载；合法草案/旧包摘要正确、确定性；危险草案 blocked 且无写入 |
| P0 approval_reference/content_digest/expiry/一次性显式确认 | unit | `python -m unittest hek-core/tests/unit/test_skill_trust.py hek-core/tests/unit/test_desktop_requests.py hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_api.py -v` | 匹配引用成功；过期/错引用/跨会话/内容变化/重复 apply/generic user.prompt 均拒绝且目标不变 |
| P0 Desktop Draft 卡片风险/引用/过期展示与禁用 | build/manual | `python -m compileall -q hek-desktop/src/hek_desktop` + `QT_QPA_PLATFORM=offscreen` 临时脚本构造 `SkillDraftCard` 验证风险摘要、引用、过期禁用、安装信号 | 编译 0；卡片渲染/意图信号/禁用态断言通过 |
| P1 凭据存储/旧 `.env` 兼容/状态枚举/路径安全 | unit/contract | `python -m unittest hek-core/tests/unit/test_skill_credentials.py hek-core/tests/unit/test_skill_creator.py hek-core/tests/unit/test_contracts.py -v` | configured/missing/disabled/conflict/invalid 状态正确；旧 `.env` 可读；非法/符号链接拒绝且旧值不变；响应无明文 |
| P1 patch/disable/rotation/last_used/跨环境隔离/runner 阻断 | unit | `python -m unittest hek-core/tests/unit/test_skill_credentials.py hek-core/tests/unit/test_skills.py -v` | 部分更新保留其他 key；禁用阻断但不丢值；轮换失败保留旧值；仅注入选中环境变量；spawn/审批前阻断并可审计 |
| P1 Desktop 低代码状态/patch/禁启用/刷新/i18n | build/manual | `python -m compileall -q hek-desktop/src/hek_desktop` + `QT_QPA_PLATFORM=offscreen` 临时脚本构造 `SkillsSettingsSection`/`SkillsController` 保存 patch 并刷新 | 编译 0；卡片显示状态/掩码输入/禁启用；只提交非空字段；中英文 retranslate |
| P2 base_revision/diff/edit/replace/冲突/内置只读 | unit | `python -m unittest hek-core/tests/unit/test_skill_update.py hek-core/tests/unit/test_skills.py hek-core/tests/unit/test_api.py -v` | 预览零写入且 diff 正确；edit 保留其他文件与 override；replace 增删改正确；stale/内置/无效候选拒绝 |
| P2 更新事务确认/快照/备份/回滚/操作锁/刷新 | unit/manual | `python -m unittest hek-core/tests/unit/test_skill_update.py hek-core/tests/unit/test_skill_creator.py -v` + 离屏更新对话框冒烟 | 未确认/未知 plan/apply 失败回滚且旧 Skill 可用；并发失败；成功后 `skills_changed` 刷新 |
| 旧 Skill/导入/启停/移除/MCP/API/CLI 兼容 | unit | `python -m unittest hek-core/tests/unit/test_skills.py hek-core/tests/unit/test_mcp.py hek-core/tests/unit/test_api.py hek-core/tests/unit/test_cli.py -v` | 既有行为全部通过，旧包无迁移，旧 `skill.create` 同名冲突不变 |
| 版本/快照/OpenSpec | unit/contract | `python scripts/bump_version.py --all`（按改动）后 `python -m unittest hek-core/tests/unit/test_versioning.py hek-core/tests/unit/test_version_snapshot.py -v`；`openspec validate harden-skill-lifecycle --strict --no-interactive` | 双版本一致、快照含新 schema/资产、OpenSpec valid |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | LinkSense 为 CPAL-1.0；直接复制源码可能引入许可证/归属义务 | 法律/合规风险 | 只借鉴协议/状态模型并独立实现，不复制源码/文案/测试；需要时做许可证评审 | no |
| R2 | P0 新字段加入 `desktop_requests._validate_skill_create` 后旧 pending 请求或旧 Core 回滚可能不识别 | 回滚/升级期间请求失败或崩溃 | 新字段可选兼容旧请求；升级前记录/清理 pending skill.create；回滚说明要求先清 pending；文档说明 | no |
| R3 | P1 两文件（metadata + `.env`）的一致性在崩溃/并发下可能漂移 | 状态错误或值暂时不可用 | 固定写入顺序 + 临时文件原子替换 + 文件锁/重试；读取时以值文件为准推导兼容；写失败保留旧状态；测试并发/失败 | no |
| R4 | P1 本地明文文件不如 LinkSense 加密凭据存储安全 | 同用户/本机恶意进程仍可读取全局 secrets | 明确不是 OS 沙箱：`0600`、全局目录不在项目、拒绝符号链接、不回显；后续可接 OS keyring/加密 key 轮换 | no |
| R5 | P0 `approval_reference` 随机值本地记录，缺少跨节点签名能力 | 多设备/无状态扩展受限 | 当前单机足够；字段保持兼容，未来可升级 HMAC token 而不改接口 | no |
| R6 | P2 edit 模式修改 description 涉及 manifest/SKILL 同步，规则复杂可能破坏 unexposed 元数据 | 更新后校验失败或信息丢失 | 明确定义 edit 仅允许 SKILL.md 正文/frontmatter description 与 manifest description/受控显示字段；YAML 语义更新并保留其他节点；严格测试 | no |
| R7 | P2 更新与现有 enable/disabled_actions 并发/状态不纳入 revision | 状态被重置或预览失效 | 沿用 plan snapshot + operation lock；revision 排除启用状态但 state action 仍受 plan 快照绑定，更新保留覆盖 | no |
| R8 | Desktop 卡片凭据输入/更新对话框增加 UI 复杂度，且 UI 测试套件已移除 | 回归风险 | 组件保持纯展示/意图，逻辑放控制器；compileall + 离屏临时脚本覆盖状态/patch/预览/刷新；人工冒烟 | no |
| R9 | P0 风险摘要字段与 `skill-risk.v1` 可能随时间扩展，旧调用方要求未知字段严格拒绝 | 兼容性问题 | schema 版本化；响应新增字段为增量，旧客户端忽略未知字段；测试锁定必需字段与兼容性 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [x] C1 Confirm the recommended architecture and component boundaries in D1/D2/D3.
- [x] C2 Confirm interface, data, compatibility, and migration choices in D2/D4/D5/D7（含随机审批引用、旧 `.env` 兼容、凭据两层存储与 revision 规则）.
- [x] C3 Confirm delivery order, rollback, verification, and accepted residual risks in D4/D5/D6/R1/R4/R5/R8.
- [x] C4 Resolve every item marked as blocking in Risks and Open Questions（当前无阻断项）.
