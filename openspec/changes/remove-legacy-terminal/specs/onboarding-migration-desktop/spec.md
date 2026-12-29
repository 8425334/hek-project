## MODIFIED Requirements

### Requirement: GUI-Only Initialization and Maintenance
Project initialization, upgrade, repair, and uninstall SHALL be initiated only from the Desktop GUI and SHALL follow read-only inspection, plan preview, explicit confirmation, apply, and deterministic check. Agent-related desired files, drift findings and actions in onboarding, upgrade/reinstall, repair and migration plans MUST be produced by the unified Core agent normalization pipeline for the selected or recorded managed agent (and MUST preserve existing plan output structure, finding codes, project-fact preservation, Plan → Confirm → Apply → Receipt backup/rollback and never-copy-`.hek/kit/**` semantics). Onboarding integration and upgrade verification Agent turns MUST run through the Core structured runtime and display their raw output in a read-only output viewer without any PTY terminal, screen scraping, or keystroke injection.

#### Scenario: Fresh project initialization
- **WHEN** a user opens a fresh Git repository in Desktop and confirms the initialization plan
- **THEN** Core applies the plan, writes a receipt, runs checks, and returns any placeholder or prerequisite blockers without silently overwriting project facts, with agent assets computed by the unified normalization pipeline

#### Scenario: Invalid target is blocked
- **WHEN** the selected target is not a Git repository or is a workspace container used as a single project
- **THEN** the operation is blocked with a remediation message and no writes occur

#### Scenario: Maintenance flows reuse unified agent normalization
- **WHEN** an upgrade, reinstall, repair, or migration plan is generated for an installed project with a recorded managed agent
- **THEN** its agent root entry, platform Skill/command, OpenSpec schema, MCP configuration, governance hook and legacy Skill cleanup entries come from the unified agent normalization pipeline with the same compatible finding ids/codes and transactional apply/rollback behavior as before

#### Scenario: Maintenance Agent output uses read-only viewer
- **WHEN** the onboarding wizard or upgrade/reinstall dialog runs its verification Agent turn
- **THEN** structured runtime events are appended to `OutputLogPanel` with no PTY terminal process, and completed logs remain visible on the corresponding complete/result view
