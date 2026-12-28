# Desktop V2 UI architecture & componentization rules

The desktop shell is layered so that page files stay
small and only orchestrate state. **All new UI work must follow these rules.**

## Layers

| Layer | Path | Responsibility |
| --- | --- | --- |
| Theme | `theme/` | Material 3 tokens, typography, font registration |
| Primitives | `ui/` | Shared style sheet, widget factories (`make_button`, `make_label`, ...), spinner, `FitListWidget`, `MaterialComboBox`, clear-action helper |
| Components | `components/` | Composed reusable widgets, rows, state views, headers, info cards, tag rows, dialogs, settings sections |
| Pages | `pages/` | Page controllers: lifecycle (`on_enter`/`on_leave`), view state, async work with `request_seq`, dialog orchestration, navigation, i18n orchestration |
| Windows | `windows/` | Top-level window shells, menus, status bar, geometry persistence, singleton factories |
| Services | `services/` | Plain-Python file/data logic (no Qt widgets) |

## Rules

1. **No widget classes in `pages/`.** A page module may only define its
   `Page` subclass (plus optional helper functions/exceptions). Rows, cards,
   state views, headers, dialogs and any other reusable widget go in
   `components/`. This is enforced by `test_pages_define_only_page_classes`.
2. **Compose, don't inline.** Page `_build_ui` composes components and wires
   their signals; repeated visual patterns (page header, loading/empty/error
   states, info card, environment tags, project list section) are components.
3. **Reusable dialogs live in `components/`** (`confirm_dialog.py`,
   `workspace_create_dialog.py`); pages only open them and handle their signals.
4. **Settings window sections are components** under `components/settings/`
   (`nav.py`, `global_section.py`, `workspace_section.py`); the window only
   composes them and persists state.
5. **One component per file** when it has its own state/behavior (e.g.
   `runtime_environment_tags.py` vs `agent_environment_tags.py`); shared tiny
   helpers go in a small module (`tag.py`).
6. **Components expose intent signals** (`open_requested`, `retry_requested`,
   `enter_requested`, ...) and never navigate or call services directly;
   pages/windows own navigation and persistence.
7. **i18n**: no hardcoded user-facing strings. Components with local captions
   expose `retranslate()`; pages call child `retranslate()` from their own
   `retranslate()` (or the component may connect to `language_manager` when
   self-contained).
8. **Async**: use `async_task.submit` + `AsyncTaskSignals` with a monotonic
   sequence token; discard stale responses (`seq != current_seq`); bump the
   sequence in `on_leave` to cancel.
9. **Tests**: every new component/flow gets an offscreen test in
   `hek-desktop/tests/test_gui_offscreen.py`; structural rules are tested there too.


## Workspace scope model (single-repo = N=1)

- A Desktop workspace is always a scope (`WorkspaceScope` in
  `services/scope_service.py`): it owns the project list, the single Core
  workspace-binding sync and the resolved primary project.
- Entering a workspace always lands on `WorkspaceOverviewPage`
  (`PageKey.WORKSPACE_OVERVIEW`): project overview (1 or N rows), requirement
  overview list and pending-request flow. There is no project-count based
  auto-forwarding and no hidden section.
- Requirement details live on a separate `RequirementDetailPage`
  (`PageKey.REQUIREMENT_DETAIL`, params `workspace_id` + `requirement_id`),
  reached by clicking a requirement row in the workspace requirement overview.
  The detail page is the actual requirement working area: it owns phase checks,
  validate/run review gates/archive/approve actions and its own back action to
  the workspace overview. The overview list never renders inline requirement
  details or operation buttons.
- `ProjectDetailPage` is a pure per-project page (facts + onboarding, upgrade,
  reinstall, uninstall), reached from a project row for both single-repo and
  multi-repo workspaces; its back button always returns to the overview.
- Workspace-level controllers consume the scope: `LifecycleController` uses
  `scope.primary` + `core_workspace_id` for the requirement overview list,
  `RequirementDetailController` owns operations for one requirement on the
  detail page, `PendingRequestFlow` polls every project root, and
  `ProjectEventWatcher` / `ProjectEventHub` watch all roots.
- `len(projects) == 1` may only decide the Core plan shape (single plan vs
  workspace plan); it must never control page routing, entry visibility or
  operation scope.
