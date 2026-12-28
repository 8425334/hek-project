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

## Approval configuration dialog

- `components/approval_config_dialog.py` edits `approval.yaml` text and only emits intent signals (`plan_requested`, `apply_requested`, `refresh_requested`, `cancel_requested`); it mirrors the Core Plan → Confirm → Apply flow (preview invalidates on edit, apply disabled until a fresh preview).
- `pages/approval_config_controller.py` calls `ApprovalConfigService` (Core `plan_approval_config` / `apply_stored_plan`) with sequence tokens; Project Detail's `verified_user` header action opens it.
- The dialog is the only GUI path for approval configuration changes; direct agent edits to `.hek/project/approval.yaml` stay blocked (protected control path).

## Migration dialog

- `components/migration_dialog.py` + `pages/migration_controller.py` implement the one-time 1.x → 2.x migration flow: preflight → manual confirmations (checkboxes) → plan preview → apply → optional rollback. The dialog only emits intent signals (`preflight_requested`, `plan_requested`, `apply_requested`, `rollback_requested`, `cancel_requested`).
- Project Detail shows the `upgrade` header action (`projectMigrateButton`) only when `MigrationService.needs_migration(project.path)` is true, and reloads the project after apply/rollback.

## Workspace settings dialog

- `components/workspace_settings/` contains `WorkspaceSettingsDialog` with `BasicInfoSection`, `MembersSection` and `PreferencesSection` (embedded `GatesConfigPanel(scope="workspace")`); sections only render state and emit intent signals (`save_requested`, `resync_requested`, `path_relocate_requested`, `add_requested`, `remove_requested`, `set_primary_requested`, `agent_language_selected`, gate panel signals).
- `pages/workspace_settings_controller.py` orchestrates `WorkspaceSettingsService`, `WorkspaceService`, `MembershipService`, `WorkspaceBindingService` and `WorkspaceGatesController` with `async_task.submit` + monotonic sequence tokens; Workspace Overview's `tune` header action (`workspaceSettingsButton`) opens the dialog and reloads the scope on `workspace_changed`.
- The Settings page `WorkspaceSettingsSection` stays a read-only guide pointing to the overview entry; the read-only info entry (`DetailsDialog`) remains separate from the writable settings dialog.

## Application icon

- Master SVG: `hek-desktop/src/hek_desktop/assets/icons/hek.svg`; generated PNG/ICO/ICNS live in `assets/icons/app/` and are built by `scripts/build_app_icon.py` (PySide6 + Pillow, committed outputs).
- `theme.app_icon()` loads the multi-size PNG set into a `QIcon`; `app.py` sets it on `QApplication` and `MainWindow` sets it on the window. Windows/macOS PyInstaller packaging uses the bundled `hek.ico` / `hek.icns`.
