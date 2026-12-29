# v1 → v2 方法论迁移状态

对照 v1 Kit（`harness-engineering-kit` 的 `core/` 23 篇方法论文档、`scripts/`、`templates/`）与 HEK v2 当前实现：

## 已迁移

| v1 方法论/资产 | v2 落点 |
| --- | --- |
| OpenSpec SDD 生命周期 / OpenSpec orchestration | OpenSpec 原生 Skills + HEK engineering Skill 路由/Apply Orchestration + workflow profiles |
| Engineering Skill 多 Agent 路由 | Core 托管 MCP Skill（`hek://skill/engineering`，2.2.6）；RAMER/RADIR 内嵌 SDD 阶段 |
| Backend/Frontend/Fullstack Profiles | `references/{backend,frontend,fullstack}.md` + RAMER/RADIR 参考 |
| Self-Repair | `references/self-repair.md` + `engine/repair` |
| Workspace Federation | v2 federation（identity v2、多 workspace、coordinator、guard/brief、`hek workspace compat` CI 模板） |
| Fitness 框架 | v2 gates 引擎（catalog/config/runner/gate-report v1、tier/硬软门禁、旧规则迁移映射） |
| 上下文工程（ai.json/AI.md、确定性解析、缓存、impact） | `engine/context`（resolve_context/context_fingerprint/cache_stats/validate_context_impact）+ `common.context-docs` 门禁 |
| Requirement Reflection | v2 `reflection.v1`（design/review）+ 响应级 `references/requirement-reflection.md` |
| Design Review 结构 | `common.design-review` 门禁 + `references/design-review.md` + design.md 模板 |
| DDD Modeling / Abstraction-First | `references/ddd-modeling.md`、`references/abstraction-first.md` |
| Frontend Architecture / Debug-Log Discipline | `references/frontend-architecture.md`、`references/debug-log-discipline.md` + debug-log-cleanup 门禁 |
| Self-Refine | `engine/workflow/self_refine.py` + profile `self_refine` + `self-refine-evidence.json.tmpl` + REVIEW 校验 |
| Lesson Memory | `engine/lessons`（failure-events → candidate → approve → retrieve/preflight/decision）+ MCP `hek_lesson_*` + ARCHIVE closure |
| Task/Execution Evidence | `engine/lifecycle/execution.py` + `execution-evidence.json.tmpl`；standard/strict REVIEW/SYNC/ARCHIVE 强制 |
| Review/Sync/Archive Evidence | review/sync 由 `reflection.v1` + `gate-report v1` `inputs_digest` 承载；`sync-evidence.json` 可选校验 + `capture_pre_sync_snapshot`；ARCHIVE 检查 + lesson/production closure |
| Production 控制 | `engine/lifecycle/production.py`（opt-in `profile.production.required`）+ `production-record.json.tmpl` + MCP `hek_production_record` |
| Methodology Governance | `references/methodology-governance.md` + v2 workflow profiles（simple/standard/strict/legacy） |
| Compaction / hooks / CI 模板 | `assets/templates/compaction/`、Claude PreToolUse hook 集成 workspace/nested-write guard、`assets/templates/ci/workspace-compat.yml.tmpl` |
| Skill 验证/指标 | `engine/skill_audit.py`（`verify_engineering_skill`、`record_skill_event`、`skill_metrics`）+ API `skill.*` |
| 旧 `docs/sdd` | migration preflight 发出 `legacy.docs-sdd` warning（不自动删除） |

## 有意移除 / 由 v2 替代

- `approval.json` / 审批中心（`approval.*` API、审批门禁）与旧 `fitness.py` / `.hek/fitness/rules` 规则体系：v2 明确移除/改造。
- Node CLI（`hek 1.0.0`）、HTML 工作台、`hek ui`/`handoff`/`agents`、`docs/methodology`、`.hek/kit/**`：v2 移除/迁移归档。
- 旧 `review-evidence.json`/`archive-evidence.json` 文件由 `reflection.v1` + `gate-report v1` + ARCHIVE 检查替代（见 `references/task-evidence.md`）。

## 剩余可选增强

- 将 `skill_metrics` / `record_skill_event` 暴露为 CLI 子命令或 MCP 工具（当前为 Core API/engine）。
- 对 v1 `docs/sdd` 提供内容级自动迁移（当前仅告警并人工迁移）。
- 生产变更记录的审计日志文件自动创建/追加（当前校验记录字段，审计日志由项目自行维护）。
