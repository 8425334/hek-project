## ADDED Requirements

### Requirement: Core-Hosted Engineering Skill Source
HEK Core SHALL treat `hek-core/assets/engineering/**`（`SKILL.md`、`manifest.yaml`、`profiles/*.yaml`、`references/*.md`）作为 `engineering` 治理 Skill 的唯一权威来源，且 MUST NOT 在全局 HEK 目录或项目 Skill 根中写入、保留或依赖 `engineering` 副本。Core 资产完整性检查 MUST 仅基于 Core 安装路径（`assets_root()`），返回 `core_ok`、文件数量、`manifest.yaml` 版本与缺失必需文件列表。

#### Scenario: Core assets available without any global materialization
- **WHEN** `~/.hek-desktop/skills/engineering/` 不存在且项目未注册 `.claude/skills/engineering/`，但 Core 安装目录包含完整 `assets/engineering/**`
- **THEN** Core 资产检查返回 `core_ok: true` 与正确版本/文件数，`hek check` 的 `skills` 检查为 `passed`

#### Scenario: Core assets incomplete
- **WHEN** Core 安装目录缺少 `SKILL_REQUIRED_FILES` 中任一文件（例如 `references/onboarding.md`）
- **THEN** 资产检查返回 `core_ok: false` 并列出缺失文件，`hek check` 的 `skills` 检查为 `failed` 且诊断为阻塞

### Requirement: MCP Resource Tree for Engineering Skill
HEK MCP Server SHALL 暴露 `engineering` Skill 的完整资源树：`hek://skill/engineering` 返回 `SKILL.md`，`hek://skill/engineering/<相对路径>` 返回 `engineering_skill_files()` 中同名文件（`manifest.yaml`、`profiles/*.yaml`、`references/*.md`）；`resources/list` MUST 列出全部可用资源，`resources/read` MUST 只接受白名单内的 URI 并拒绝路径穿越、未知 URI 或不存在的文件。

#### Scenario: List and read skill resources
- **WHEN** 客户端调用 MCP `resources/list` 与 `resources/read`（URI 为 `hek://skill/engineering` 或 `hek://skill/engineering/references/backend.md`）
- **THEN** 列表包含入口资源与所有子资源，读取返回对应 Core 资产内容，且不读取全局目录或项目文件

#### Scenario: Illegal resource URI rejected
- **WHEN** 客户端读取 `hek://skill/engineering/../../etc/passwd`、`hek://skill/engineering/unknown.md` 或未知 URI
- **THEN** `resources/read` 返回 JSON-RPC 错误（非法参数/资源不存在），不返回任何文件内容

#### Scenario: Core assets missing at read time
- **WHEN** Core `assets/engineering` 目录缺失或 `SKILL.md` 不可读而客户端读取 `hek://skill/engineering`
- **THEN** 读取返回明确错误或空内容标识（而非回退到全局目录路径），且工具调用返回可诊断的错误 envelope

### Requirement: MCP Skill Read Tool
HEK MCP Server SHALL 提供 `hek_skill_read` 工具：参数 `path` 可选（默认 `SKILL.md`，只允许 `engineering_skill_files()` 内的相对路径），返回 `api-envelope.v1` 形状的结果，`data` 包含 `skill`、`version`、`path`、`content` 与可用 `files` 列表；该工具 MUST 出现在 `tools/list` 与 `handoff()` 的 `mcp.tools` 列表中，非法 `path` MUST 返回非 ok 状态的错误 envelope。

#### Scenario: Read entry and reference via tool
- **WHEN** Agent 调用 `hek_skill_read`（无参数或 `path: "references/backend.md"`）
- **THEN** 返回 `status: ok`，`data.path` 为实际路径，`data.content` 为 Core 资产全文，`data.files` 列出 Skill 树内全部相对路径，`data.version` 与 `manifest.yaml` 版本一致

#### Scenario: Invalid tool path fails closed
- **WHEN** Agent 调用 `hek_skill_read` 且 `path` 为 `../SKILL.md`、绝对路径或 Skill 树之外的文件
- **THEN** 返回非 ok 的 envelope（错误码与消息说明路径无效），不泄露沙箱外文件内容

