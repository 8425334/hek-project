# HEK v2 — Project Workspace

HEK v2 refactor base project. Product CLI command: **`hek`** (Python Core CLI, non-initialization commands only).

Design authority: [docs/refactor-baseline.zh.md](docs/refactor-baseline.zh.md) (v14, covers P0/P1 decisions and prototype interaction results).

## Repository layout

```text
hek-project/
├─ hek-core/                 # HEK Core (independent Python package; distribution hek-core; script hek)
│  ├─ pyproject.toml
│  ├─ src/hek_core/          # contracts/kernel/engine/adapters/api/cli
│  ├─ assets/                # core docs, templates, gates catalog/preset, migrations, guides, engineering Skill
│  └─ tests/                 # unittest suites (core)
├─ hek-desktop/              # HEK Desktop (independent Python package; distribution hek-desktop; script hek-desktop)
│  ├─ pyproject.toml
│  ├─ src/hek_desktop/       # app, navigation, windows, pages, services, ui, theme, components
│  ├─ tests/                 # Desktop offscreen GUI tests (PySide6)
│  └─ packaging/             # runtime / windows / macos installer & signing guides
├─ scripts/                  # workspace scripts (bump_version.py)
├─ runtime/                  # Python/runtime build notes
├─ docs/                     # refactor baseline + desktop UI conventions
├─ ci/                       # CI documentation
├─ openspec/                 # OpenSpec specs / changes
└─ .github/workflows/        # CI workflow
```

## What is implemented in this base scaffold

