---
name: engineering
description: Automatically govern requested feature implementation, bug fixes, refactoring, API/database/UI changes, and other non-trivial code changes by delegating lifecycle actions to native OpenSpec Skills, with HEK v2 gates, state machine, and evidence controls. Also use for HEK onboarding, upgrades, repair, or migration. Do not use for read-only explanation, diagnosis, or review.
---

# Engineering

Engineering is a governance wrapper, not a competing lifecycle. OpenSpec owns change creation, artifact order, task progress, Sync, and Archive. Repository policy comes from applicable native instructions, `.hek/project/agent-policy.yaml`, the resolved path context, and the selected profile.

## V2 Boundaries

- The engineering Skill is hosted by HEK Core and served only through the HEK MCP server (`hek mcp`, stdio): read it via the `hek_skill_read` tool or MCP resources `hek://skill/engineering` (entry `SKILL.md`) and `hek://skill/engineering/<relative path>` (`manifest.yaml`, `profiles/*.yaml`, `references/*.md`). HEK Core never copies it into the global HEK directory or into project Skill roots (`.claude/skills/`, `.agents/skills/`, ...); legacy copies are removed by upgrade/repair. Do not create or rely on project-local `engineering` Skill or `.hek/kit/**` copies.
- HEK ↔ Agent communication uses the HEK MCP server (`hek mcp`, stdio) only: call `hek_*` MCP tools for project checks, gates, onboarding state and repair; read resources `hek://guide/onboarding` and `hek://skill/engineering`. Do not shell out to the `hek` CLI for these flows. If a legacy `hek 1.0.0` (Node CLI) error appears, ignore it and never downgrade files to v1 formats.
- Keep `.hek/project/identity.yaml` at `schema_version: 2` with `workspaces[]`.
- Never edit `.hek/state/kit-identity.json`, `.hek/VERSION`, or `.hek/state/onboarding.json`; those are owned by HEK Core/Desktop.
- `.hek/state/agent-onboarding.json` is written only through the HEK MCP tools `hek_onboarding_state_begin` / `hek_onboarding_state_set` / `hek_onboarding_state_show`, never by hand and never through a CLI subcommand.
- Follow the global onboarding guide at `~/.hek-desktop/guides/agent-onboarding.md` during onboarding.

## Onboarding

When the user asks to 接入、初始化、升级或迁移 HEK, call HEK MCP tool `hek_skill_read` with `path: "references/onboarding.md"` and follow it. HEK v2 initialization is Desktop-GUI only: the GUI applies the plan, then the Agent follows the global onboarding guide and advances `.hek/state/agent-onboarding.json` through the state machine until `ready`. Never invent a headless `hek init` flow or copy OpenSpec Skill prompts into HEK.

## Self-Repair

When the control plane or HEK runtime is missing, stale, or drifted, call HEK MCP tool `hek_skill_read` with `path: "references/self-repair.md"` and follow it. Diagnose read-only with the `hek_repair_diagnose` MCP tool, apply the reviewed plan with `hek_repair_apply` (`confirm: true`), re-run `hek_project_check`, and report every residual manual finding with its remedy. Repair never installs interpreters or packages, never rewrites existing project facts, and never writes outside the project root.

## Requirement Reflection

Before a consequential action, report only: result, evidence, assumptions, recommendation, and the confirmation needed. Stop on material ambiguity, conflict, missing authorization, or missing evidence. Read `.hek/project/agent-policy.yaml` and `.hek/context/AI.md` before proposing changes.

## Route

1. Read `.hek/context/AI.md`, `.hek/context/ai.json`, `.hek/project/agent-policy.yaml`, and `.hek/project/profile.yaml` for the target paths and task keywords.
2. When the repository has `.hek/project/identity.yaml`, call the `hek_workspace_guard` MCP tool for every write target first: a `blocked` result means the target is nested inside, or belongs to, another unit — stop and report it instead of entering Apply.
3. Classify the scope as backend, frontend, or fullstack and read only the matching reference through HEK MCP: call `hek_skill_read` with `path: "references/<mode>.md"` (or read resource `hek://skill/engineering/references/<mode>.md`).
4. Review existing context files and lessons relevant to the change; do not copy rules into `.hek/context/ai.json` or create a second change state machine.
5. Select the native OpenSpec Skill that matches the user's action when OpenSpec is available:
   - explore or clarify: `openspec-explore`
   - create a complete proposal: `openspec-propose`
   - create a change: `openspec new change`
   - revise planning artifacts: `openspec-update-change`
   - implement: `openspec-apply-change`
   - validate artifact structure: `openspec validate --strict`
   - verify implementation consistency: `openspec-verify-change`
   - sync delta specs: `openspec-sync-specs`
   - archive: `openspec-archive-change`
6. If OpenSpec or a required native Skill is unavailable, follow the project's configured workflow and report the missing dependency; do not recreate a second lifecycle inside Engineering.

## Design Confirmation

Use the project's configured OpenSpec schema and implementation-ready design template when present. Present the recommendation, scope, topology, runtime flow, boundaries, interfaces/data, failure behavior, delivery/rollback, verification, risks, and every numbered confirmation item.

Require explicit developer confirmation before recording design approval. The original request, generated artifacts, OpenSpec readiness, or silence is not approval. Contract changes after approval require renewed approval. Approval configuration and protected approval actions are managed by HEK Core/Desktop; never bypass the approval center.

## Lifecycle

Follow the OpenSpec lifecycle exposed by its native Skills:

```text
openspec-explore → openspec-propose → openspec-apply-change → openspec-verify-change → openspec-sync-specs → openspec-archive-change
```

Engineering wraps that sequence with HEK v2 controls:

- Explore/Propose: context resolution, requirement reflection, design review, and OpenSpec strict artifact validation.
- Apply: require current approval; keep scoped drift checks before edits; run project commands declared in `.hek/project/agent-policy.yaml`; never invent commands or permissions.
- Verify/Review: run project tests/build declared by the project, call `hek_project_check`, and call `hek_gates_run` with `stage: "review"` and `tier: "normal"` (or the tier required by project policy). Fix only reported failures.
- Sync/Archive: validate specs, run gates appropriate to the project policy, and require governance/production closure before archive.

HEK has no second change state machine. Approval and evidence files are facts checked against OpenSpec artifacts, not lifecycle state transitions.

## Apply Orchestration

Before invoking `openspec-apply-change`, inspect runtime concurrency and isolation. OpenSpec `tasks.md` is the only task definition and progress source. If safe parallel work is available, group only dependency-independent tasks with disjoint write scopes; otherwise execute sequentially and record the fallback reason.

After each OpenSpec task succeeds, record the task id, actor, isolation, changed files, exact verification commands, and evidence in the project's existing execution-evidence location when the project defines one. Then allow the OpenSpec Apply Skill to mark that task complete. Never maintain a second task graph or repair OpenSpec checkboxes from Harness evidence.

The coordinator owns integration, conflict resolution, final verification, and review evidence. If implementation reveals contract drift, stop, update the OpenSpec artifacts, invalidate stale approval, and request confirmation again.

## Evidence

Use the project's existing evidence/lessons conventions when present. Project Agents must not edit `.hek/fitness/**` or other protected controls; protected gate/approval changes remain in the Desktop GUI and approval center.

If OpenSpec or a required native Skill is unavailable, report the missing dependency and stop lifecycle work; do not recreate its workflow inside Engineering. Return the selected OpenSpec action, governance checks, changed files, exact verification, uncovered cases, and the next valid OpenSpec action.