- Adding a project from the overview project list uses `AddMemberDialog`
  (path input → Core `add_member_plan` preview → confirm → `apply_member_plan`);
  uninitialized repositories open `OnboardingWizard` with the workspace ID and
  `primary: false`, preserving the existing workspace primary.

## Maintenance dialog

- `components/maintenance/` contains `DiagnosticCard`, `BackupRow`, `RestoreConfirmDialog` and `MaintenanceDialog`.
- Project Detail's header maintenance (`build`) action opens it; pages orchestrate Core calls (`MaintenanceService`) with `async_task.submit` and sequence tokens, while the dialog only renders state, emits intent signals (`refresh_requested`, `restore_requested`, `cancel_requested`) and copies remedies to the clipboard.
- Restore always goes through the diff confirmation dialog; long-running loads/restores show indeterminate progress and a Cancel action that discards stale results.

## Git commit dialog

- `components/git_commit_dialog.py` renders repository status, file checklist, diff preview, commit message and result/error state; it only emits intent signals (`refresh_requested`, `diff_requested`, `commit_requested`, `cancel_requested`).
- `pages/git_commit_controller.py` owns Core `GitService` calls with `async_task.submit` and sequence tokens; Project Detail's git header action and each workspace-overview project row's git button open the dialog for that repository.
- Commits are per repository, respect hooks, never push and never use `--no-verify`.

## Workspace board dialog

- `components/board/` contains `BoardUnitCard` and `WorkspaceBoardDialog`; the dialog renders the Core board projection (plan, members, contracts, diagnostics, session entry) and only emits intent signals (`refresh_requested`, `page_requested`, `cancel_requested`).
- `pages/board_controller.py` loads `board` + `session.build_session` via `BoardService` with sequence tokens; Workspace Overview's `dashboard` header action opens it. The board never writes OpenSpec artifacts or introduces a second state authority.

## Desktop user prompt dialog and terminal prompt host

- `components/desktop_requests/choice_dialog.py` renders `user.prompt` requests with a native Desktop dialog: `confirm`, `single` (radio) and `multi` (checkbox with min/max constraints); future prompt kinds extend the dialog's body-builder registry (`kind` dispatch) without changing the queue, MCP lifecycle or host.
- `components/desktop_requests/prompt_host.py` is a reusable per-session host used by terminal-running dialogs (`OnboardingWizard`, `UpgradeDialog`, future agent terminal pages). It filters pending `user.prompt` requests by session id, shows at most one dialog per session, writes `answered`/`cancelled`/`expired` through `DesktopRequestService`, and never auto-selects an option.
- Desktop terminal sessions create a short-lived session record under `<global>/desktop-sessions/` and inject `HEK_DESKTOP_SESSION_ID` / `HEK_DESKTOP_SESSION_TOKEN` into the PTY environment. `hek_ask_user` and `hek_agent_reply` validate the session; manual CLI sessions receive `desktop.channel-unavailable` by default (future project settings may opt in) and the workspace overview `PendingRequestFlow` ignores session-bound `user.prompt` requests.
- `user.prompt` only carries business confirmations/choices; approvals, onboarding apply and protected controls remain on their dedicated GUI-only flows.

## Agent normalization request dialog

- `pages/workspace_overview_page.py` + `pages/request_flow.py` aggregate MCP-orchestrator-generated `agent.normalize` requests with other pending requests; `components/desktop_requests/dialog.py` renders the per-agent grouped findings (agent/category/status/target, never raw file contents) with localized title/subtitle and Confirm/Decline actions.
- `services/desktop_request_service.py` executes confirmed `agent.normalize` requests through Core Desktop channel calls `agent.normalize.plan` (request fingerprint as `expected_fingerprint`) and `agent.normalize.apply(confirm=true)`; it records the request `approved` with plan/receipt summary, or `failed` with diagnostics on `agent.drift-changed`/`agent.normalize-failed`; `agent.normalized` events refresh the workspace scope and the completion status uses `desktop_request.completed_agent_normalize`.
- Desktop agent selection, environment probing, onboarding wizard and agent session launch consume the Core agent descriptor/launch recipe (`services/agent_cli.py`, `services/environment_service.py`, `services/onboarding_service.py`, `components/onboarding/wizard.py`, `pages/agent_session_controller.py`); `components/tool_icons.py` keeps only the id→icon asset mapping with fallback.

