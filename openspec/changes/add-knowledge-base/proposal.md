## Why

HEK 目前有两类可被 Agent 读取的治理知识，但缺少**用户可主动沉淀、可检索的项目/全局知识**：

- **方法论（规范层）**：Core 托管的 `engineering` Skill（`hek-core/assets/engineering/**`，经 MCP `hek://skill/engineering` / `hek_skill_read` 提供）与仓库 `docs/standards/*.md`，属于规范性约束（SHALL/MUST），随 Core 版本发布、只读、版本受控。
- **项目经验（lessons）**：`engine/lessons/` 闭环（`failure-events → lesson-candidate → 审批 → .hek/state/lessons/*.json → preflight`），从失败事件自动提炼、经显式审批后仅作建议性预防提示。

用户希望后续能**自己添加知识**（领域术语、架构决策、踩坑记录、可复用做法、外部参考资料），并让 Agent 在变更的 Explore 阶段按路径/关键词检索到这些知识。若把方法论直接并入同一个“知识库”存储，会带来三个问题：

1. **信任边界破坏**：知识库内容是用户/仓库可写文本，`docs/threat-model.md` 将仓库文本列为不可信数据（只作为数据，不作为指令）；与规范层同源同权会被用于绕过治理（`docs/refactor-baseline.zh.md` §2.5、`references/methodology-governance.md`）。
2. **版本治理冲突**：方法论有 `manifest.yaml` 版本、`required_sections` 与 Core 发布节奏；用户知识的增删改是自由文本生命周期，混合后规则必然漂移。
3. **重复真源**：规则散落在 Skill 与知识库两份来源，违反“方法论只由 Core 托管”的边界。

本次变更新增独立的**知识库模块**作为第三层：**建议性（advisory）、用户所有、可检索、不覆盖规范**；方法论保持 Core 托管的只读规范层不变，二者共享检索/证据风格但不同存储、不同权限、不同生命周期，知识只允许通过显式流程单向提升为 lesson 或 Core 方法论（本次不自动化）。

## What Changes

- **新增知识库引擎 `engine/knowledge/`（文件优先）**：
  - 项目知识库 `<root>/.hek/knowledge/<id>.md`，全局知识库 `<HEK_GLOBAL_DIR>/knowledge/<id>.md`（默认 `~/.hek-desktop/knowledge/`，`HEK_GLOBAL_DIR` 可覆盖）。
  - 条目格式：Markdown + YAML frontmatter（`id`/`title`/`kind`/`status`/`tags`/`paths`/`source`/`created_at`/`updated_at`/`approved_by`/`approved_at`），`kind ∈ {reference, decision, pattern, gotcha}`，`status ∈ {draft, active, archived}`（默认 `draft`）。用户可直接新建/编辑文件。
  - 解析与校验：复用 `kernel/yaml.py` 的 YAML 子集解析器；`id` 必须为 slug 且与文件名一致（缺省取文件名）；拒绝符号链接、嵌套目录与超限文件；无效条目跳过并给出 `knowledge.invalid` 警告，不崩溃、不阻塞。
- **确定性检索**：仅返回 `active` 条目；支持关键词（标题/标签/正文大小写不敏感子串）、`paths` 前缀、`kinds` 过滤与 `scope`（project/global）；结果排序确定（项目优先、再按 id），摘要截断有界，每条结果携带 `authority: "advisory"` 与 `basis`；同名 id 项目条目覆盖全局条目。
- **写路径与状态机**：`add` 只创建/重置为 `draft`（覆盖已有条目需 `overwrite=true` + `confirm=true`）；`draft → active` 与 `archived → active` 需 `confirm=true` 并记录 `approved_by`/`approved_at`；`→ archived` 无需确认；全局知识库通过工具只读（由用户直接管理文件）。
- **变更级 preflight 证据**：`knowledge.preflight` 检索并写入 `openspec/changes/<change_id>/knowledge-preflight.json`（`authority: "advisory"`、`matched_ids` 带 `project:`/`global:` 前缀、`no_match`）；仅作审计/建议，**不新增任何阻塞性门禁或归档要求**。
- **信任边界加固**：`.hek/knowledge/**` 加入 `engine/governance.py` 的 `is_agent_protected_control_path`，Claude PreToolUse hook 拦截 Agent 直接写入知识文件（改走 MCP 工具）；知识内容 MUST NOT 写入 `assets/engineering/**`、`.hek/context/ai.json`、`.hek/project/**`、`openspec/schemas/**` 或 Agent 配置；不自动提升为 lesson/方法论；不接入 `resolve_context` 的强制上下文加载。
- **MCP / API / CLI 暴露**：
  - MCP 新增 5 个工具：`hek_knowledge_search`、`hek_knowledge_read`、`hek_knowledge_add`、`hek_knowledge_set_status`、`hek_knowledge_preflight`；
  - JSON-RPC API 新增 `knowledge.search|read|add|set-status|preflight`；
  - CLI 新增只读子命令 `hek knowledge list|search|read|preflight`（写入走 MCP 或直接编辑文件）。
