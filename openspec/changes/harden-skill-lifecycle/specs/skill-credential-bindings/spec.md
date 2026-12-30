## ADDED Requirements

### Requirement: Global Skill Credential Store and Binding Contract
Core SHALL own a global Skill credential store and binding metadata outside Skill packs and project repositories, encouraging a structured schema (for example `skill-credential-bindings.v1` in `<HEK_GLOBAL_DIR>/v2/`) while remaining backward compatible with existing `<HEK_GLOBAL_DIR>/secrets/<skill>.env` values. Each credential binding MUST declare `skill`, optional `environment`/`env_group`, `env_key`, optional `credential_key`, `status` (`active`/`disabled`), and timestamps (`created_at`, `updated_at`, optional `last_used_at`); secret values MUST stay in controlled global files with atomic writes and `0600` permissions, MUST reject symlink targets/parents and invalid names/values, and MUST NEVER be returned by Core APIs, MCP, Desktop services, diagnostics, audit or UI.

#### Scenario: Save credentials returns redacted metadata only
- **WHEN** Desktop saves a value for `OPS_PROD_DB_DSN` for a global or project Skill
- **THEN** Core atomically stores the value under the global HEK directory with restrictive permissions, returns the Skill name, env key, status and configured keys/metadata, and the response contains no secret value

#### Scenario: Existing secrets file remains readable
- **WHEN** a Skill has an existing `<HEK_GLOBAL_DIR>/secrets/<skill>.env` with valid `KEY=VALUE` lines and no structured binding metadata
- **THEN** Core derives equivalent active bindings and resolution status from that file so existing installed Skills continue to run without migration

#### Scenario: Unsafe paths and malformed bindings rejected
- **WHEN** a save/resolve operation targets a symlinked global secrets file/directory, an invalid environment variable name, a multi-line/oversized value, or an invalid binding/credential key
- **THEN** Core returns `skill.env-invalid` (or a credential-binding diagnostic) and leaves previous files, bindings and values unchanged

### Requirement: Credential Configuration Status Enum and Resolution
Core SHALL report and enforce the status enum `configured | missing | disabled | conflict | invalid` for every required Skill environment key in catalog/env-status metadata and before script execution. Resolution MUST read the selected environment's active binding (host process environment may take documented precedence), MUST fail closed with structured diagnostics before spawning a script or creating an execution approval when the status is `missing`, `disabled`, `conflict` or `invalid`, and MUST keep cross-environment values isolated.

#### Scenario: Missing versus configured status
- **WHEN** a Skill declares `OPS_TEST_DB_DSN` and `OPS_PROD_DB_DSN` and only `OPS_TEST_DB_DSN` is bound/configured
- **THEN** status metadata reports the test key as `configured` and the prod key as `missing`, and `missing_env` lists only the missing key

#### Scenario: Disabled, conflict and invalid block execution
- **WHEN** the selected environment key's binding is disabled, has duplicate/ambiguous mappings to different credential keys, or is malformed
- **THEN** status reports `disabled`, `conflict` or `invalid` respectively and `hek_skill_run`/runner returns a blocked envelope before spawn and before creating any approval request

#### Scenario: Selected environment only
- **WHEN** a safety-governed Skill executes with `env: test`
- **THEN** Core resolves and injects only the active test-environment credential bindings and never resolves, injects or reports prod credential values

#### Scenario: Status available in catalog and Desktop refresh
- **WHEN** Core lists skills after a credential change
- **THEN** each Skill's `env_groups`/credential status metadata reflects the new per-environment statuses and `missing_env`, and Desktop receives metadata without plaintext values

### Requirement: Patch Updates, Rotation, Disable/Enable and Usage Tracking
Core SHALL support partial credential updates: `set` updates only submitted env keys, `remove` removes values, `disable`/`enable` toggles a binding without deleting its stored value, and rotation updates a credential value/key atomically. Unsubmitted keys/values/comments MUST be preserved. Successful resolution/execution MUST update `last_used_at` and audit metadata (without values); failed writes MUST leave the previous state intact.

#### Scenario: Partial patch preserves other keys
- **WHEN** a caller saves a new value for `OPS_PROD_DB_DSN` only
- **THEN** `OPS_TEST_DB_DSN` and unrelated secrets/comments remain unchanged and the update is atomic

