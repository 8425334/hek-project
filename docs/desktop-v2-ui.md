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
   `settings_dialog.py`); pages/controllers only open them and handle their signals. The workspace agent chat is a full stack page (`pages/workspace_chat_page.py`).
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



## Project selection home and operations hub (current UI)

- `pages/workspace_list_page.py` is the project-selection home: it offers a native directory picker (`QFileDialog`) plus a recent-projects list backed by the V2 workspace store. Selecting a directory reuses an existing workspace record for that path or creates one automatically (folder name, generated workspace ID, current OS user) and emits `project_requested`; no runtime/agent environment check blocks selection. Runtime/agent environment tags remain visible at the bottom as non-blocking status with click-to-install actions.
- `pages/workspace_chat_page.py` (`WorkspaceChatPage`, `PageKey.WORKSPACE_CHAT`) + `pages/workspace_chat_controller.py` implement the workspace workbench navigated to from the home page (or `--workspace`) instead of a modal dialog: **left** is the persisted conversation history (`components/lifecycle/conversation_list.py`, new conversation + switchable conversations with title and last-message preview stored in `<global>/v2/conversations/<workspace-key>.json` via `services/conversation_store.py`); **top-left** shows the Project selector alongside an Agent selector (populated from managed agent labels; changing it stops the current turn, runs Core's Desktop-channel `agent.select.plan`/`agent.select.apply` transaction to write `.hek/project/agent-policy.yaml` and normalize the chosen agent's HEK MCP configuration, pins the selected agent for subsequent `AgentSessionController` turns bound to the Desktop session env/HEK MCP, and refreshes HEK preflight; failed selection reverts the combo), then the HEK status/version text with a compact 18px refresh icon button directly to its right (while HEK preflight/loading runs the refresh button is swapped for a standard ring spinner; no "checking" text is shown, and manual refresh runs in the background without disabling the workspace page or chat); **top-right** is the action bar (`Markdown documents` toggle, `Settings`, back — clicking back closes the workspace session and navigates to `PageKey.WORKSPACE_LIST`); **center** is the `AgentDock` conversation feed (user/agent/activity/gate/question/stream events; agent replies render Markdown); **right** is the toggleable `MarkdownReaderPanel` (`components/markdown_reader.py`) listing project `.md`/`.markdown` files and rendering the selected document with the open-source `markdown` package (`markdown>=3.5`, `markdown_render.py` + `services/markdown_service.py`; bounded, root-contained reads, relative Markdown links navigate inside the reader, and agent-chat Markdown links open the matching document); **bottom-center** is the chat composer owned by `AgentDock` — a four-line scrollable multiline input (Enter sends, Shift+Enter inserts a newline); clicking the input opens an anchored auxiliary-actions popup card with requirement creation, requirement exploration and code analysis, which prefills the matching task prompt. Sending a message runs the workspace agent via `AgentSessionController` (`session_kind="workspace"`, persistent session, bounded transcript prompt) and persists events and the first-message conversation title back to the store. HEK preflight runs on background worker threads (multiple projects in parallel) after the workspace scope is bound, so the page, conversation list and chat composer stay enabled while HEK detection/refresh is in progress; a normal ring spinner replaces the refresh button until it completes.
- `pages/project_hub_controller.py` + `services/preflight_service.py` own workspace loading and automatic HEK preflight. The manual `ProjectHubDialog` and its maintenance/configuration action buttons were removed; before binding/enabling the chat, every project in the workspace scope runs `PreflightService` (migration with automatic confirmations → onboarding with inferred defaults → kit upgrade → repair → active-agent normalization). Failures show a retryable error and keep the chat disabled until a successful refresh.
- `components/settings_dialog.py` + `pages/settings_dialog_controller.py` host global settings (language, agent working language, theme and General Gates) in a modal dialog opened from the home settings icon, the hub, or `Navigator.open_settings_requested`.

## Workspace scope model (single-repo = N=1)

