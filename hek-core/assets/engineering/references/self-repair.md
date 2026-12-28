# HEK v2 Self-Repair

Use this playbook when the HEK control plane, runtime, or onboarding state is not healthy during a conversation. Repair is bounded, evidence-first: diagnose, restore canonical Core resources, re-check, and report. It never invents project facts and never copies `.hek/kit/**` into the project.

All HEK ↔ Agent communication goes through the HEK MCP server (`hek mcp`, stdio). Do not shell out to the `hek` CLI for these flows; if a legacy `hek 1.0.0` (Node CLI) error appears, ignore it.

## Triggers

- `hek_skill_read` or MCP resource `hek://skill/engineering` fails or reports missing Core assets (`hek_project_check` reports a failed `skills` check with `onboarding.skills-assets-missing`).
- Legacy `engineering` Skill copies remain in a project Skill root (for Claude Code: `.claude/skills/engineering/`; `hek_project_check` reports `skill-copies` / `onboarding.legacy-skill-copy`) — repair removes them; the engineering Skill is hosted by HEK Core via HEK MCP.
- OpenSpec platform Skills or `openspec/schemas/harness-engineering/` are missing/stale (`hek_project_check` reports `platform-skills` or `openspec`).
- `.hek/state/agent-onboarding.json` is invalid or `hek_project_check` reports a failed control-plane/kit/state check.
- `hek_environment_probe` reports `hek.legacy_shadow: true` (PATH resolves to legacy `hek 1.0.0`); switch to the reported `hek.v2_path` and report the environment problem.
- Installed HEK files drift from HEK Core kit identity, or hooks/scripts/MCP configuration/context assets are incomplete.

Do not use repair for a clean uninstall/uninitialized project (that is GUI onboarding) or a design dispute.

## Diagnose (read-only)

Call the MCP tools:

1. `hek_repair_diagnose` with `path` = project root.
2. `hek_project_check` with `path` = project root.

Read findings, diagnostics, placeholders and remedies. `hek_project_check` validates kit identity, project facts, placeholders, gates, agent hooks, agent MCP configuration and the agent onboarding state machine.

## Repair

Report findings and the planned restores to the user; only after explicit confirmation apply the canonical plan:

1. `hek_repair_apply` with `path`, `plan_id` from `hek_repair_diagnose`, and `confirm: true`.
2. `hek_project_check` to verify.

Repair restores only canonical Core-owned resources (including the HEK MCP server entry in the selected agent's project configuration) and records an audit receipt; it is idempotent and must be verified by re-running `hek_project_check`.

## Boundaries

- Never rewrite project-owned facts that already exist: root entry docs, `.hek/context/ai.json`, `AI.md`, `.hek/project/agent-policy.yaml`, `profile.yaml`, `identity.yaml`, `gates.yaml`, and `openspec/config.yaml`. Missing facts may be restored only with explicit user approval.
- Never install interpreters, runtimes, or packages and never write outside the project root (except the global HEK guide directory owned by Core).
- Never edit `.hek/VERSION`, `.hek/state/kit-identity.json`, or `.hek/state/onboarding.json` manually; use the repair MCP tools.
- Never downgrade an installation or rewrite `.hek/project/identity.yaml` to schema_version 1.
- If repair reports a manual finding (missing runtime, unavailable source, permissions), report it with its remedy and stop that path. Do not report success before `hek_project_check` passes again.
