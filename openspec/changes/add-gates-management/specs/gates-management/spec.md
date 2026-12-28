## ADDED Requirements

### Requirement: Settings General Gates Management Entry
The Desktop Settings window SHALL provide a "General Gates" (`通用门禁`) navigation section that lists the built-in gate catalog grouped by `common`, `frontend` and `backend`, allows filtering/searching by group, stack, category and status, shows gate metadata/parameter/dependency information, and lets the user configure global default enable/disable, tier, hard gate and typed parameters for built-in gates.

#### Scenario: Open General Gates from Settings
- **WHEN** the user opens Settings and selects the General Gates section
- **THEN** the window shows the global gate configuration summary and the built-in gate list with each gate's effective default state, source and editable fields

#### Scenario: Disable a built-in gate globally
- **WHEN** the user turns off enabled for a built-in gate in General Gates and previews the change
- **THEN** Core plans a global `gates.yaml` change through `gates.plan` equivalent, validates parameters/dependencies, and returns a preview or a blocking diagnostic with the required approval details

#### Scenario: Parameter editing follows manifest types
- **WHEN** a gate parameter is declared as integer, number, boolean, string, `list[string]` or `list[integer]`
- **THEN** the editor renders the matching control, rejects out-of-range/invalid values before planning, and supports restoring the manifest/preset default

### Requirement: Project Custom Gates Management Entry
The Project Detail page SHALL provide a gates entry for initialized projects that opens the project gates management dialog, where the user can view effective gates (merged built-in + global + project layers, with source labels), edit project-level enable/disable overrides, and perform full create/edit/delete/enable operations on project `custom_gates` in `.hek/project/gates.yaml`.

#### Scenario: Full custom gate CRUD
- **WHEN** the user creates a custom gate with a valid `custom.*` id, edits its command/pattern/stages/tier/hard_gate/path_scope/params, disables it, and later deletes it
- **THEN** each mutation is reflected in the draft, previewed through the plan flow, persisted only after apply, and the effective gate list reflects the result

#### Scenario: Enable or disable a custom gate
- **WHEN** the user toggles enabled on an existing custom gate
- **THEN** the draft marks the gate disabled/enabled, preview shows the diff and `gates.plan`-equivalent plan, and after apply gate runs exclude/include that gate

#### Scenario: Invalid custom gate is rejected
- **WHEN** a custom gate id does not match `custom.<lowercase...>`, duplicates an existing id, or required fields are invalid
- **THEN** the dialog reports field-level validation errors and does not call apply

#### Scenario: Uninitialized project has no gates entry
- **WHEN** the Project Detail page shows an uninitialized project
- **THEN** the project gates entry is hidden, while the initialized project entry remains available

### Requirement: Transactional Gate Configuration Changes
All gate configuration mutations SHALL go through a Core-bound plan (`plan_id` snapshot binding), explicit user confirmation, apply and receipt; the Desktop MUST NOT write `.hek/project/gates.yaml` or the global gates config directly.

#### Scenario: Apply valid project gate change
- **WHEN** the user confirms a valid previewed project gate change
- **THEN** Desktop calls apply with the `plan_id`, Core writes the config with backup/receipt, an event `gates.updated` is emitted, and the dialog reloads the overview

#### Scenario: Plan is stale or replayed
- **WHEN** the underlying config/catalog changes between plan and apply or an already consumed `plan_id` is applied again
- **THEN** Core fails closed with the existing plan conflict/error status and the UI shows the error and requires a new preview

#### Scenario: Global and project layers remain separate
- **WHEN** the user edits General Gates in Settings
- **THEN** only `<global HEK dir>/gates-config/gates.yaml` is planned/applied and no project repository file is written; project custom gates remain stored only in `.hek/project/gates.yaml`

### Requirement: High-Risk Gate Configuration Approval
High-risk gate changes (disabling a default hard gate, relaxing `hard_gate` from true to false, relaxing numeric thresholds such as `minimum_percent`/max limits, or declaring dependency-breaking custom/built-in changes) SHALL require an explicit Desktop GUI approval record bound to the digest of the **proposed** configuration for the corresponding layer (global or project), and MUST remain blocked until that approval exists.

