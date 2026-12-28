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
- **Contracts**: 19 versioned JSON Schemas under `hek-core/src/hek_core/contracts/schemas/` (identity v1/v2, governance v1/v2/workspace.v2, approval v1/v2, approval-config.v1, gates-config.v1, gate-manifest.v1, gates-effective.v1, gate-report.v1, workspace-binding.v1, workspace-brief.v1, init-preset.v1, plan.v1, receipt.v1, diagnostic.v1, api-envelope.v1) with a dependency-free validator, legacy readers and unified diagnostics catalog.
- **OpenSpec adapter**: preserves OpenSpec's Node CLI, probes Node ≥ 20.19 / OpenSpec 1.12, controls env (UTF-8, telemetry off, isolated HOME) and timeouts. HEK exposes no `node`/`npm`/`npx` commands.
- **Agent registry**: one data table for Claude Code / Codex / OpenCode / Cursor / Gemini / WorkBuddy / Trae Work.
- **Gate catalog**: common (8) + frontend (vue/react) + backend (java/python) gate packages (76 gates) with `standard` preset defaults, manifest validation, high-risk config approval and `gate-report.v1`; filterable via API/CLI/MCP.
- **Core API / MCP**: JSON-RPC 2.0 over stdio covering environment, project inspect/check, onboarding/upgrade/repair/uninstall, gates, approval, lifecycle requirements, git, workspace federation, events and desktop requests; plus a zero-dependency MCP server (`hek mcp`, tools/resources documented below).
- **Kit storage**: official kit assets (templates, gate catalog, migrations) stay in the Core install path (`kit_storage: core` in `.hek/state/kit-identity.json`); projects only keep project facts, context, `.hek/VERSION`, install state and the manifest/fingerprint instead of copying `.hek/kit/**`. Legacy project-local `.hek/kit/**` installs (`kit_storage: project`) remain supported by check / repair / uninstall.
- **CLI**: `hek --version`, `environment`, `check`, `doctor`, `repair diagnose|apply`, `uninstall plan|apply`, `project inspect|check|list`, `detect`, `gates catalog|status|plan|apply|run|explain|detect`, `workspace ...`, `approval list|config|preview`, `git status|diff|commit`, `preset validate|export|prefill`, `backup list|restore`, `support`, `mcp` and `api --stdio`. Initialization (`hek init`) is intentionally absent (GUI-only).
- **Desktop GUI V2 (PySide6/Qt, Material Design 3)**: `hek-desktop` is a simplified V2 shell, intentionally incompatible with V1. It keeps the Material 3 theme (colour roles, MiSans + Material Icons fonts, filled/tonal/outlined/text buttons, outlined cards, linear progress) and rebuilds the UI from plain Qt widgets. The home page is the workspace page: it selects, creates, or deletes a workspace (local V2 JSON store under `~/.hek-desktop/v2/workspaces.json`); creating a workspace requires a name, a workspace ID (auto-generated, editable, core-compatible format), an owner (defaults to the OS username) and an existing working directory, with one-click clear icons on text fields; deleting removes the workspace record by default, with an opt-in (unchecked by default) checkbox to also delete the working directory. A settings gear icon opens a dedicated Settings page in the main navigation stack (not a popup), with a back button returning to the previous page and preserving the selected section. Entering a workspace always opens the same workspace overview page for single-repo and multi-repo workspaces: it discovers projects (Git repositories) in the working directory — the workspace root itself for a single-repo workspace, or direct child repositories for a multi-repo workspace — shows the project list (one row for single-repo, N rows for multi-repo) with each project's HEK initialization status, hosts the workspace-scoped requirement lifecycle hub and aggregated pending desktop requests, and exposes workspace metadata (name, path, owner, created time) from a header info entry (`DetailsDialog`). Project details are opened from a project row for both scopes and are a pure per-project view (path/workspace/HEK status behind the project info entry, HEK status + onboarding/upgrade/uninstall actions inline, back button always returns to the workspace overview). The home page keeps environment status in compact, label-free tag rows at the bottom corners: runtime environment tags at the bottom-left (Python, Node.js, OpenSpec, HEK Core — mandatory; missing tools become clickable install tags that install via the platform package manager — winget / brew / npm — then re-detect; workspace creation stays disabled until all are installed) and agent environment tags at the bottom-right for installed agent CLIs (Claude Code, Codex, OpenCode, Cursor, Gemini CLI). The New Workspace dialog contains only the workspace fields (name, ID, owner, working directory). For an uninitialized single-repository workspace project, the project page offers a three-step HEK onboarding wizard (Configure → Review → Integrate) backed by the HEK Core onboarding engine (detect / plan / apply / check): the first step shows detected stacks and prerequisites together with the agent/tier/unit ID controls, the second previews the bound plan before confirming, and the third runs the integration and switches to the Done view with post-install checks and retained agent logs once verification passes. An embedded PTY terminal component (`hek-desktop/src/hek_desktop/components/terminal/`, backed by pyte + pywinpty/libpty) is driven automatically by the Integrate step and rendered inline inside that step through the reusable `TerminalPanel` component (agent/cwd header + `TerminalWidget`, plus `start`/`stop`/`process_finished` APIs so other flows can embed it too). After the plan is applied, the selected agent CLI runs with a guided handoff prompt (project/workspace/unit context, fill-placeholder rules and HEK MCP tool usage) while the spinner and the live terminal are shown together in the wizard—no popup window is opened. The wizard binds integration progress to the agent onboarding state machine (`.hek/state/agent-onboarding.json`, delivered through the project event stream): intermediate states are shown in the status line, `ready` triggers HEK `check` verification, and a clean check stops the lingering agent process and advances to Done. Only the agent-reported `ready` state plus a clean check counts as final completion — screen text, idle prompts and process exit never complete onboarding by themselves: the inline terminal stays interactive while the agent works or waits for user input, and a process exit without `ready` fails (with the check reasons, or an explicit exited-before-ready reason when checks are clean) and offers Retry. A `ready` record that predates the current agent session is ignored, and after `ready` + clean check the wizard still waits in a finishing phase (holding the terminal open until the agent's trailing output settles, no working/interrupt indicator remains and no permission prompt is pending) before stopping the agent and advancing to Done. `failed`/`blocked` trigger rollback with the agent-reported reason and Retry. If the agent hits an interactive permission/confirmation prompt (permission requests, workspace-trust dialogs, `[y/N]`, etc.), the wizard pauses the spinner, shows a waiting-for-confirmation status, and focuses the inline terminal so the user can approve the action; the flow resumes once the prompt is answered. If integration fails (agent/check failure) or the wizard window is closed while integrating, the applied changes (including the apply receipt and empty directories created by apply) are rolled back automatically to the pre-onboarding backup; failures show the concrete reasons and offer Retry, which re-plans, re-applies and relaunches the agent with the failure reasons in the prompt. Only a clean check advances the wizard to Done, where the retained agent terminal logs remain visible (scrollable/copyable) alongside the check results. The terminal maps modified keys including Shift+Tab (mode switching), Shift/Ctrl+arrows and Ctrl+Shift+V paste, and supports mouse selection: drag to select, double-click a word, copy with Ctrl+C (when a selection exists), Ctrl+Shift+C, Ctrl+Insert or the right-click menu (Copy / Select all / Paste), including after the process exits. Its rendering is Warp-inspired: dark gradient canvas with rounded border and comfortable padding, a vivid 16/256/truecolor ANSI palette, bold/italic text with underline and strikethrough, rounded selection highlights, and a blinking rounded block cursor. Non-SGR private CSI sequences ending in `m` (keyboard-protocol negotiation such as `CSI > 4;2 m`) are filtered before pyte so they cannot leave underline stuck on. The terminal keeps up to 5000 scrollback lines with a slim scrollbar, mouse-wheel and scrollbar-drag scrolling, Shift+PageUp/PageDown (and PageUp/PageDown/Up/Down after exit), keeps the viewport stable when output arrives while scrolled, and lets selection/copy span history plus the live screen. Wide CJK glyphs are rendered across two terminal cells (and wide-char stub cells are skipped when copying) so Chinese text is never clipped to half a character, and the reusable `TerminalPanel` header includes an expand/restore icon button that maximizes the hosting wizard/dialog for the terminal, showing many more lines. Connected projects also expose an Uninstall HEK flow backed by Core (preview removals/preserved files, keep-project-facts option, explicit confirmation, receipt-driven apply) and refresh the project state afterwards. Gate management is available in two GUI entries (Desktop GUI only; MCP keeps read/run tools only): Settings → **General Gates** edits the global default layer for built-in gates (`<global HEK dir>/gates-config/gates.yaml` — preset, auto_detect, enabled/disabled, tier, hard_gate, typed parameters, diffs, apply and high-risk GUI approval), and Project Detail → **Gates** manages project custom gates (full create/edit/delete/enable CRUD), project-level overrides, effective gate overview, plan/preview/apply with proposed-digest `gate_config` approval, and full gate runs (stage/tier/change, live progress, cancel, per-gate diagnostics/remedies, recent summary/evidence reports). English is the default UI language; Settings → Global Settings → Language switches between English and 简体中文 live (persisted in `QSettings`). Settings → Global Settings → Agent working language chooses the language agents use when interacting (Follow interface language by default, or an explicit English / 简体中文 choice) and is injected into the onboarding and upgrade/reinstall agent prompts. Settings → Global Settings → Theme switches between Light (default) and Dark Material 3 colour schemes live (dynamic QSS + palette, persisted in `QSettings`). Launches always open the workspace chooser (the last workspace is never auto-entered), with single-instance lock, cancellable in-flight requests, and window geometry persistence.

