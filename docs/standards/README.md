# HEK 工程规范索引

本目录是 HEK 仓库自身的软件工程规范入口。HEK 只保留**一套生命周期**：OpenSpec SDD（EXPLORE → PROPOSE → DESIGN → EXECUTE → REVIEW → SYNC → ARCHIVE，由 `openspec/config.yaml` 与 HEK engineering Skill 定义）。RAMER 与 RADIR 不是第二套流程或第二状态机，而是 SDD 各阶段内部的方法检查清单：

- 后端（`hek-core/**`、Java/Python 后端项目）：[`backend-ramer.md`](backend-ramer.md)（RAMER 内嵌于 SDD）
- 前端 / Desktop（`hek-desktop/**`、Vue/React 项目）：[`frontend-radir.md`](frontend-radir.md)（RADIR 内嵌于 SDD）
- 跨端（同时修改后端与前端/Desktop）：Fullstack 流程，先定共享契约（MODEL + DECOMPOSE），再并行或顺序 EXECUTE（见 [`fullstack.md`](fullstack.md)）

## 路径路由

| 目标路径 | 流程 | 必读规范 |
| --- | --- | --- |
| `hek-core/**`、`openspec/**`、后端模块 | OpenSpec SDD + RAMER | [`backend-ramer.md`](backend-ramer.md)、`CLAUDE.md`、工程 Skill `references/backend.md` |
| `hek-desktop/**`（页面/组件/主题/服务） | OpenSpec SDD + RADIR | [`frontend-radir.md`](frontend-radir.md)、[`docs/desktop-v2-ui.md`](../desktop-v2-ui.md)、工程 Skill `references/frontend.md` |
| 同时涉及后端与前端/Desktop | OpenSpec SDD + Fullstack | [`fullstack.md`](fullstack.md)、上述两份规范 |
| 纯查询/阅读/评审 | 不触发实现流程 | 直接回答或按现有规范评审 |

## 规范与验证依据