- **Kernel foundations**: path containment/symlink safety, git facts, SemVer & content fingerprint, diagnostic model, Plan/Action/plan_id/operation lock, cross-platform process helpers.
- **Contracts**: 16 versioned JSON Schemas under `hek-core/src/hek_core/contracts/schemas/` (identity v1/v2, governance v1/v2/workspace.v2, gates-config.v1, gate-manifest.v1, gates-effective.v1, gate-report.v1, workspace-binding.v1, workspace-brief.v1, init-preset.v1, plan.v1, receipt.v1, diagnostic.v1, api-envelope.v1) with a dependency-free validator, legacy readers and unified diagnostics catalog.
- **OpenSpec adapter**: preserves OpenSpec's Node CLI, probes Node ≥ 20.19 / OpenSpec 1.12, controls env (UTF-8, telemetry off, isolated HOME) and timeouts. HEK exposes no `node`/`npm`/`npx` commands.
- **Agent registry**: one data table for Claude Code / Codex / OpenCode / Cursor / Gemini / WorkBuddy / Trae Work, including structured runtime driver metadata (Claude SDK / ACP).
- **Gate catalog**: common (7) + frontend (vue/react) + backend (java/python) gate packages (75 gates) with `standard` preset defaults, manifest validation, high-risk config metadata and `gate-report.v1`; filterable via API/CLI/MCP.
- **Core API / MCP**: JSON-RPC 2.0 over stdio covering environment, project inspect/check, onboarding/upgrade/repair/uninstall, gates, lifecycle requirements, git, workspace federation, events and desktop requests; plus a zero-dependency MCP server (`hek mcp`, tools/resources documented below).
- **Kit storage**: official kit assets (templates, gate catalog, migrations) stay in the Core install path (`kit_storage: core` in `.hek/state/kit-identity.json`); projects only keep project facts, context, `.hek/VERSION`, install state and the manifest/fingerprint instead of copying `.hek/kit/**`. Legacy project-local `.hek/kit/**` installs (`kit_storage: project`) remain supported by check / repair / uninstall.
- **CLI**: `hek --version`, `environment`, `check`, `doctor`, `repair diagnose|apply`, `uninstall plan|apply`, `project inspect|check|list`, `detect`, `gates catalog|status|plan|apply|run|explain|detect`, `workspace ...`, `git status|diff|commit`, `preset validate|export|prefill`, `backup list|restore`, `support`, `mcp` and `api --stdio`. Initialization (`hek init`) is intentionally absent (GUI-only).
- **Desktop GUI V2 (PySide6/Qt, Material Design 3)**: `hek-desktop` is a simplified V2 shell, intentionally incompatible with V1. It keeps the Material 3 theme (colour roles, MiSans + Material Icons fonts, filled/tonal/outlined/text buttons, outlined cards, linear progress) and rebuilds the UI from plain Qt widgets. The home page is a project selector: it chooses a local project directory (native folder picker) or reopens a recent project from the local V2 JSON store (`~/.hek-desktop/v2/workspaces.json`); selecting a directory registers/reuses its workspace record and navigates to the `WorkspaceChatPage` workbench with a top-right back button returning to the home page — no environment installation is required first. The workbench layout is: left **conversation history** (persisted per workspace, switchable and extensible with new conversations, with last-message previews), center **Agent chat** with the chat composer at bottom-center, a toggleable right-side **Markdown document reader** (project `.md`/`.markdown` files rendered with the open-source `markdown` package, relative links navigate inside the reader), and top-right **Markdown documents** / **Settings** actions. The composer permission-mode selector (`approve-all` / `approve-reads` / `deny-all`) remains editable while a turn is running and applies the new scope to subsequent tool requests without restarting the agent. Pending tool-permission requests are answered from a prompt inside the composer input area, and permission requests in the conversation feed collapse like tool-call groups once resolved (expandable on demand). Deleting a recent project removes the record by default, with an opt-in (unchecked by default) checkbox to also delete the working directory. Environment status stays visible in compact, label-free tag rows at the bottom corners as non-blocking indicators: runtime environment tags at the bottom-left (Python, Node.js, OpenSpec, HEK Core; missing tools remain clickable install tags via winget / brew / npm, then re-detect) and agent environment tags at the bottom-right for installed agent CLIs (Claude Code, Codex, OpenCode, Cursor, Gemini CLI). Opening a workspace runs automatic **HEK preflight** for every project in the scope (migration with automatic confirmations, onboarding with inferred defaults, kit upgrade, repairable drift repair, active-agent configuration normalization) and applies any required update before enabling the chat; failures keep the chat disabled with a retryable error. Manual HEK maintenance/configuration dialogs (`ProjectHubDialog`) were removed. A settings gear icon on the home title bar and the workspace Settings button open `SettingsDialog` for app preferences. For an uninitialized single-repository workspace project, the project page offers a three-step HEK onboarding wizard (Configure → Review → Integrate) backed by the HEK Core onboarding engine (detect / plan / apply / check): the first step shows detected stacks and prerequisites together with the agent/tier/unit ID controls, the second previews the bound plan before confirming, and the third runs the integration and switches to the Done view with post-install checks and retained agent logs once verification passes. The Integrate step embeds the read-only `OutputLogPanel` component (`hek-desktop/src/hek_desktop/components/output_log.py`, built on a read-only `QPlainTextEdit`) to show structured agent event text with an expand/restore header control; completed logs stay visible on the Done view. After the plan is applied, the selected agent runs through a structured driver with a guided handoff prompt (project/workspace/unit context, fill-placeholder rules and HEK MCP tool usage) while the spinner and live output panel are shown together in the wizard—no popup window is opened. Structured drivers (`claude-agent-sdk` for Claude Code, embedded `acpx` runtime for Gemini CLI/OpenCode; requires `npm install -g acpx`) stream typed events and route tool permission requests into the session-bound `agent.permission` Desktop queue, shown as native Desktop choice dialogs; the output viewer is display-only and never runs a process or accepts terminal input. The wizard binds integration progress to the agent onboarding state machine (`.hek/state/agent-onboarding.json`, delivered through the project event stream): intermediate states are shown in the status line, `ready` triggers HEK `check` verification, and a clean check waits for the structured turn completion signal before advancing to Done. Only the agent-reported `ready` state plus a clean check counts as final completion — terminal screen text and process exit never complete onboarding by themselves, and a turn ending without `ready` fails (with the check reasons, or an explicit exited-before-ready reason when checks are clean) and offers Retry. A `ready` record that predates the current agent session is ignored, and after `ready` + clean check the wizard still waits in a finishing phase until the driver turn reports completion. `failed`/`blocked` trigger rollback with the agent-reported reason and Retry. If integration fails (agent/check failure) or the wizard window is closed while integrating, the applied changes (including the apply receipt and empty directories created by apply) are rolled back automatically to the pre-onboarding backup; failures show the concrete reasons and offer Retry, which re-plans, re-applies and relaunches the agent with the failure reasons in the prompt. Only a clean check advances the wizard to Done, where the retained agent output logs remain visible (read-only, selectable and copyable) alongside the check results. Legacy terminal viewer components and their PTY dependencies were removed after the ACP/structured-runtime migration. Connected projects also expose an Uninstall HEK flow backed by Core (preview removals/preserved files, keep-project-facts option, explicit confirmation, receipt-driven apply) and refresh the project state afterwards. Gate management is available in two GUI entries (Desktop GUI only; MCP keeps read/run tools only): Settings → **General Gates** edits the global default layer for built-in gates (`<global HEK dir>/gates-config/gates.yaml` — preset, auto_detect, enabled/disabled, tier, hard_gate, typed parameters, diffs, apply and high-risk metadata), and the Project Operations hub → **Gates** manages project custom gates (full create/edit/delete/enable CRUD), project-level overrides, effective gate overview, plan/preview/apply, and full gate runs (stage/tier/change, live progress, cancel, per-gate diagnostics/remedies, recent summary/evidence reports). English is the default UI language; Settings → Global Settings → Language switches between English and 简体中文 live (persisted in `QSettings`). Settings → Global Settings → Agent working language chooses the language agents use when interacting (Follow interface language by default, or an explicit English / 简体中文 choice) and is injected into the onboarding and upgrade/reinstall agent prompts. Settings → Global Settings → Theme switches between Light (default) and Dark Material 3 colour schemes live (dynamic QSS + palette, persisted in `QSettings`). Launches always open the project selector (the last project is never auto-entered), with single-instance lock, cancellable in-flight requests, and window geometry persistence.

## Agent onboarding guide and state machine

Core materializes the agent onboarding guide at `~/.hek-desktop/guides/agent-onboarding.md` (global HEK directory, override with `HEK_GLOBAL_DIR`) on Desktop startup, `onboarding.handoff` and every agent onboarding state call. The guide is referenced by the handoff prompt and MCP resource `hek://guide/onboarding`; it tells agents to communicate with HEK **only through the HEK MCP server** (`hek mcp`), keep `identity.yaml` at `schema_version: 2`, fill placeholders with verified repository facts, call `hek_project_check`, and record progress through `hek_onboarding_state_begin` / `hek_onboarding_state_set` instead of editing state files manually or using the `hek` CLI.

The agent onboarding state file lives at `.hek/state/agent-onboarding.json` and is driven only through the HEK MCP tools `hek_onboarding_state_begin` / `hek_onboarding_state_set` / `hek_onboarding_state_show` (the legacy `hek onboarding-state` CLI subcommand was removed as part of the MCP-only breaking refactor; Core JSON-RPC `onboarding.state.*` remains as the internal API):