## Agent onboarding guide and state machine

Core materializes the agent onboarding guide at `~/.hek-desktop/guides/agent-onboarding.md` (global HEK directory, override with `HEK_GLOBAL_DIR`) on Desktop startup, `onboarding.handoff` and every agent onboarding state call. The guide is referenced by the handoff prompt and MCP resource `hek://guide/onboarding`; it tells agents to communicate with HEK **only through the HEK MCP server** (`hek mcp`), keep `identity.yaml` at `schema_version: 2`, fill placeholders with verified repository facts, call `hek_project_check`, and record progress through `hek_onboarding_state_begin` / `hek_onboarding_state_set` instead of editing state files manually or using the `hek` CLI.

The agent onboarding state file lives at `.hek/state/agent-onboarding.json` and is driven only through the HEK MCP tools `hek_onboarding_state_begin` / `hek_onboarding_state_set` / `hek_onboarding_state_show` (the legacy `hek onboarding-state` CLI subcommand was removed as part of the MCP-only breaking refactor; Core JSON-RPC `onboarding.state.*` remains as the internal API):

- States: `pending → inspecting → configuring → verifying → ready`, with `blocked` and `failed` branches for user-action/error reporting that can transition back to `inspecting`/`configuring`/`verifying`; `ready` can be re-verified via `verifying`.
- Transitions are enforced by Core with an append-only history; `hek_onboarding_state_set` with `state: ready` re-runs the project check and refuses to write `ready` unless it passes. `hek_project_check` validates the state file and its transition history (reporting an `agent-onboarding` check item) and the GUI/Desktop service reads the same state.
- While integrating, the Desktop wizard reacts to `onboarding.state` events from the project event stream (after one initial state read): intermediate states are shown in the status line, `ready` immediately triggers verification and advances to Done, and `blocked`/`failed` trigger rollback with the agent-reported reason and Retry. Rollback and uninstall remove the agent onboarding state record so stale state is never recognized.

