## ADDED Requirements

### Requirement: Requirement Draft Contract

Core SHALL define a versioned `requirement-draft.v1` contract for the structured draft proposed before a requirement exists. The contract MUST require a valid proposed `change_id`, non-empty `description`, non-empty `summary`, and MAY include `goal`, a non-binding suggested `profile`, `workspace_id`, and `member_paths`; unknown fields MUST be rejected. Length and path semantics MUST be validated in Core beyond the structural contract.

#### Scenario: Valid structured draft

- **WHEN** an agent submits a draft containing `change_id`, `description`, `summary`, optional `goal`, an optional `profile` from `simple|standard|strict`, and optional `member_paths`
- **THEN** the draft validates against `requirement-draft.v1` and no field is treated as a pinned workflow profile

#### Scenario: Invalid draft fields

- **WHEN** a draft contains an invalid `change_id` (for example Chinese text, `archive`, `..`, or a trailing `.`), an unknown profile, an unknown field, or an unbounded field length
- **THEN** validation fails with `requirement.draft-invalid` and no file or directory is created

### Requirement: Draft Validation and Preview

Core SHALL expose a read-only requirement draft validation and preview operation that reuses the same identity, workflow profile, workspace membership, OpenSpec readiness, and collision checks as requirement creation. It MUST NOT write any project file, directory, request record, or governance file.

#### Scenario: Preview resolves single-project draft

- **WHEN** a valid draft for a single project is validated through `validate_requirement_draft` or `lifecycle.requirement.draft`
- **THEN** the response returns status ok, the normalized proposed `change_id`, effective schema derived from the suggested or selected profile, active profile rules, and an empty member plan without creating `openspec/changes/<id>`

#### Scenario: Preview resolves multi-repo members

- **WHEN** a valid draft selects non-primary workspace members
- **THEN** the preview returns the coordinator change id plus each member unit id, derived member change id, and path, and validates membership and identity without writing anything

#### Scenario: Draft conflicts are detected before confirmation

- **WHEN** a draft targets an already existing coordinator or member change directory, an uninitialized project, an invalid member path, a member outside the workspace, or `simple` with member projects
- **THEN** validation returns blocked diagnostics including `requirement.draft-conflict` or the existing dedicated error code, and the user can edit the draft before creating

### Requirement: Session-Bound Draft Proposal Queue

The Core desktop request queue SHALL support a `requirement.draft` operation bound to a valid Desktop session, and MCP SHALL expose `hek_requirement_propose` to validate a draft and enqueue it for the active session. Manual CLI sessions MUST be rejected with `desktop.channel-unavailable`. The queue MUST reject a second pending draft from the same session until the first is resolved, and ending the session MUST cancel pending drafts for that session.

#### Scenario: Agent proposes draft inside Desktop session

- **WHEN** an agent running in a valid Desktop-launched session calls `hek_requirement_propose` with a valid draft
- **THEN** a pending `requirement.draft` request is recorded under the global requests directory with the session id and a created event, and the tool returns its request id and pending status without creating the requirement

#### Scenario: Manual CLI cannot propose drafts

- **WHEN** a manually launched CLI agent calls `hek_requirement_propose` without desktop session environment variables
- **THEN** the call fails with `desktop.channel-unavailable` and no request is created

#### Scenario: Pending draft deduplication and cleanup

- **WHEN** the same Desktop session already has a pending `requirement.draft` request and proposes another, or the session ends while a draft is pending
- **THEN** the second proposal is rejected with `desktop.draft-busy`, and ending the session transitions the pending draft to `cancelled`

#### Scenario: Draft decision statuses

- **WHEN** Desktop confirms a draft by creating the requirement, rejects it, or records a failed result
- **THEN** `decide_request` accepts `approved` (with creation result fields), `rejected`, or `failed` for `requirement.draft`, and rejects malformed results or decisions from a non-pending state

### Requirement: Creation Channel Isolation

Requirement creation SHALL remain a Desktop-confirmed operation. The `lifecycle.requirement.create` API method MUST require the Desktop channel regardless of whether `profile` is supplied, and the MCP tool surface MUST NOT expose `hek_requirement_create`. A draft's `profile` field MUST be treated only as a suggestion; the actual profile MUST be selected by the Desktop user and pinned through the existing Desktop channel path with `selected_by: desktop-gui`.

