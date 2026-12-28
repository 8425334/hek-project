## ADDED Requirements

### Requirement: Workflow Profile Presets and Pinned Selection
HEK Core SHALL define exactly three selectable workflow profiles: `simple`, `standard`, and `strict`. Each requirement (OpenSpec change) created through the Desktop GUI MUST pin its selected profile in `openspec/changes/<id>/governance.json` under the `workflow` field, validated by a versioned contract. Changes without a pinned `workflow.profile` MUST be treated as legacy and MUST keep their existing phase/gate/approval behavior unchanged.

| Profile | OpenSpec schema | Active phases | Gate requirement | Reflection | Design/coordinator approval |
| --- | --- | --- | --- | --- | --- |
| `simple` | `harness-quick` | `PROPOSE`, `EXECUTE`, `ARCHIVE` | none | none | none |
| `standard` | `harness-engineering` | all 7 existing phases | `REVIEW` and `SYNC` reports, minimum tier `normal` | `DESIGN` and `REVIEW` | none |
| `strict` | `harness-engineering` | all 7 existing phases | `REVIEW` and `SYNC` reports, minimum tier `normal` | `DESIGN` and `REVIEW` | required from `EXECUTE` onward |

#### Scenario: Desktop creation pins the selected profile
- **WHEN** the user creates a requirement in the Desktop create dialog with a selected profile (`simple`, `standard`, or `strict`)
- **THEN** Core creates the OpenSpec change with the profile's schema, writes `governance.json` containing `workflow.profile` and initial `workflow.history`, and the requirement overview/detail reports that pinned profile

#### Scenario: Legacy changes keep existing behavior
- **WHEN** a change has no `workflow.profile` (pre-existing or MCP-created without a profile)
- **THEN** phase checks, gate evidence checks, governance and hooks apply exactly the pre-change behavior, including the existing approval requirement from `EXECUTE` onward

#### Scenario: Unknown or tampered profile fails closed
- **WHEN** a `governance.json` contains a `workflow.profile` value outside `simple|standard|strict` or fails contract validation
- **THEN** lifecycle checks return blocked diagnostics with code `workflow.profile-invalid` and do not fall back to a more permissive profile

#### Scenario: Simple profile is single-project only
- **WHEN** a `simple` profile is requested for a multi-repo requirement with member paths
- **THEN** the creation request is rejected with diagnostic `workflow.simple-multi-repo-unsupported` and no change or governance file is written

#### Scenario: Multi-repo requirement pins profile on every change
- **WHEN** a multi-repo requirement is created with `standard` or `strict`
- **THEN** the coordinator change and every member implementation change carry the same `workflow.profile` in their `governance.json`

### Requirement: Minimal OpenSpec Schema for Simple Profile
Core SHALL bundle and install an OpenSpec schema named `harness-quick` whose artifact graph contains only `proposal` and `tasks` (`tasks` requires `proposal`; `apply` requires `tasks` and tracks `tasks.md`). Onboarding/upgrade/repair MUST install `harness-quick` alongside `harness-engineering`, and `simple` requirements MUST be created, validated and archived through OpenSpec using `harness-quick`; OpenSpec remains the lifecycle authority.

#### Scenario: Simple change created with minimal schema
- **WHEN** a `simple` requirement is created
- **THEN** OpenSpec creates the change with schema `harness-quick` and its `.openspec.yaml` records that schema; `hek_lifecycle_*` / requirement checks treat only `PROPOSE`, `EXECUTE`, `ARCHIVE` as active phases

#### Scenario: Simple change archive uses OpenSpec archive
- **WHEN** a `simple` requirement is archived with confirmation
- **THEN** Core checks the active simple profile exit criteria and invokes OpenSpec archive for the change; missing `design.md` or `specs/**` does not block, missing `proposal.md` or `tasks.md` does block

#### Scenario: Inactive phases report informational diagnostics
- **WHEN** a phase check is requested for a phase inactive in the pinned profile (e.g. `DESIGN` on a `simple` change)
- **THEN** the check returns `ok: true` with an informational diagnostic `workflow.phase-inactive` and does not require the inactive phase's artifacts

#### Scenario: Custom schema is installed for existing projects
- **WHEN** an existing project is upgraded or repaired after this change is installed
- **THEN** the GUI install/repair plan installs `openspec/schemas/harness-quick` without overwriting project facts or existing `harness-engineering` schema content

### Requirement: Profile-Driven Phase Checks, Gates, Governance and Hooks
`check_phase`, requirement-level phase checks, gate evidence validation, `evaluate_requirement_governance`, and Claude hooks SHALL resolve the pinned profile and enforce its criteria. Standard and strict changes MUST fail `DESIGN`/`REVIEW`/`SYNC`/`ARCHIVE` phase checks when required design/specs artifacts or gate evidence are missing, and strict changes MUST fail `EXECUTE` onward when the digest-bound GUI design/coordinator approval is missing. Hooks MUST NOT block governed source edits when covered by an active `simple` or `standard` change that has its required minimal artifacts; protected control paths (gate config, fitness control plane, approval config and records, governance metadata) MUST remain protected and approved in all profiles.

#### Scenario: Standard change skips approval but requires gates and reflection
- **WHEN** a `standard` change has proposal/specs/design/tasks, valid design and review reflections, and passing `review` and `sync` gate reports at or above tier `normal`
- **THEN** `check_phase` reports `EXECUTE` through `ARCHIVE` as passing without any `approval.json`

