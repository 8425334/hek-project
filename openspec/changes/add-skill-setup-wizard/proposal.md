## Why

`harden-skill-lifecycle` 已经提供 Core 的 `env_groups`、逐变量 `env_status`（`configured|missing|disabled|conflict|invalid`）、结构化 `save_skill_env` patch、Desktop Skill 卡片内联环境变量配置与 `skills_changed` 刷新；但用户安装/更新带环境变量要求的 Skill 后，仍需要自己在设置卡片里逐个找变量并保存。变量较多、区分 test/prod 或需要去获取只读凭据时，容易出现漏配、误以为已经配置完成、关闭后难以继续、或多窗口旧页面覆盖新绑定等问题。

`D:\project-personal\linksense` 的“安装后配置指南”交互提供了可借鉴模式：安装/更新成功自动进入指南，列出未满足项与状态，允许每项独立保存、乱序/关闭后续配，完成时统一重校验，并用修订/冲突保护避免旧页面覆盖新配置。本变更把这种**低代码配置指南**落到 HEK Desktop 的 Skill 管理流程中，作为独立可交付的 P0 交互增强。

## What Changes

- Core 在现有凭据绑定/状态模型上增加**向后兼容的 `credential_revision`**（或等价乐观并发 token），`save_skill_env` 支持可选 `expected_revision`：旧页面/并发保存若修订不匹配必须 fail-closed，不覆盖新绑定；成功返回新的脱敏状态与修订。旧 `v2/skill-credentials.json` 与 legacy `secrets/<skill>.env` 自动兼容。
- Core 暴露 Skill setup/readiness 只读视图：`setup_status: ready|needs_setup`、复用 `env_groups`/`env_status`/`env_bindings`/`last_used_at`、`credential_revision`；无环境变量或全部 `configured` 才 `ready`，任何 `missing/disabled/conflict/invalid` 为 `needs_setup`；响应永不包含 Secret 值。完成校验重新检查全部必需绑定并返回定位到环境/变量的结构化诊断。
- Desktop：
  - Skill 安装/创建/更新成功后若 `needs_setup`，自动提供/打开配置指南；Settings Skill 卡片显示 `需配置/已就绪` 状态与 `完成配置` 入口，保留已有快速内联状态/操作。
  - 新增 `components/skills/skill_setup_wizard.py`（或等价组件）：按环境/组分步展示变量、当前状态、上次使用、掩码输入与已配置占位；支持每步/每变量独立保存、乱序、关闭后重开续配、`稍后完成`、完成校验、错误定位、进度/成功状态。
  - `SkillsController`/`SkillsService` 使用现有 `async_task.submit` + 单调序号、patch 保存与 `expected_revision`，保存失败保留用户输入/旧状态，冲突时刷新状态并提示复核；完成后发出 `skills_changed` 刷新 Skill 卡片、Settings 列表与 `+` 动作，向导组件只发意图信号、不调 Core 引擎/不写文件。
  - 未保存的凭据输入只保留在内存，关闭表单即丢弃；不回显明文、不写入草稿/会话/日志/审计；中英文 i18n 与 `retranslate()`，键盘可操作、窄屏堆叠、长译文换行。
- Core 审计/诊断：记录 setup save/complete 的 Skill/环境/key/状态/修订/actor/outcome（不含值）；登记 credential revision 冲突/未就绪相关诊断及 remedy。
- 兼容性：无 `env_groups` 的旧 Skill 不强制进入向导；旧凭据 patch/旧 `.env`/旧 catalog 字段与现有 Skill 安装/更新/导入/启停/移除行为保持兼容；不新增数据库迁移、不新增 Desktop UI 测试套件。

## Capabilities

### New Capabilities

- `skill-setup-wizard`: Skill 安装/更新后的配置指南、readiness 派生、分步/部分/续配保存、credential revision 冲突保护、完成校验、审计/诊断与 Desktop 向导交互。

### Modified Capabilities

- 无。现有 Skill 凭据/创建/更新/管理能力保持兼容，本变更新增交互能力并在其上扩展。

## Impact

- Core：
  - 修改 `hek-core/src/hek_core/engine/skills/env_config.py`、`store.py`、`catalog.py`（setup/readiness/revision/冲突/完成校验/审计元数据）、`engine/skill_audit.py`、`contracts/diagnostics.yaml`（如新增诊断）。
  - 兼容面涉及 `api/server.py`/`mcp/tools.py` 返回的 Skill 列表字段（追加只读字段，不改旧字段）；新增/更新 `tests/unit/test_skill_setup.py`、`test_skill_credentials.py`、`test_contracts.py`。
- Desktop：
  - 新增 `hek-desktop/src/hek_desktop/components/skills/skill_setup_wizard.py`；修改 `components/settings/skills_section.py`、`pages/skills_controller.py`、`services/skills_service.py`、`i18n.py`、`ui/style.py`；必要时修改 `pages/workspace_chat_controller.py`（安装/更新成功后的向导入口）与 `windows/main_window.py`（设置/刷新连线）。
- 数据与存储：
  - 继续使用 `<HEK_GLOBAL_DIR>/v2/skill-credentials.json`（`0600`、原子写，追加兼容 revision/status 字段）与 `<HEK_GLOBAL_DIR>/secrets/<skill>.env`（兼容 legacy 自动推导）；不写项目事实、Skill 包或 Agent Skill root，不新增数据库迁移；未保存 Secret 输入不落盘。
- 用户与运营：
  - 用户安装/更新 Skill 后可分步、可恢复、低代码地完成环境变量/凭据配置；错误/冲突/未完成状态清晰，完成后所有 Skill 展示面即时刷新；现有 Skills 管理/凭据/审批/事务行为保持兼容。
