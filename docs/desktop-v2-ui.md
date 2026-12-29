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
9. **Tests**: UI widget/offscreen tests are intentionally excluded from the
   default suite to keep it fast; cover Qt-free services/controllers with unit
   tests and verify UI changes manually or with ad-hoc offscreen checks.



## Workbench-only UI (no home page)

- The application opens **directly into the workbench**: `PageKey` contains only `WORKSPACE_CHAT`, `MainWindow._startup_navigate()` calls `ProjectHubController.startup(last_workspace_id)`, and `pages/workspace_list_page.py` / the back-to-home button no longer exist. Startup loads persisted global conversations immediately, restores the last active workspace (or the first known workspace), and auto-binds the sole known workspace to an unassigned active conversation when only one project exists.
- `pages/workspace_chat_page.py` (`WorkspaceChatPage`) + `pages/workspace_chat_controller.py` implement the single workbench page: **left** is the persisted conversation history **grouped by working project** (`components/lifecycle/conversation_list.py`, a real two-level `QTreeWidget`: top-level project nodes with chevron/folder icon/count and indented conversation child rows with title, last-message preview and hover/active delete). The whole history sidebar collapses to a 52px rail via its header chevron toggle (tree/title/new button hide, chevron flips to expand and stays pinned at the top) and expands back to 276px. All conversations live in one global v2 store `<global>/v2/conversations/workbench.json` via `services/conversation_store.py`, each carrying `project_path`, `project_name` and `workspace_id`; legacy v1 `<key>.json` files are migrated on first load. **Top bar** shows the workbench/workspace heading, HEK status/version text with a compact 18px refresh icon (swapped for a ring spinner during preflight) and the right-hand action bar (`Markdown documents` toggle, `Settings`). **Center** is the `AgentDock` conversation feed (user/agent/activity/gate/question/stream events; agent replies render Markdown). **Right** is the toggleable `MarkdownReaderPanel` (`components/markdown_reader.py`) listing project `.md`/`.markdown` files and rendering the selected document via `markdown_render.py` + `services/markdown_service.py` (open-source `markdown` when installed, bounded fallback renderer otherwise; relative Markdown links navigate inside the reader).
- **New conversations are configured before creation**: clicking **New conversation** opens the modal `NewConversationDialog` (`components/lifecycle/new_conversation_dialog.py`) instead of creating a conversation immediately. The dialog collects working project (known-project combo + directory browse), Agent (runtime-capable managed agents selectable; config-only agents disabled with tooltip), permission mode and an optional first message. Confirming emits `create_requested(dict)`; `WorkspaceChatController` creates the conversation bound to the selected project, applies the Agent (`agent.select.plan`/`apply` normalization) and permission mode, registers an unregistered directory through `project_directory_selected`, and sends the first message when present. The chat composer keeps its project/permission/Agent selectors for in-conversation and mid-run changes.
- The composer permission-mode selector (`approve-all` / `approve-reads` / `deny-all`) remains editable while a turn is running and applies the new scope to subsequent tool requests without restarting the agent; the Agent selector (`workspaceAgentCombo`) sits next to the send button and runs Core's Desktop-channel `agent.select.plan`/`agent.select.apply` transaction, normalizing HEK MCP configuration and refreshing preflight. Pending tool-permission requests are answered from a prompt inside the composer input area and collapse once resolved.
- `pages/project_hub_controller.py` + `services/preflight_service.py` own workspace scopes and automatic HEK preflight. Preflight runs `PreflightService` (migration → onboarding → kit upgrade → repair → active-agent normalization) for every project in the active scope; failures show a retryable error and keep the chat disabled until a successful refresh. A workspace directory with no Git repositories is treated as a single project candidate (the workspace scope falls back to its root) and a standalone fresh directory is initialized with `git init` before automatic onboarding, while directories inside an existing repository or multi-repo containers are never implicitly initialized. Initial messages from the new-conversation dialog are queued until the project's preflight succeeds and are released after a successful retry, so an Agent never starts against an uninitialized project. `components/settings_dialog.py` + `pages/settings_dialog_controller.py` host global settings in a modal dialog opened from the workbench settings action or `Navigator.open_settings_requested`.

## Workspace scope model (single-repo = N=1)

- A Desktop workspace is still the internal scope record (`WorkspaceScope` in
  `services/scope_service.py`): it owns the project list, the single Core
  workspace-binding sync and the resolved primary project.
- Picking a directory in the workbench composer registers a workspace (reusing
  one for an identical directory path); the workspace record is only the
  storage key for the selected project and is never shown as a separate
  creation form.
