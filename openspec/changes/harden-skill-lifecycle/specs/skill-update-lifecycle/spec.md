## ADDED Requirements

### Requirement: Skill Content Revision and Update Preview Contract
Core SHALL compute a deterministic `base_revision` for every installed non-builtin Skill from its name, description/display metadata and file content digests, and SHALL provide `skill.update.plan`/`skill.update.apply` (or an equivalent explicit update mode) distinct from create/import transactions. Update planning MUST validate the candidate pack/safety/static safety, require the caller's `base_revision` to match the current installed revision, require an explicit update `mode` (`edit` or `replace`), return a file diff `added`/`modified`/`deleted`/`unchanged_count`, file hashes, risk/安全摘要 and conflicts, and MUST write nothing to target directories before apply.

#### Scenario: Matching base revision produces update preview
- **WHEN** a caller previews an updated package with a valid `base_revision` equal to the currently installed Skill revision
- **THEN** Core returns a preview with `mode`, `base_revision`, file-level `added`/`modified`/`deleted`/`unchanged_count`, risk/safety metadata and a snapshot-bound `plan_id`, while the installed Skill files/state remain unchanged

#### Scenario: Stale or mismatched base revision rejected
- **WHEN** the caller supplies a missing/wrong `base_revision` or the installed Skill changes after preview before apply
- **THEN** plan/apply fails closed with a structured revision/update-conflict diagnostic, leaves current files/state unchanged and does not delete or overwrite the Skill

#### Scenario: Built-in or unchanged Skill update rejected
- **WHEN** an update targets `engineering`, `workspace-actions`, `skills-creator` or another built-in Skill, or the candidate file diff is empty
- **THEN** Core rejects the update with `skill.builtin-readonly` or `skill.update-unchanged`, writes nothing and returns no applyable plan

#### Scenario: Invalid update candidate blocked before staging
- **WHEN** the candidate package contains unsafe paths, credential files, invalid manifest/frontmatter, invalid safety policy or production static risks
- **THEN** Core returns the corresponding blocked diagnostics, runs no candidate script, leaves the installed Skill intact and writes no staging target

### Requirement: Edit Mode Preserves Unexposed Files and Metadata
In `edit` mode Core MUST update `SKILL.md` body/frontmatter description and controlled display metadata while preserving all other files (references, scripts, assets, safety.yaml, extra manifest/interface fields) and existing Skill state/overrides. Edit mode MUST validate the resulting SKILL.md/manifest and MUST NOT allow changing the Skill name, risk classification or safety policy outside the validated package rules.

#### Scenario: Edit only updates SKILL.md and description
- **WHEN** a user updates the `SKILL.md` content/description of an installed Skill in `edit` mode
- **THEN** the installed `SKILL.md`/description changes, every reference/script/safety file and untouched metadata remains byte-identical, and the Skill catalog/preview shows the new content

#### Scenario: Edit preserves unexposed metadata and overrides
- **WHEN** the installed Skill has a safety policy, enabled/disabled state and disabled action overrides and is edited
- **THEN** those files and overrides remain unchanged and the updated Skill still validates and appears in catalog/actions with preserved enabled/disabled state

#### Scenario: Invalid edit rejected with no partial write
- **WHEN** an edit yields missing/invalid manifest/SKILL.md frontmatter, mismatched name or unsafe content
- **THEN** Core rejects the edit with structured diagnostics and the previous `SKILL.md` and metadata remain byte-identical

### Requirement: Replace Mode Applies Full File Diff with Validation
In `replace` mode Core MUST validate the complete replacement package and apply its file diff atomically: create added files, overwrite modified files and delete obsolete files, update state `version`/`digest`/`files`, recording a receipt. Replacement MUST preserve existing `enabled` and `disabled_actions` overrides unless explicitly changed by a separate operation, and MUST reject package name changes, built-in names, conflicting scope records or unvalidated safety/static risk changes.

#### Scenario: Replace adds, modifies and deletes files
- **WHEN** a valid replacement package for the same installed Skill changes `SKILL.md`, adds a reference/script and removes an obsolete reference
- **THEN** apply updates state version/digest/files, writes/overwrites the changed files, deletes the obsolete file, records a receipt, and the effective Skill catalog/actions reflect the replacement

#### Scenario: Replacement cannot rename the Skill or cross scope ambiguously
- **WHEN** a replacement changes the manifest name or resolves the same name in a different scope than the planned target
- **THEN** Core rejects the update with `skill.scope-invalid`/`skill.name-invalid` or conflict diagnostics and preserves all existing files/state

#### Scenario: Replacement validation is re-run at apply
- **WHEN** safety policy, production static safety or manifest files change in a replacement
- **THEN** apply revalidates before writing and blocks any dangerous/invalid candidate without partial writes or script execution