- States: `pending → inspecting → configuring → verifying → ready`, with `blocked` and `failed` branches for user-action/error reporting that can transition back to `inspecting`/`configuring`/`verifying`; `ready` can be re-verified via `verifying`.
- Transitions are enforced by Core with an append-only history; `hek_onboarding_state_set` with `state: ready` re-runs the project check and refuses to write `ready` unless it passes. `hek_project_check` validates the state file and its transition history (reporting an `agent-onboarding` check item) and the GUI/Desktop service reads the same state.
- While integrating, the Desktop wizard reacts to `onboarding.state` events from the project event stream (after one initial state read): intermediate states are shown in the status line, `ready` immediately triggers verification and advances to Done, and `blocked`/`failed` trigger rollback with the agent-reported reason and Retry. Rollback and uninstall remove the agent onboarding state record so stale state is never recognized.

### Multi-repo workspace onboarding

Multi-repo workspaces use the same onboarding wizard as single-repo projects, with one operation for the whole workspace:

- The project operations hub exposes **Initialize HEK** for uninitialized projects; the onboarding wizard covers every repository in the workspace scope and preselects the workspace primary repository as the primary repository.
- The wizard discovers all projects in the workspace and runs one three-step Configure → Review → Integrate flow (detection and configuration share the first step; integration and Done share the third). When a member repository is in a state that requires manual action (`legacy`/`relayout`/`downgrade`/`invalid`), the wizard lists the offending repositories and their localized states (for example legacy format) instead of a generic blocked state.
- Configure lets the user select the **primary repository**; every repository is planned with the shared `workspace_id`, its own derived `unit_id`, and `primary: true` only for the selected primary repository. Review shows combined actions prefixed by repository name.
- Applying is sequential across repositories; a failure rolls back repositories already applied. Closing during integration rolls back every applied repository.
- Exactly **one agent session** is launched, rooted at the primary repository. The workspace onboarding state machine is bound to the primary repository's `.hek/state/agent-onboarding.json`; the prompt lists every repository and instructs the agent to use HEK MCP tools with each repository's `path` while recording state-machine progress against the primary repository.
- Verification (`hek_project_check` recheck/complete) aggregates checks across every repository; Done lists the combined checks tagged per repository.

### Multi-repo requirements

A multi-repo requirement is one coordinator change in the workspace primary repository plus one linked implementation change in each participating member repository, connected through `governance.json` v2 workspace blocks (`role`, `derived_from`, `related_changes`, coordinator `skip_specs: true`) and a synced Core workspace binding.

- **Create**: Core `lifecycle.requirement.create` takes optional `member_paths`; empty creates a single-project requirement, while non-empty creates the coordinator change in the workspace primary repository plus implementation changes (`<requirement>-<unit>`) in the selected member repositories, writes both `governance.json` files, syncs the workspace binding, and rolls back created changes if any step fails.
- **View**: Core `lifecycle.requirement.overview` aggregates coordinator + member status, task totals, per-project next phase, governance and phase checks for the whole workspace. The Desktop GUI no longer hosts requirement pages; agents coordinate through the workspace Agent chat.
- **Add member**: `WorkspaceSettingsDialog` exposes an **Add member** entry (`workspace_settings.members_add`). It runs Core `add_member_plan` → preview/confirm → `apply_member_plan` against an existing initialized Git repository; uninitialized projects are routed to the HEK onboarding wizard prefilled with the workspace ID/unit ID and `primary: false` (existing workspace primary is preserved), then the scope reloads and the workspace binding syncs the new member. Root-repository workspaces hide the entry.
- **Unified operations**: Validate, Run review gates and Archive run across every active change in the requirement and aggregate per-project results (`<unit>: ...`); phase results are shown read-only. Archive archives active member implementation changes first and then the primary coordinator change; a member failure stops before the coordinator.
- **API/MCP**: Core API exposes `lifecycle.requirement.overview/create/validate/check-phase/run-gates/archive` (`create` is Desktop-channel gated; `archive` requires `confirm=true`); the trimmed MCP surface exposes `hek_requirement_overview`, `hek_requirement_propose` and `hek_requirement_check_phase`.

### Engineering Skill (V2)