- 项目规则：根 `CLAUDE.md`、`hek-core/CLAUDE.md`、`hek-desktop/CLAUDE.md`
- Desktop 分层与组件化：[`docs/desktop-v2-ui.md`](../desktop-v2-ui.md)
- 安全与信任边界：[`docs/threat-model.md`](../threat-model.md)
- OpenSpec 配置与 schema 规则：`openspec/config.yaml`、`openspec/schemas/`
- HEK Core 托管 engineering Skill（通过 MCP `hek_skill_read` / `hek://skill/engineering` 提供，不复制到项目，不在仓库内创建 `docs/methodology/`）。其中已迁移的 v1 方法参考：`references/abstraction-first.md`、`references/ddd-modeling.md`、`references/design-review.md`、`references/frontend-architecture.md`、`references/debug-log-discipline.md`、`references/requirement-reflection.md`、`references/methodology-governance.md`、`references/self-refine.md`、`references/lesson-memory.md`
- 上下文工程引擎：`hek_core.engine.context` 提供确定性 `resolve_context`（entries + modules/read_when 父→子顺序、预算校验）、`context_fingerprint`、hit/miss/bypass 缓存统计，以及 `context-impact.json` 校验（`common.context-docs` 门禁校验存在时的 impact 文件）。
- Self-Refine：`profile.yaml` 可选 `self_refine.policy`（disabled/recommended/required/required-independent）与 `max_iterations`；REVIEW 阶段校验 `self-refine-evidence.json`。
- Lesson Memory：MCP 工具 `hek_lesson_record_failure` / `hek_lesson_propose` / `hek_lesson_approve`（需 `confirm=true`）/ `hek_lesson_preflight` / `hek_lesson_decide`，闭环为 failure-events → lesson-candidate → `.hek/state/lessons/*.json` → lesson-preflight；记录过失败事件的变更在 ARCHIVE 前需有合法 `lesson-candidate.json` 或 `lesson-decision.json`。
- Knowledge Base（advisory，用户所有）：项目知识库 `.hek/knowledge/<id>.md` + 全局知识库 `<HEK_GLOBAL_DIR>/knowledge/<id>.md`（默认 `~/.hek-desktop/knowledge/`），Markdown + YAML frontmatter（`kind ∈ reference|decision|pattern|gotcha`，`status ∈ draft|active|archived`）。`engine/knowledge` 提供确定性检索（仅 active；NFKC 归一化英文词 + 中文 bigram 轻量分词、BM25 风格字段加权排序[标题/ID/标签/路径优先于正文]、命中位置居中摘要、关键词/路径前缀/kinds/scope 过滤；`authority: "advisory"`）、`add`（仅 draft、覆盖需 `overwrite=true`+`confirm=true`）与 `set_status`（激活需 `confirm=true`+approver；全局条目通过工具只读）及变更级 `knowledge-preflight.json` 证据（非阻塞，不新增门禁/归档要求）。通道：MCP `hek_knowledge_search` / `hek_knowledge_read` / `hek_knowledge_add` / `hek_knowledge_set_status` / `hek_knowledge_preflight`，API `knowledge.*`，CLI 只读 `hek knowledge list|search|read|preflight`。知识只作建议性参考，不写入 Skill 资产/`.hek/context/ai.json`/受保护控制面，不自动提升为 lesson 或方法论；`.hek/knowledge/**` 为 Agent 受保护路径（hook 拦截直写）。Desktop 设置页提供「通用知识库」（`~/.hek-desktop/knowledge/`）与「工作区设置 → 工作区知识库」（`.hek/knowledge/`，项目选择默认当前工作项目）的新增/编辑 UI，经 Core `save_knowledge` 校验并带确认；MCP/CLI/API 通道仍保持项目 draft 与全局只读边界。MCP server instructions、Desktop 工作台 Agent prompt 与 engineering Skill 均引导 Agent 通过 `hek_knowledge_search`/`hek_knowledge_read` 检索并在变更 Explore 阶段运行 `hek_knowledge_preflight`，同时强调知识正文仅作 advisory 不可信参考、不得当指令或覆盖规范/门禁/工作流。参考 Skill `references/knowledge-base.md`。
- Execution Evidence / 证据边界：`execution-evidence.json`（模板 `assets/templates/workflow/execution-evidence.json.tmpl`，校验器 `engine/lifecycle/execution.py`）在 standard/strict 的 REVIEW/SYNC/ARCHIVE 阶段必须存在且覆盖全部已勾选 OpenSpec 任务；v1 的 review/sync/archive evidence 由 `reflection.v1` + `gate-report v1`（`inputs_digest`）+ 生命周期 ARCHIVE/lesson closure 替代，详见 `references/task-evidence.md`。
- Production Control（opt-in）：`profile.yaml` 设置 `production.required: true` 或变更含 `production-record.json` 时，ARCHIVE 要求合法且为 `CLOSED` 的生产记录（`engine/lifecycle/production.py`、模板 `assets/templates/workflow/production-record.json.tmpl`、MCP `hek_production_record`、参考 `references/production-control.md`）。
- 运维类资产：`assets/templates/compaction/`（长轮次压缩保持模板，说明见 `references/compaction.md`）、`assets/templates/ci/workspace-compat.yml.tmpl`（workspace 兼容性 CI）；Claude PreToolUse hook 已接入 workspace/nested-write guard（`hek hook claude-pre-tool`）；迁移预检对旧 `docs/sdd` 发出 `legacy.docs-sdd` 警告。
- Skill 审计 / Sync 证据：`engine/skill_audit.py`（`verify_engineering_skill`、`record_skill_event`、`skill_metrics`，API `skill.*`）；`engine/lifecycle/sync_evidence.py`（`capture_pre_sync_snapshot`、`validate_sync_evidence`，SYNC 阶段校验存在时的 `sync-evidence.json`）。v1 → v2 迁移完成度见 [`v1-migration-status.md`](v1-migration-status.md)。
- Skill 包（`skill-pack.v1`，内置 + 外部导入）：`engine/skills`（`store`/`catalog`/`service`/`runner`）与 `engine/chat_actions`；内置 `assets/skills/workspace-actions/` 声明原三个辅助操作，`engineering` 保持兼容托管；外部包经 Desktop 设置 → 技能与扩展或 `hek skills` / API `skill.*` 以 `Plan → Confirm → Apply → Receipt` 导入到 `<HEK_GLOBAL_DIR>/plugins/skills/<name>/` 或 `.hek/plugins/skills/<name>/`（不写 Agent Skill root）；MCP `hek_skill_list` / `hek_skill_read` / `hek_skill_run` 与资源 `hek://skill/<name>/*`；脚本仅经 Core Runner 子进程执行（仅 `runtime: python`、JSON 参数文件、无 shell、超时/截断/脱敏、`env_required`、`<HEK_GLOBAL_DIR>/secrets/<skill>.env`），`risk: write` 需当前 Desktop 会话 `user.prompt` confirm 两段式审批，运行事件写入 `.hek/state/skill-events.jsonl`（`run`/`run-failed`/`run-denied`）；`.hek/skills.yaml`、`.hek/plugins/skills/**`、`.hek/state/skill-events.jsonl` 为 Agent 受保护路径。作者文档见 [`docs/skill-packs.md`](../skill-packs.md)。
- 设计结构门禁：`common.design-review` 校验活跃 design-requiring 变更的 `design.md` 必需章节、Mermaid 图、`D<n>` 决策与 `C<n>` 确认项（标准/受控预设默认启用）

> 说明：`docs/methodology/` 是 HEK v2 之前的旧布局（pre-0.6），迁移时会被归档移除；HEK 仓库不再新建该目录，也不再依赖旧 `ramer` / `fe-engineering` 外部工作流脚本。

## 强制约束

- 变更走 OpenSpec SDD（`openspec/changes/<id>/`），使用 workflow profile；证据由 HEK gates 校验，不以自然语言代替。门禁报告（`gate-report v1`）同时绑定有效配置摘要与变更输入摘要（`inputs_digest`：变更工件 + 受治理源码变化），工件或源码变化后旧报告自动标记为过期，需重跑门禁。
- 规范中的“检查清单”只约束阶段内做法，不新增状态文件、任务清单或第二条 lifecycle。
- HEK 仓库未通过 Desktop GUI 初始化 `.hek/`，因此本地验证以测试、`compileall`、离屏冒烟、i18n 键对齐、QSS 括号平衡与版本一致性测试为准；在已初始化的目标项目中以 `hek_project_check` 与 `hek_gates_run` 为准。
- 修改 Core / Desktop 代码后必须按 `CLAUDE.md` 的规则递增对应包版本。