- Legacy operation dialogs were previously hosted inside `ProjectHubDialog` and its nested
  dialogs; the only stacked page is the workbench (`PageKey.WORKSPACE_CHAT`).
  `len(projects) == 1` may only decide the Core plan shape (single plan vs
  workspace plan), never dialog visibility or operation scope.
- Workspace-level controllers (`PendingRequestFlow`, `ProjectEventHub`,
  `WorkspaceSettingsController`, `WorkspaceBoardController`, `GatesController`,
  `GitCommitController`, `MigrationController`) are owned by
  `ProjectHubController`. The Desktop GUI no longer hosts requirement pages or
  requirement dialogs; requirement creation happens in the workspace Agent chat
  (user confirms summary and workflow profile, then `hek_requirement_propose`
  with `confirm: true` creates directly), legacy pending `requirement.draft`
  requests are cancelled by `PendingRequestFlow`, and requirement lifecycle APIs
  remain a Core/CLI/MCP capability.
- Adding a member repository happens through `WorkspaceSettingsDialog` →
  `MembersSection` → `AddMemberDialog` (path input → Core `add_member_plan`
  preview → confirm → `apply_member_plan`); uninitialized repositories open
  `OnboardingWizard` with the workspace ID and `primary: false`, preserving the
  existing workspace primary. Workspace records are managed through
  `WorkspaceSettingsDialog` / `WorkspaceService` rather than a home page list.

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