### Requirement: No Project or Global Engineering Skill Copies
onboarding、upgrade、reinstall、repair 与 migration 计划 SHALL NOT 创建或同步任何 `engineering/**` 平台 Skill 文件；`platform_skill_files()` MUST 只返回 OpenSpec 原生 `openspec-*` SKILL.md 与 Claude `/opsx` 命令；`ensure_guide()` MUST 幂等移除 `~/.hek-desktop/skills/engineering/` 目录且不影响 `skills/` 下其他条目。`openspec-*` Skill、`/opsx` 命令与 `openspec/schemas/harness-engineering/` 的项目级注册 MUST 保持原样。

#### Scenario: Fresh onboarding writes no engineering copy
- **WHEN** 用户通过 Desktop GUI 完成新项目 onboarding（任一受支持 Agent）
- **THEN** 项目 Skill 根下存在 `openspec-*` Skill 与 `/opsx` 命令、存在 OpenSpec schema，但不存在 `<skill_root>/engineering/**`；`.hek/state/onboarding.json` 的 `managed_files` 不含 engineering 路径

#### Scenario: Global guide refresh removes legacy global copy
- **WHEN** `~/.hek-desktop/skills/engineering/` 仍存在旧物化副本，随后 Desktop 启动、`onboarding.handoff` 或 `hek_onboarding_state_*` 触发 `ensure_guide()`
- **THEN** `~/.hek-desktop/skills/engineering/` 被移除，`~/.hek-desktop/guides/agent-onboarding.md` 被写入/刷新，`skills/` 下其他条目保持不变

#### Scenario: OpenSpec native skills remain registered
- **WHEN** 新项目 onboarding 或 repair 刷新平台 Skill
- **THEN** 7 个 `openspec-*` SKILL.md、Claude 的 `.claude/commands/opsx/*.md` 与 `openspec/schemas/harness-engineering/**` 仍按现有规则创建或修复

### Requirement: Legacy Engineering Skill Copy Removal
HEK Core SHALL 在项目已知 Skill root（`.claude/skills`、`.agents/skills`、`.opencode/skills`、`.cursor/skills`、`.gemini/skills`、`.trae/skills`）下发现 `engineering/**` 遗留副本时无条件移除（不兼容重构，不保留用户修改副本、不做摘要判断）：onboarding/upgrade/reinstall/repair/migration 计划 MUST 通过 `Plan → Confirm → Apply → Receipt` 的 `remove` 动作移除这些目录，失败可回滚；`hek_project_check` 对存在遗留副本 MUST 返回阻塞诊断 `onboarding.legacy-skill-copy`（remedy 指向 repair/upgrade/repair），repair 诊断 MUST 返回 repairable finding 并提供 remove 动作。

#### Scenario: Legacy copies are removed by upgrade/reinstall plan
- **WHEN** 项目 Skill root 下存在 `.claude/skills/engineering/**`（无论内容是否被修改），用户确认执行 upgrade 或 reinstall 计划
- **THEN** 计划包含对应 `remove` 动作，apply 后 `engineering/` 目录被完整删除，receipt 记录操作，`hek_project_check` 通过

#### Scenario: Repair removes legacy copy without recreating it
- **WHEN** 项目存在遗留 `.claude/skills/engineering/**` 且用户执行 `hek_repair_diagnose` / `hek_repair_apply`
- **THEN** 诊断返回 repairable finding 与 remove 动作，apply 后副本被删除且不会重新写入；再次检查 `skill-copies` 为 passed

### Requirement: Prompt, Guide and Handoff Reference via MCP
root 入口模板（`assets/templates/root/*.md.tmpl`）、onboarding guide 模板（`assets/guides/agent-onboarding.md.tmpl`）、`handoff()` 的 prompt/instructions 与 hooks 阻断文案 SHALL 让 Agent 通过 HEK MCP 读取 `engineering` Skill（`hek://skill/engineering` 资源或 `hek_skill_read` 工具），且 MUST NOT 再给出 `~/.hek-desktop/skills/engineering/SKILL.md` 或 `<skill_root>/engineering/SKILL.md` 文件路径。`handoff()` 返回字段 MUST 以 `engineering_skill_resource: "hek://skill/engineering"` 替代原 `engineering_skill` 文件路径字段，并在 `mcp.resources` 保留 `hek://guide/onboarding` 与 `hek://skill/engineering`、在 `mcp.tools` 包含 `hek_skill_read`。`SKILL.md` 与 `references/*.md` 中的子文档读取说明 MUST 改为 MCP URI 或 `hek_skill_read(path=...)`；`manifest.yaml` MUST 递增版本并声明托管方式。