### Multi-repo workspace onboarding

Multi-repo workspaces use the same onboarding wizard as single-repo projects, with one operation for the whole workspace:

- The **Workspace Overview** project list exposes a one-click **Onboard all** (`一键接入`) entry whenever any repository in the workspace is not yet connected at the current HEK version; clicking it opens the merged wizard for every repository in the workspace, regardless of how many repositories there are, with the workspace primary repository preselected as the primary repository. Project pages keep the per-project **Connect** entry, which runs the same merged flow over all workspace projects.
- The wizard discovers all projects in the workspace and runs one three-step Configure → Review → Integrate flow (detection and configuration share the first step; integration and Done share the third). When a member repository is in a state that requires manual action (`legacy`/`relayout`/`downgrade`/`invalid`), the wizard lists the offending repositories and their localized states (for example legacy format) instead of a generic blocked state.
- Configure lets the user select the **primary repository**; every repository is planned with the shared `workspace_id`, its own derived `unit_id`, and `primary: true` only for the selected primary repository. Review shows combined actions prefixed by repository name.
- Applying is sequential across repositories; a failure rolls back repositories already applied. Closing during integration rolls back every applied repository.
- Exactly **one agent session** is launched, rooted at the primary repository. The workspace onboarding state machine is bound to the primary repository's `.hek/state/agent-onboarding.json`; the prompt lists every repository and instructs the agent to use HEK MCP tools with each repository's `path` while recording state-machine progress against the primary repository.
- Verification (`hek_project_check` recheck/complete) aggregates checks across every repository; Done lists the combined checks tagged per repository.

### Multi-repo requirements

A multi-repo requirement is one coordinator change in the workspace primary repository plus one linked implementation change in each participating member repository, connected through `governance.json` v2 workspace blocks (`role`, `derived_from`, `related_changes`, coordinator `skip_specs: true`) and a synced Core workspace binding.

- **Create**: Workspace overview → Requirement lifecycle → **New requirement** lists the other workspace projects (unchecked by default); checked projects are attached to a multi-repo requirement, while leaving all unchecked creates a single-project requirement. Core creates the coordinator change in the primary repository, implementation changes (`<requirement>-<unit>`) in the member repositories, writes both `governance.json` files, syncs the workspace binding, and rolls back created changes if any step fails.
- **View**: the lifecycle hub lives on the workspace overview and shows Requirements scoped to the whole workspace (aggregated coordinator + member status, task totals, per-project next phase, aggregated governance/approval and phase checks) and hides linked changes from the standalone local list; project detail pages stay a pure per-project view.
- **Add member**: the workspace overview project list exposes an **Add Project** entry (`detail.add_project_title`). It runs Core `add_member_plan` → preview/confirm → `apply_member_plan` against an existing initialized Git repository; uninitialized projects are routed to the HEK onboarding wizard prefilled with the workspace ID/unit ID and `primary: false` (existing workspace primary is preserved), then the scope reloads and the workspace binding syncs the new member. Root-repository workspaces hide the entry.
- **Unified operations**: Validate, Run review gates and Archive run across every active change in the requirement and aggregate per-project results (`<unit>: ...`); phase results are shown read-only, and Approve records pending approvals per project via the shared request dialog. Archive archives active member implementation changes first and then the primary coordinator change; a member failure stops before the coordinator.
- **API/MCP**: `lifecycle.requirement.overview/create/validate/check-phase/run-gates/archive` and `hek_requirement_overview/create/validate/check_phase/run_gates/archive`; archive requires `confirm=true`.

### Engineering Skill (V2)