- A Desktop workspace is still the internal scope record (`WorkspaceScope` in
  `services/scope_service.py`): it owns the project list, the single Core
  workspace-binding sync and the resolved primary project.
- The home page registers a workspace (reusing one for an identical directory
  path) when the user picks a project directory; the workspace record is only
  the storage key for the selected project and is never shown as a separate
  creation form.
- Legacy operation dialogs were previously hosted inside `ProjectHubDialog` and its nested
  dialogs; the only stacked page is the project-selection home page
  (`PageKey.WORKSPACE_LIST`). `len(projects) == 1` may only decide the Core
  plan shape (single plan vs workspace plan), never dialog visibility or
  operation scope.
- Workspace-level controllers (`PendingRequestFlow`, `ProjectEventHub`,
  `WorkspaceSettingsController`, `WorkspaceBoardController`, `GatesController`,
  `GitCommitController`, `MigrationController`) are owned by
  `ProjectHubController`. The Desktop GUI no longer hosts requirement pages or
  requirement dialogs; requirement lifecycle APIs remain a Core/CLI/MCP
  capability.
- Adding a member repository happens through `WorkspaceSettingsDialog` →
  `MembersSection` → `AddMemberDialog` (path input → Core `add_member_plan`
  preview → confirm → `apply_member_plan`); uninitialized repositories open
  `OnboardingWizard` with the workspace ID and `primary: false`, preserving the
  existing workspace primary. Home rows keep the remove-recent-project flow
  with an opt-in directory deletion checkbox.

## Maintenance dialog

- `components/maintenance/` contains `DiagnosticCard`, `BackupRow`, `RestoreConfirmDialog` and `MaintenanceDialog`.
- The legacy maintenance action is no longer exposed; `PreflightService` runs Core repair diagnose/apply automatically during workspace preflight, while `MaintenanceDialog` remains an internal component that only renders state, emits intent signals (`refresh_requested`, `restore_requested`, `cancel_requested`) and copies remedies to the clipboard.
- Restore always goes through the diff confirmation dialog; long-running loads/restores show indeterminate progress and a Cancel action that discards stale results.

## Git commit dialog

- `components/git_commit_dialog.py` renders repository status, file checklist, diff preview, commit message and result/error state; it only emits intent signals (`refresh_requested`, `diff_requested`, `commit_requested`, `cancel_requested`).
- `pages/git_commit_controller.py` owns Core `GitService` calls with `async_task.submit` and sequence tokens; the manual `ProjectHubDialog` Git entry was removed (the controller/dialog remain internal).
- Commits are per repository, respect hooks, never push and never use `--no-verify`.

## Workspace board dialog

- `components/board/` contains `BoardUnitCard` and `WorkspaceBoardDialog`; the dialog renders the Core board projection (plan, members, contracts, diagnostics, session entry) and only emits intent signals (`refresh_requested`, `page_requested`, `cancel_requested`).
- `pages/board_controller.py` loads `board` + `session.build_session` via `BoardService` with sequence tokens; its manual `ProjectHubDialog` entry was removed. The board never writes OpenSpec artifacts or introduces a second state authority.

## Desktop user prompt dialog and structured prompt host

- `components/desktop_requests/choice_dialog.py` renders `user.prompt`/`agent.permission` requests with a native Desktop dialog: `confirm`, `single` (radio) and `multi` (checkbox with min/max constraints); future prompt kinds extend the dialog's body-builder registry (`kind` dispatch) without changing the queue, MCP lifecycle or host.
- `components/desktop_requests/prompt_host.py` is a reusable per-session host used by structured agent-running dialogs (`OnboardingWizard`, `UpgradeDialog`). It filters pending `user.prompt` and `agent.permission` requests by session id, shows at most one dialog per session, writes `answered`/`cancelled`/`expired` through `DesktopRequestService`, and never auto-selects an option.
- Desktop agent sessions create a short-lived session record under `<global>/desktop-sessions/` and pass `HEK_DESKTOP_SESSION_ID` / `HEK_DESKTOP_SESSION_TOKEN` to the structured driver process. The Core permission/user-prompt brokers validate the session; ACP elicitation/permission and Claude `AskUserQuestion`/`can_use_tool` map into those queues, while legacy MCP communication tools `hek_ask_user`/`hek_agent_reply` were removed; manual CLI sessions do not get Desktop UI prompts by default and `PendingRequestFlow` ignores session-bound requests.
- `user.prompt` carries business choices and `agent.permission` carries structured tool approval (allow once / always allow / deny); onboarding apply and protected controls remain on their dedicated GUI-only flows.

