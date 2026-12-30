## ADDED Requirements

### Requirement: Structured Skill Risk Summary Contract
Core SHALL define a deterministic `skill-risk.v1` risk summary for every validated Skill draft/package (create/update/import preview) and MUST include it in draft validation, proposal responses, `skill.create`/update requests and plan previews. The summary MUST include `content_digest`, `source_type`, `files_count`, `scripts_count`, `script_risks`, `contains_scripts`, `contains_external_references`, `contains_dependency_download_commands`, `requires_environment_variables`, `declared_environment_keys`, `environment_groups`, `production_governed`, `static_risk_count`, `requires_explicit_approval` and `warnings`; it MUST NOT contain credential values or full file contents.

#### Scenario: Risk summary for mixed test/prod troubleshooting skill
- **WHEN** a draft declares `test`/`prod` environments, production read-only/approval policy, bounded fixed diagnostic script arguments and per-environment env variable names
- **THEN** Core returns a `skill-risk.v1` summary with `production_governed: true`, `contains_scripts: true`, `requires_environment_variables: true`, `declared_environment_keys` listing the declared variable names, `environment_groups` grouped by environment, `static_risk_count: 0`, and `requires_explicit_approval: true`

#### Scenario: Legacy prompt-only skill remains low risk
- **WHEN** a valid `skill-pack.v1` package has only `manifest.yaml`, `SKILL.md` and reference Markdown files with no scripts, URLs, dependency commands or safety policy
- **THEN** the risk summary reports no scripts, no external references, no environment variables, `static_risk_count: 0`, `production_governed: false` and `requires_explicit_approval: false`

#### Scenario: Dangerous draft blocked with diagnostics before any install
- **WHEN** a production-bound draft script contains a dangerous pattern or accepts unbounded SQL/shell input
- **THEN** Core rejects the draft with `skill.static-risk`, returns no installable risk summary approval, writes no draft target files and does not execute draft code

#### Scenario: Risk summary is deterministic
- **WHEN** the same bounded draft/package content is validated twice without changes
- **THEN** Core returns the same `content_digest` and identical `skill-risk.v1` summary fields except for explicitly documented timestamp fields

### Requirement: One-time Approval Reference, Content Digest and Expiry Binding
`desktop_requests` SHALL persist a Core-generated random `approval_reference`, `content_digest`, `risk_summary` and `expires_at` on every `skill.create` request, and `creator.skill_create_plan`/`apply` MUST verify that the draft, request, plan and requested scope all bind to the same content digest, approval reference, session and project root. Re-proposing a draft MUST issue a new reference and MUST supersede an older pending `skill.create` request for the same session/scope/name without allowing the old reference to install.

#### Scenario: Valid proposal returns trusted review metadata
- **WHEN** an Agent calls `hek_skill_propose` with a valid draft inside an active Desktop session
- **THEN** the response and pending `skill.create` request include `draft_id`, `request_id`, `approval_reference`, `content_digest`, `risk_summary`, `expires_at`, validation diagnostics and safety summary, and target Skill directories remain unchanged

#### Scenario: Superseded or changed content cannot use old approval
- **WHEN** a new proposal for the same session/scope/name supersedes a pending proposal, or draft content changes after the pending request/plan was created
- **THEN** the old request is cancelled or rejected, and plan/apply using the old draft/request/reference fails closed with `skill.approval-invalid`, `plan.changed` or `skill.draft-not-found` while leaving targets unchanged

#### Scenario: Expired, cross-session or mismatched reference rejected
- **WHEN** `skill.create.apply` is called after `expires_at`, from another Desktop session, with a missing/mismatched `approval_reference`, with a mismatched content digest, or after the plan was already applied
- **THEN** Core returns a blocked envelope with `skill.draft-not-found`, `skill.approval-invalid` or `plan.changed`, consumes nothing and writes no Skill files or state

#### Scenario: Expiry cleanup
- **WHEN** a pending `skill.create` request passes `expires_at` while unread
- **THEN** Core transitions it to `expired`, marks the bound draft cancelled/expired, records the decision source as system timeout, and prevents any later installation from that draft

