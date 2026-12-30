# Design

## Design Summary

本设计为 `add-skill-setup-wizard` 创建独立可交付的 P0 交互增强：在现有 `engine/skills/env_config.py` 凭据绑定/状态模型与 Desktop Skills 管理之上，增加 **setup/readiness 派生视图 + credential revision 乐观并发保护 + 可中断分步配置指南**。

- Core 从 `env_groups`/`env_status`/`env_bindings` 派生 `setup_status`（`ready|needs_setup`）和脱敏环境状态，为 `v2/skill-credentials.json` 增加向后兼容 `credential_revision`，`save_skill_env` 接受可选 `expected_revision` 并在冲突时拒绝写入；完成校验重新读取全部必需绑定，永不返回值明文。
- Desktop 新增 `SkillSetupWizard`（步骤/环境分组/状态 badge/掩码输入/保存并继续/稍后完成/完成校验），由 `SkillsController`/`SkillsService` 异步调用 Core；Skill 安装/创建/更新成功后若 `needs_setup` 自动/可手动打开，Skill 卡片显示 `需配置/已就绪` 与 `完成配置`，完成后 `skills_changed` 刷新 Settings 列表与 `+` 动作。
- 借鉴 LinkSense 安装后配置指南的“独立保存、可乱序续配、完成前重检”交互，但保持 HEK 本地零第三方依赖、PySide6 分层、凭据不回显/未保存值不落盘、现有 `Plan → Apply → Receipt`/凭据 patch 语义不变。

## Scope and Constraints

- In scope:
  - Core setup status/readiness/revision 元数据、`save_skill_env` 的 `expected_revision` 冲突校验、完成重校验、setup 审计与诊断。
  - Desktop 配置向导组件、Skills 卡片 `需配置/已就绪`/`完成配置` 入口、安装/更新后向导触发、异步 patch/冲突刷新、i18n/`retranslate()`、键盘/窄屏/长译文/状态展示。
- Out of scope:
  - 不实现 P1 审查工作台/批注、P2 推荐答案/等待策略、P3 统一输入草稿/IME 规范（分别由独立变更承载）。
  - 不新增外部服务连通性检查/凭据自动验证调用；不把 `setup_status` 写成项目事实/Agent Skill root；不隐藏或删除旧 Skills 卡片已有内联凭据操作/导入/启停/移除/更新能力；不新增 UI 测试套件。
- Constraints:
  - Core Python 3.11+ 零第三方依赖；沿用 `kernel.paths`、`config.global_dir`、既有原子写/`0600`/符号链接拒绝规则；不新增数据库迁移。
  - Desktop 遵守 `docs/desktop-v2-ui.md` 分层：组件只发意图信号/局部展示状态、控制器编排、Qt-free `SkillsService` 懒调用 Core、`async_task.submit` + 单调递增序号；无硬编码文案、中英文 i18n + `retranslate()`；组件不直接调 Core 引擎/写文件。
  - 凭据明文永不进入响应/日志/审计/Desktop 持久化草稿；未保存凭据输入仅在向导打开期间内存保存，关闭丢弃；已保存值不回显。
  - 新字段/新行为向后兼容旧 `v2/skill-credentials.json`、旧 `secrets/<skill>.env`、旧 Skill catalog/API/MCP 字段与现有 Skill 操作；用户确认/显式完成遵守既有权限与审计边界。
- Assumptions:
  - `harden-skill-lifecycle` 的凭据绑定元数据、`env_groups`/`env_status`/`env_bindings`、structured patch `save_skill_env`、`skills_changed` 刷新链已经存在；本变更在其上增量扩展。
  - Core 无后台 daemon 时 readiness 按需派生即可；persist 的 setup 完成标记不是必需，若为跨重启状态需要可保存在全局 credential metadata 中并保持可忽略兼容（默认以实时状态为准）。

## Current State

