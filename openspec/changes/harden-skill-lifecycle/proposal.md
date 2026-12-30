## Why

`add-skills-creator` 已经提供内置 `skills-creator`、草案校验、静态安全、事务安装、会话绑定 `skill.create` 请求与 Desktop `skill_draft` 审查卡片；随后又补充了 Desktop 低代码环境变量配置。但对照 `D:\project-personal\linksense` 的成熟实践后，HEK 的 Skill 生命周期仍有三处值得按优先级补齐的缺口：

- **P0 提案可信度不足**：当前草案校验结果以 diagnostics 列表为主，缺少面向用户的统一结构化风险摘要；`skill.create` 请求虽有 session/draft 绑定与超时，但没有独立 `approval_reference`、内容摘要绑定和一次性确认引用，风险较高的 Skill 的“明确确认”语义还可以更清晰、更可审计。
- **P1 凭据配置模型偏简单**：当前环境变量配置是 `<global>/secrets/<skill>.env` 的扁平键值文件，只有“已配置/缺失”二元状态；缺少每环境变量到凭据 key 的绑定、`disabled/conflict/invalid` 状态、按字段 patch 更新、禁用/轮换与 `last_used_at` 等状态，Desktop 难以表达更复杂的测试/生产凭据关系。
- **P2 已有 Skill 更新未开放**：当前创建事务默认阻断同名 Skill，用户只能删除后重装；缺少 `base_revision` 乐观锁、文件级 `added/modified/deleted/unchanged` diff、`edit`/`replace` 两种更新模式与更新冲突拒绝，无法安全地迭代已有 Skill。

本变更按 **P0 → P1 → P2** 顺序把 LinkSense 中可借鉴的协议与状态模型（仅借鉴设计思路，不复制 CPAL-1.0 源码）落到 HEK 的本地零依赖架构：先增强 Skill 提案的风险摘要与一次性审批引用，再升级环境变量为凭据绑定/状态模型，最后开放受修订锁与 diff 审查保护的 Skill 更新事务。

## What Changes

### P0：Skill 提案信任与一次性确认引用

- 新增结构化 Skill 风险摘要（`skill-risk.v1` 契约与 Core 计算函数），对草案/导入包/更新包给出统一摘要：内容摘要、脚本数量与风险、外部引用、依赖下载命令、环境变量需求与声明 key、环境安全分组、生产策略标记、静态风险数量、是否需要显式审批、警告列表。
- 扩展草案与 `skill.create` 请求：增加 `approval_reference`（随机、不可猜测、展示给用户并可审计）、`content_digest`、`risk_summary`、`expires_at`；草案/请求/计划/应用绑定同一内容摘要与 `approval_reference`。
- 强化显式确认语义：高风险/生产治理/更新 Skill 必须由用户在 Desktop `skill_draft` 卡片明确点击确认；通用 `user.prompt` 不得替代受保护安装审批；默认值、推荐答案、超时、取消、拒绝、会话结束均不构成批准；计划/应用重复使用、过期、跨会话、内容已变化或 `approval_reference` 不匹配均 fail-closed 并保持目标零写入。
- MCP `hek_skill_propose`、API `skill.draft.validate`/`skill.create.plan/apply`、Desktop `SkillDraftCard` 展示风险摘要、审批引用与有效期；不需要新增 CLI 初始化入口。
- 兼容既有 `skill-pack.v1`、Skill 导入/启停/移除、`hek_skill_list/read/run` 与无 `safety.yaml` 的旧包；旧的 `skill.create` 请求在缺少新字段时按旧规则仍受会话与确认保护，不强制迁移已安装 Skill。

### P1：Skill 凭据绑定与状态模型

- 引入全局 Skill 凭据存储与绑定元数据（项目/Skill 包/仓库内不保存明文）：凭据条目、`env_key` ↔ `credential_key` 绑定、按环境（如 `test`/`prod`）的变量映射、目标/状态元数据；值仍只保存在全局受控位置（兼容读取既有 `<global>/secrets/<skill>.env`），任何 API/MCP/Desktop 响应都不返回值明文。
- Core 报告每变量状态枚举：`configured | missing | disabled | conflict | invalid`，并在 catalog/环境接口中使用；`conflict` 覆盖重复/歧义绑定，`invalid` 覆盖非法绑定或值，`disabled` 表示保留值但不可用；运行时在 spawn 前按状态阻断。
- 扩展配置保存为按字段 patch：`set` 更新指定变量、`remove` 移除、`disable`/`enable` 切换绑定；未提交的变量与已有值保持不变；成功解析/运行记录 `last_used_at` 与审计元数据（不含明文）。支持凭据轮换与值校验、原子写入、`0600`、拒绝符号链接与非法路径。
- Desktop 设置页 Skill 卡片按环境展示每变量状态徽标与低代码表单，只提交非空输入字段；支持禁用/启用与显示上次使用信息，不回显明文；i18n 中英文与 `retranslate()` 完整，保存后刷新列表与 `+` 动作目录。
- runner 继续按选中环境隔离注入，只解析该环境绑定；`disabled/conflict/invalid`/缺失状态在 spawn 与创建审批之前返回结构化诊断，不泄露跨环境值。