- **诊断码**：`contracts/diagnostics.yaml` 增加 `knowledge.invalid`（warning）与 `knowledge.exists`、`knowledge.not-found`、`knowledge.confirm-required`、`knowledge.path-unsafe`、`knowledge.invalid-transition`、`knowledge.global-readonly`、`knowledge.change-missing`（blocked）。
- **Skill 与规范文档同步**：新增 Core 资产 `assets/engineering/references/knowledge-base.md`；`SKILL.md` Explore 步骤与参考列表引用知识库 preflight 与建议性边界；`manifest.yaml` 增加 `knowledge-base` capability 并递增 Skill 版本；`engineering_skill.py` 的 `SKILL_REQUIRED_FILES` 增加该 reference；更新 `docs/standards/README.md` 与 `docs/threat-model.md`（信任边界与威胁矩阵）。
- **兼容与收尾**：不改 `.hek/project/**`、`.hek/state/**`、`.hek/context/**` 既有结构；uninstall/repair/upgrade/migration 保留 `.hek/knowledge/**`；按仓库规则运行 `python scripts/bump_version.py --core` 递增 Core 版本（Desktop 版本不变）。

## Capabilities

### New Capabilities

- `knowledge-base`：项目/全局知识库的存储布局与条目契约、确定性建议性检索、写入与状态机、变更级 preflight 证据、advisory 信任边界与 Agent 直接写入保护、MCP/API/CLI 通道、Engineering Skill 与规范文档集成。

### Modified Capabilities

无。既有的 `engineering-skill-hosting`（Core 唯一源 + MCP 资源树托管）与 `learning` 相关闭环（lessons）保持不变；知识库仅新增一个参考文件到现有 Skill 资产树，由新能力 `knowledge-base` 承载其规范增量。

## Impact

- **Core 模块**：
  - `hek-core/src/hek_core/engine/knowledge/__init__.py`（新增）
  - `hek-core/src/hek_core/engine/governance.py`（保护路径增加 `.hek/knowledge/**`）
  - `hek-core/src/hek_core/mcp/tools.py`（5 个工具注册）
  - `hek-core/src/hek_core/api/server.py`（5 个 API 方法）
  - `hek-core/src/hek_core/cli/main.py`（`hek knowledge` 只读子命令）
  - `hek-core/src/hek_core/engine/onboarding/engineering_skill.py`（`SKILL_REQUIRED_FILES`）
  - `hek-core/src/hek_core/contracts/diagnostics.yaml`
- **Core 资产**：`hek-core/assets/engineering/references/knowledge-base.md`（新增）、`SKILL.md`、`manifest.yaml`（版本 `2.2.6 → 2.3.0`）。
- **文档**：`docs/standards/README.md`、`docs/threat-model.md`。
- **测试**：新增 `hek-core/tests/unit/test_knowledge.py`；更新 `test_mcp.py`（工具表）、`test_agent_hooks.py`（受保护路径）、`test_contracts.py`（诊断码目录）、`test_api.py` / `test_cli.py`（通道覆盖）。
- **API/MCP 影响**：仅新增工具与方法（向后兼容）；无既有字段删除或重命名；无 Agent 配置/MCP 注册变更（工具由 `tools/list` 动态发现）。
- **数据/持久化**：新增用户所有目录 `.hek/knowledge/`（项目）与 `~/.hek-desktop/knowledge/`（全局）；不触碰受保护控制面；卸载/修复/升级/迁移保留知识文件。
- **Desktop**：本变更不改动 `hek-desktop/**`；知识库管理页面、全局知识编辑 UI 与 i18n 作为后续独立变更。
- **不兼容项**：无破坏性变更；不新增阻塞性门禁；不提供 `hek init`。