- Entry points:
  - `hek-core/src/hek_core/engine/skills/env_config.py`：`skill_env_state` 返回 `missing_env/env_status/env_bindings`；`save_skill_env` 支持 flat/structured `set/remove/disable/enable`、原子写 `v2/skill-credentials.json` 与 `secrets/<skill>.env`、保留注释/回滚/无值响应；当前无 `credential_revision`/`expected_revision`/setup 完成重校验辅助。
  - `hek-core/src/hek_core/engine/skills/catalog.py`：`list_skills` 组装 `env_groups`/`env_status`/`env_bindings`/`missing_env`/`revision`；当前无 `setup_status`/`credential_revision`。
  - `hek-core/src/hek_core/engine/skill_audit.py` / `contracts/diagnostics.yaml`：现有 Skill 审计/诊断基础；缺 setup save/complete 专用元数据与可能的新冲突诊断。
  - `hek-desktop/src/hek_desktop/components/settings/skills_section.py`、`pages/skills_controller.py`、`services/skills_service.py`、`i18n.py`、`ui/style.py`：Skills 卡片内联环境变量状态/保存/禁用启用、异步 `_submit_apply`、`skills_changed`；当前无独立向导/完成配置入口/状态 badge。
  - `hek-desktop/src/hek_desktop/pages/workspace_chat_controller.py`、`windows/main_window.py`：Skill 安装/更新成功后的 `skills_changed` 刷新；当前无安装/更新后自动打开配置向导的接线。
- Current owners: Core `env_config` 拥有凭据绑定/值文件/状态；`catalog` 只读暴露状态；Desktop `SkillsController` 拥有设置页异步流程、`SkillsService` 适配 Core、组件只发意图；`MainWindow` 连接 `skills_changed` 刷新 `+` 动作/设置列表。
- Evidence: `openspec/changes/harden-skill-lifecycle/**`、`docs/skill-packs.md`（凭据绑定章节）、`docs/desktop-v2-ui.md`、`hek-core/tests/unit/{test_skill_credentials,test_skill_creator,test_skill_update,test_contracts}.py`、`hek-desktop/src/hek_desktop/components/settings/skills_section.py`。

## Architecture and Relationship Topology

```mermaid
flowchart LR
    subgraph Desktop
        Wizard[SkillSetupWizard\nsteps/env/status/masked inputs]
        Card[SkillsSettingsSection\n需配置/已就绪 + 完成配置]
        SkillsCtl[SkillsController\nasync/submit/seq/refresh]
        ChatCtl[WorkspaceChatController\ninstall/update success trigger]
        Svc[SkillsService\nQt-free adapter]
        Wizard --> SkillsCtl
        Card --> SkillsCtl
        ChatCtl --> SkillsCtl
        SkillsCtl --> Svc
    end
    subgraph Core
        Env[env_config.py\nbindings + credential_revision\nsetup/complete check]
        Cat[catalog.py\nlist/setup status/revision]
        Audit[skill_audit / diagnostics]
        Env --> Cat
        Env --> Audit
    end
    subgraph Storage
        Meta[(v2/skill-credentials.json\n0600 atomic no values)]
        Secrets[(secrets/<skill>.env\n0600 atomic)]
        Skills[(installed skills/state)]
    end
    Env --> Meta
    Env --> Secrets
    Cat --> Skills
    Svc --> Cat
    Svc --> Env
```

边界：Desktop 组件只依赖 Qt/theme/i18n/metrics 与样式/共享控件，不直接调用 Core 引擎或写文件；凭据值与 `0600` 文件逻辑只归 Core；Skill 安装/更新/回滚事务仍由既有 creator/service/kernel 承担，本变更只读取其结果状态与触发向导。

## Responsibilities

