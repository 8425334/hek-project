## ADDED Requirements

### Requirement: Structured Reflection Artifacts and Digest Binding
HEK Core SHALL define a versioned `reflection.v1` contract for structured reflection artifacts and validate two files per applicable change: design reflection at `openspec/changes/<id>/requirement-reflection.json` (`stage: "design"`) and review reflection at `openspec/changes/<id>/review-reflection.json` (`stage: "review"`). Each artifact MUST contain at minimum: `schema_version`, `kind: "reflection"`, `stage`, `change_id`, non-empty `summary`, `findings` (array of `{category: assumption|alternative|risk|open_question, summary, disposition: resolved|accepted|deferred, note}` with non-empty fields), `acceptance_mapping` (array of `{criterion, verification}`), and `reviewed_digest` bound to the reviewed inputs.

#### Scenario: Design reflection digest covers design artifacts
- **WHEN** Core validates a design reflection
- **THEN** `reviewed_digest` is recomputed over the current `proposal.md`, `specs/**/*.md`, and `design.md` of the change (excluding `tasks.md`, reflections, approvals and evidence) and MUST match; any change to those artifacts makes the reflection stale with a `reflection.stale` diagnostic

#### Scenario: Review reflection digest also covers review gate evidence
- **WHEN** Core validates a review reflection
- **THEN** `reviewed_digest` is recomputed over the same design artifacts plus `openspec/changes/<id>/evidence/gates-review.json` and MUST match; rerunning gates with a different report makes the reflection stale

#### Scenario: Malformed or missing reflection is blocked
- **WHEN** a required reflection file is missing, unreadable, invalid JSON, fails `reflection.v1` schema validation, contains unresolved empty fields, or has a mismatched `change_id`/`stage`
- **THEN** the phase check returns blocked diagnostics (`reflection.missing` / `reflection.invalid` / `reflection.stale`) with a remedy naming the expected path, stage and schema

#### Scenario: Reflection files do not break gate evidence discovery
- **WHEN** a change contains reflection files alongside gate reports
- **THEN** reflection files are stored at the change root rather than `evidence/` and gate-report discovery/validation (`check_gate_evidence`) behavior is unchanged

### Requirement: Reflection Enforcement by Profile
`check_phase` and requirement-level phase checks SHALL enforce reflection only for profiles that require it: `standard` and `strict` changes MUST require a valid design reflection at `DESIGN` and a valid review reflection at `REVIEW`. `simple` and legacy changes MUST NOT be blocked for missing reflections. Reflection validation MUST run before reporting the phase as passed and MUST be included in `archive`/`archive_requirement` checks indirectly through the existing phase check.

#### Scenario: Standard change blocked at design without reflection
- **WHEN** a `standard` change reaches `DESIGN` with proposal/specs/design present but no valid `requirement-reflection.json`
- **THEN** `check_phase` returns `ok: false` with `reflection.missing` (or `reflection.invalid`/`reflection.stale`) and the overview's `next_phase` reports `DESIGN`

#### Scenario: Standard change review requires valid review reflection
- **WHEN** a `standard` change has passing `gates-review.json` but missing or stale `review-reflection.json`
- **THEN** `REVIEW` phase check blocks with reflection diagnostics while retaining the gate evidence result, and `ARCHIVE` remains blocked until the reflection is refreshed

#### Scenario: Strict reflection and approval are both required
- **WHEN** a `strict` change has valid design and review reflections but no valid GUI approval
- **THEN** `DESIGN` passes reflection checks, `EXECUTE` and later phases fail with approval diagnostics, and after GUI approval succeeds the same reflections satisfy the reflection checks without regeneration

#### Scenario: Simple and legacy changes are not blocked by reflection
- **WHEN** a `simple` or legacy change has no reflection files
- **THEN** phase checks do not emit reflection diagnostics and behave as defined by their own profile/legacy rules

#### Scenario: Reflection stale after design edit
- **WHEN** `design.md` or `specs/**` changes after the design reflection was written
- **THEN** `DESIGN` (and `ARCHIVE` if the change has not refreshed it) blocks with `reflection.stale` until the reflection is regenerated with the new digest

### Requirement: Desktop Reflection Panel and Agent Guidance
The Desktop requirement detail page SHALL show per-profile reflection status for the design and review stages, and the Core-hosted engineering Skill and lifecycle responses SHALL tell agents when reflections are required, where to write them, and how to compute/confirm their binding.

#### Scenario: Desktop shows reflection status and missing actions
- **WHEN** the user opens a `standard` or `strict` requirement detail page
- **THEN** the detail surfaces design/review reflection status (missing/invalid/stale/ok) with localized captions, and hides reflection requirements for `simple`/legacy changes that do not need them

#### Scenario: Agent learns reflection requirements from MCP
- **WHEN** an agent queries the effective workflow profile or lifecycle status for a `standard`/`strict` change
- **THEN** the response lists required reflection stages, expected artifact paths, contract/schema reference and current stale/missing state, and the engineering Skill `references/workflow-profiles.md` documents the reflection fields and digest rule