## Agent normalization request dialog

- `pages/request_flow.py` (owned by `ProjectHubController`) aggregates MCP-orchestrator-generated `agent.normalize` requests with other pending requests; `components/desktop_requests/dialog.py` renders the per-agent grouped findings (agent/category/status/target, never raw file contents) with localized title/subtitle and Confirm/Ignore actions, explaining that Ignore applies only to the current HEK version and that a later HEK version update will prompt again.
- `services/desktop_request_service.py` executes confirmed `agent.normalize` requests through Core Desktop channel calls `agent.normalize.plan` (request fingerprint as `expected_fingerprint`) and `agent.normalize.apply(confirm=true)`; it records the request `approved` with plan/receipt summary, or `failed` with diagnostics on `agent.drift-changed`/`agent.normalize-failed`; `agent.normalized` events refresh the workspace scope and the completion status uses `desktop_request.completed_agent_normalize`.
- Desktop agent selection, environment probing, onboarding wizard and agent session launch consume the Core agent descriptor/runtime metadata (`services/agent_cli.py`, `services/agent_runtime.py`, `services/environment_service.py`, `services/onboarding_service.py`, `components/onboarding/wizard.py`, `pages/agent_session_controller.py`); `components/tool_icons.py` keeps only the id→icon asset mapping with fallback.

## Migration dialog

- `components/migration_dialog.py` + `pages/migration_controller.py` implement the one-time 1.x → 2.x migration flow: preflight → manual confirmations (checkboxes) → plan preview → apply → optional rollback. The dialog only emits intent signals (`preflight_requested`, `plan_requested`, `apply_requested`, `rollback_requested`, `cancel_requested`).
- Workspace preflight (`PreflightService` → `MigrationService`) migrates legacy projects automatically with all automatic confirmations and reloads the scope afterwards; the manual `ProjectHubDialog` Migrate HEK entry was removed.

## Workspace settings dialog

- `components/workspace_settings/` contains `WorkspaceSettingsDialog` with `BasicInfoSection`, `MembersSection` and `PreferencesSection` (embedded `GatesConfigPanel(scope="workspace")`); sections only render state and emit intent signals (`save_requested`, `resync_requested`, `path_relocate_requested`, `add_requested`, `remove_requested`, `set_primary_requested`, `agent_language_selected`, gate panel signals).
- `pages/workspace_settings_controller.py` orchestrates `WorkspaceSettingsService`, `WorkspaceService`, `MembershipService`, `WorkspaceBindingService` and `WorkspaceGatesController` with `async_task.submit` + monotonic sequence tokens; the manual `ProjectHubDialog` workspace-settings entry was removed (the controller/dialog remain internal).
- `SettingsDialog` keeps a read-only `WorkspaceSettingsSection` guide; the read-only project details entry (`DetailsDialog`) remains separate from the writable settings dialog.

## Agent chat and prompt dialogs