#### Scenario: Handoff prompt points to MCP resource
- **WHEN** Core 生成 onboarding 或 upgrade/reinstall handoff
- **THEN** prompt 与 instructions 包含 `hek://skill/engineering` 与 `hek_skill_read`，不包含 `~/.hek-desktop/skills/engineering` 或 `.claude/skills/engineering/SKILL.md`；响应含 `engineering_skill_resource` 字段且不含 `engineering_skill` 文件路径字段

#### Scenario: Root entry and guide templates updated
- **WHEN** onboarding、repair 或 migration 渲染受管 root entry（含 HEK 标记）或 `ensure_guide()` 生成 guide
- **THEN** 文档指示 Agent 通过 HEK MCP 读取 `hek://skill/engineering` / 调用 `hek_skill_read`，并保留 `openspec-*` 原生 Skill 不可发现时停止的约束

#### Scenario: Desktop prompt uses resource URI
- **WHEN** Desktop onboarding/upgrade 对话框构造 Agent 提示词
- **THEN** 提示词包含 `hek://skill/engineering` 与 `hek_skill_read`，English 与简体中文文案一致，不再出现全局 Skill 文件路径

### Requirement: Project Check and Diagnostics for Hosted Skill
`hek_project_check` / `check_installation` SHALL 调整检查语义：`skills` 检查只验证 Core 资产完整性（只产生 `passed`/`failed`，不再有“全局目录未生成/过期”状态，消息如 `engineering Skill {version} hosted by HEK Core ({count} files)`）；`platform-skills` 只验证 `openspec-*` Skill 与 `/opsx` 命令；新增 `skill-copies` 检查报告遗留 `engineering` 副本状态。`contracts/diagnostics.yaml` MUST 包含所用诊断码（含 `onboarding.skills-assets-missing`、`onboarding.legacy-skill-copy`），Desktop `core_i18n` 与 i18n 文案 MUST 覆盖新消息。

#### Scenario: Check passes on clean new project
- **WHEN** 新项目 onboarding 完成且 Core 资产完整
- **THEN** `skills`、`platform-skills` 与 `skill-copies` 均为 `passed`，`hek_project_check` 返回 `ok: true`

#### Scenario: Legacy copy blocks check until cleaned
- **WHEN** 项目中存在遗留 `.claude/skills/engineering/**`
- **THEN** `hek_project_check` 返回 `ok: false` 与阻塞诊断 `onboarding.legacy-skill-copy`，remedy 指向 `hek_repair_diagnose` / `hek_repair_apply` 或 Desktop 升级/重装向导

#### Scenario: Diagnostics catalog and localization cover new messages
- **WHEN** 运行契约测试与 Desktop i18n/离屏检查消息映射测试
- **THEN** `diagnostics.yaml` 校验通过，English 与简体中文均能翻译 `skills`、`platform-skills` 与 `skill-copies` 的新消息

### Requirement: Uninstall Compatibility
uninstall SHALL 继续基于旧收据 `.hek/state/onboarding.json` 的 `managed_files` 做摘要校验删除：对于旧版本记录在 `managed_files` 中的 `engineering` 平台 Skill 路径，仅当文件摘要与记录一致时才删除；新版本生成的收据 MUST NOT 再记录 engineering 平台 Skill 路径。uninstall MUST NOT 删除全局 `~/.hek-desktop/skills/engineering/`（由 Core 自己清理）。

#### Scenario: Uninstall old project removes recorded engineering copies
- **WHEN** 旧收据 `managed_files` 记录了 `.claude/skills/engineering/**` 摘要且文件未被修改，用户执行 uninstall
- **THEN** 这些文件被摘要校验后删除，uninstall 成功

#### Scenario: Uninstall keeps modified copy
- **WHEN** 旧收据记录了 `.claude/skills/engineering/SKILL.md` 摘要但文件已被修改
- **THEN** uninstall 不删除该文件并报告人工/保留项