#### Scenario: Project high-risk change requires approval
- **WHEN** the user previews disabling a default hard gate in Project Detail without an approval record for the proposed project config digest
- **THEN** planning is blocked with `gates.approval-required` and the dialog shows the high-risk reasons plus an approval action

#### Scenario: Approve proposed config digest in GUI
- **WHEN** the user selects an eligible approver in the Desktop approval dialog and confirms with channel `desktop-gui`
- **THEN** Core writes a digest-bound `gate_config` approval record for the proposed digest, the dialog re-plans the same draft automatically, and the user can apply the resulting `plan_id`

#### Scenario: Non-GUI approval is rejected
- **WHEN** an Agent, MCP client or non-GUI channel attempts to approve a `gate_config` subject
- **THEN** approval is rejected and the gate plan stays blocked

#### Scenario: Global high-risk change requires GUI confirmation
- **WHEN** a General Gates change is high-risk
- **THEN** Settings requires explicit Desktop GUI confirmation and records a digest-bound global `gate_config` approval under the global gates config root before re-planning/applying

### Requirement: Gate Run Operations with Progress, Cancel and Reports
The project gates dialog SHALL provide complete gate run operations: choose `stage` (`review`/`sync`), `tier` (`fast`/`normal`/`deep`) and optional `change_id`; run gates through Core; show live progress; allow cancellation; display summary and per-gate results, diagnostics and remedies; and list/open recent reports and evidence paths.

#### Scenario: Run gates with live progress
- **WHEN** the user starts a gate run with a stage and tier
- **THEN** Desktop executes the run asynchronously, displays per-gate progress events in order, and on completion shows the summary and per-gate results from the `gate-report.v1` report

#### Scenario: Cancel a running gate run
- **WHEN** the user cancels while gates are running
- **THEN** Desktop signals cancellation to Core, the current/remaining gates stop within the runner's cancellation semantics, and the UI shows a cancelled result without marking the run as passed

#### Scenario: Failed hard gate is visible and actionable
- **WHEN** an enabled hard gate fails during the run
- **THEN** the result shows `blocked`/exit code 2, the failing gate's message/exit code/diagnostics localized in the UI, and its report path

#### Scenario: View recent reports and evidence
- **WHEN** the user opens the run/history section
- **THEN** Desktop lists the latest review/sync reports and known change evidence reports with timestamps, summaries and paths, and can display each report's gate results

### Requirement: Agent Boundary and Configuration Security
Gate configuration changes SHALL remain Desktop GUI only; the HEK MCP tool surface MUST NOT expose gate config plan/apply/write tools. Agents MAY continue to read the catalog/status/explain and run gates through MCP. Gate config files MUST remain protected control paths that agents cannot modify directly.

#### Scenario: MCP tool surface stays read/run only
- **WHEN** an Agent inspects available HEK MCP tools
- **THEN** only `hek_gates_catalog`, `hek_gates_status`, `hek_gates_explain` and `hek_gates_run` are available for the gates domain; no config write/plan/apply tool exists

#### Scenario: Agent write attempt is blocked
- **WHEN** an Agent attempts to directly write `.hek/project/gates.yaml` or the global gates config path
- **THEN** HEK governance reports the path as protected and does not allow the direct modification

#### Scenario: Global config is outside project repositories
- **WHEN** General Gates changes are persisted
- **THEN** the file is written under `<global HEK dir>/gates-config/` and never inside any project workspace or repository

### Requirement: Gate Management Localization and UI Refresh
All new gate management labels, diagnostics, approval prompts and run states SHALL be available in English and 简体中文 and follow the existing Desktop theme, event-driven refresh and layering rules.

#### Scenario: Language switch updates gates UI
- **WHEN** the user switches the UI language while the gates dialog/settings section is open
- **THEN** visible gate management labels, buttons, tooltips and statuses retranslate without losing the current draft

#### Scenario: External apply refreshes project gates UI
- **WHEN** a `gates.updated` event is delivered for the current project
- **THEN** the Project Detail gates controller refreshes its overview/effective gate list through the page event hub without adding polling timers