The `engineering` governance Skill is shipped as Core assets under `hek-core/assets/engineering/` (`SKILL.md`, `manifest.yaml`, `profiles/`, `references/`) and hosted exclusively by HEK Core through the HEK MCP server: MCP resource `hek://skill/engineering` (entry `SKILL.md`, sub-files `hek://skill/engineering/<relative path>`) and the `hek_skill_read` MCP tool (default `SKILL.md`, optional `path`). Nothing is written into project Skill roots (`.claude/skills/engineering`, `.agents/skills/engineering`, ...) or the global HEK directory (`~/.hek-desktop/skills/engineering/`); any legacy project copy is removed by onboarding/upgrade/reinstall/repair/migration plans and `ensure_guide()` cleans the retired global copy. `hek check` reports `skills` (Core asset integrity), `platform-skills` (only the 7 native `openspec-*` Skills and Claude `/opsx` commands registered into the selected Agent's project-level Skill root), `skill-copies` (legacy engineering Skill dirs; blocked `onboarding.legacy-skill-copy`), `openspec` schema and `legacy-references` checks; upgrade/reinstall plans sync OpenSpec platform Skills, provision `openspec/schemas/harness-engineering/` from bundled Core assets (`hek-core/assets/openspec/`) and migrate stale references transactionally. `hek environment` (and `hek doctor`) reports `hek.legacy_shadow` when PATH resolves to legacy `hek 1.0.0` and exposes the v2 CLI path. The handoff prompt, onboarding guide, Desktop prompt rules, and generated root entry docs point agents to `hek_skill_read` / `hek://skill/engineering` before non-trivial code changes (the handoff response exposes `engineering_skill_resource` instead of the removed `engineering_skill` path field). The V2-adapted Skill routes backend/frontend/fullstack work through OpenSpec's native lifecycle plus HEK MCP checks/gates (`hek_project_check`, `hek_gates_run`, `hek_workspace_guard`), uses `hek_onboarding_state_*` for onboarding, and uses `hek_repair_diagnose`/`hek_repair_apply` for self-repair instead of the legacy kit scripts.

## HEK upgrade and reinstall

Project pages keep HEK lifecycle actions compact in a single `ProjectActionBar` placed directly to the right of the **HEK Status** field: uninitialized projects show **Connect**, while initialized projects show a **Manage HEK** menu containing **Upgrade {latest}** (when installed `.hek/VERSION` is behind the current Core `KIT_VERSION`), **Reinstall**, and **Uninstall**. Upgrade/reinstall use reusable `hek-desktop/src/hek_desktop/components/upgrade/dialog.py` (`UpgradeDialog`: loading → plan preview → explicit confirmation → apply → result) backed by the Desktop `UpgradeService` adapter and Core `plan_upgrade` / `plan_reinstall` / `apply_upgrade` / `apply_reinstall` engines.

- Upgrade refreshes HEK-managed state (`.hek/VERSION`, `.hek/state/kit-identity.json`, `.hek/state/onboarding.json`), OpenSpec platform Skills (`openspec-*`), `openspec/schemas/harness-engineering/`, managed root entry docs (those carrying the HEK marker), and missing canonical files, removes legacy engineering Skill copies, and migrates stale HEK v1 path references in root entry/context/policy files while preserving other project facts; it refuses to run when already current (`upgrade.not-required`) or not installed (`upgrade.not-installed`).
- Reinstall restores missing/corrupted HEK-owned files, OpenSpec platform Skills, OpenSpec schema and stale v1 references to the current version, removes legacy engineering Skill copies, and preserves unrelated project facts; it is available for current or older installed projects.
- Both plans go through the standard transactional Plan → Confirm → Apply → Receipt path with backup/rollback and never copy `.hek/kit/**`. Core ships deterministic per-Core-version snapshots (`hek-core/src/hek_core/version_snapshots/<version>.json`, generated by `scripts/bump_version.py --core`) and records the installed snapshot in `.hek/state/version-snapshot.json`. Upgrade/reinstall plans diff the old project manifest against the target snapshot, write `.hek/state/upgrade-snapshot.json` (added/modified/removed kit assets and contracts plus release migrations), and push its summary and file path to the Agent through the handoff prompt and `version_snapshot` response field so migration can precisely identify what changed. After apply, Core moves a `ready` onboarding state back to `verifying` and returns an upgrade/reinstall agent handoff prompt; the dialog automatically launches the project's configured agent in an inline `TerminalPanel` (same permission-focus, event-driven state monitoring, `hek check` verification and failure-reasons/Retry behavior as onboarding, binding verification completion to the agent state machine's `ready` state (plus the same finishing-phase wait for the agent to settle, with stale pre-session `ready` records ignored) when a state record exists (projects without a state record fall back to idle-prompt/process-exit check verification)), finishing on the result page after verification succeeds with the retained agent terminal logs still visible. Core reasons (`HEK installation state refresh`, `HEK managed root entry refresh`) and diagnostics are localized in the Desktop UI.

## Project maintenance (Desktop diagnostics & backups)

Project Detail exposes a **Maintenance** header icon (`projectMaintenanceButton`, `build` icon) that opens `MaintenanceDialog` (`components/maintenance/`):

- **Diagnostics**: read-only Core `repair.diagnose` findings rendered as `DiagnosticCard`s (severity, code/area, localized message, remedy text with a copy-to-clipboard icon button; informational findings have no copy button). Empty state when there are no findings.
- **Backups**: Core pre-apply backups for the project (`kernel.backup.list_backups`) shown as `BackupRow`s (id, operation, created time, target count) with a **Restore** action. Restoring opens `RestoreConfirmDialog` with the restore diff (`Restore  <target>` for entries that existed, `Remove  <target>` for entries that did not) plus an overwrite warning and explicit confirmation; it calls Core `restore_backup`, reports per-target failures in the dialog, and on success reloads diagnostics/backups and the project page.
- **Long tasks / cancel**: loading diagnostics, refreshing and restoring run through `async_task.submit` with monotonic sequence tokens; the dialog shows an indeterminate progress bar, a status label and a **Cancel** button. Cancelling bumps the sequence so the in-flight result is discarded and the dialog reports `Cancelled` and remains usable.

## Git commit panel (Desktop)

Per-repository commits are available from the Project Detail header git icon (`projectGitButton`, `commit` icon) and from each project row's git icon on the workspace overview (single- and multi-repo workspaces alike). Both open `GitCommitDialog` through `GitCommitController` (`pages/git_commit_controller.py`, `services/git_service.py` wrapping Core `engine.gitops`):