## Approval configuration dialog

- `components/approval_config_dialog.py` renders valid `approval.yaml` configuration as a localized form (`components/approval_config_form.py`: approval mode plus one approver card per entry with enabled/ID/name/email/roles fields and scope checkboxes, add/remove actions) and falls back to a raw YAML editor only for invalid/unparseable files. It only emits intent signals (`plan_requested`, `apply_requested`, `refresh_requested`, `cancel_requested`, `config_edited(config)`) and mirrors the Core Plan → Confirm → Apply flow (preview invalidates on edit, apply disabled until a fresh preview).
- `pages/approval_config_controller.py` calls `ApprovalConfigService` (Core `plan_approval_config` / `apply_stored_plan`, plus deterministic `serialize` for form edits) with sequence tokens; entries are Project Detail's `verified_user` header action, each workspace project row's `verified_user` action, and the `Configure approvers…` action in `RequestDialog` whenever approval preview fails with `approval.config-missing`/`approval.config-invalid` or yields no eligible candidates. Request-dialog entries pause/reopen the approval flow so the pending request or local approval is retried with a fresh preview after the configuration dialog closes.
- The dialog is the only GUI path for approval configuration changes; direct agent edits to `.hek/project/approval.yaml` stay blocked (protected control path).

## Migration dialog

- `components/migration_dialog.py` + `pages/migration_controller.py` implement the one-time 1.x → 2.x migration flow: preflight → manual confirmations (checkboxes) → plan preview → apply → optional rollback. The dialog only emits intent signals (`preflight_requested`, `plan_requested`, `apply_requested`, `rollback_requested`, `cancel_requested`).
- Project Detail shows the `upgrade` header action (`projectMigrateButton`) only when `MigrationService.needs_migration(project.path)` is true, and reloads the project after apply/rollback.

## Workspace settings dialog

- `components/workspace_settings/` contains `WorkspaceSettingsDialog` with `BasicInfoSection`, `MembersSection` and `PreferencesSection` (embedded `GatesConfigPanel(scope="workspace")`); sections only render state and emit intent signals (`save_requested`, `resync_requested`, `path_relocate_requested`, `add_requested`, `remove_requested`, `set_primary_requested`, `agent_language_selected`, gate panel signals).
- `pages/workspace_settings_controller.py` orchestrates `WorkspaceSettingsService`, `WorkspaceService`, `MembershipService`, `WorkspaceBindingService` and `WorkspaceGatesController` with `async_task.submit` + monotonic sequence tokens; Workspace Overview's `tune` header action (`workspaceSettingsButton`) opens the dialog and reloads the scope on `workspace_changed`.
- The Settings page `WorkspaceSettingsSection` stays a read-only guide pointing to the overview entry; the read-only info entry (`DetailsDialog`) remains separate from the writable settings dialog.

## Workflow profiles, reflection and agent dock