| Component / module | Responsibility | Depends on | Must not own | Change type |
|---|---|---|---|---|
| `engine/skills/env_config.py` | 凭据 metadata `credential_revision` 递增/推导、`expected_revision` 乐观校验、setup 状态/完成重校验、审计元数据、兼容旧 meta/legacy `.env` | `store`、`kernel.paths`、`skill_audit` | Desktop 展示、Skill 安装事务 | modify |
| `engine/skills/catalog.py` | 将脱敏 `setup_status`/`credential_revision`/`env_status`/`last_used` 组装进 Skill 公开视图，保持旧字段兼容 | `env_config`、`risk`、`store` | 写凭据、渲染 UI | modify |
| `engine/skill_audit.py` / `contracts/diagnostics.yaml` | 记录 setup save/complete 审计（skill/env keys/status/revision/actor/outcome，无明文）；登记所需的 credential revision/未就绪诊断/remedy | 现有审计 | 保存 secret/完整表单值 | modify |
| `api/server.py` / `mcp/tools.py` | 保持 Skill catalog/凭据相关既有接口与 envelope 兼容；如追加只读 setup/revision 字段则仅为增量、不暴露值 | `catalog`、`env_config` | 新增绕过 Desktop/权限的写入路径 | unchanged/modify |
| Desktop `components/skills/skill_setup_wizard.py` | 向导展示：步骤、环境分组、状态 badge、掩码输入、已配置占位、上次使用、保存并继续/稍后完成/完成校验、进度/错误；只发意图信号 | Qt/theme/i18n/metrics、共享 UI 组件 | 调服务/写文件/持久化 secret | add |
| Desktop `components/settings/skills_section.py` | Skill 卡片显示 `需配置/已就绪`、`完成配置` 入口；保留已有内联凭据状态/禁用启用/保存与旧管理操作 | Qt/theme/i18n | 异步/凭据写逻辑 | modify |
| Desktop `pages/skills_controller.py` / `services/skills_service.py` | 向导状态/步骤编排、异步 `save_skill_env(..., expected_revision)`/setup 查询/完成校验、单调序号、冲突刷新、`skills_changed`/列表刷新 | Qt-free service、async_task、i18n | 组件内写业务/Access Core 引擎直写 | modify |
| Desktop `pages/workspace_chat_controller.py` / `windows/main_window.py` | 安装/更新成功后按 setup 状态触发向导入口与刷新连线（可经 signal） | `skills_changed`、`SkillsController` | 凭据逻辑/安装事务 | modify |
| `i18n.py` / `ui/style.py` | 向导/状态/错误/占位/按钮中英文文案与样式、`retranslate()` | language/theme | 外部 Skill 文案 | modify |

## Runtime Flows

```mermaid
sequenceDiagram
    participant U as User
    participant C as SkillsController
    participant W as SkillSetupWizard
    participant S as SkillsService
    participant E as env_config
    participant Cat as Skill catalog/list
    participant UI as Skill card / Settings / + actions

    Note over C,E: Skill 安装/更新成功或打开 Skills 设置
    C->>S: list_skills / read setup state
    S->>Cat: list public entries (env_groups/env_status/bindings/revision/setup_status)
    Cat->>E: redacted setup state + credential_revision
    Cat-->>C: ready vs needs_setup (+ groups/statuses)
    alt needs_setup and trigger from install/update/card
        C->>W: open wizard(skill, groups, statuses, revision)
        U->>W: select environment/step, enter masked value(s)
        W->>C: save_step_requested(skill, patch, expected_revision)
        C->>S: save_env(skill, patch, expected_revision)
        S->>E: validate + revision check + atomic patch write
        alt stale revision/conflict
            E-->>C: blocked conflict diagnostic (no overwrite)
            C->>W: reload setup state/revision + localized error
        else success
            E-->>C: redacted statuses/bindings + new revision
            C->>W: update statuses/revision (keep unsaved other-step inputs)
        end
        U->>W: 稍后完成
        W-->>C: close guide (skill remains needs_setup with saved partial bindings)
    end
    U->>W: Complete setup
    W->>C: complete_requested
    C->>S: revalidate setup (all required env_groups statuses)
    alt any missing/disabled/conflict/invalid
        S-->>C: statuses/diagnostics
        C->>W: keep open, focus/highlight affected env/key
    else all configured
        C->>UI: skills_changed + reload card/list/+ actions (ready)
    end
```

失败分支：保存失败/写错误保留输入与旧状态；旧 revision 不覆盖新绑定；关闭/稍后完成保留已保存 patch 但显示 `需配置`；完成校验任何未 configured 项阻断并定位；向导永远不发起外部服务连通性测试。

## Interfaces and Data

- Inputs / outputs:
  - `catalog.list_skills`（及可选 setup 查询）新增只读字段（旧字段全部保留）：`setup_status: "ready"|"needs_setup"`、`credential_revision: string`；复用 `env_groups`、`env_status`、`env_bindings`、`missing_env`、`last_used_at`。`ready` 条件：无 `env_groups` 或所有 group/name `env_status == "configured"`；任一非 configured 为 `needs_setup`。响应不含任何 secret 值。
  - `save_skill_env(skill, updates, *, expected_revision: str = "")`（或等价结构化字段）：扩展 `expected_revision` 可选参数；`updates` 保持 flat/structured patch 兼容。返回 `status/ok/skill/configured/updated/removed/disabled/enabled/bindings/credential_revision`（无值）。revision 不匹配返回 blocked + 结构化冲突/credential 诊断；具体诊断码可使用 `skill.credential-conflict` 或新增 `skill.credential-revision-conflict`（登记 diagnostics.yaml + remedy）。
  - 完成校验辅助可复用 `skill_env_state`/`save_skill_env`/`skill_setup_status(skill, groups)`：返回 `status`、`setup_status`、`credential_revision`、每环境状态、未满足项诊断/名称；不产生外部调用。
  - 凭据元数据 `v2/skill-credentials.json`：兼容追加每 Skill/文档 `credential_revision`（字符串/哈希/递增 token）与既有 bindings/updated_at；旧文件无 revision 时首次读取可确定性推导初始 revision（基于不包含值的 bindings/keys 元数据），写入后持久化新 revision；不改变旧 `.env` 解析规则。