#### Scenario: Non-desktop creation rejected

- **WHEN** a JSON-RPC caller invokes `lifecycle.requirement.create` without the Desktop channel, with or without `profile`
- **THEN** the call is rejected with the existing desktop-channel error (`retcode -32001`) and no change directory is created

#### Scenario: Agent cannot create requirements through MCP

- **WHEN** the MCP tool list is inspected
- **THEN** `hek_requirement_propose` is present and `hek_requirement_create` is absent, and an agent cannot create a requirement or write governance control files through HEK MCP tools

#### Scenario: Desktop profile selection remains authoritative

- **WHEN** a draft suggests `simple` or `strict` and the user confirms another profile in the creation page
- **THEN** Core creates the requirement with the user-selected profile and schema, pins `workflow.selected_by` as `desktop-gui`, and ignores the draft suggestion

### Requirement: Discussion Session Continuity

A requirement creation discussion SHALL keep one stable Desktop session across multiple user turns and maintain bounded conversation history in Desktop so each one-shot agent invocation receives prior context. The Desktop controller MUST prevent concurrent sends while a turn is running and MUST terminate the agent process and end the session on leave, creation success, or explicit discard.

#### Scenario: Multi-turn discussion keeps session and context

- **WHEN** the user sends a second message in the same discussion after the first agent turn completes
- **THEN** the agent process is launched with a prompt containing the bounded prior conversation and draft context, using the same `HEK_DESKTOP_SESSION_ID`/token environment as the first turn, and no request session is rotated

#### Scenario: Busy guard and stop

- **WHEN** a turn is running and the user attempts another send or triggers stop
- **THEN** additional sends are ignored until the turn finishes or is stopped, and stop terminates the terminal process, ends the session, and leaves the page reusable

### Requirement: Local Draft Persistence without Repository Mutation

Discussion events, editable draft fields, and handoff text SHALL be persisted only in Desktop-local state outside project repositories, and requirement confirmation SHALL be the first action that writes repository files. The local draft store MUST use per-workspace keys, restrict file permissions, bound stored event history, and clear the draft after successful creation or explicit discard.

#### Scenario: Discussion does not touch repositories

- **WHEN** the user discusses and edits a draft before confirming creation, including canceling or leaving the page
- **THEN** no files are created or modified under `openspec/changes/`, `.hek/`, or project git working trees, and the local draft can be restored for the same workspace

#### Scenario: Successful creation clears the local draft

- **WHEN** the user confirms creation and `create_requirement` succeeds
- **THEN** the local draft file for that workspace is removed, the pending `requirement.draft` request is marked `approved` with the creation result, and subsequent navigation does not resurrect the draft

### Requirement: Draft Confirmation Creates the Requirement

The creation page SHALL present the agent suggestion as an editable proposal rather than auto-creating. On user confirmation, Desktop MUST run draft validation, then invoke the existing Core requirement creation with the user-edited fields (`change_id`, `description`, optional `goal`, selected `profile`, `member_paths`, and `workspace_id`). On validation or creation failure the page MUST keep the draft editable and display diagnostics; on success it MUST navigate to the requirement detail page with the confirmed summary as handoff.

#### Scenario: User edits and confirms a proposed draft

- **WHEN** the user applies an agent proposal, changes the `change_id` or profile in the form, and clicks create
- **THEN** Desktop validates the edited draft, creates the requirement with the edited values, records the outcome on the draft request, and navigates to the new requirement detail

#### Scenario: Creation failure remains retryable

- **WHEN** creation fails, is blocked by a conflict, or the OpenSpec adapter is unavailable
- **THEN** the creation page remains open with the edited draft and diagnostics, the pending draft request is not marked approved, and the user can fix fields and retry or discard

#### Scenario: Confirmed summary handed off without preseeded artifacts

- **WHEN** requirement creation succeeds from a confirmed draft
- **THEN** the requirement detail page receives the confirmed summary for its AgentDock handoff (initial activity/summary and prefilled continuation prompt), while `openspec/changes/<id>/` contains only the existing OpenSpec scaffold and governance files and no preseeded `tasks.md` or other artifacts