### Requirement: Explicit Approval Semantics for Risky Skill Proposals
For drafts with `requires_explicit_approval: true` (production-governed, scripts, external references, dependency commands, static warnings or Skill updates), Core and Desktop MUST require an explicit user approval action bound to the matching `approval_reference`. Default values, recommended answers, timeout, cancellation, rejection, session end, process restart or system actor MUST NOT approve; approval MUST record actor/source/reference/digest and MUST be single-use.

#### Scenario: High-risk draft requires explicit user action
- **WHEN** a production-governed draft is shown in the Desktop `SkillDraftCard`
- **THEN** the card displays the risk summary, environment matrix, `approval_reference` and expiry, and the Install action requires an explicit user click; no automatic timeout or default action approves the draft

#### Scenario: Generic prompt or mismatched reference cannot approve
- **WHEN** an Agent or caller attempts to authorize a protected Skill install through generic `user.prompt`, a non-Desktop channel, another session, or an approval decision whose `approval_reference`/content digest does not match the pending `skill.create` request
- **THEN** Core refuses to treat it as approval, keeps the `skill.create` request pending or rejected with `skill.approval-invalid`/`desktop.channel-unavailable`, and installs nothing

#### Scenario: Cancellation and timeout never approve
- **WHEN** the user cancels/rejects the draft, the owning Desktop session ends, or the request expires while the draft card is open
- **THEN** the request/draft transitions to `cancelled` or `expired`, `decided_by`/result metadata does not claim user approval, and no target files are installed

### Requirement: Proposal Trust Surface and Backward Compatibility
MCP `hek_skill_propose`, API `skill.draft.validate`/`skill.create.plan/apply`, Desktop `SkillDraftCard`/Settings controls and `desktop_requests` SHALL expose the risk summary, content digest, approval reference and expiry consistently using `api-envelope.v1` and structured diagnostics. Existing `skill-pack.v1` packages, Skill import/enable/remove, `hek_skill_list`/`hek_skill_read`/`hek_skill_run` and legacy packages without `safety.yaml` MUST retain their behavior, and legacy `skill.create` requests without the new fields MUST remain protected by session/draft/plan binding where present.

#### Scenario: MCP and API return the same trust metadata
- **WHEN** a caller validates/proposes a valid draft through MCP or API
- **THEN** the ok/pending envelope includes the same `approval_reference`, `content_digest`, `risk_summary`, `expires_at` and validation summary, and plan/apply accept matching `approval_reference`/`draft_id`/`content_digest`

#### Scenario: Desktop card blocks expired or mismatched review
- **WHEN** a pending `skill_draft` event is expired, already cancelled/installed, or its content digest no longer matches the stored draft
- **THEN** the Desktop card disables or hides the install action, shows a localized expired/invalid state using `retranslate()` and does not call `skill.create.apply`

#### Scenario: Legacy skill behavior unchanged
- **WHEN** existing tests import/use classic `skill-pack.v1` packs, workspace-actions/engineering built-ins or old MCP/API skill calls
- **THEN** no new risk summary or approval reference is required for legacy read/list/run/import operations and all previous envelopes/statuses remain compatible

### Requirement: Trust Audit and Secret Hygiene
Core SHALL record audit metadata for draft creation, proposal, approval/decision, plan and apply including `draft_id`, `request_id`, `approval_reference`, `content_digest`, risk summary classification, outcome and session/project binding. Audit events, envelopes, Desktop UI and diagnostics MUST NOT contain credential values or raw secret content.

#### Scenario: Trusted lifecycle audit is complete without secrets
- **WHEN** a proposed Skill draft is approved and applied
- **THEN** the operation log/receipt/audit records the draft/request/approval reference, content digest, plan id, receipt id, result and actor/source, and contains no environment variable values or secret file contents

#### Scenario: Rejected or expired proposal is audited as non-approved
- **WHEN** a proposal is rejected, cancelled or expires
- **THEN** audit records the terminal status and diagnostic/error code without an approval record and without writing target Skill files