- `components/lifecycle/conversation_list.py` (`ConversationList`) owns the workbench conversation sidebar: header + new-conversation action, `FitListWidget` rows with title, last-message preview and hover/active delete affordance; it emits `new_requested`, `conversation_selected`, `conversation_delete_requested` and never persists state.
- `components/markdown_reader.py` (`MarkdownReaderPanel` + `MarkdownView`) is the read-only Markdown document reader: file list, loading/empty/error states, rendered HTML via `markdown_render.py`, and intent signals (`close_requested`, `refresh_requested`, `file_requested`, `link_requested`). `services/markdown_service.py` lists/reads project Markdown files with root containment, size/depth bounds and relative-link resolution; `pages/workspace_chat_controller.py` runs those reads through `async_task.submit` with monotonic sequence tokens.
- `components/lifecycle/agent_dock.py` renders the workspace conversation feed (`user`, `agent`, `activity`, `question`, `gate`, `stream`, `error`, `thinking` cards) and the bottom chat composer (four-line scrollable input plus auxiliary tag/dropdown); agent reply text is rendered as Markdown and Markdown links emit `link_activated`; the permission-mode selector stays enabled while a turn is running and emits `permission_mode_changed`; pending `agent.permission` requests are selected in a permission prompt inside the composer input area (above the text field), while the feed renders permission requests as collapsible cards (collapsed by default, including resolved/cancelled ones, with expand/collapse like tool-call groups); it emits `send_requested`, `quick_prompt_requested`, `auxiliary_action_requested`, `option_selected`, `action_requested`, `stop_requested` and never spawns processes or calls services.
- Runtime permission-scope changes: `AgentSessionController.set_permission_mode` forwards `permission_mode_changed` to the active `DesktopAgentTurn.set_permission_mode` → Core `AgentTurnRunner.set_permission_mode`, which updates the live `TurnRequest.permission_mode` for subsequent tool requests (Claude `can_use_tool` reads it on every call; the ACP driver forwards `set_permission_mode` to `acpx_bridge.mjs`, whose `onPermissionRequest` enforces the live mode). A running turn records a localized activity event when the mode changes; pending permission prompts are still answered normally.
- `components/output_log.py` provides the read-only `OutputLogView` (`QPlainTextEdit` log view) and reusable `OutputLogPanel` (optional header/subtitle and expand toggle) used by onboarding and upgrade flows. `pages/agent_session_controller.py` creates a Desktop session (`kind="workspace"`), runs one turn through Core `engine/agent_runtime` (`DesktopAgentTurn` worker thread + event queue), polls session-bound `user.prompt`/`agent.permission` requests, renders inline choice cards or a native `ChoiceDialog` for text/form prompts, streams structured message/tool/status/error text into the live output block via `AgentDock.start_agent_output` / `set_agent_output` / `finish_agent_output`, and applies driver `TurnResult` as the authoritative final answer.
- Onboarding `IntegratingStep`/`CompleteStep` and the upgrade result page embed the same `OutputLogPanel`; `AgentRunMonitor` appends structured turn events to it and emits `turn_finished`. No PTY terminal, terminal emulation, or keystroke injection exists in Desktop; the legacy terminal components and their PTY dependencies were removed.
- Agent CLIs run through structured drivers: `claude-agent-sdk` for Claude Code (`can_use_tool` routes permission prompts and built-in `AskUserQuestion` to Desktop), and the embedded `acpx` runtime (ACP) for Gemini CLI/OpenCode via a Node bridge asset (`assets/agent_runtime/acpx_bridge.mjs`) that preserves first-class `session/update`, `session/request_permission` and `elicitation/create` handling; both drivers inject the HEK MCP server into the active session for HEK governance tools only.

## Application icon

- Master SVG: `hek-desktop/src/hek_desktop/assets/icons/hek.svg`; generated PNG/ICO/ICNS live in `assets/icons/app/` and are built by `scripts/build_app_icon.py` (PySide6 + Pillow, committed outputs).
- `theme.app_icon()` loads the multi-size PNG set into a `QIcon`; `app.py` sets it on `QApplication` and `MainWindow` sets it on the window. Windows/macOS PyInstaller packaging uses the bundled `hek.ico` / `hek.icns`.
