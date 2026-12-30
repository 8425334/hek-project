## Why

`harden-skill-lifecycle` 已经实现 Skill 草案/更新的风险摘要、`approval_reference`/`content_digest`/`expires_at`、`base_revision`/文件级 diff、`skill.update.plan/apply`，Desktop 也有 `SkillDraftCard` 与 `SkillUpdateDialog`。但当前审查形式仍是纵向卡片/单栏对话框：文件与 diff 的对照不够直观，用户难以同时查看当前版本与候选版本、文件列表、预览、风险/安全/诊断；也不能在具体文件/行上做编号批注并批量反馈给 Agent，修改后旧确认/旧批注的失效关系也缺少明确交互。

`D:\project-personal\linksense` 的 Skill 更新预览对话框、capability risk summary 与交互式预览标注提供了可借鉴模式：左侧文件/差异、右侧只读预览/风险摘要、显式确认、编号选区批注、版本冻结与过期拒绝。本变更把 HEK 的 Skill 草案/更新审查升级为**分栏审查工作台 + 版本绑定批注 + 显式确认失效**，作为独立可交付的 P1 交互增强。

## What Changes

- Desktop 新增/重构审查工作台（`components/skills/skill_review_workbench.py`、`skill_annotation.py`，或升级 `SkillDraftCard`/`SkillUpdateDialog` 组合）：
  - 左栏文件树与 `added/modified/deleted/unchanged_count`、`base_revision → new_revision`；
  - 右栏只读文件预览、`skill-risk.v1` 风险摘要、安全矩阵与校验诊断；
  - 可键盘操作的左右分隔线、最小宽度、窄窗口上下堆叠；resize/切换 tab/展开折叠不丢用户输入/批注/预览选择；只读预览可滚动/复制、长路径/长文本不溢出。
- 支持**版本绑定编号批注**：用户对文件/行/预览区块添加带编号文字批注，支持定位、编辑、删除、清空、批量发送；批注绑定当前 draft/request 或 `skill+scope+base_revision+new_revision+content_digest` 的 review key；存在待发送批注/批注模式时冻结当前预览/revision；内容/候选 revision 变化后拒绝旧批注提交并提示重新标注；发送成功只清已提交批注，失败/取消/忙保留并提供重试/排队/预填。
- 草案审查的批注/继续修改进入现有 Skills Creator 对话 revise/tag 流程（空闲发送，忙时排队或预填，不静默写 Skill/替换已安装 Skill）；用户直接发起的更新审查中的批注作为本地审查笔记，取消/失败不写目标文件。
- 显式确认绑定当前新鲜预览/plan/revision：修改编辑内容/更新源/批注/过期/revision 后旧预览/确认失效并禁用 confirm，必须重新 preview；确认只通过现有 `SkillsService`/`DesktopRequestService` 携带匹配 draft/plan/approval reference 调用 Core，不直接写文件；进度/结果/错误状态清晰，成功后 `skills_changed` 刷新 Skills 列表与 `+` 动作，取消/失败旧 Skill 保持完整。
- Core 按需补充审查所需只读候选文件/预览/诊断数据（保持 bounded、不执行脚本、不返回值/Secret；不改变既有 `skill.create`/`skill.update` 请求/计划/apply/approval reference/revision 语义）；旧请求/旧 draft/update 兼容。
- 所有新文案中英文 i18n + `retranslate()`，组件只发意图信号/不直接调用 Core/写文件；不新增 UI 测试套件，采用 `compileall` + 临时离屏脚本/人工冒烟验证。

## Capabilities

### New Capabilities

- `skill-review-workbench`: Skill 草案/更新的分栏文件树/diff/只读预览/风险/诊断审查、可访问分隔线、版本绑定编号批注、批量反馈/继续修改、过期失效与显式确认、刷新/兼容。

### Modified Capabilities

- 无。现有 `skills-creator`/`skill-update-lifecycle`/Desktop draft/update 流程保持兼容，本变更新增审查交互能力并在其上扩展。

## Impact

- Core：
  - 可能修改 `engine/skills/{creator,skill_update,risk,service}.py` 或 API 响应以返回审查所需的只读 bounded 候选文件/行号定位/诊断元数据（不泄露 Secret、不改变现有 plan/apply/approval/revision/回滚语义）；`engine/skill_audit.py`/`contracts/diagnostics.yaml` 如需新增只读审查/批注发送审计/诊断。
  - 新增/更新测试：`test_skill_update.py`、`test_skill_trust.py`、`test_skill_creator.py`、`test_api.py`、`test_contracts.py`。
- Desktop：
  - 新增 `components/skills/skill_review_workbench.py`、`components/skills/skill_annotation.py`（或等价组件）；修改/组合 `components/skills/skill_draft_card.py`、`components/skills/skill_update_dialog.py`、`pages/skills_controller.py`、`pages/workspace_chat_controller.py`、`services/skills_service.py`、`i18n.py`、`ui/style.py`。
  - 审查数据/批注/确认状态在组件/控制器局部管理，不进入 Core Skill 包/计划/项目事实；不新增 UI 测试套件。
- 数据与存储：
  - 沿用现有 draft/update plan/安装目录/事务/审计，不新增数据库迁移；摘要/批注/预览选择为 Desktop 本地/内存状态（草稿/更新上下文有效期间），不上传/不写入 Skill 文件；不修改项目事实/Agent Skill root。
- 用户与运营：
  - 用户能在左右对照中查看 Skill 草案/更新差异、风险和安全策略，使用编号批注批量反馈给 Agent 或继续修改，确认始终针对当前新鲜版本；取消/失败不破坏已安装 Skill；现有 draft/update/API/MCP/事务行为兼容。