- `components/lifecycle/conversation_list.py` (`ConversationList`) owns the workbench conversation sidebar: header + new-conversation action, two-level project-grouped tree with title, last-message preview and hover/active delete affordance; it emits `new_requested`, `conversation_selected`, `conversation_delete_requested` and never persists state.
- `components/lifecycle/new_conversation_dialog.py` (`NewConversationDialog`) renders the AirUI-styled configuration modal with aligned form rows, semantic status hints and submit feedback; option rows keep a 36px minimum height with row-wide click selection (long agent lists scroll inside the form instead of compressing rows), the default permission mode is selected from construction, and errors show inline under the project field with a short footer hint. It emits `browse_requested` and `create_requested(dict)` and never calls services or persists state. Its scoped QSS lives in `ui/style.py` (`_new_conversation_dialog_qss`).
- `components/markdown_reader.py` (`MarkdownReaderPanel` + `MarkdownView`) is the read-only Markdown document reader: file list, loading/empty/error states, rendered HTML via `markdown_render.py`, and intent signals (`close_requested`, `refresh_requested`, `file_requested`, `link_requested`). `services/markdown_service.py` lists/reads project Markdown files with root containment, size/depth bounds and relative-link resolution; `pages/workspace_chat_controller.py` runs those reads through `async_task.submit` with monotonic sequence tokens.
- `components/lifecycle/agent_dock.py` renders the workspace conversation feed (`user`, `agent`, `activity`, `question`, `gate`, `stream`, `error`, `thinking` cards) and the bottom chat composer (four-line scrollable input plus auxiliary tag/dropdown); agent reply text is rendered as Markdown and Markdown links emit `link_activated`; the permission-mode selector stays enabled while a turn is running and emits `permission_mode_changed`; pending `agent.permission` requests are selected in a permission prompt inside the composer input area (above the text field), while the feed renders permission requests as collapsible cards (collapsed by default, including resolved/cancelled ones, with expand/collapse like tool-call groups); it emits `send_requested`, `quick_prompt_requested`, `auxiliary_action_requested`, `option_selected`, `action_requested`, `stop_requested` and never spawns processes or calls services.
- Runtime permission-scope changes: `AgentSessionController.set_permission_mode` forwards `permission_mode_changed` to the active `DesktopAgentTurn.set_permission_mode` → Core `AgentTurnRunner.set_permission_mode`, which updates the live `TurnRequest.permission_mode` for subsequent tool requests (Claude `can_use_tool` reads it on every call; the ACP driver forwards `set_permission_mode` to `acpx_bridge.mjs`, whose `onPermissionRequest` enforces the live mode). A running turn records a localized activity event when the mode changes; pending permission prompts are still answered normally.
- `components/output_log.py` provides the read-only `OutputLogView` (`QPlainTextEdit` log view) and reusable `OutputLogPanel` (optional header/subtitle and expand toggle) used by onboarding and upgrade flows. `pages/agent_session_controller.py` creates a Desktop session (`kind="workspace"`), runs one turn through Core `engine/agent_runtime` (`DesktopAgentTurn` worker thread + event queue), polls session-bound `user.prompt`/`agent.permission` requests, renders inline choice cards or a native `ChoiceDialog` for text/form prompts, streams structured message/tool/status/error text into the live output block via `AgentDock.start_agent_output` / `set_agent_output` / `finish_agent_output`, and applies driver `TurnResult` as the authoritative final answer.
- Each conversation owns an independent `AgentSessionController` + `pages/conversation_runtime.py::ConversationDock`; switching conversations detaches the visible dock without stopping the previous turn, background turns keep streaming into their persisted events and collect pending question cards, and switching back replays events and resumes any live output block.
- The chat feed (`AgentDock`) shows only user messages, Agent final answers and errors. Every Agent-run operation (streaming output, tool calls, activities, pending questions/permissions, resolved choices, gates, errors) renders in the right-hand `components/session_workspace.py::SessionWorkspacePanel` ("Session workspace") with pinned actionable pending cards, Process filters, and Overview / Workflow / Gates tabs (workflow and gate summaries come from `services/session_insight_service.py`); the panel is toggled from the top bar and yields to the Markdown reader while it is open. Driver status noise (`[status] init`, `[status] thinking_tokens`) is stripped from stream text; HEK MCP governance tool calls (`mcp__hek__*`, `mcp_hek_*`, `hek_*`) and Claude tool-result identifiers (`call_*`, `toolu_*`) are excluded from tool-call events via `services/tool_call_filter.py` at ingestion, recording and rendering (historical events are sanitized on load; Core's Claude driver no longer emits `UserMessage` tool results as tool events); tool calls, resolved question/permission records and gate events render as single-line sections collapsed by default (expand on click, per-conversation state); stream output shows one-line preview collapsed and full text expanded. All scroll content is width-locked to the panel viewport (`_sync_content_width` on resize/show/viewport events) and every wrapped label uses `QSizePolicy.Ignored` horizontal policy (`_wrap_label`) so long unbreakable paths, titles, option labels and stream previews wrap inside cards instead of pushing content beyond the container; rows/tabs use zero horizontal scrollbar. `WorkspaceChatController` routes dock signals, panel option answers, live runtime updates and insight refreshes, and auto-reveals the panel for new pending actions.
- Onboarding `IntegratingStep`/`CompleteStep` and the upgrade result page embed the same `OutputLogPanel`; `AgentRunMonitor` appends structured turn events to it and emits `turn_finished`. No PTY terminal, terminal emulation, or keystroke injection exists in Desktop; the legacy terminal components and their PTY dependencies were removed.
- Agent CLIs run through structured drivers: `claude-agent-sdk` for Claude Code (`can_use_tool` routes permission prompts and built-in `AskUserQuestion` to Desktop), and the embedded `acpx` runtime (ACP) for Gemini CLI/OpenCode via a Node bridge asset (`assets/agent_runtime/acpx_bridge.mjs`) that preserves first-class `session/update`, `session/request_permission` and `elicitation/create` handling; both drivers inject the HEK MCP server into the active session for HEK governance tools only.

## Global font management

- `theme/font_manager.py` owns the global font state (`font` and `font_scale` in `QSettings`, both defaulting to `auto`). Auto mode detects the primary screen's logical resolution, DPI and device pixel ratio and classifies it into `compact` (<1920px, non-HiDPI), `standard` (1080p class), `high` (HiDPI or ≥1440p) and `ultra` (≥3200px at <150% DPI). Compact displays favour system-hinted CJK fonts for crisp small glyphs; standard/high/ultra displays use the bundled MiSans. Auto size scale is 100% for compact/standard, 108% for high and 115% for ultra.
- `theme/fonts.py::make_font` reads the active families and scale from `font_manager`; `ui/style.py` scales fixed QSS `font-size` rules, `markdown_render.py` and `components/output_log.py` follow the same scale. `FontManager.apply()` live-updates the application font, existing widgets (tagged with `hekFontRole` or reverse-matched to `TYPOGRAPHY`), QSS and Markdown without restart; Material Icons and monospace families are preserved (monospace size still scales).
- `components/settings/global_section.py` exposes the **Global Font** card on the Global Settings page with font and font-size dropdowns plus a live resolution/recommendation info line; `pages/settings_dialog_controller.py` persists choices and `MainWindow` restores them on startup. Available font options are filtered to bundled and installed families.

## Application icon

- Master SVG: `hek-desktop/src/hek_desktop/assets/icons/hek.svg`; generated PNG/ICO/ICNS live in `assets/icons/app/` and are built by `scripts/build_app_icon.py` (PySide6 + Pillow, committed outputs).
- `theme.app_icon()` loads the multi-size PNG set into a `QIcon`; `app.py` sets it on `QApplication` and `MainWindow` sets it on the window. Windows/macOS PyInstaller packaging uses the bundled `hek.ico` / `hek.icns`.