#### Scenario: Disable keeps value but stops use
- **WHEN** a binding is disabled and later re-enabled
- **THEN** the value remains stored and hidden while disabled, status is `disabled` and execution is blocked; after re-enable the status returns to `configured` and execution resolves the same value

#### Scenario: Rotation updates atomically
- **WHEN** a credential value/key is rotated
- **THEN** the new value is written atomically with a new revision/timestamp, the old value is no longer resolvable, and a failed write/rotation leaves all previous values and bindings intact

#### Scenario: Last-used metadata recorded without secrets
- **WHEN** a Skill script successfully resolves credentials and runs
- **THEN** credential metadata/audit records `last_used_at` and skill/env/script/outcome metadata with no credential value

### Requirement: Per-Environment Mapping and Conflict Detection
Core SHALL allow a Skill's logical `env_key` to map to a `credential_key` per environment (for example test vs prod can refer to distinct credential records/keys) and MUST detect duplicate or ambiguous mappings as `conflict`. Environment metadata MUST expose available environments/levels and variable names without exposing credential values; mapping changes MUST NOT silently alter other environments.

#### Scenario: Distinct test/prod credential keys
- **WHEN** `OPS_DB_DSN` is mapped to `test_ro` in the test environment and `prod_ro` in the production environment
- **THEN** selecting `env: test` resolves `test_ro` only and selecting `env: prod` resolves `prod_ro` only

#### Scenario: Ambiguous mapping detected
- **WHEN** the same environment/env_key is bound to two different active credential keys
- **THEN** Core reports `conflict`, refuses to pick one arbitrarily, blocks execution before spawn, and leaves both records unmodified

### Requirement: Desktop Low-code Credential UX
Desktop Skills settings SHALL render each Skill's environment groups and per-variable credential status (`configured`/`missing`/`disabled`/`conflict`/`invalid`), masked inputs with configured placeholders, save intent that submits only changed/non-empty fields as a patch, and disable/enable plus last-used display where available. All components MUST remain presentation/intent-only, call Core through the Qt-free `SkillsService`/async task pattern with monotonic sequence tokens, never show plaintext values, provide localized en/简体中文 text with `retranslate()`, and refresh Skill cards and `+` actions after success.

#### Scenario: Configure a single variable from Desktop
- **WHEN** a user enters a value for one missing variable and clicks Save on a Skill card
- **THEN** Desktop submits only that field as a patch, shows progress, updates status to `configured` after refresh, clears the input, and preserves other variables' values/status

#### Scenario: Disabled/conflict status is actionable
- **WHEN** a Skill variable is reported `disabled` or `conflict`
- **THEN** the card shows a localized status badge and retry/enable guidance, keeps execution blocked, and does not display any secret value

#### Scenario: Save or reload failure preserves state
- **WHEN** the patch save fails (invalid value, permission error, concurrent cache/save failure) or refresh fails
- **THEN** the UI surfaces a localized error, does not mark the variable configured, and Core preserves the previous credential store/bindings

#### Scenario: Language switch retranslates credential UI
- **WHEN** the user switches between English and 简体中文 while the Skill settings section is open
- **THEN** headings, environment group labels, status badges, placeholders and save/disable actions retranslate without losing unsaved input state

### Requirement: Credential API/MCP Hygiene, Diagnostics and Compatibility
Any Core API/MCP/service surface exposing Skill credential configuration SHALL return metadata/status only and MUST NOT return secret values; existing Skills without credential metadata continue to work with `<global>/secrets/<skill>.env` and host environment variables. New diagnostics such as `skill.env-invalid`, `skill.credential-conflict` and `skill.credential-disabled` MUST be registered with remediation metadata, and credential changes MUST NOT modify project fact files, Skill pack contents or Agent Skill roots.

#### Scenario: Metadata-only API/MCP response
- **WHEN** a caller reads Skill credential status or saves a credential through an API/MCP/Desktop service
- **THEN** the response contains skill/env/key/status/timestamps/diagnostics only and never the secret value or secret file content

#### Scenario: Legacy Skill and runner compatibility
- **WHEN** existing tests run classic Skills without credential binding metadata or safety policy
- **THEN** host environment and legacy secrets file resolution behave as before, no migration is forced, and no existing API/MCP envelope or runner behavior regresses
