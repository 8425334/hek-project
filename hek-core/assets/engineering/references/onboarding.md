# HEK v2 Onboarding

Use this reference when a repository is not integrated, was onboarded with an older layout, or has drifted from the current HEK v2 Core.

## Boundaries

- HEK v2 initialization is Desktop-GUI only. There is no public headless init; the GUI previews and applies the plan transactionally.
- HEK ↔ Agent communication uses the HEK MCP server (`hek mcp`, stdio) only. The project/agent MCP configuration registers the `hek` server automatically during onboarding/upgrade/repair. Do not script `hek` CLI commands for onboarding state, checks or gates; if a legacy `hek 1.0.0` CLI appears in output, ignore its v1 demands.
- MCP resources: `hek://guide/onboarding` (this workflow's authoritative guide) and `hek://skill/engineering`.
- Never create or copy `.hek/kit/**` into the project: official kit/skill assets are served from HEK Core (`kit_storage: core` in `.hek/state/kit-identity.json`).
- Keep `.hek/project/identity.yaml` at `schema_version: 2` with `workspaces[]`; never downgrade to v1.
- Never edit `.hek/state/agent-onboarding.json` manually; use the `hek_onboarding_state_*` MCP tools.

## Agent Flow After GUI Apply

1. `hek_onboarding_state_begin` (`path`, `message: "start HEK onboarding"`).
2. `hek_onboarding_state_set` (`state: "inspecting"`).
   Read `AGENTS.md` / `CLAUDE.md`, `.hek/context/AI.md`, `.hek/project/agent-policy.yaml`, `profile.yaml`, `identity.yaml`, and context entries; locate remaining placeholders.
3. `hek_onboarding_state_set` (`state: "configuring"`).
   Fill only placeholders backed by verified repository facts; never invent commands or permissions; preserve existing project facts unless evidence corrects them.
4. `hek_onboarding_state_set` (`state: "verifying"`).
   Call `hek_project_check` (or `hek_onboarding_check`); fix only reported issues; repeat until `status: ok`. If blocked or unable to finish, set `blocked` or `failed` with a concrete `message`.
5. `hek_onboarding_state_set` (`state: "ready"`, `message: "hek check passed"`) — Core re-runs the project check and refuses if it fails.
6. `hek_onboarding_state_show` to confirm state and allowed next transitions.

## State Machine

`pending → inspecting → configuring → verifying → ready`, with `blocked`/`failed` branches that can return to `inspecting`/`configuring`/`verifying`; `ready` can return to `verifying`. History transitions are validated by Core, `hek_project_check` and the GUI.

The HEK GUI polls `.hek/state/agent-onboarding.json`: intermediate states appear in the status line, `ready` triggers verification and Done after the agent finishes its turn, and `blocked`/`failed` trigger rollback with the reported reason and Retry.

## Drift / Repair

For a broken or drifted control plane after onboarding, read `references/self-repair.md` via `hek_skill_read` (`path: "references/self-repair.md"`) and use the MCP tools `hek_repair_diagnose` / `hek_repair_apply` and `hek_project_check` instead of reinstalling or hand-copying kit files. Mentioning the equivalent `hek repair` command is optional for humans only; Agents must use MCP.