- Status: branch, git author (`user.name`/`user.email`; a warning is shown and commit stays disabled when missing), and changed files with checkboxes (`path [code]`); clean repositories show a "Working tree clean" empty state.
- Diff: selecting a file requests Core `git_diff` for that file (staged flag included) and shows the unified diff; diffs are not fetched until a file is selected.
- Commit: requires at least one checked file and a non-empty message; commits only the checked files in that repository via Core `git_commit` (hooks run normally, `hooks_ran: true`, `pushed: false`, never `--no-verify`, never push). Hook failures are surfaced with `Git hook failed: ...` and the file list stays in place. After success the dialog reloads status (remaining uncommitted files refresh) and shows `Committed <sha>`.
- Each repository has its own dialog/status/commit call: committing one repository never touches another, and the workspace overview row entry opens the dialog for exactly that project.
- Long-running loads/commits show indeterminate progress and a Cancel button; cancel bumps sequence tokens so in-flight results are discarded.

## Workspace board (Desktop)

The Workspace Overview header exposes a **Workspace board** (`dashboard`) action (`workspaceBoardButton`) that opens `WorkspaceBoardDialog` through `WorkspaceBoardController` (`pages/board_controller.py`, `services/board_service.py` wrapping Core `federation.board` + `federation.session.build_session`):

- **Overall plan**: workspace name, health (`ok` / `degraded` / `blocked`), generated time and cached/fresh marker; coordinator change summary (change id, task progress, approval status, latest review gates summary), total active changes and pagination (Previous / Next, 50 changes per page).
- **Members**: one `BoardUnitCard` per binding unit with primary marker, status (`ok`, `version-behind`, `not-onboarded`, `path-missing`, `remote`), HEK kit version, git branch/pending count (commit status), gate configuration summary, pending approval count, brief stale/missing state and the paginated change list (`change_id · role · tasks · approval · gates`).
- **Contracts**: contract list (`contract: provider → consumers`) and contract edges (`provider → consumer (contract)`), plus board diagnostics (binding/coordination/contract) at the top.
- **Agent session entry**: launchability, primary repository path, writable members and session env keys; **Copy session config** copies `KEY=VALUE` env lines plus the Core session prompt to the clipboard (disabled when the session is blocked).
- **Long tasks / cancel**: loads, page switches and forced refresh run through `async_task.submit` with sequence tokens; the dialog shows indeterminate progress and a Cancel button that discards stale results. `Refresh` requests `force_refresh=true` for the current page; the board remains a read-only projection (no second authority).

## Approval configuration (Desktop)

Approval configuration is reachable from Project Detail's **Approval configuration** header action (`projectApprovalConfigButton`, `verified_user` icon), each workspace project row's `verified_user` action, and the **Configure approvers…** action in `RequestDialog` when an approval preview reports a missing/invalid `approval.yaml` or no eligible approvers. These entries open `ApprovalConfigDialog` through `ApprovalConfigController` (`pages/approval_config_controller.py`, `services/approval_config_service.py`):

- Loads `.hek/project/approval.yaml` via Core (`load_approval_config` + `validate_approval_config`); missing files show the Core default configuration, while unparseable/invalid files show the validation error and fall back to the raw YAML editor.
- Valid configuration is edited in a form (`ApprovalApproversForm`): approval mode plus one card per approver with enabled/ID/name/email/roles fields and scope checkboxes, add/remove actions and English/简体中文 labels. Form edits serialize through `ApprovalConfigService.serialize` into the bound `.hek/project/approval.yaml` text; **Plan changes** calls Core `plan_approval_config` (schema/scope/duplicate validation, at-least-one-approver check, bound `plan_id`, `team` mode warning) and shows a preview (`Plan <plan_id> · action <kind> <target> · digest <digest>` plus warnings). Editing after preview invalidates the pending plan and disables apply; unchanged configurations preview as “No changes to apply.”
- **Confirm & Apply** calls Core `apply_stored_plan` (`approval.config.apply`): Plan → Confirm → Apply with pre-apply backup, receipt under `.hek/state/receipts/`, rollback on failure, and an audit record (`approval.config.updated` with digest + plan id). The dialog reloads the applied file and shows `Approval configuration updated · digest … · backup …`.
- Agents cannot edit `.hek/project/approval.yaml` directly: it is a protected control path blocked by the governance hook and `check_fitness_protection`; legacy env approvals remain read-compatible with `approval.legacy-env-deprecated`.
- Loads/plans/applies show indeterminate progress and a Cancel button that discards stale results.

## 1.x → 2.x migration (Desktop)