- Validation and errors:
  - 沿用 `skill.env-invalid`/`skill.name-invalid`/凭据状态诊断；revision 冲突/未就绪/保存失败返回 blocked exit_code=2 + `diagnostics[]` + remedy；错误不包含任何 secret 值/文件内容；Desktop 映射为本地化 inline error + 可重试/刷新。
- Persistence / schema:
  - 全局凭据元数据/值文件保持 `0600`、原子临时替换、拒绝符号链接父/文件；值文件路径/key 规则不变；不写项目事实、Skill 包、Agent Skill root；不新增数据库迁移；未保存 Secret 输入仅向导组件/控制器内存，关闭丢弃。
- Compatibility:
  - 旧 `v2/skill-credentials.json`/legacy `secrets/<skill>.env`/flat patch/old catalog fields 自动兼容；无 `env_groups` Skill 不显示需配置/向导；现有 Settings 卡片内联凭据/导入/启停/移除/更新/`skills_changed` 行为保持可用。

## Quality and Operations

- Security and permissions:
  - Secret 值只存在 Core 全局受控文件；API/Desktop/日志/审计/诊断不回显；向导未保存值只内存、关闭即弃、不写 ConversationStore/QSettings/事件；setup/完成只基于 Core 脱敏状态；stale revision 不覆盖新绑定；`0600`/原子写/符号链接拒绝保持；不调用外部服务。
- Reliability:
  - 每步 patch 独立、失败回滚旧文件/旧绑定并保留用户输入；关闭/重开/乱序续配不丢已保存状态；完成重校验确定性；冲突时重新加载状态避免盲目重试；并发保存由 revision/文件锁保护。
- Observability:
  - setup save/complete 审计记录 Skill、环境/key 名称、状态、revision、actor、outcome，不含值；diagnostics/error envelope 可定位环境变量名；保存/完成失败有 error_code。
- Performance and capacity:
  - setup 只读取每 Skill 有界的 `env_groups`/bindings 元数据与小 `.env` 文件；向导仅传输状态/名称不传输值；不新增常驻进程/循环；异步请求避免阻塞 UI。
- UX / accessibility:
  - 向导步骤/环境/状态可读（颜色+文字 badge），键盘可导航/保存/完成/稍后完成，焦点可见，窄窗口堆叠/长译文换行，保存/加载/错误/成功状态明确；`retranslate()` 中英文保留未保存输入与当前步骤；组件纯展示/意图信号。

## Delivery and Rollback

- Implementation order:
  1. Core `env_config` credential_revision/expected_revision/冲突诊断/无值返回 + `catalog` setup_status/credential_revision + setup 完成校验/审计（`tests/unit/test_skill_setup.py`、`test_skill_credentials.py`）。
  2. Desktop `SkillSetupWizard` 组件 + `SkillsSettingsSection` `需配置/已就绪`/`完成配置` 入口 + `SkillsController`/`SkillsService` 异步/冲突/完成刷新 + i18n/style。
  3. 安装/更新成功后的向导触发接线（`workspace_chat_controller`/`main_window`）与临时离屏冒烟。
  4. 文档/版本递增/全量测试/OpenSpec 校验。
- Migration / rollout:
  - 无数据库/项目事实迁移；旧 credential metadata/`.env` 自动兼容；Core 先发布（新增只读字段/可选 revision 默认兼容），Desktop 后发布；旧 Desktop 忽略新字段、旧 Core 对可选 expected_revision 回滚时需在回滚前关闭向导/清除未完成 pending 操作（本变更不改请求队列/持久计划格式）。
- Rollback:
  - Desktop 回滚隐藏/移除向导，保留现有 Skills 卡片内联配置/旧对话框；已保存绑定/值文件格式保持兼容；Core 回滚时新 `credential_revision` 字段被旧 Core 忽略，旧 `.env`/patch 仍可用；若新 revision 字段导致旧 Core 异常，回滚前备份/移除新增可选字段，不触碰绑定值/用户 Skill/项目事实。
