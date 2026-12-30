## Why

HEK v2 已经具备 `skill-pack.v1`、Skill 导入/启停/移除事务、MCP `hek_skill_list`/`hek_skill_read`/`hek_skill_run`、受控脚本执行、凭据隔离、输出脱敏与 write 风险审批（见 `openspec/changes/add-skill-pack-import` 与 `docs/skill-packs.md`）。但用户仍然需要自己手写 `manifest.yaml`、`SKILL.md`、参考文档和脚本，才能把一个真实场景（例如测试机/生产机、测试库/生产库的问题排查）沉淀为可复用 Skill；同时现有 `skill-pack.v1` 只有脚本级 `risk: read|write`，缺少环境级安全策略（生产只读、生产审批、限制超时/行数/时间范围、禁止危险操作、按环境隔离凭据），无法约束“生成出来的运维 Skill 不能把生产查崩”。

本变更新增 **Skills Creator**：让 Agent 通过对话引导用户把经验抽象成合规 Skill 草案；草案必须经过 Core 校验、生产安全策略校验和 Desktop 用户确认后才能通过现有 Skill 事务安装；安装后的 Skill 在运行时继续受生产安全策略、脚本审批、环境变量隔离、脱敏和审计约束。

## What Changes

- 新增内置 Skill `skills-creator`（`hek-core/assets/skills/skills-creator/`）：`manifest.yaml`（声明 `create_skill` 辅助动作）、`SKILL.md`、`references/{pack-format,safety-guide,ops-runbook,script-guide,examples}.md`，强制先澄清场景/环境/资源/禁止操作/凭据，再生成草案；生产环境默认只读、默认审批、禁止任意 SQL/shell、优先固定检查项与 prompt-only 方案。
- 新增 Skill 安全策略契约 `skill-safety.v1`（`contracts/schemas/skill-safety.v1.json`）与包内可选 `safety.yaml`：声明环境（`test`/`prod` 等）、环境级别、只读、是否审批、允许/禁止操作、限制（超时/最大行数/时间范围/输出/并发）、动作/脚本的环境绑定、按环境声明的 `env_required` 名称；既有 `skill-pack.v1` 包无 `safety.yaml` 时行为不变。
- 新增 Core `engine/skills/creator.py` 与 `engine/skills/static_safety.py`：
  - 草案模型 `skill-draft.v1`：作用域、名称、版本、描述、文件集合、摘要、草案 id、会话/项目绑定；草案保存在受控草稿区，确认前不写入目标 Skill 目录。
  - 草案校验：复用现有 `skill-pack` 文件/路径/体积/类型/manifest 校验，补充保留名与同名冲突检查、`safety.yaml` 语义校验（生产只读/审批/禁止操作/限制）、脚本静态危险模式扫描（DDL/DML 写语句、kill/restart、删除/递归删除、未声明 shell 执行等）和模式/凭据检查。
  - 创建事务：`skill.create.plan` / `skill.create.apply`（`Plan → Confirm → Apply → Receipt`，快照绑定 `plan_id`、显式 confirm、备份旧包、失败回滚、回执、digest/state 更新；默认阻止同名覆盖）。
- 扩展 MCP / Desktop 请求协议：
  - 新增 `hek_skill_propose`（校验草案；通过后写入受控草稿区并创建会话绑定的 `skill.create` Desktop 待确认请求；不写目标 Skill 目录；无有效 Desktop 会话 fail-closed）。
  - `desktop_requests` 支持会话绑定 operation `skill.create`（载荷边界校验：作用域、名称、文件白名单/大小、摘要）；Desktop 待确认流程渲染 Skill Draft 卡片，而不是 Agent 直接写文件。
  - 新增 API `skill.draft.validate`、`skill.create.plan`、`skill.create.apply`（`skill.create.plan/apply` 需要 Desktop channel 或 confirm=true 语义；与现有 `skill.*` envelope 一致），不新增 CLI 初始化入口。
- 扩展 Core 运行时安全执行：
  - `engine/skills/runner.py` 在存在 `safety.yaml` 时校验本次调用参数中的环境选择（`env` 必须在声明环境内），按环境执行只读/审批/限制策略：只读环境拒绝 `risk: write` 脚本；生产或 `requires_approval` 环境使用现有两段式 `user.prompt` 审批并绑定环境/参数/脚本 digest/session；只注入目标环境声明的环境变量，不跨环境暴露凭据；生效超时取脚本声明与策略上限的较小值；限制最大输出与并发；审计事件记录 `environment` 与策略结果；无 `safety.yaml` 的旧 Skill 保持现有行为。
