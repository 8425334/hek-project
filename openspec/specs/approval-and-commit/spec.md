# approval-and-commit Specification

## Purpose
定义 hek_core 的审批中心与提交能力：审批在 Desktop GUI 内完成并绑定产物摘要，MVP 采用单人审批并保留团队审批口径，统一覆盖设计、协调者、门禁配置、Fitness 受保护控制面与生产审批；多仓提交保持各仓独立且允许在 GUI 内执行。

## Requirements

### Requirement: GUI Approval Center with Single Approver MVP
Approvals SHALL be created only through the Desktop GUI approval center, using an approver from the configured and enabled approver catalog, recording the approver identity, roles, scopes, configuration digest, artifact digests and local attestation in an `approval.v2` record.

#### Scenario: Single-approver design approval
- **WHEN** an authorized approver confirms a pending design in the GUI with `approval_mode: single`
- **THEN** Core recomputes artifact digests, validates policy and non-self-approval, writes `approval.json` v2 with one entry in `approvers`, and records an audit event

#### Scenario: Artifact changes after approval
- **WHEN** a bound artifact changes after approval
- **THEN** the approval is invalid and the change must be re-approved through the GUI

#### Scenario: Agent or CLI cannot self-approve
- **WHEN** an Agent or non-GUI CLI attempts to create a new approval
- **THEN** the attempt is rejected

### Requirement: Unified Approval Scopes and Legacy Compatibility
The approval policy SHALL support `design`, `coordinator`, `gate_config`, `fitness_change`, and `production` scopes; legacy `FITNESS_CHANGE_APPROVAL_*` environment variables SHALL be read-compatible for one transition major version with a deprecation warning and removed afterwards.

#### Scenario: Protected Fitness change approval
- **WHEN** a protected Fitness baseline change is approved in the GUI
- **THEN** the protection check reads the digest-bound GUI approval record and passes

#### Scenario: Legacy environment variable used
- **WHEN** a legacy environment-variable approval is used during the transition version
- **THEN** the check accepts it with `approval.legacy-env-deprecated` warning and guides migration to a GUI approval record

### Requirement: Independent Per-Repository GUI Commit
The GUI SHALL allow committing changed files in each repository independently while respecting repository hooks, never auto-committing, force-pushing, or bypassing `--no-verify` by default.

#### Scenario: Commit one repository
- **WHEN** the user confirms a commit for `backend-api`
- **THEN** only that repository creates a commit with the selected files and message, hooks run, and other repositories remain unchanged

#### Scenario: Commit failure
- **WHEN** a repository commit fails
- **THEN** the failure is reported for that repository while already committed repositories and other repositories remain unaffected