The `engineering` governance Skill is shipped as Core assets under `hek-core/assets/engineering/` (`SKILL.md`, `manifest.yaml`, `profiles/`, `references/`) and hosted exclusively by HEK Core through the HEK MCP server: MCP resource `hek://skill/engineering` (entry `SKILL.md`, sub-files `hek://skill/engineering/<relative path>`) and the `hek_skill_read` MCP tool (default `SKILL.md`, optional `path`). Nothing is written into project Skill roots (`.claude/skills/engineering`, `.agents/skills/engineering`, ...) or the global HEK directory (`~/.hek-desktop/skills/engineering/`); any legacy project copy is removed by onboarding/upgrade/reinstall/repair/migration plans and `ensure_guide()` cleans the retired global copy. `hek check` reports `skills` (Core asset integrity), `platform-skills` (only the 7 native `openspec-*` Skills and Claude `/opsx` commands registered into the selected Agent's project-level Skill root), `skill-copies` (legacy engineering Skill dirs; blocked `onboarding.legacy-skill-copy`), `openspec` schema and `legacy-references` checks; upgrade/reinstall plans sync OpenSpec platform Skills, provision `openspec/schemas/harness-engineering/` from bundled Core assets (`hek-core/assets/openspec/`) and migrate stale references transactionally. `hek environment` (and `hek doctor`) reports `hek.legacy_shadow` when PATH resolves to legacy `hek 1.0.0` and exposes the v2 CLI path. The handoff prompt, onboarding guide, Desktop prompt rules, and generated root entry docs point agents to `hek_skill_read` / `hek://skill/engineering` before non-trivial code changes (the handoff response exposes `engineering_skill_resource` instead of the removed `engineering_skill` path field). The V2-adapted Skill routes backend/frontend/fullstack work through OpenSpec's native lifecycle plus HEK MCP checks/gates (`hek_project_check`, `hek_gates_run`, `hek_workspace_guard`), uses `hek_onboarding_state_*` for onboarding, and uses `hek_repair_diagnose`/`hek_repair_apply` for self-repair instead of the legacy kit scripts.

## HEK upgrade and reinstall

HEK lifecycle operations are no longer exposed as manual UI actions: opening a workspace automatically runs `PreflightService` (`hek-desktop/src/hek_desktop/services/preflight_service.py`) through the Desktop `UpgradeService` / `OnboardingService` / `MigrationService` adapters and Core plan/apply engines before the chat becomes usable.

- Upgrade refreshes HEK-managed state (`.hek/VERSION`, `.hek/state/kit-identity.json`, `.hek/state/onboarding.json`), OpenSpec platform Skills (`openspec-*`), `openspec/schemas/harness-engineering/`, managed root entry docs (those carrying the HEK marker), and missing canonical files, removes legacy engineering Skill copies, and migrates stale HEK v1 path references in root entry/context/policy files while preserving other project facts; it refuses to run when already current (`upgrade.not-required`) or not installed (`upgrade.not-installed`).
- Reinstall restores missing/corrupted HEK-owned files, OpenSpec platform Skills, OpenSpec schema and stale v1 references to the current version, removes legacy engineering Skill copies, and preserves unrelated project facts; it is available for current or older installed projects.
- Both plans go through the standard transactional Plan → Confirm → Apply → Receipt path with backup/rollback and never copy `.hek/kit/**`. Core ships deterministic per-Core-version snapshots (`hek-core/src/hek_core/version_snapshots/<version>.json`, generated by `scripts/bump_version.py --core`) and records the installed snapshot in `.hek/state/version-snapshot.json`. Upgrade/reinstall plans diff the old project manifest against the target snapshot, write `.hek/state/upgrade-snapshot.json` (added/modified/removed kit assets and contracts plus release migrations), and push its summary and file path to the Agent through the handoff prompt and `version_snapshot` response field so migration can precisely identify what changed. After apply, Core moves a `ready` onboarding state back to `verifying` and returns an upgrade/reinstall agent handoff prompt; the dialog automatically launches the project's configured agent through the same structured driver/event monitoring/permission dialog pipeline as onboarding (with `hek check` verification, failure-reasons/Retry, `ready`-state binding plus the finishing-phase wait for turn completion, and stale pre-session `ready` records ignored), finishing on the result page after verification succeeds with the retained raw agent output still visible. Core reasons (`HEK installation state refresh`, `HEK managed root entry refresh`) and diagnostics are localized in the Desktop UI.

## Project maintenance (Desktop diagnostics & backups)

Automatic preflight runs repair diagnosis/apply through `PreflightService` (the legacy `MaintenanceDialog` component under `components/maintenance/` is no longer exposed in the UI):

- **Diagnostics**: read-only Core `repair.diagnose` findings rendered as `DiagnosticCard`s (severity, code/area, localized message, remedy text with a copy-to-clipboard icon button; informational findings have no copy button). Empty state when there are no findings.
- **Backups**: Core pre-apply backups for the project (`kernel.backup.list_backups`) shown as `BackupRow`s (id, operation, created time, target count) with a **Restore** action. Restoring opens `RestoreConfirmDialog` with the restore diff (`Restore  <target>` for entries that existed, `Remove  <target>` for entries that did not) plus an overwrite warning and explicit confirmation; it calls Core `restore_backup`, reports per-target failures in the dialog, and on success reloads diagnostics/backups and the project page.
- **Long tasks / cancel**: loading diagnostics, refreshing and restoring run through `async_task.submit` with monotonic sequence tokens; the dialog shows an indeterminate progress bar, a status label and a **Cancel** button. Cancelling bumps the sequence so the in-flight result is discarded and the dialog reports `Cancelled` and remains usable.

## Git commit panel (Desktop)

The `GitCommitDialog` component and `GitCommitController` (`pages/git_commit_controller.py`, `services/git_service.py` wrapping Core `engine.gitops`) remain available internally, but the manual `ProjectHubDialog` entry was removed:

- Status: branch, git author (`user.name`/`user.email`; a warning is shown and commit stays disabled when missing), and changed files with checkboxes (`path [code]`); clean repositories show a "Working tree clean" empty state.
- Diff: selecting a file requests Core `git_diff` for that file (staged flag included) and shows the unified diff; diffs are not fetched until a file is selected.
- Commit: requires at least one checked file and a non-empty message; commits only the checked files in that repository via Core `git_commit` (hooks run normally, `hooks_ran: true`, `pushed: false`, never `--no-verify`, never push). Hook failures are surfaced with `Git hook failed: ...` and the file list stays in place. After success the dialog reloads status (remaining uncommitted files refresh) and shows `Committed <sha>`.
- Each repository has its own dialog/status/commit call: committing one repository never touches another,.
- Long-running loads/commits show indeterminate progress and a Cancel button; cancel bumps sequence tokens so in-flight results are discarded.

## Workspace board (Desktop)

The `WorkspaceBoardDialog` component and `WorkspaceBoardController` (`pages/board_controller.py`, `services/board_service.py` wrapping Core `federation.board` + `federation.session.build_session`) remain available internally, but the manual `ProjectHubDialog` entry was removed:

- **Overall plan**: workspace name, health (`ok` / `degraded` / `blocked`), generated time and cached/fresh marker; coordinator change summary (change id, task progress, latest review gates summary), total active changes and pagination (Previous / Next, 50 changes per page).
- **Members**: one `BoardUnitCard` per binding unit with primary marker, status (`ok`, `version-behind`, `not-onboarded`, `path-missing`, `remote`), HEK kit version, git branch/pending count (commit status), gate configuration summary, brief stale/missing state and the paginated change list (`change_id · role · tasks · gates`).
- **Contracts**: contract list (`contract: provider → consumers`) and contract edges (`provider → consumer (contract)`), plus board diagnostics (binding/coordination/contract) at the top.
- **Agent session entry**: launchability, primary repository path, writable members and session env keys; **Copy session config** copies `KEY=VALUE` env lines plus the Core session prompt to the clipboard (disabled when the session is blocked).
- **Long tasks / cancel**: loads, page switches and forced refresh run through `async_task.submit` with sequence tokens; the dialog shows indeterminate progress and a Cancel button that discards stale results. `Refresh` requests `force_refresh=true` for the current page; the board remains a read-only projection (no second authority).

## 1.x → 2.x migration (Desktop)

Legacy 1.x projects are migrated automatically by workspace preflight (`PreflightService` → `MigrationService`, Core `detect_legacy` / `plan_migration` / `apply_migration`), which supplies the automatic confirmations for migration manual items; the legacy `MigrationDialog` component is no longer exposed in the UI:

- Preflight (`migration.preflight`) with diagnostics; blocked preflights disable planning and can be retried with the refresh action.
- Planning (`migration.plan`): the first plan returns `confirmation-required` with manual items shown as checkboxes; **Confirm & Plan** is enabled only after every item is checked and returns a bound `plan_id` preview (from → to version, action list).
- Apply (`migration.apply`): backup → apply → post-check; post-check failure rolls back automatically and is reported. Success shows the backup id and post-check results; **Rollback** restores the pre-migration backup.
- Long operations show indeterminate progress with a Cancel action that discards stale results.
- Full step-by-step guide, conversion rules, failure matrix and the exercised 1.x fixture drill are in [docs/migration-manual.zh.md](docs/migration-manual.zh.md).

## Release packaging and supply chain

`python scripts/build_release.py` builds release artifacts offline (stdlib-only, no downloads):

- `dist/hek_core-<version>-py3-none-any.whl`: Core package with `hek_core/assets` + `hek_core/contracts` bundled (package-local asset resolution added to `config.assets_root()` so wheel/PyInstaller installs work without the source tree).
- `dist/hek_desktop-<version>-py3-none-any.whl`: Desktop package (fonts/icons included).
- `--single-file` additionally builds a PyInstaller one-file `hek` CLI (`dist/single/hek(.exe)`), verified by running `--version --json` and `gates catalog --json` from a temp directory.
- After building, the script extracts the Core wheel into a clean directory and validates both envelopes against `api-envelope.v1` (core/kit version, API schema version, `jsonrpc-2.0` protocol, `source_fingerprint`, and the 76-gate catalog) before writing the manifest.
- `dist/release-manifest.json` records core/desktop/kit versions, API schema version, protocol, `source_fingerprint`, artifact paths/sizes/SHA-256, and verification results; `dist/SHA256SUMS` covers every artifact + the manifest.
- `hek --version --json` and `hek environment --json` are the runtime queries for version / protocol / fingerprint; the manifest carries the same `source_fingerprint` for installed packages.

Container and Desktop installers:

- CLI container recipe: `hek-core/packaging/cli/Dockerfile` (verifies the wheel against `SHA256SUMS`, installs `hek_core` wheel, runs `hek --version --json`; Node/OpenSpec stay external prerequisites).
- Desktop runtime/PyInstaller bundle, Windows installer + `signtool` signing, macOS `.app`/`.dmg` + `codesign`/`notarytool` notarization steps and the managed-source/fingerprint checks are documented in `hek-desktop/packaging/runtime/README.md`, `hek-desktop/packaging/windows/README.md`, `hek-desktop/packaging/macos/README.md` and `runtime/README.md`.
- CI job `packaging` (`.github/workflows/ci.yml`) runs `scripts/build_release.py --single-file`, verifies `SHA256SUMS`, and uploads the artifacts.

## Agent communication over MCP (`hek mcp`)

HEK Core ships a zero-dependency MCP (Model Context Protocol) server over stdio: `hek mcp` speaks newline-delimited JSON-RPC 2.0 (`initialize` with protocol versions `2025-06-18` / `2025-03-26` / `2024-11-05`, `ping`, `tools/list`, `tools/call`, `resources/list`, `resources/read`). Configure it in any MCP-capable coding agent, for example a project `.mcp.json`:

```json
{ "mcpServers": { "hek": { "command": "hek", "args": ["mcp"] } } }
```

- Tools return the same `api-envelope.v1` payload as CLI/API (`status`/`data`/`errors`/`error_code`/`exit_code`).
- Trimmed MCP surface (16 tools): `hek_skill_read`, `hek_project_check`, `hek_onboarding_state_show/begin/set` (`ready` re-runs Core `hek check` and is rejected on failure), `hek_repair_diagnose/apply`, `hek_gates_run`, `hek_workspace_guard`, `hek_workflow_profile`, `hek_requirement_overview/propose/check_phase`, `hek_agent_status`, `hek_desktop_request_install/status`; resources `hek://guide/onboarding` and `hek://skill/engineering`. Agent permissions, user questions and final answers use the active agent protocol (ACP elicitation/permission/session or Claude `AskUserQuestion`/`can_use_tool`), not MCP. Upgrade/reinstall, gates config/read, lifecycle reads, receipts/operations/git reads and Desktop request list/cancel remain available through the Core API/CLI rather than MCP. The Desktop GUI no longer hosts requirement pages: in a Desktop-launched session the agent confirms the summary and workflow profile with the user in chat, then `hek_requirement_propose` (`confirm: true`) validates and creates the requirement directly.
- Agent management normalization: the MCP server acts as a lazy orchestrator that detects normalized drift for the five stable agents (`claude`, `codex`, `opencode`, `cursor`, `gemini`) during `initialize` and throttled/forced `tools/call` hooks, then creates project-level `agent.normalize` requests in the Desktop request queue (fingerprint-deduplicated, superseding old pending requests, suppressing same-fingerprint terminal requests only within the same HEK version context so a later HEK/Core/Desktop/project version update still prompts, fail-open, never writing project files). `hek_agent_status` is the read-only status tool; no MCP normalization write/apply tool exists.
- Boundaries are preserved: HEK initialization/plan/apply (`onboarding.plan`/`onboarding.apply`) stay Desktop GUI only and are not exposed as MCP tools; the Core JSON-RPC API gains `onboarding.state.show/begin/set`, `upgrade.plan` and `upgrade.apply` (confirm-gated) for parity with the MCP tool layer.
- Breaking change (MCP-only agent interface): onboarding/upgrade/reinstall/repair now install and refresh the HEK MCP server entry in the selected agent's project configuration (`claude`: `.mcp.json`, `cursor`: `.cursor/mcp.json`, `gemini`: `.gemini/settings.json`, `opencode`: `opencode.json`, `codex`: managed `[mcp_servers.hek]` block in `.codex/config.toml`), `hek_project_check` reports an `agent-mcp` check item, and `hek onboarding-state` CLI is removed; agent-facing prompts/guides/Skills only reference MCP tools and resources.

## Requirement lifecycle management (Core API + MCP)

HEK Core exposes one unified requirement lifecycle service (`hek-core/src/hek_core/engine/lifecycle/service.py`) used by the JSON-RPC API, CLI and HEK MCP tools. A requirement is either a single-project change or a multi-repo requirement (coordinator change in the workspace primary repository plus linked implementation changes in member repositories); both use the same structure and operations:

- Overview (`lifecycle.requirement.overview` / `hek_requirement_overview`): requirements involving the project (multi-repo requirements plus single-project changes) with project participation, `tasks.md` progress, governance.json v2 validation, phase checks (`EXPLORE..ARCHIVE`) and the next incomplete phase.
- Draft / Create from chat (`lifecycle.requirement.draft` / `hek_requirement_propose`): validates a structured `requirement-draft.v1` draft (change id, description, optional goal, summary, user-selected workflow profile, workspace/member paths) and, in an active Desktop-launched session with explicit user confirmation (`confirm: true`), creates the requirement directly through the same transactional creation path as `lifecycle.requirement.create` (profile pin, coordinator/member changes, governance.json, workspace binding, rollback on failure). Manual CLI sessions return `desktop.channel-unavailable`; no `requirement.draft` Desktop request is queued.
- Create (`lifecycle.requirement.create`, Desktop channel guard): `member_paths` is optional — empty creates a single-project change; non-empty creates the coordinator change in the workspace primary repository, implementation changes (`<requirement>-<unit>`) in the member repositories, writes both `governance.json` files (with an optional workflow profile pin), syncs the Core workspace binding and rolls back created changes on failure. The API call requires the Desktop channel; agents create from chat through `hek_requirement_propose`.
- Validate (`lifecycle.requirement.validate`): runs OpenSpec strict validation across active changes and aggregates per-project errors (Core API/CLI).
- Phase check (`lifecycle.requirement.check_phase` / `hek_requirement_check_phase`): runs one HEK phase check across all active changes; diagnostics are prefixed with the unit id.
- Gates (`lifecycle.requirement.run_gates` / `hek_gates_run`): runs review/sync gates across active changes and writes `gate-report v1` evidence; MCP exposes `hek_gates_run` for per-project runs.
- Archive (`lifecycle.requirement.archive`): requires `confirm=true`, archives active member changes first and then the primary coordinator change for multi-repo requirements (single-project requirements archive via the same path); exposed through Core API/CLI.

The Desktop GUI no longer hosts requirement pages or requirement dialogs; requirements are created from the workspace Agent chat after user confirmation of the summary and workflow profile (`hek_requirement_propose` with `confirm: true`), and requirement lifecycle APIs (`lifecycle.requirement.*`) remain available through Core CLI/API/MCP.

## Desktop confirmation queue (MCP → GUI authorization)

GUI-only operations can no longer be executed directly by agents, but agents can request them and have the user confirm in HEK Desktop:

- Core `engine/desktop_requests.py` owns a durable per-project request queue under `<global HEK dir>/requests/<project-key>/` (never writes into uninitialized projects). Core operations: `onboarding.install`, session-bound `user.prompt`, session-bound `agent.permission` (structured tool permission requests from structured agent drivers), session-bound `requirement.draft`, and project-level `agent.normalize` (generated by the MCP orchestrator with bounded agents/fingerprint/findings summary, no file contents); params are strictly validated/sanitized (agent, tier, unit/workspace ids, project facts size limit; bounded draft fields). Statuses: `pending → approved | rejected | failed | cancelled` (`user.prompt`/`agent.permission` use `answered/cancelled/expired/failed`); ending a Desktop session cancels its pending prompts, permissions and drafts, and a session may have only one pending prompt/permission/draft. `requirement.draft` now exists only for legacy queued records; Desktop automatically cancels leftover pending `requirement.draft` requests when a workspace scope is opened. The Desktop UI handles `onboarding.install`, `agent.normalize`, session-bound `user.prompt` and `agent.permission`.
- MCP tools: `hek_desktop_request_install` and `hek_desktop_request_status`. Creating a request executes nothing; the tool returns a `request_id` and the agent polls `hek_desktop_request_status` for the result. Request listing/cancellation remains available through the Core desktop-request APIs.
- Structured driver turns return their final answer as a typed `TurnResult` (ACP prompt result/session updates or Claude `ResultMessage`); HEK Desktop renders it in the Agent collaboration conversation list and marks the turn complete. The former MCP `hek_ask_user`/`hek_agent_reply` communication tools were removed: ACP emits native elicitation/permission requests and Claude handles built-in `AskUserQuestion` plus `can_use_tool`.
- MCP-originated `onboarding.install` requests are confirmed in the request dialog and then open the prefilled OnboardingWizard (agent/tier/workspace context) — no headless apply path; completing the wizard records the request as `approved`, cancelling rejects it.
- Desktop `pages/request_flow.py` (owned by `ProjectHubController`) checks pending requests for the active project scope and opens `components/desktop_requests/dialog.py`: it shows the request summary, executes on Confirm, rejects on Decline/close, shows execution errors inline and refreshes the page on completion. English and 简体中文 supported.
- `agent.normalize` requests show grouped drift findings (agent/category/status/target, never raw file contents); Confirm calls Core `agent.normalize.plan` with the request fingerprint as `expected_fingerprint` and `agent.normalize.apply(confirm=true)` (transactional backup/rollback/receipt), records `approved` with the plan/receipt summary, or marks `failed` with diagnostics when drift changed (`agent.drift-changed`) or apply failed (`agent.normalize-failed`).

## Agent management normalization

HEK normalizes agent-managed project assets for the five stable platforms (`claude`, `codex`, `opencode`, `cursor`, `gemini`; `workbuddy` and `trae-work` stay resolvable but unmanaged) through one Core pipeline (`hek-core/src/hek_core/engine/agent_management/`):

- `adapters/agents/registry.py` is the single descriptor source (root entry template, Skill/command roots, MCP adapter/path, hooks capability, launch recipe, probe command). Desktop agent services, onboarding selection, environment probing and launch derive from it instead of duplicate literal tables.
- Unified drift model: findings cover managed root entries (shared `AGENTS.md` deduped, unmarked user entries preserved), OpenSpec platform Skills/Claude commands, bundled OpenSpec schemas, HEK MCP configuration, governance hooks by honest capability matrix (only Claude has native hooks; others report `unsupported` without fabricated config), legacy `engineering` Skill copies and invalid configuration (manual findings, no destructive writes). Onboarding, upgrade/reinstall, repair and migration plans all consume this pipeline.
- Core API: `agent.status` (read-only), `agent.normalize.plan` and `agent.normalize.apply` (Desktop channel only; snapshot-bound `plan_id`, `confirm: true`, operation lock/backup/rollback/receipt, emits `agent.normalized`), plus `agent.select.plan` and `agent.select.apply` (Desktop channel only; atomically updates the selected agent in `.hek/project/agent-policy.yaml` and `.hek/state/onboarding.json`/`kit-identity.json` and normalizes that agent's managed assets including its HEK MCP configuration, emits `agent.selected`). `agent.drift-changed`, `agent.normalize-failed`, `agent.select-failed`, `agent.unsupported` diagnostics. No persisted contract was added; `agent.normalize` requests reuse request schema v1.

## Real-time event stream (Desktop)

Core keeps a durable append-only per-project event log at `<global HEK dir>/events/<project-key>.jsonl` (`hek-core/src/hek_core/engine/events.py`, byte-offset reads, partial-line safe, 1 MB trim) and emits events from domain operations:

- `onboarding.state` — agent onboarding state machine `begin` / `set` transitions (state, previous, message, allowed_next, actor).
- `desktop_request` — MCP-originated Desktop confirmation requests created / decided / cancelled.
- `lifecycle.updated` — requirement change created, review/sync gates run, archived.
- `project.updated` — onboarding/upgrade/reinstall apply and uninstall completed.
- `desktop_request` / `agent.normalized` / `onboarding.state` / `project.updated` — structured Desktop/agent lifecycle events (final answers come from driver `TurnResult`).
- `agent.normalized` — agent normalization plan applied (plan_id, receipt_id, agents, fingerprint).
- `agent.selected` — agent selection transaction applied (plan_id, receipt_id, agent, mcp_path).

Desktop `ui/project_events.py` (`ProjectEventWatcher`) watches the event log with `QFileSystemWatcher` plus a 60 ms debounce and an offset cursor, replacing periodic polling:

- Onboarding wizard and upgrade/reinstall dialog no longer poll `.hek/state/agent-onboarding.json` every 350 ms; they do one initial state read on agent start and then react immediately to `onboarding.state` events.
- `PendingRequestFlow` no longer polls the confirmation queue; it does one initial pending lookup and then reacts to `desktop_request` events (and closes the dialog if the request is decided elsewhere).
- `ProjectHubController` refreshes on `project.updated` / `onboarding.applied` events; requirement lifecycle remains a Core/CLI/MCP capability (the Desktop GUI no longer hosts requirement pages).
- The home page and the workspace chat dialog each own one `ProjectEventHub` (`ui/project_events.py`): the workspace controller watches every project root in the scope and controllers (`PendingRequestFlow`) subscribe to the hub instead of opening their own watchers.

### Automatic workspace binding sync (Desktop)

Desktop `services/workspace_binding_service.py` keeps Core's per-user workspace bindings (`~/.hek-desktop/workspaces/<workspace_id>.json`, `workspace-binding.v1`) in sync with Desktop's workspace store and on-disk projects by reading `.hek/project/identity.yaml` memberships (exactly one primary per workspace) and calling Core `sync_workspace_binding`. Sync is best-effort and automatic:

- via `WorkspaceScopeService.load` whenever `ProjectHubController` loads (covers project selection, onboarding completion and re-entering after external MCP changes);
- after onboarding completes (the page reloads and syncs) and after uninstall completes (the page reloads and syncs);
- workspace deletion removes the Core binding (`remove_binding`).

## Workspace settings (Desktop)

The manual `ProjectHubDialog` entry for `WorkspaceSettingsDialog` (`components/workspace_settings/`) was removed; `SettingsDialog`'s **Workspace Settings** section remains a read-only guide (remove-recent-project stays on the home project list). Sections:

- **Basic info**: edit the workspace name and owner (validated, atomic write to `~/.hek-desktop/v2/workspaces.json`, now `schema_version: 3` with optional `agent_language`; v2 files remain readable); workspace ID and created time are read-only; the path can be copied/opened. The Core workspace-binding sync status (`ok` / skipped reasons / error) is shown together with a **Resync** action instead of being silently ignored. Renaming also updates an existing Core binding name via `binding.update_binding_name`.
- **Member repositories**: lists each member project with its `unit_id` (read-only from `.hek/project/identity.yaml`), primary flag and HEK status; supports **Add member** (reuses `AddMemberDialog` → Core `add_member_plan/apply_member_plan`), **Remove member** (Core `remove_member_plan/apply_remove_member`, choosing a new primary first when removing the primary) and **Set primary** (Core `set_primary_plan/apply_set_primary`). All identity writes go through Core plans; Desktop never edits `identity.yaml` directly.
- **Path relocation**: validates the new directory, previews discovered Git repositories, saves the local workspace path first, then resyncs the Core binding best-effort; on sync failure the new path is kept and the reason plus a **Resync** retry is shown.
- **Preferences**: workspace-level **Agent working language** (`inherit global` / `auto` follow UI / `English` / `简体中文`) is persisted on the workspace record and overrides the global setting in onboarding and upgrade/reinstall prompts; **Workspace default gates** manage the workspace layer stored at `<global HEK dir>/gates-config/workspaces/<workspace_id>.yaml` (no `custom_gates`), merged as preset/manifest defaults < global general gates < workspace defaults < project `.hek/project/gates.yaml`. High-risk workspace changes (disabling default hard gates, relaxing `hard_gate`/thresholds) are reported as `high_risk` metadata. Core exposes `gates.workspace.get/plan/apply` and accepts optional `workspace_id` in `gates.overview/status/run/watch`, CLI `hek gates status|run --workspace <id>`, and MCP `hek_gates_run` (no MCP config writes; gate status remains Core API/CLI); omitting `workspace_id` preserves the previous behavior.

## Desktop UI conventions

Desktop application icon: `theme.app_icon()` (master SVG `hek-desktop/src/hek_desktop/assets/icons/hek.svg`, rasterized PNG/ICO/ICNS under `assets/icons/app/` via `scripts/build_app_icon.py`) is applied to the Qt application and main window, and used as the Windows/macOS packaging icon.

Desktop V2 pages are pure composition/controllers: reusable widgets, rows, state views, dialogs and settings sections live in `hek-desktop/src/hek_desktop/components/`, primitives in `ui/`, and page files may only define their `Page` subclass (enforced by `test_pages_define_only_page_classes`). See [docs/desktop-v2-ui.md](docs/desktop-v2-ui.md).

## Setup and verification

```bash
# Core (stdlib only)
python -m pip install -e hek-core

# Desktop (requires PySide6-Essentials; Windows/macOS desktop)
python -m pip install -e hek-desktop
hek-desktop

# Core CLI
hek --version
hek environment
hek project inspect --path .
hek gates catalog --group backend --stack java

# Tests
python -m unittest discover -s hek-core/tests -t hek-core -v
```

> 若本机曾全局安装旧版 Node `hek`，请确保 PATH 中的 `hek --version` 为 HEK v2（2.x）；如命中旧版 1.0.0，请调整 PATH 或重新安装 HEK v2 CLI。

> If you do not install the packages, set `PYTHONPATH` for core tests or use the discovery commands above (test packages add `src` to `sys.path`).

## Non-negotiable boundaries

- Initialization is **Desktop GUI only**: no public `hek init` / headless init command or API.
- HEK itself has **no Node commands**; `hek` is Python. OpenSpec keeps its Node CLI and is detected by GUI, controlled by Python Core.
- All writes go through `Plan → Confirm → Apply → Receipt` with `plan_id` snapshot binding, backup and rollback; fail-closed exit code `2`.
- Project facts (`agent-policy.yaml`, `profile.yaml`, `identity.yaml`, `ai.json`, `gates.yaml`) are never silently overwritten.
- Workspace federation: main repo coordinator + single workspace Agent launched from primary repo + per-repo local SDD + GUI board; same project may join multiple workspaces.

## Next steps (from refactor baseline P0/P1)

1. Final acceptance is complete (46/46 tasks): see [evidence/final-acceptance.md](openspec/changes/archive/2026-12-27-hek-core-p0-p1-implementation/evidence/final-acceptance.md). Both changes (`unify-workspace-scope-overview`, `hek-core-p0-p1-implementation`) have been archived via OpenSpec and the main specs are synced under `openspec/specs/`; there are no active changes remaining.
2. Packaging, supply chain & security docs (2.6 / 7.1 / 7.2): replace `hek-desktop/packaging/**` placeholders with build/sign/notarize steps and CLI distribution smoke; write the threat model.
3. CI & manuals (8.3 / 8.4): add Node/OpenSpec lifecycle tests, packaging smoke and `openspec validate` to CI; write the migration manual.
4. Final acceptance (8.5): run full core/desktop suites, CLI/API smoke and migration rollback drill, record evidence and archive the change.