- Stop conditions:
  - 若向导/回执/状态响应会泄露 Secret 明文或未保存 Secret 被写入磁盘/日志/事件 → 停止发布。
  - 若 stale revision 可覆盖新绑定、完成校验可把非 configured 误判 ready、或旧 credential/legacy `.env` 兼容被破坏 → 停止发布。
  - 若向导组件直接调用 Core 引擎/写文件、破坏现有 Skill 管理/刷新链路或引入非零第三方依赖 → 停止发布。

## Decisions and Alternatives

### D1: Setup 状态采用 Core 派生 + credential revision token，不新增项目级 setup 状态文件
- Choice: readiness 由 Core 从 `env_groups`/`env_status` 派生；在 `v2/skill-credentials.json` 增加向后兼容 `credential_revision`，保存 patch 接受可选 `expected_revision` 做乐观锁；完成时重新读取全部状态确认。
- Reason: 凭据状态已是唯一权威；派生避免“完成标记”与真实绑定漂移；revision 解决多窗口/旧页面覆盖新绑定；不污染项目/Skill 包。
- Alternatives: 在 Skill state/项目写 `setup_complete`（更新新增变量/删除凭据时易漂移且写项目事实）；不做 revision 校验（旧页面可能覆盖新值）；引入外部依赖加密/配置中心（不必要）。
- Consequences: 旧元数据需兼容推导 revision；保存需刷新 revision；冲突时 UI 需明确提示重载/重试。
- Owner: `engine/skills/env_config.py`、`components/skills/skill_setup_wizard.py`。

### D2: 配置指南采用可中断分步向导，而非强制一次填完
- Choice: 按环境/组分步展示，每步/变量独立保存，支持乱序、关闭/稍后完成续配；未完成显示 `需配置`，完成后 `skills_changed` 刷新；已保存值不回显、未保存 Secret 仅内存。
- Reason: 生产/测试凭据来源不同，用户可能需去获取只读账号或分时配置；强制一次完成会丢输入/挫败；LinkSense 配置指南已验证独立保存/续配模式。
- Alternatives: 单页大表单一次保存（易漏项/丢失）；只保留卡片内联（变量多时难看清/易漏）；把凭据值写进 Skill 包/manifest（违反输入与安全边界）。
- Consequences: 向导步骤/状态/刷新/冲突/焦点逻辑与 i18n 需要实现；向导关闭时不保留未保存 secret；已有内联卡片保留为快捷状态/入口。
- Owner: `components/skills/skill_setup_wizard.py`、`pages/skills_controller.py`、`services/skills_service.py`。

### D3: 不新增 Desktop UI 测试套件，采用纯逻辑测试 + compileall + 临时离屏脚本
- Choice: Core setup/revision/冲突/完成校验/审计用 unit/contract tests；Desktop 通过 `compileall` 与 `QT_QPA_PLATFORM=offscreen` 临时脚本构造 `SkillSetupWizard`/`SkillsSettingsSection`/`SkillsController` 验证步骤、保存、冲突刷新、完成信号；人工冒烟关键流程。
- Reason: 仓库已移除 Desktop UI 测试目录且约定不新增 UI 套件；状态放 Core/Qt-free helper 提高测试确定性；离屏脚本覆盖关键信号/布局回归。
- Alternatives: 重新引入 UI 单测套件（与约定冲突）；只编译不验证（状态/交互回归风险）。
- Consequences: 需维护临时验证脚本与验证记录；组件保持简单/仅发意图信号。
- Owner: Desktop components/controllers、Core tests、docs/desktop-v2-ui.md。

## Verification Strategy