#### Scenario: Strict change still requires design approval
- **WHEN** a `strict` change reaches `EXECUTE` or later without a valid digest-bound GUI approval
- **THEN** phase checks fail with the existing approval diagnostics, and the Desktop approval action remains available

#### Scenario: Simple change allows governed source edits without approval
- **WHEN** an active `simple` change has `proposal.md` and `tasks.md` and a governed source file is edited by an agent
- **THEN** governance evaluation and hooks allow the edit without requiring `approval.json`

#### Scenario: Protected control paths remain blocked without approval in every profile
- **WHEN** a `simple` or `standard` change attempts to modify `.hek/project/gates.yaml`, `.hek/fitness/**`, `.hek/project/approval.yaml`, approvals or change governance metadata without the corresponding GUI approval
- **THEN** protection/hook checks block the write regardless of the requirement's workflow profile

#### Scenario: Agent cannot select a relaxed profile
- **WHEN** an agent calls MCP `hek_requirement_create` (the tool exposes no profile parameter) or a non-Desktop channel attempts to pass a profile
- **THEN** the requirement retains legacy behavior (no pinned workflow profile) or the profile parameter is rejected, so an agent cannot self-select `simple` or `standard` to bypass governance

### Requirement: Workflow Profile Upgrade via Plan Apply
Core SHALL provide a transactional, Desktop-channel-only workflow upgrade flow for pinned changes. Allowed transitions are only `simple → standard` and `standard → strict`; downgrades, same-profile upgrades and legacy changes MUST be rejected. Planning SHALL return a snapshot-bound `plan_id` and the added requirements; applying MUST update `governance.json` `workflow.profile` and append a `workflow.history` entry, and for `simple → standard` MUST switch the change `.openspec.yaml` schema from `harness-quick` to `harness-engineering`, all under the existing Plan → Confirm → Apply → Receipt transaction with backup and rollback.

#### Scenario: Upgrade simple to standard switches schema and tightens criteria
- **WHEN** the user confirms upgrading a pinned `simple` change to `standard`
- **THEN** `governance.json` `workflow.profile` becomes `standard`, a history entry records the transition, `.openspec.yaml` schema becomes `harness-engineering`, and subsequent checks require design/specs, reflection and gates

#### Scenario: Upgrade standard to strict requires approval and keeps reflections
- **WHEN** a pinned `standard` change is upgraded to `strict`
- **THEN** only `governance.json` profile and history change; existing reflections remain and the change now requires the GUI design/coordinator approval before `EXECUTE`

#### Scenario: Downgrade or legacy upgrade is rejected
- **WHEN** a caller attempts to upgrade `strict`/same profile or upgrade a legacy change, or calls the upgrade API without the Desktop channel
- **THEN** the request is rejected with a blocked diagnostic and no file is modified

#### Scenario: Upgrade apply rolls back on failure
- **WHEN** writing `governance.json` or `.openspec.yaml` fails during upgrade apply
- **THEN** the existing backup/rollback transaction restores both files and no partial profile switch remains

### Requirement: Profile Visibility for Agents and MCP API
Lifecycle/requirement APIs and MCP tools and the Core-hosted engineering Skill SHALL expose the effective workflow profile, active phases, per-phase exit criteria (gates minimum tier, reflection requirements, approval requirement) and next action for a change. `hek_requirement_overview`/`hek_lifecycle_change(s)`/`hek_requirement_check_phase` responses MUST include profile-aware fields (`workflow`, `active_phases`, `next_phase`, `next_action`), and a read-only MCP tool `hek_workflow_profile` SHALL return the resolved profile rules for a project/change.

#### Scenario: Agent queries profile and next action
- **WHEN** an agent calls `hek_requirement_overview`, `hek_lifecycle_change`, or `hek_workflow_profile` for a pinned change
- **THEN** the response includes `profile`, `active_phases`, effective gate minimum tier, reflection required stages, whether approval is required, and the next action with OpenSpec action/tool names

#### Scenario: Diagnostics carry profile-aware remedy
- **WHEN** a phase check blocks under `standard` or `strict`
- **THEN** the diagnostic remedy names the missing artifact, reflection file or gate stage required by that profile, and never suggests an action that is forbidden in the profile

#### Scenario: Engineering Skill guides profile-aware workflow
- **WHEN** an agent reads the Core-hosted engineering Skill and its onboarding guide/handoff prompt
- **THEN** it is instructed to query the effective workflow profile and reflection requirements through MCP before deciding the next OpenSpec action, and the `references/workflow-profiles.md` resource is served and listed in the Skill required files

### Requirement: Profile-Aware Approval Boundary
Approval requirements SHALL be derived from the effective workflow profile for design/coordinator approval: `strict` and legacy changes require the existing digest-bound Desktop GUI approval from `EXECUTE` onward, while `simple` and `standard` changes MUST NOT require or fabricate an `approval.json` for design/coordinator scope. Independent of profile, `gate_config`, `fitness_change`, `production` scopes and protected control plane changes SHALL retain their existing GUI-only approval requirements.

#### Scenario: Protected scopes unchanged across profiles
- **WHEN** any change (any profile) modifies gate configuration, protected Fitness control plane, approval configuration or production-scoped changes
- **THEN** the existing digest-bound GUI approval requirement applies exactly as before

#### Scenario: Non-strict profile has no design approval action
- **WHEN** a `simple` or `standard` requirement is shown in the Desktop detail page
- **THEN** the design approval action is hidden or disabled with a localized reason, and phase checks do not report missing approval for that requirement