Project Detail detects legacy 1.x projects (`MigrationService.needs_migration`, Core `detect_legacy`) and shows a **Migrate HEK** header action (`projectMigrateButton`, `upgrade` icon) that opens `MigrationDialog` through `MigrationController` (`pages/migration_controller.py`, `services/migration_service.py`):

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
- Installation collaboration: `hek_onboarding_detect`, `hek_onboarding_check`, `hek_onboarding_handoff`, `hek_onboarding_plan_preview` (pure preview, writes nothing) and the agent state machine (`hek_onboarding_state_show` / `_begin` / `_set`, where `ready` re-runs Core `hek check` and is rejected on failure).
- Upgrade/reinstall: `hek_upgrade_plan` creates a bound plan (`plan_id`); `hek_upgrade_apply` requires `confirm: true` after review and runs through the transactional backup/receipt/rollback path.
- Lifecycle/gates/read tools: `hek_requirement_overview/propose/validate/check_phase/run_gates/archive`, `hek_lifecycle_status/changes/change/evidence/check_phase`, `hek_desktop_request_install/approval/status/list/cancel`, `hek_ask_user`, `hek_agent_reply`, `hek_agent_status`, `hek_workspace_status/board/brief/guard`, `hek_gates_catalog/status/explain/run`, `hek_approval_list/preview`, `hek_receipts_list/read`, `hek_operations_list`, `hek_repair_diagnose/apply`, `hek_git_status`; resources `hek://guide/onboarding` and `hek://skill/engineering`. Requirement creation is Desktop-confirmed only: agents submit a structured `requirement.draft` via `hek_requirement_propose` from a Desktop-hosted session; direct `hek_requirement_create` is removed.
- Agent management normalization: the MCP server acts as a lazy orchestrator that detects normalized drift for the five stable agents (`claude`, `codex`, `opencode`, `cursor`, `gemini`) during `initialize` and throttled/forced `tools/call` hooks, then creates project-level `agent.normalize` requests in the Desktop request queue (fingerprint-deduplicated, superseding old pending requests, suppressing same-fingerprint terminal requests, fail-open, never writing project files). `hek_agent_status` is the read-only status tool; no MCP normalization write/apply tool exists.
- Boundaries are preserved: HEK initialization/plan/apply (`onboarding.plan`/`onboarding.apply`) and approval decisions stay Desktop GUI only and are not exposed as MCP tools; the Core JSON-RPC API gains `onboarding.state.show/begin/set`, `upgrade.plan` and `upgrade.apply` (confirm-gated) for parity with the MCP tool layer.
- Breaking change (MCP-only agent interface): onboarding/upgrade/reinstall/repair now install and refresh the HEK MCP server entry in the selected agent's project configuration (`claude`: `.mcp.json`, `cursor`: `.cursor/mcp.json`, `gemini`: `.gemini/settings.json`, `opencode`: `opencode.json`, `codex`: managed `[mcp_servers.hek]` block in `.codex/config.toml`), `hek_project_check` reports an `agent-mcp` check item, and `hek onboarding-state` CLI is removed; agent-facing prompts/guides/Skills only reference MCP tools and resources.

## Requirement lifecycle management (Desktop + MCP)

HEK Core exposes one unified requirement lifecycle service (`hek-core/src/hek_core/engine/lifecycle/service.py`) used by the Desktop GUI, JSON-RPC API and HEK MCP tools. A requirement is either a single-project change or a multi-repo requirement (coordinator change in the workspace primary repository plus linked implementation changes in member repositories); both use the same structure and operations:

- Overview (`lifecycle.requirement.overview` / `hek_requirement_overview`): requirements involving the project (multi-repo requirements plus single-project changes) with project participation, `tasks.md` progress, governance.json v2 validation, approval state, phase checks (`EXPLORE..ARCHIVE`) and the next incomplete phase.
- Draft (`lifecycle.requirement.draft` / `hek_requirement_propose`): read-only validation and preview of a structured `requirement-draft.v1` draft (change id, description, optional goal, summary, non-binding profile suggestion, workspace/member paths) without writing anything; `hek_requirement_propose` validates then queues a session-bound `requirement.draft` request for confirmation in the Desktop creation page.
- Create (`lifecycle.requirement.create`, Desktop channel only): `member_paths` is optional — empty creates a single-project change; non-empty creates the coordinator change in the workspace primary repository, implementation changes (`<requirement>-<unit>`) in the selected member repositories, writes both `governance.json` files (with the Desktop-selected workflow profile pin), syncs the Core workspace binding and rolls back created changes on failure. The API call requires the Desktop channel even for legacy creation without a profile; MCP does not expose direct creation.
- Validate (`lifecycle.requirement.validate` / `hek_requirement_validate`): runs OpenSpec strict validation across active changes and aggregates per-project errors.
- Phase check (`lifecycle.requirement.check_phase` / `hek_requirement_check_phase`): runs one HEK phase check across all active changes; diagnostics are prefixed with the unit id.
- Gates (`lifecycle.requirement.run_gates` / `hek_requirement_run_gates` / `hek_gates_run`): runs review/sync gates across active changes and writes `gate-report v1` evidence.
- Archive (`lifecycle.requirement.archive` / `hek_requirement_archive`): requires `confirm=true`, archives active member changes first and then the primary coordinator change for multi-repo requirements (single-project requirements archive via the same path).

Requirement lifecycle management is hosted by the **workspace overview** and the dedicated requirement pages for initialized projects (`pages/workspace_overview_page.py`, `pages/requirement_create_page.py`, `pages/requirement_detail_page.py`, `pages/agent_session_controller.py` + `components/lifecycle/`): unified requirement list filtered to the workspace scope (with a Show all toggle), a pre-creation discussion page where the user clarifies intent with a Desktop-hosted agent and confirms an editable draft before any `openspec/changes` file is written (direct form creation still works without an agent CLI; drafts persist locally only), requirement detail (artifacts / participating projects, tasks, governance, approval, read-only phase checks) with AgentDock, and three primary actions — Validate, Run review gates, Archive — plus an **Approve** action that reuses the request confirmation dialog. English and 简体中文 are supported. In multi-repo workspaces each project participates with identical operations; cross-repo governance is enforced by Core.

## Desktop confirmation queue (MCP → GUI authorization)

GUI-only operations can no longer be executed directly by agents, but agents can request them and have the user confirm in HEK Desktop:

- Core `engine/desktop_requests.py` owns a durable per-project request queue under `<global HEK dir>/requests/<project-key>/` (never writes into uninitialized projects). Supported operations: `onboarding.install`, `approval.apply`, session-bound `user.prompt`, session-bound `requirement.draft`, and project-level `agent.normalize` (generated by the MCP orchestrator with bounded agents/fingerprint/findings summary, no file contents); params are strictly validated/sanitized (agent, tier, unit/workspace ids, project facts size limit; approval scope/change/requester/reason; bounded draft fields). Statuses: `pending → approved | rejected | failed | cancelled` (`user.prompt` uses `answered/cancelled/expired/failed`); ending a Desktop session cancels its pending prompts and drafts, and a session may have only one pending prompt or draft.
- MCP tools: `hek_desktop_request_install`, `hek_desktop_request_approval`, `hek_desktop_request_status`, `hek_desktop_request_list`, `hek_desktop_request_cancel`. Creating a request executes nothing; the tool returns a `request_id` and the agent polls `hek_desktop_request_status` for the result.
- Desktop-launched agent sessions also sync their final answer through the session-bound MCP tool `hek_agent_reply` (`path` optional, `text` required): Core validates the active Desktop session/token and emits an `agent.reply` event carrying `reply_id`, `session_id` and `text`. HEK Desktop renders that message in the Agent collaboration conversation list, marks the turn complete (so interactive CLIs that stay alive at their prompt no longer appear as running), and stops the idle process; manual CLI sessions receive `desktop.channel-unavailable`.
- MCP-originated `onboarding.install` requests are confirmed in the request dialog and then open the prefilled OnboardingWizard (agent/tier/workspace context) — no headless apply path; completing the wizard records the request as `approved`, cancelling rejects it. Desktop `services/desktop_request_service.py` executes `approval.apply` requests with the `desktop-gui` channel: previews the subject digest, requires an eligible approver candidate and calls `approve_subject` with `expected_digest` binding.
- Desktop `pages/request_flow.py` checks pending requests for the current project on Project Detail and opens `components/desktop_requests/dialog.py`: it shows the request summary (or approval digest + approver selection), executes on Confirm, rejects on Decline/close, shows execution errors inline and refreshes the page on completion. English and 简体中文 supported.
- `agent.normalize` requests show grouped drift findings (agent/category/status/target, never raw file contents); Confirm calls Core `agent.normalize.plan` with the request fingerprint as `expected_fingerprint` and `agent.normalize.apply(confirm=true)` (transactional backup/rollback/receipt), records `approved` with the plan/receipt summary, or marks `failed` with diagnostics when drift changed (`agent.drift-changed`) or apply failed (`agent.normalize-failed`).

## Agent management normalization

HEK normalizes agent-managed project assets for the five stable platforms (`claude`, `codex`, `opencode`, `cursor`, `gemini`; `workbuddy` and `trae-work` stay resolvable but unmanaged) through one Core pipeline (`hek-core/src/hek_core/engine/agent_management/`):

- `adapters/agents/registry.py` is the single descriptor source (root entry template, Skill/command roots, MCP adapter/path, hooks capability, launch recipe, probe command). Desktop agent services, onboarding selection, environment probing and launch derive from it instead of duplicate literal tables.
- Unified drift model: findings cover managed root entries (shared `AGENTS.md` deduped, unmarked user entries preserved), OpenSpec platform Skills/Claude commands, bundled OpenSpec schemas, HEK MCP configuration, governance hooks by honest capability matrix (only Claude has native hooks; others report `unsupported` without fabricated config), legacy `engineering` Skill copies and invalid configuration (manual findings, no destructive writes). Onboarding, upgrade/reinstall, repair and migration plans all consume this pipeline.
- Core API: `agent.status` (read-only), `agent.normalize.plan` and `agent.normalize.apply` (Desktop channel only; snapshot-bound `plan_id`, `confirm: true`, operation lock/backup/rollback/receipt, emits `agent.normalized`). `agent.drift-changed`, `agent.normalize-failed`, `agent.unsupported` diagnostics. No persisted contract was added; `agent.normalize` requests reuse request schema v1.

## Real-time event stream (Desktop)

Core keeps a durable append-only per-project event log at `<global HEK dir>/events/<project-key>.jsonl` (`hek-core/src/hek_core/engine/events.py`, byte-offset reads, partial-line safe, 1 MB trim) and emits events from domain operations:

- `onboarding.state` — agent onboarding state machine `begin` / `set` transitions (state, previous, message, allowed_next, actor).
- `desktop_request` — MCP-originated Desktop confirmation requests created / decided / cancelled.
- `lifecycle.updated` — requirement change created, review/sync gates run, archived.
- `project.updated` — onboarding/upgrade/reinstall apply and uninstall completed.
- `agent.reply` — Desktop-session-bound final agent answer delivered through `hek_agent_reply`.
- `agent.normalized` — agent normalization plan applied (plan_id, receipt_id, agents, fingerprint).

Desktop `ui/project_events.py` (`ProjectEventWatcher`) watches the event log with `QFileSystemWatcher` plus a 60 ms debounce and an offset cursor, replacing periodic polling:

- Onboarding wizard and upgrade/reinstall dialog no longer poll `.hek/state/agent-onboarding.json` every 350 ms; they do one initial state read on agent start and then react immediately to `onboarding.state` events.
- `PendingRequestFlow` no longer polls the confirmation queue; it does one initial pending lookup and then reacts to `desktop_request` events (and closes the dialog if the request is decided elsewhere).
- Workspace Overview refreshes on `project.updated` / `onboarding.applied` events and its requirement lifecycle hub refreshes on `lifecycle.updated` events; Project Detail refreshes on its own project events.
- Each page owns one `ProjectEventHub` (`ui/project_events.py`): the page creates a single `ProjectEventWatcher` (watching every project root in the workspace scope on the overview, or the single project root on Project Detail) and controllers (`LifecycleController`, `PendingRequestFlow`) subscribe to the hub instead of opening their own watchers.

### Automatic workspace binding sync (Desktop)