### P2：已有 Skill 更新事务（revision + diff + edit/replace）

- 为已安装的非内置 Skill 增加内容修订号 `base_revision`（基于名称、描述/显示元数据与文件内容/哈希的确定性摘要）和 `skill.update.plan/apply`（或显式 update 模式）事务；默认 `skill.create` 仍阻断同名冲突，只有显式更新模式才允许更新。
- 更新计划必须重跑 pack/safety/静态安全校验，返回 `mode`（`edit`/`replace`）、`base_revision`、文件级 diff（`added`/`modified`/`deleted`/`unchanged_count`）、安全/风险摘要与冲突列表，零目标写入；目标 revision 变化时 apply 以冲突诊断 fail-closed。
- `edit` 模式只更新 `SKILL.md` 正文与受控描述/显示元数据并保留未暴露的其他文件与元数据；`replace` 模式整包更新并删除被移除文件。两者都通过现有 `Plan → Confirm → Apply → Receipt`、staging/原子替换、备份、失败回滚、`plan_id` 快照绑定与状态更新，保留既有启用状态与 `disabled_actions` 覆盖。
- Desktop Skills 卡片提供更新入口：选择 zip/文件夹或编辑 `SKILL.md`，预览 revision/diff/风险摘要后确认；成功后通过 `skills_changed` 刷新 Skill 列表与 `+` 菜单。API 暴露 `skill.update.plan/apply`（统一 `api-envelope.v1`、confirm/Desktop 规则）；MCP 不提供绕过 Desktop 的直接更新写入。
- 内置 Skill 不可更新；跨作用域（project/global）与同名冲突、Stale revision、备份/回滚失败均 fail-closed；旧 `skill-pack.v1`/导入/创建行为保持不变。

## Capabilities

### New Capabilities

- `skill-proposal-trust`: P0 结构化 Skill 风险摘要、内容摘要与 `approval_reference`/有效期绑定、一次性显式确认语义，以及 MCP/API/Desktop 展示与失败关闭行为。
- `skill-credential-bindings`: P1 全局 Skill 凭据存储、`env_key` 绑定映射、配置状态枚举、按字段 patch/禁用/轮换、Desktop 低代码配置与运行时隔离解析。
- `skill-update-lifecycle`: P2 `base_revision` 乐观锁、文件级 diff、`edit`/`replace` 更新模式、事务/回滚/冲突拒绝及 Desktop/API 审查与刷新。

### Modified Capabilities

- 无。现有 `skills-creator`/`skill-packs` 等能力的规范行为保持兼容；本变更新增能力并在其上扩展。

## Impact

- Core：
  - 新增 `contracts/schemas/skill-risk.v1.json`（如设计确认）、风险摘要计算模块（可置于 `engine/skills/creator.py` 或独立 `risk.py`）、凭据存储/绑定模块（可在 `engine/skills/env_config.py` 上演进）与更新 diff/staging 模块。
  - 修改 `engine/skills/{store,catalog,creator,service,runner,env_config}.py`、`engine/desktop_requests.py`、`mcp/tools.py`、`api/server.py`、`engine/skill_audit.py`、`contracts/diagnostics.yaml`。
  - 新增/更新 Core 测试：`test_skill_trust.py`、`test_skill_credentials.py`、`test_skill_update.py` 及 `test_skill_creator.py`、`test_skills.py`、`test_desktop_requests.py`、`test_mcp.py`、`test_api.py`、`test_contracts.py`。
- Desktop：
  - 修改 `components/skills/skill_draft_card.py`、`components/settings/skills_section.py`、`pages/skills_controller.py`、`pages/workspace_chat_controller.py`、`services/skills_service.py`、`services/desktop_request_service.py`、`i18n.py`、`ui/style.py`；新增更新预览/编辑对话框组件（如 `components/skills/skill_update_dialog.py`）。
- 数据与存储：
  - 风险摘要/审批引用进入草案 JSON、`skill.create` 请求、计划 extra 与 receipt/审计元数据；不写入项目事实文件。
  - 凭据元数据与值保存在全局 HEK 目录受控位置（`<global>/v2/skill-credentials.*` 与兼容的 `<global>/secrets/<skill>.env`），`0600`、原子写入、拒绝符号链接、不进入项目仓库/Skill 包。
  - Skill 更新沿用现有全局/项目 Skill 目录与状态文件；staging/备份位于既有全局备份/操作锁机制内，不新增数据库迁移。
- 用户与运营：
  - 用户能在 Desktop Draft 卡片看到明确风险摘要、审批引用与有效期；在 Skill 设置中配置、禁用、轮换凭据并查看状态；对已有 Skill 预览 diff 后安全更新，无需删除重装。
  - 所有高风险操作保持显式确认与审计；既有旧包、旧请求字段与旧 CLI/MCP/API 调用保持兼容。
