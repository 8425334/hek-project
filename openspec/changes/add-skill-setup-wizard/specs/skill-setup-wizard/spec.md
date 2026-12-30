## ADDED Requirements

### Requirement: Skill Setup Trigger and Readiness Contract
Core SHALL expose a redacted setup/readiness view for each effective Skill derived from its `env_groups`, credential bindings and per-variable status (`configured|missing|disabled|conflict|invalid`), without returning secret values. A Skill with no required environment variables MUST be `ready` with no setup guide needed; a Skill with any non-`configured` required key MUST be `needs_setup`. Desktop SHALL automatically enter or offer the setup guide after Skill create/install/update when `needs_setup`, and MUST expose a `完成配置`/`需配置` entry on the Skill card for later access. Readiness MUST mean configuration requirements are satisfied in HEK only and MUST NOT claim external service connectivity.

#### Scenario: Skill install with missing variables opens setup guide
- **WHEN** a Skill with `env_groups` is successfully installed/created and at least one required binding is `missing`
- **THEN** Core reports setup status `needs_setup` with per-group/per-key statuses, and Desktop offers/opens the Skill setup guide for that Skill without marking it ready

#### Scenario: Configured or no-variable Skill is ready without guide
- **WHEN** a Skill has no `env_groups` or every required key resolves to `configured`
- **THEN** Core reports `ready`, Desktop does not auto-open the guide, and the Skill card shows the ready/configured state without an unresolved-warning badge

#### Scenario: Redacted readiness never leaks values
- **WHEN** Desktop or an API/client reads Skill setup/readiness metadata
- **THEN** the response contains skill/scope/environment/env key/status/last_used/bindings metadata and diagnostics only, and never contains any credential value or secret file content

### Requirement: Stepwise Partial Configuration and Resumability
The setup guide SHALL group required variables by environment/group, show each variable's current status and last-used metadata, and allow each step/variable to be saved independently through Core's patch-based `save_skill_env` semantics. Users MUST be able to configure steps out of order, close the guide, reopen it later, and continue without losing already saved bindings; `稍后完成` MUST be allowed without pretending the Skill is ready. Unsubmitted fields/values MUST remain unchanged, saved values MUST NOT be displayed in plaintext, and a failed save MUST preserve the user's input and the previous stored bindings.

#### Scenario: Configure one environment and return later
- **WHEN** a user fills only the `test` environment variables and saves, then closes the guide and reopens the Skill setup later
- **THEN** the `test` bindings remain configured, the `prod` step still shows its prior status (`missing`/etc.), and the guide resumes from current state without requiring the completed fields again

#### Scenario: Out-of-order steps and partial save
- **WHEN** a user configures the production step before the test step or saves only one of several variables
- **THEN** Desktop submits only the changed/non-empty fields as a patch, Core preserves the other variables and comments, and the guide updates only the saved variable statuses

#### Scenario: Save failure preserves input and previous state
- **WHEN** a guide save fails because of an invalid value, permission/write error, conflict or transient service failure
- **THEN** Desktop shows a localized inline error, keeps the user's entered text for retry, does not mark the variable configured, and Core keeps the previous credential bindings/values intact

#### Scenario: Finish later is explicitly incomplete
- **WHEN** a user closes the guide with `稍后完成` while some required variables are still non-configured
- **THEN** the Skill remains `needs_setup` with a visible `需配置` status and the saved partial progress remains available for the next open

### Requirement: Credential Revision and Conflict Protection
Core credential binding metadata SHALL expose a deterministic revision/version (or equivalent optimistic concurrency token), and setup-guide saves MUST carry the expected revision when provided by the client. A stale guide save whose expected revision no longer matches MUST fail closed with a structured conflict/credential diagnostic, MUST NOT overwrite newer bindings, and Desktop MUST refresh the status and ask the user to review/retry the pending changes.

#### Scenario: Stale setup page cannot overwrite newer bindings
- **WHEN** the credential metadata changes after a setup guide was opened and the stale guide submits a patch with the old expected revision
- **THEN** Core rejects the save with a conflict/credential diagnostic, leaves all newer bindings/values untouched, and Desktop reloads current status rather than retrying blindly

