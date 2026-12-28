## ADDED Requirements

### Requirement: Core User Prompt Queue Contract
Core SHALL provide a durable `user.prompt` desktop request operation in `desktop_requests` that stores a validated prompt record in the global HEK request queue and supports `pending`, `answered`, `cancelled`, `expired`, and `failed` statuses without writing into the project repository.

#### Scenario: Create confirm/single/multi prompt
- **WHEN** a Desktop session creates a `user.prompt` request with `kind` in `confirm`, `single`, or `multi`
- **THEN** Core validates title, message, options, defaults, and selection constraints, persists the record with `status: pending`, and emits a `desktop_request` event

#### Scenario: Invalid prompt rejected
- **WHEN** a prompt uses an unsupported `kind`, duplicate option ids, invalid selection bounds, an unknown `min_selected`/`max_selected`, or oversized fields
- **THEN** Core rejects the request with `request.params-invalid` and writes no queue record

#### Scenario: Prompt result stored
- **WHEN** the Desktop host answers a `confirm` prompt or submits a valid `single`/`multi` selection
- **THEN** Core transitions the request to `answered` with a structured result containing `kind` and the confirmed or selected option ids, and records the Desktop actor

#### Scenario: Cancel and timeout
- **WHEN** the user cancels the prompt, the owning session ends, or the prompt passes its expiration time while still pending
- **THEN** Core transitions the request to `cancelled` or `expired`, stores no automatic selection, and emits a decision event

#### Scenario: Operation-specific decision statuses
- **WHEN** a caller attempts to set an invalid status for the request operation (for example `approved` on a `user.prompt` or `answered` on `approval.apply`)
- **THEN** Core rejects the transition with `request.status-invalid` and leaves the record unchanged

### Requirement: Desktop Session Binding and Manual CLI Isolation
Core SHALL register short-lived Desktop terminal sessions under the global HEK directory and SHALL allow `user.prompt` creation only from a valid active Desktop session matching the project root; manual CLI sessions MUST receive `desktop.channel-unavailable` by default.

#### Scenario: Desktop-launched terminal session can prompt
- **WHEN** Desktop starts an onboarding, upgrade, or future terminal session and injects valid `HEK_DESKTOP_SESSION_ID` and `HEK_DESKTOP_SESSION_TOKEN` environment variables into the PTY
- **THEN** HEK MCP in the Agent process validates the session against the active global session record and may create `user.prompt` requests for that project root

#### Scenario: Manual CLI session is isolated by default
- **WHEN** a user runs an Agent CLI manually without a valid Desktop session environment or active session record
- **THEN** `hek_ask_user` returns `desktop.channel-unavailable` without creating a pending request, blocking, or opening a Desktop dialog

#### Scenario: Session lifecycle cleanup
- **WHEN** the Desktop terminal session stops, the wizard/dialog closes, or the session record is removed
- **THEN** pending `user.prompt` requests bound to that session transition to `cancelled`, the session record is removed, and further prompt creation for that session fails with `desktop.channel-unavailable`

#### Scenario: Future project-level opt-in extension point
- **WHEN** a future project setting explicitly enables manual CLI Desktop prompts
- **THEN** the session validation path can accept the opted-in project without changing the prompt queue schema, dialog components, or MCP tool contract

### Requirement: MCP User Prompt Tool
HEK MCP SHALL expose `hek_ask_user` to create `user.prompt` requests from the current Agent environment and SHALL expose status, list, and cancel operations that return structured prompt records.

#### Scenario: Agent asks user with single choice
- **WHEN** an Agent calls `hek_ask_user` with `kind: single`, title, message, and option list from a valid Desktop session
- **THEN** MCP returns an ok envelope containing the pending request id and prompt metadata, and the Agent can poll `hek_desktop_request_status` for the result

#### Scenario: Agent asks multiple selection with constraints
- **WHEN** an Agent calls `hek_ask_user` with `kind: multi`, options, `min_selected`, and `max_selected`
- **THEN** MCP validates and preserves those constraints and the Desktop dialog enforces them before answering

#### Scenario: Unavailable channel returns structured error
- **WHEN** `hek_ask_user` is called outside a valid Desktop session
- **THEN** MCP returns a blocked envelope with `error_code: desktop.channel-unavailable` and does not create a request

#### Scenario: Status and cancel support prompt lifecycle
- **WHEN** the Agent queries or cancels a `user.prompt` request with the existing desktop request tools
- **THEN** status returns the current prompt status/result and cancel moves a pending prompt to `cancelled` with a decision event

### Requirement: Desktop Native Choice Dialog and Terminal Host
Desktop SHALL render `user.prompt` requests as native dialogs with radio controls for `single`, checkboxes for `multi`, and confirm/cancel actions for `confirm`, and SHALL host request consumption inside the active Desktop terminal surface as well as existing pending-request flows.

#### Scenario: Onboarding or upgrade terminal asks user
- **WHEN** an Agent running inside a modal onboarding wizard or upgrade dialog creates a `user.prompt` request
- **THEN** the dialog's prompt host displays the request above the modal terminal window, blocks conflicting prompt requests for that session, and returns the user's choice to the waiting Agent

#### Scenario: Single selection requires a choice
- **WHEN** a `single` prompt has no preselected default
- **THEN** the submit action is disabled until the user selects one option, and the selected option id is written as the answer

#### Scenario: Multi selection validates bounds
- **WHEN** a `multi` prompt has `min_selected` or `max_selected`
- **THEN** the dialog disables submission outside the allowed count and writes all selected option ids in the answer

#### Scenario: Confirm prompt returns explicit boolean
- **WHEN** the user confirms or cancels a `confirm` prompt
- **THEN** the dialog writes `confirmed: true` for confirmation or `cancelled` for cancel, and never auto-confirms

#### Scenario: Timeout and close behavior
- **WHEN** a dialog is open and the request reaches `expires_at`, or the owning terminal dialog closes
- **THEN** the open dialog closes without auto-selection, the request transitions to `expired` or `cancelled`, and the Agent receives that terminal status

### Requirement: Extensible Prompt Protocol and Protected Operation Isolation
The user prompt protocol SHALL dispatch validation, rendering, and result handling by an extensible `kind` registry so future text/form prompt kinds can be added without replacing the queue, session binding, timeout, or MCP lifecycle; `user.prompt` MUST NOT authorize protected operations.

#### Scenario: New kind extension path
- **WHEN** a future prompt kind such as `text` or `form` is added
- **THEN** it extends the Core validator and Desktop renderer registry while reusing the existing `user.prompt` queue record, session host, timeout, cancellation, status, and MCP `hek_ask_user` lifecycle

#### Scenario: Protected operation cannot be performed through a prompt
- **WHEN** an Agent needs approval, onboarding apply, protected Fitness change, or another Desktop-GUI-only protected action
- **THEN** it MUST use the corresponding dedicated protected flow and MUST NOT use `user.prompt` as a substitute

### Requirement: Project Settings Extension Point for Manual CLI
The design SHALL retain a project/engineering setting extension point for enabling Desktop user prompts from manually launched Agent CLI sessions in that project; the initial implementation SHALL NOT expose or implement the writable setting and manual CLI SHALL remain disabled by default.

#### Scenario: Setting absent
- **WHEN** no project setting is present
- **THEN** manual CLI sessions are rejected with `desktop.channel-unavailable`

#### Scenario: Future setting integration
- **WHEN** a later change adds the project setting
- **THEN** only the session validation policy resolves the project-level allow flag while the existing prompt queue, MCP tool, and Desktop dialog contracts remain unchanged