### Requirement: Transactional Update Apply, Backup, Rollback and Conflict Lock
Every Skill update SHALL use `Plan → Confirm → Apply → Receipt` with explicit `confirm=true`, snapshot-bound `plan_id`, operation lock, staging/atomic replacement (or equivalent rollback-protected apply), backup of the previous Skill, rollback on any write/state failure, audit/receipt recording, and single-use consumption. Concurrent updates or target changes after planning MUST fail closed without corrupting the installed Skill; a failed apply MUST keep the previous Skill fully usable and leave no partial state.

#### Scenario: Unconfirmed or unknown plan rejected
- **WHEN** `skill.update.apply` is called without explicit confirmation, with an unknown plan id, from a mismatched scope/project, or a second time after apply
- **THEN** Core returns `operation.confirm-required`/`operation.not-found`/`skill.scope-invalid` or conflict diagnostics, leaves files/state unchanged and consumes nothing

#### Scenario: Apply failure rolls back completely
- **WHEN** a file write or state update fails during update apply
- **THEN** Core rolls back all added/modified/deleted files and state to the previous revision, records failure diagnostics/receipt outcome, preserves the previous Skill in catalog/actions and allows a fresh plan or cancellation

#### Scenario: Concurrent or stale update refused
- **WHEN** another update changes the Skill between planning and apply, or two apply requests race on the same Skill
- **THEN** the operation lock/snapshot check rejects the losing request with a conflict/plan-changed diagnostic and the surviving installed revision remains consistent

### Requirement: Desktop Update Review UX and Refresh
Desktop Skills management SHALL expose an Update action for non-builtin Skills that lets the user choose a zip/folder replacement or edit `SKILL.md` (and controlled description/display fields), then previews `mode`, `base_revision`, file diff counts/details, risk/safety summary and diagnostics before an explicit Confirm action. Confirming runs `skill.update.plan/apply` through `Services`/`async_task` with monotonic sequence tokens and progress status, never directly writes Skill files, and on success emits `skills_changed` to refresh Skill list, settings cards and `+` menu actions without restart. All new UI text MUST be localized in English and 简体中文 with `retranslate()`; components expose only intent signals.

#### Scenario: User updates a Skill from settings with preview
- **WHEN** a user opens a non-builtin Skill card, chooses a replacement zip/folder or edits SKILL.md, and confirms after viewing diff and risk summary
- **THEN** Desktop shows planning/applying progress, sends explicit confirm=true to Core, updates the card/catalog on success, clears stale dialog state and refreshes `+` actions via `skills_changed`

#### Scenario: Edit preserves script/reference files in preview
- **WHEN** the user chooses edit mode and only changes SKILL.md content/description
- **THEN** the preview shows only the expected modified/unchanged counts, Core preserves scripts/references/safety files, and the installed Skill keeps its enabled/disabled override state

#### Scenario: Update failure or cancel leaves old Skill intact
- **WHEN** the preview/apply fails (stale revision, validation error, apply rollback), the user cancels, or the request is stale
- **THEN** the previous Skill remains installed and usable, the UI surfaces the localized diagnostic without claiming success, and no target files or state are partially modified

#### Scenario: Built-in Skills have no update action
- **WHEN** the settings list renders `engineering`, `workspace-actions` or `skills-creator`
- **THEN** no update/edit/remove action is offered for the built-in Skill and any API attempt returns `skill.builtin-readonly`

### Requirement: Update API, Compatibility and Diagnostics
Core SHALL expose update planning/applying through the JSON-RPC API using `api-envelope.v1` with confirm/snapshot/session rules consistent with existing `skill.*` operations, and MUST NOT expose a direct MCP Skill update write that bypasses Desktop confirmation. New diagnostics (`skill.update-conflict`, `skill.update-unchanged`, `skill.builtin-readonly`, `skill.revision-invalid`) MUST be registered with remediation metadata. Existing `skill.create` same-name conflict behavior, `skill.import.*`, `skill.set-enabled.*`, `skill.remove.*`, `skill-pack.v1` validation, MCP list/read/run and resources MUST remain backward compatible.

#### Scenario: API update plan/apply envelope rules
- **WHEN** an API caller previews a valid update, attempts apply without confirm, applies with confirm after target changes, or applies from an invalid scope
- **THEN** responses use the standard envelope with expected preview/blocked status, error codes and diagnostics, and no target files change on rejection

#### Scenario: Existing create conflict behavior remains
- **WHEN** a caller uses existing `skill.create.plan` for a name that already exists in the selected scope without choosing explicit update mode/base_revision
- **THEN** Core continues to block with `skill.name-conflict` and does not silently update the Skill

#### Scenario: Existing skill surface regression suite unchanged
- **WHEN** existing Skill import/catalog/enable/remove/MCP/API/resource tests run after this change
- **THEN** they pass with no forced migration or changed legacy envelope semantics