| Risk / acceptance criterion | Verification level | Exact command or evidence | Expected result |
|---|---|---|---|
| setup 状态/缺 env 触发/ready 判定/无值泄露 | unit/contract | `python -m unittest hek-core/tests/unit/test_skill_credentials.py hek-core/tests/unit/test_skill_setup.py hek-core/tests/unit/test_contracts.py -v` | `needs_setup`/`ready` 正确；无 env_groups 不导向导；响应无值 |
| 分步/部分/乱序/续配/失败保留/完成校验 | unit | `python -m unittest hek-core/tests/unit/test_skill_setup.py hek-core/tests/unit/test_skill_credentials.py -v` | 部分保存保留其他绑定；失败保留旧状态；完成校验阻断/成功状态正确 |
| credential revision 冲突保护/旧元数据兼容 | unit | `python -m unittest hek-core/tests/unit/test_skill_setup.py hek-core/tests/unit/test_skill_credentials.py -v` | 旧 revision 保存拒绝且不覆盖新绑定；旧 `.env`/meta 可读；成功返回新 revision |
| Desktop 向导/卡片入口/异步/冲突/完成刷新/i18n | build/manual | `python -m compileall -q hek-desktop/src/hek_desktop` + `QT_QPA_PLATFORM=offscreen` 临时脚本构造 `SkillSetupWizard`/`SkillsSettingsSection`/`SkillsController` | 编译 0；向导步骤/保存/错误/冲突刷新/完成 `skills_changed`/语言切换保留输入/窄屏布局断言通过 |
| 现有 Skill 凭据/创建/更新/管理/MCP/API 兼容 | unit | `python -m unittest hek-core/tests/unit/test_skill_creator.py hek-core/tests/unit/test_skill_credentials.py hek-core/tests/unit/test_skill_update.py hek-core/tests/unit/test_skills.py hek-core/tests/unit/test_api.py hek-core/tests/unit/test_mcp.py -v` | 既有测试全部通过，旧 patch/旧 `.env`/旧 catalog 字段无回归 |
| 审计无 secret/诊断完整 | unit/contract | `python -m unittest hek-core/tests/unit/test_skill_setup.py hek-core/tests/unit/test_contracts.py -v` | 审计/setup envelope 无值；新诊断在 catalog 且有 remedy |
| 版本/快照/OpenSpec | unit/contract | 按改动 `python scripts/bump_version.py --core`/`--desktop`（或 `--all`）后 `python -m unittest hek-core/tests/unit/test_versioning.py hek-core/tests/unit/test_version_snapshot.py -v`；`openspec validate add-skill-setup-wizard --strict --no-interactive` | 版本一致、快照同步、OpenSpec valid |

## Risks and Open Questions

| ID | Risk or question | Impact | Recommendation / mitigation | Blocks implementation? |
|---|---|---|---|---|
| R1 | LinkSense 为 CPAL-1.0；复制源码/文案/样式有许可证/归属风险 | 法律/合规 | 只借鉴配置指南交互模型，独立实现 Python/Qt；不复制源码/文案/测试 | no |
| R2 | 向导持有未保存 Secret 输入，可能误写入 Desktop 草稿/日志/事件 | 凭据泄露 | 明确只内存、关闭即弃、不写 ConversationStore/QSettings/日志/审计；已保存值永不回显；测试/检查覆盖 | no |
| R3 | 旧 `v2/skill-credentials.json`/legacy `.env` 无 revision，推导策略不当可能首轮保存误冲突/旧 UI 异常 | 兼容/可用性 | 缺失 revision 时按不包含值的绑定元数据确定性推导/首次写入生成；仅递增写入；冲突时刷新重试；测试旧/新互操作 | no |
| R4 | 向导/控制器交互复杂但无 Desktop UI 测试套件 | 回归风险 | 组件只管展示/意图，状态/校验/异步放控制器与 Qt-free service；compileall + 离屏脚本 + 人工冒烟 | no |
| R5 | 保存/冲突刷新后未保存输入可能被清空或焦点丢失 | 用户体验/数据丢失 | 冲突/失败只更新状态/保留手动输入；向导字段按环境/key 隔离；测试失败/冲突/语言切换保留输入 | no |
| R6 | 完成校验误把 disabled/conflict/invalid 当作 ready 或未完成状态不同步 | 配置误判/执行失败 | 完成条件严格 `configured` 全部满足；更新后新增变量自动 needs_setup；测试各状态与更新场景 | no |

## Developer Confirmation

Implementation must not start until the developer explicitly confirms the material choices and all blocking questions are resolved.

- [ ] C1 Confirm the recommended architecture and component boundaries in D1/D2.
- [ ] C2 Confirm interface, data, compatibility, and migration choices in D1（含 credential revision、setup 派生状态、旧 `.env`/meta 兼容、不落盘 secret）.
- [ ] C3 Confirm delivery, rollback, verification, and accepted residual risks in D2/D3/R1/R2/R3/R4/R5/R6.
- [ ] C4 Resolve every item marked as blocking in Risks and Open Questions（当前无阻断项）.