Desktop `services/workspace_binding_service.py` keeps Core's per-user workspace bindings (`~/.hek-desktop/workspaces/<workspace_id>.json`, `workspace-binding.v1`) in sync with Desktop's workspace store and on-disk projects by reading `.hek/project/identity.yaml` memberships (exactly one primary per workspace) and calling Core `sync_workspace_binding`. Sync is best-effort and automatic:

- via `WorkspaceScopeService.load` whenever the Workspace Overview or Project Detail loads (covers workspace creation, entering a workspace/project, onboarding completion and re-entering after external MCP changes);
- after onboarding completes (the page reloads and syncs) and after uninstall completes (the page reloads and syncs);
- workspace deletion removes the Core binding (`remove_binding`).

## Workspace settings (Desktop)

The workspace overview header exposes a **Workspace settings** entry (`workspaceSettingsButton`) that opens `WorkspaceSettingsDialog` (`components/workspace_settings/`), orchestrated by `pages/workspace_settings_controller.py`; the Settings page **Workspace Settings** section is now a guide pointing to this overview entry (empty-delete stays on the home workspace list). Sections:

- **Basic info**: edit the workspace name and owner (validated, atomic write to `~/.hek-desktop/v2/workspaces.json`, now `schema_version: 3` with optional `agent_language`; v2 files remain readable); workspace ID and created time are read-only; the path can be copied/opened. The Core workspace-binding sync status (`ok` / skipped reasons / error) is shown together with a **Resync** action instead of being silently ignored. Renaming also updates an existing Core binding name via `binding.update_binding_name`.
- **Member repositories**: lists each member project with its `unit_id` (read-only from `.hek/project/identity.yaml`), primary flag and HEK status; supports **Add member** (reuses `AddMemberDialog` → Core `add_member_plan/apply_member_plan`), **Remove member** (Core `remove_member_plan/apply_remove_member`, choosing a new primary first when removing the primary) and **Set primary** (Core `set_primary_plan/apply_set_primary`). All identity writes go through Core plans; Desktop never edits `identity.yaml` directly.
- **Path relocation**: validates the new directory, previews discovered Git repositories, saves the local workspace path first, then resyncs the Core binding best-effort; on sync failure the new path is kept and the reason plus a **Resync** retry is shown.
- **Preferences**: workspace-level **Agent working language** (`inherit global` / `auto` follow UI / `English` / `简体中文`) is persisted on the workspace record and overrides the global setting in onboarding and upgrade/reinstall prompts; **Workspace default gates** manage the workspace layer stored at `<global HEK dir>/gates-config/workspaces/<workspace_id>.yaml` (no `custom_gates`), merged as preset/manifest defaults < global general gates < workspace defaults < project `.hek/project/gates.yaml`. High-risk workspace changes (disabling default hard gates, relaxing `hard_gate`/thresholds) require a digest-bound Desktop GUI approval (`desktop-gui` channel, workspace-scoped approval records). Core exposes `gates.workspace.get/plan/apply` (`gates.workspace.approve` Desktop-only) and accepts optional `workspace_id` in `gates.overview/status/run/watch`, CLI `hek gates status|run --workspace <id>`, and MCP `hek_gates_status`/`hek_gates_run` (no MCP config writes); omitting `workspace_id` preserves the previous behavior.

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

# Tests (PySide6 only required for offscreen GUI tests; skipped if missing)
python -m unittest discover -s hek-core/tests -t hek-core -v
python -m unittest discover -s hek-desktop/tests -t hek-desktop -v
```

> 若本机曾全局安装旧版 Node `hek`，请确保 PATH 中的 `hek --version` 为 HEK v2（2.x）；如命中旧版 1.0.0，请调整 PATH 或重新安装 HEK v2 CLI。

> If you do not install the packages, set `PYTHONPATH` for core tests or use the discovery commands above (test packages add `src` to `sys.path`).

## Non-negotiable boundaries

- Initialization is **Desktop GUI only**: no public `hek init` / headless init command or API.
- HEK itself has **no Node commands**; `hek` is Python. OpenSpec keeps its Node CLI and is detected by GUI, controlled by Python Core.
- All writes go through `Plan → Confirm → Apply → Receipt` with `plan_id` snapshot binding, backup and rollback; fail-closed exit code `2`.
- Project facts (`agent-policy.yaml`, `profile.yaml`, `identity.yaml`, `ai.json`, `approval.yaml`, `gates.yaml`) are never silently overwritten; protected Fitness controls remain human-approved.
- Workspace federation: main repo coordinator + single workspace Agent launched from primary repo + per-repo local SDD + GUI board; same project may join multiple workspaces.

## Next steps (from refactor baseline P0/P1)

1. Final acceptance is complete (46/46 tasks): see [evidence/final-acceptance.md](openspec/changes/archive/2026-12-27-hek-core-p0-p1-implementation/evidence/final-acceptance.md). Both changes (`unify-workspace-scope-overview`, `hek-core-p0-p1-implementation`) have been archived via OpenSpec and the main specs are synced under `openspec/specs/`; there are no active changes remaining.
2. Packaging, supply chain & security docs (2.6 / 7.1 / 7.2): replace `hek-desktop/packaging/**` placeholders with build/sign/notarize steps and CLI distribution smoke; write the threat model.
3. CI & manuals (8.3 / 8.4): add Node/OpenSpec lifecycle tests, packaging smoke and `openspec validate` to CI; write the migration manual.
4. Final acceptance (8.5): run full core/desktop suites, CLI/API smoke and migration rollback drill, record evidence and archive the change after GUI approval.
