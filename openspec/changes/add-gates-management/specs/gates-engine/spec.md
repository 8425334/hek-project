## ADDED Requirements

### Requirement: Global General Gates Configuration Layer
The gate engine SHALL support an optional user-level global general gates configuration stored at `<global HEK dir>/gates-config/gates.yaml` with the `gates-config.v1` schema subset (`preset`, `auto_detect`, `domains`, `gates`; `custom_gates` MUST be rejected), and SHALL merge it into effective gate resolution with the following precedence: manifest/preset defaults < global general gates < project `.hek/project/gates.yaml` overrides (project `custom_gates` are project-only). When the global file does not exist, resolution MUST remain behavior-compatible with the current implementation.

#### Scenario: Global defaults affect projects without overrides
- **WHEN** a global general gates config enables/disables a built-in gate or changes its tier/hard_gate/params and a project does not override that gate
- **THEN** `resolve_effective` returns the global value in the effective gate list with source metadata indicating the global layer

#### Scenario: Project override wins for that gate
- **WHEN** both the global layer and the project `gates.yaml` configure the same built-in gate
- **THEN** the project value wins for the overridden fields and the effective gate metadata records the project source

#### Scenario: Global config cannot define custom gates
- **WHEN** a global general gates config contains non-empty `custom_gates`
- **THEN** validation fails closed with a gates config diagnostic and no global change plan is created

#### Scenario: Existing behavior without global config
- **WHEN** no global general gates config file exists
- **THEN** effective gate resolution, digests and gate reports are identical to the previous project-only behavior

### Requirement: Gate Enable Disable Overrides and Dependency Validation
The system SHALL allow enabling or disabling built-in gates and project custom gates through valid configuration overrides, and MUST validate parameter types, unknown gates/parameters, configurable flags and enabled-gate dependencies before producing a plan.

#### Scenario: Disable an enabled dependency gate
- **WHEN** a draft configuration disables a gate that another enabled gate depends on
- **THEN** planning is blocked with a `gates.config-invalid` diagnostic naming the dependency

#### Scenario: Disable a soft gate
- **WHEN** the user disables a non-hard default gate
- **THEN** the change is planned as a normal configuration preview without requiring high-risk approval

#### Scenario: Disable a default hard gate
- **WHEN** the user disables a default hard gate or relaxes its hard_gate/threshold
- **THEN** the change is reported as high-risk and requires a digest-bound Desktop GUI `gate_config` approval before a plan can be applied

#### Scenario: Custom gate enable switch
- **WHEN** a project custom gate is disabled in project configuration
- **THEN** effective gate resolution reports it with `enabled: false` and gate runs do not execute it

### Requirement: Gates Overview and Refresh Events
Core SHALL expose a read-only gates overview operation that returns the global config, project config, effective gate list with source metadata, detected/active stacks, missing tools, diagnostics, high-risk items, configuration digests and recent report summary; applying a gate configuration SHALL emit a refresh event.

#### Scenario: Overview payload for Desktop
- **WHEN** Desktop requests the gates overview for an initialized project
- **THEN** Core returns project/global config, effective gates with enabled/tier/hard_gate/params/source, detected stacks, missing tools, blocked diagnostics, high-risk items and config digests

#### Scenario: Apply emits refresh event
- **WHEN** a project gates configuration is applied successfully
- **THEN** Core emits `gates.updated` to the project event stream and the Desktop page refreshes without polling

#### Scenario: Overview is read-only
- **WHEN** the overview is requested
- **THEN** no plan, file write, approval record or state mutation occurs

### Requirement: Proposed Configuration Digest Approval
Gate planning SHALL bind high-risk approval to the digest of the proposed configuration for the affected layer, and the Desktop approval flow SHALL be able to preview and approve a specific proposed digest for scope `gate_config` using the `desktop-gui` channel.

#### Scenario: Project proposed digest approval
- **WHEN** a project plan is blocked by `gates.approval-required` with a proposed `config_digest`
- **THEN** the approval preview shows the proposed digest, requires an eligible approver, approves exactly that digest via `desktop-gui`, and a subsequent plan with the same config succeeds

#### Scenario: Digest changes after approval
- **WHEN** the draft configuration changes after approval so its `config_digest` differs
- **THEN** the previous approval no longer satisfies the plan and the new digest must be approved again

#### Scenario: Global proposed digest approval
- **WHEN** a global general gates plan is high-risk
- **THEN** Core verifies a digest-bound global `gate_config` approval record stored under the global gates config root before producing a preview/apply plan

### Requirement: Gate Configuration Plan Apply Compatibility
Global and project gate configuration writes SHALL reuse the existing transactional Plan → Confirm → Apply → Receipt model with backup and rollback, and existing project `gates.plan/gates.apply`/CLI/API callers MUST remain compatible.

#### Scenario: Global apply rollback
- **WHEN** applying a global gates change fails after validation
- **THEN** Core rolls back/reports the failure without corrupting any project repository and exposes the error to the Settings UI

#### Scenario: Existing project gates flow remains usable
- **WHEN** the API/CLI calls existing `gates.plan`/`gates.apply` with the existing project config payload and no global config exists
- **THEN** the returned statuses, plan ids, receipts and effective digests remain compatible with existing tests

### Requirement: Gate Report History Access
Core SHALL expose report history/read helpers for Desktop so the run UI can list recent summary reports and known change evidence reports without reading arbitrary project files.

#### Scenario: List recent reports
- **WHEN** Desktop requests recent gate reports for a project
- **THEN** Core returns the latest review/sync reports and change evidence reports with stage, tier, summary, timestamp and project-relative path

#### Scenario: Read report detail
- **WHEN** Desktop requests a listed report
- **THEN** Core validates and returns a `gate-report.v1` payload including gate results, diagnostics and summary