#### Scenario: Concurrent successful save refreshes revision
- **WHEN** a setup save succeeds
- **THEN** Core returns the new redacted status/revision metadata and Desktop updates the guide's expected revision and per-variable badges

### Requirement: Completion Validation, Refresh and Update Re-evaluation
The setup guide's completion action MUST revalidate every required environment binding through Core, block completion with structured diagnostics when any key is missing/disabled/conflict/invalid, and mark the Skill `ready` only when all requirements are `configured`. Successful completion/save MUST refresh the Skill card, Settings Skill list and `+` action catalog via `skills_changed` without restart. When a later Skill update adds/changes required variables, the setup status MUST become `needs_setup` again for the new requirements while preserving existing bindings.

#### Scenario: Completion blocks on unresolved variable
- **WHEN** the user clicks complete while a required key is `missing`, `disabled`, `conflict` or `invalid`
- **THEN** Core returns the unresolved statuses/diagnostics, Desktop keeps the guide open, focuses/highlights the affected environment/variable, and does not claim readiness

#### Scenario: Successful completion refreshes all Skill surfaces
- **WHEN** every required key is `configured` and the user completes setup
- **THEN** Core reports `ready`, Desktop closes/updates the guide, refreshes the Skill card, Settings list and `+` actions via `skills_changed`, and shows no unresolved environment warning

#### Scenario: Skill update introduces new required variables
- **WHEN** an updated Skill version adds or renames a required environment key not configured yet
- **THEN** after the successful update Core reports `needs_setup` for the new requirement, Desktop offers the guide again, and previously configured unrelated bindings remain intact

### Requirement: Desktop Setup Guide Presentation and Layering
Desktop SHALL implement the setup guide as a presentation/intent component orchestrated by `SkillsController`/`SkillsService` using the existing `async_task.submit` + monotonic sequence pattern. The guide MUST show steps/groups, status badges, masked inputs with configured placeholders, last-used metadata, progress/saving/failed/success states, keyboard-accessible navigation/focus, narrow-window stacking/wrapping, reduced-motion-safe updates, and localized English/简体中文 text with `retranslate()`. Components MUST NOT call Core engines or write files directly, and MUST NOT display secret values.

#### Scenario: Keyboard and responsive setup navigation
- **WHEN** a user navigates the setup steps/fields with keyboard only or resizes the Desktop window to a narrow width
- **THEN** all steps/fields/actions remain reachable with visible focus, layouts stack/wrap without hiding save/complete/close controls, and unsaved input in other steps is preserved

#### Scenario: Language switch preserves in-progress setup
- **WHEN** the user switches between English and 简体中文 while the setup guide is open with unsaved input
- **THEN** headings, step labels, statuses, placeholders, help/error text and actions retranslate without clearing the inputs or changing the current step

#### Scenario: Stale async response discarded
- **WHEN** an earlier save/reload response arrives after a newer save/step change
- **THEN** Desktop discards the stale response using the monotonic sequence token and does not overwrite newer statuses/input state

### Requirement: Setup Audit, Diagnostics and Compatibility
Core SHALL audit setup-related credential saves/completion with skill/environment/key names, status/revision, actor and outcome without secret values. New diagnostics for revision conflict/unresolved setup MUST be registered with remediation metadata. Existing Skills without `env_groups`, legacy `<global>/secrets/<skill>.env` resolution, quick inline Skill-card credential actions, Skill import/create/update/remove and `skills_changed` behavior MUST remain backward compatible.

#### Scenario: Setup audit contains no secret values
- **WHEN** a guide save or completion check runs
- **THEN** operation/credential audit metadata records skill, env keys, statuses, revision and result only, with no credential value or secrets file content

#### Scenario: Legacy inline card and legacy secrets remain compatible
- **WHEN** an existing Skill has no `env_groups` or only a legacy secrets file and existing Settings tests/card actions run
- **THEN** no setup guide is forced, legacy resolution/status behavior remains intact, and existing Skill management surfaces continue to work