- 扩展 Desktop：
  - `+` 操作栏 Skills 分类新增 `创建技能`（`skills-creator.create_skill`），选中后沿用 tag 模式，输入框显示标签，发送后对话仅展示 tag + 用户问题 + 思考/结果，不展示内部提示词。
  - 设置 → 技能与扩展新增 `创建技能` 入口（默认当前项目，可选全局）。
  - 对话流新增 `skill_draft` 事件/卡片：展示名称、版本、作用域、环境安全矩阵、动作、脚本风险/环境变量、校验诊断、文件树/只读文件预览，以及 `安装技能`、`继续修改`、`取消` 操作；安装过程复用“处理中” spinner 与结果展示，成功后刷新 Skills 列表与 `+` 菜单。
  - 新建/删除/取消草案不修改项目事实；草案内容路径/文件数/大小有界，不执行生成脚本。
- 文档：更新 `docs/skill-packs.md` 补充 `safety.yaml` 与 Skills Creator 草案/校验/审批/运行时策略规则；更新 `docs/desktop-v2-ui.md` 记录 Skills Creator 入口、Draft 卡片与刷新链路；更新 engineering Skill/MCP INSTRUCTIONS 说明 `hek_skill_propose` 与安全边界。
- 非破坏性：现有 `skill-pack.v1` 包、`workspace-actions`、`engineering`、`hek_skill_list`/`hek_skill_read`/`hek_skill_run` 旧调用行为保持不变；无 `safety.yaml` 的包不强制环境参数；不写入任何 Agent Skill root（`.claude/skills` 等）或 `.hek/kit/**`。

## Capabilities

### New Capabilities

- `skills-creator`: 内置 `skills-creator` 引导 Skill、`skill-safety.v1` 环境安全策略契约、`skill-draft.v1` 草案模型与校验、静态安全扫描、`skill.create.plan/apply` 事务、MCP `hek_skill_propose` 与 Desktop `skill.create` 待确认请求、生产安全运行时执行策略、Desktop `+` 菜单/设置入口与 Skill Draft 卡片审查安装流程。

### Modified Capabilities

- 无。现有 `skill-packs`/`chat-auxiliary-actions` 的规范行为保持兼容；本变更新增能力在其上扩展，不修改既有 Requirement 语义。

## Impact

- Core 新增/修改：
  - 新增 `hek-core/src/hek_core/contracts/schemas/skill-safety.v1.json`、`hek-core/src/hek_core/engine/skills/creator.py`、`hek-core/src/hek_core/engine/skills/static_safety.py`、内置资产 `hek-core/assets/skills/skills-creator/**`。
  - 修改 `hek-core/src/hek_core/engine/skills/{store,catalog,service,runner}.py`、`engine/skills/__init__.py`、`engine/skill_audit.py`、`engine/desktop_requests.py`、`mcp/{tools,server}.py`、`api/server.py`、`contracts/validate.py`（如需动态 schema 辅助）与相关错误码/诊断。
  - 新增/更新 Core 测试：`tests/unit/test_skill_creator.py`（草案/校验/静态安全/事务/生产策略）、更新 `test_skills.py`、`test_mcp.py`、`test_api.py`、`test_desktop_requests.py`、`test_contracts.py`、`test_agent_runtime.py` 相关断言与 `test_versioning.py`/版本快照。
- Desktop 新增/修改：
  - 修改 `components/lifecycle/agent_dock.py`（`创建技能` 动作/菜单与 tag 模式）、`pages/workspace_chat_controller.py`（草案提交/审查/安装与刷新）、`components/settings/skills_section.py`、`pages/skills_controller.py`、`components/settings_dialog.py`/`settings/nav.py`/`settings_dialog_controller.py`、`services/skills_service.py`、`i18n.py`、`ui/style.py`。
  - 新增 `components/skills/skill_draft_card.py`（或等价组件）与草案文件预览对话框；遵守 Desktop 分层：组件只发意图信号，页面/控制器编排，Qt-free 服务惰性调用 Core。
  - 修改 `docs/desktop-v2-ui.md`、`i18n.py` 中英文文案；所有新增文案均经 i18n 与 `retranslate()`。
- 数据与存储：
  - 目标安装位置沿用现有 Skill 目录：全局 `<global>/plugins/skills/<name>/`、项目 `<project>/.hek/plugins/skills/<name>/`；状态沿用 `<global>/v2/skills.json`、`.hek/skills.yaml`。
  - 草案存储：`<global>/v2/skill-drafts/<draft_id>.json`（限制大小/文件数、0600 权限、不写入项目仓库）；确认安装成功后清理或标记已消费；取消/拒绝清理草案。
  - 生产安全策略文件：包内可选 `safety.yaml`；审计记录扩展 `.hek/state/skill-events.jsonl` 元数据（`environment`、`policy` 结果等，不含明文输出/凭据）。
  - 不修改 `gates.yaml`、`agent-policy.yaml`、`identity.yaml`、`profile.yaml` 等项目事实；不复制 Skill 到 Agent Skill root。
- 用户与运营：用户可以从 `+` 菜单或设置页用自然语言创建 skill-pack，Agent 按安全清单引导并生成草案；用户在对话内审查环境矩阵、脚本风险和文件后确认安装；安装后无需重启即可在工作台使用；生产环境动作受只读策略、审批、限制、凭据隔离、脱敏与审计约束。