- `components/lifecycle/workflow_profile_selector.py` renders the three workflow profile cards (`simple` / `standard` / `strict`) in `RequirementDraftForm` on the requirement creation page; the form defaults to `standard`, disables member-project selection for `simple`, shows the selected OpenSpec schema hint, and the controller passes the user-selected profile to `LifecycleService.create_requirement(..., profile=...)`. Profile selection is Desktop-channel only; Core writes the pin into `governance.json`.
- **Requirement creation discussion page** (`pages/requirement_create_page.py` + `pages/requirement_create_controller.py`, `PageKey.REQUIREMENT_CREATE`): the workspace overview "New requirement" action navigates here instead of opening a modal dialog. Left: `components/lifecycle/requirement_draft_form.py` (editable `change_id`, multi-line description, optional goal, summary, profile selector, member repositories) and `components/lifecycle/requirement_draft_proposal_card.py` (agent proposal review card). Right: the parameterized `AgentDock` in discussion mode. The controller keeps one stable Desktop session (`kind="requirement-draft"`) across discussion turns, injects a bounded Desktop-maintained transcript into each one-shot agent prompt (the agent only has read-only instructions and `hek_requirement_propose`), polls session-bound `requirement.draft` requests, and applies proposals only through user action or when the form is pristine. Confirmation runs Core read-only draft validation then `create_requirement`; success marks the request `approved`, clears the local draft, and navigates to requirement detail with a handoff summary (activity card + prefilled continuation prompt). Failure keeps the draft and pending request editable. Drafts are stored only in `<global>/v2/requirement-drafts/<key>.json` (0600, bounded events) via `services/requirement_draft_store.py`; discarding ends the session, rejects any pending draft, and clears local state. Core `requirement.draft` requests are session-bound, reject duplicates (`desktop.draft-busy`), and are cancelled when the session ends. `lifecycle.requirement.create` requires the Desktop channel unconditionally and MCP no longer exposes direct requirement creation (`hek_requirement_create` removed; `hek_requirement_propose` only queues a draft).
- `components/lifecycle/profile_badge.py` shows the pinned profile (or legacy) on requirement views. `components/lifecycle/stage_stepper.py` renders the compact top stage stepper with only the profile's active phases (passed/blocked/pending). `stage_checklist.py` is hidden by default and only renders a detail row when a phase is blocked (diagnostics for the current blocker), keeping the detail workspace compact; `reflection_panel.py` renders design/review reflection status (ok/missing/invalid/stale/pending) and paths, while `profile_rules_card.py` summarises simple/legacy rules.
- `components/lifecycle/upgrade_profile_dialog.py` confirms one-way upgrades (`simple → standard`, `standard → strict`); `RequirementDetailController` calls `LifecycleService.plan_workflow_upgrade` then `apply_workflow_upgrade` with sequence tokens and refreshes the requirement on success; failed plans keep the dialog open with diagnostics and never change the displayed profile.
- `components/lifecycle/agent_dock.py` is the right-hand agent collaboration panel: structured events (`user`, `agent`, `activity`, `question`, `approval`, `gate`, `error`, `thinking`) render cards; it emits `send_requested`, `quick_prompt_requested`, `option_selected`, `action_requested`, `stop_requested`, `terminal_toggle_requested` and never calls services or spawns processes itself.
- `components/lifecycle/agent_terminal_dialog.py` (non-modal `TerminalPanel` host) shows raw agent CLI output; `AgentSessionController` creates a Desktop session (`kind="requirement"`) for the agent PTY, polls session-bound `user.prompt` requests and renders inline question cards, launches the agent CLI with requirement/profile/stage context, streams the terminal's ANSI-free rendered transcript (latest 30 lines, `TerminalWidget.transcript_text`) into a live output block inside the agent feed via `AgentDock.start_agent_output` / `set_agent_output` / `finish_agent_output`, and appends validation/gate feedback events to the dock. Primary completion/reply sync is MCP-driven: the agent calls `hek_agent_reply` at the end of each turn, Core validates the Desktop session and emits an `agent.reply` project event (`services/core` → `engine/desktop_requests.py::publish_agent_reply`), and `AgentSessionController.handle_event` appends the authoritative answer card, marks the turn done, and stops the still-idle interactive CLI process; terminal transcript extraction (`services/agent_output.py::extract_final_answer`) remains the fallback when an agent cannot call the MCP tool. Approvals remain on the existing GUI-only `RequestDialog` flow; agents never receive profile selection or approval rights.
- Agent CLIs render their own permission/choice menus inside the PTY (OpenCode numbered field menus, Claude Code numbered prompts, Codex yes/no `(y)`/`(esc)` prompts, Gemini/Cursor inline `[y/n]`). `services/terminal_prompt.py::parse_terminal_prompt` parses that screen into a `TerminalPrompt` with options and the exact key sequence for each option; `components/lifecycle/agent_prompt_dialog.py` (`AgentPromptDialog`) mirrors it as a native modal dialog (`option_selected`, `terminal_requested`) and `RequirementDetailController` sends the chosen keys back to the agent terminal, suppresses duplicate re-open until the prompt clears, and offers an "answer in terminal" fallback. This path is agent-agnostic and coexists with structured `user.prompt` (`hek_ask_user`) cards.

## Application icon

- Master SVG: `hek-desktop/src/hek_desktop/assets/icons/hek.svg`; generated PNG/ICO/ICNS live in `assets/icons/app/` and are built by `scripts/build_app_icon.py` (PySide6 + Pillow, committed outputs).
- `theme.app_icon()` loads the multi-size PNG set into a `QIcon`; `app.py` sets it on `QApplication` and `MainWindow` sets it on the window. Windows/macOS PyInstaller packaging uses the bundled `hek.ico` / `hek.icns`.
