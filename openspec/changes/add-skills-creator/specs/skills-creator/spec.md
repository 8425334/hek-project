## ADDED Requirements

### Requirement: Built-in Skills Creator Guidance Skill
Core SHALL ship a non-removable built-in `skills-creator` Skill under `hek-core/assets/skills/skills-creator/` with `manifest.yaml`, `SKILL.md`, and references covering pack format, safety policy, operations runbook, script guidance, and examples. The built-in Skill MUST declare the auxiliary prompt action `create_skill` so Desktop can expose `创建技能` in the Skills category of the `+` action bar, MUST be listed and readable through existing `hek_skill_list`/`hek_skill_read` and `hek://skill/skills-creator/*` resources, and MUST NOT be removable or overwritable by imported or generated packs. The `SKILL.md` MUST require the Agent to clarify the scenario, environments, resources, forbidden actions, credential names, output expectations, and approval constraints before generating any draft; MUST default production environments to read-only with explicit approval and bounded limits; MUST prefer prompt-only Skills or fixed diagnostic checks over arbitrary SQL/shell scripts; and MUST require the Agent to submit the draft through `hek_skill_propose` instead of writing Skill files directly.

#### Scenario: Built-in skills-creator available in catalog and action bar
- **WHEN** Core resolves the effective Skill catalog with no imported Skills
- **THEN** `skills-creator` is listed with source `builtin`, one `SKILL.md`, its reference files, and action `skills-creator.create_skill` with a localized title/description and prompt that directs the Agent to read the Skill before acting

#### Scenario: Creator guidance enforces clarification and safety gates
- **WHEN** an Agent follows `skills-creator` for an operations troubleshooting request that mentions test and production environments
- **THEN** the Skill instructs the Agent to collect environment/resource/forbidden-action/credential/limit requirements, define a production safety matrix, and refrain from generating a draft until those critical answers are present

#### Scenario: Built-in creator Skill is protected
- **WHEN** an import, remove, or generated draft attempts to target the built-in name `skills-creator`
- **THEN** Core rejects the operation with `skill.name-reserved` or `skill.builtin-readonly` and no files change

### Requirement: Skill Safety Policy Contract
Core SHALL define the `skill-safety.v1` contract through `contracts/schemas/skill-safety.v1.json` for an optional `safety.yaml` file inside a Skill pack, validated with engine semantic rules. The policy MUST support an environment map (at least environment id, level, `read_only`, `requires_approval`, `allowed_operations`, `forbidden_operations`, limits including timeout/max rows/time range/max output/max concurrency, and target requirements such as read-only credentials), action policy entries binding action ids to allowed environments/risk/approval requirements, and script policy entries binding declared script ids to allowed environments and per-environment `env_required` variable names. Unknown fields, undeclared action/script ids, invalid environment ids, invalid limits, or duplicate entries MUST be rejected with structured diagnostics and no installation. Packs without `safety.yaml` MUST remain valid under `skill-pack.v1` with unchanged behavior. Production-level environments MUST be rejected unless `read_only` is true, `requires_approval` is true, forbidden operations include write/DDL/DML/restart/kill/shell mutation categories, and all bounded limits are declared.

#### Scenario: Valid safety policy accepted
- **WHEN** a pack provides `safety.yaml` with `schema_version: 1`, `test` and `prod` environments, per-action and per-script bindings, and complete production read-only/approval/limit constraints
- **THEN** Core accepts the policy, exposes its normalized environment summaries in Skill metadata, and preserves the pack's existing manifest validation result

#### Scenario: Production environment without mandatory guardrails rejected
- **WHEN** `safety.yaml` declares a production-level environment without `read_only: true`, without `requires_approval: true`, with missing timeout/row/time-range limits, or with a forbidden-operations list that permits write/destructive operations
- **THEN** Core rejects the draft or pack with `skill.safety-invalid` diagnostics naming the offending environment and field and installs nothing

#### Scenario: Invalid references and unknown fields rejected
- **WHEN** `safety.yaml` references an action or script id not declared in `manifest.yaml`, uses an unsupported schema version, or contains unknown fields
- **THEN** Core rejects it with `skill.manifest-invalid` or `skill.safety-invalid` diagnostics without writing target files

#### Scenario: Legacy pack without safety policy remains compatible
- **WHEN** an existing `skill-pack.v1` pack has no `safety.yaml`
- **THEN** Core accepts it as before, lists it without safety metadata, and `hek_skill_run` continues to require only the existing manifest/environment/approval checks

### Requirement: Creator Draft Contract and Storage Isolation
Core SHALL define a bounded `skill-draft.v1` draft model containing a draft id, scope (`project` or `global`), project root binding when project-scoped, session/conversation id, name, version, description, file map (relative path to text content), summary metadata, and optional safety policy metadata. Drafts submitted through `hek_skill_propose` MUST be persisted under `<global>/v2/skill-drafts/<draft_id>.json` with restrictive permissions, MUST obey the same path whitelist, allowed extensions, credential-file ban, symlink rejection, file count/size/total-size limits, and reserved-name checks as `skill-pack.v1`, and MUST NOT write anything under `<global>/plugins/skills/`, `<project>/.hek/plugins/skills/`, `<project>/.hek/skills.yaml`, or any Agent Skill root before confirmation. Draft submission MUST reject missing `manifest.yaml`/`SKILL.md`, invalid frontmatter, project-scope requests for a missing project root, and explicitly oversized or binary payloads with structured diagnostics.

#### Scenario: Valid draft stored without target side effects
- **WHEN** an Agent proposes a valid draft with `scope: project`, a valid project root, manifest/SKILL/reference/script files, and optional safety policy
- **THEN** Core stores the draft under the global draft directory with restrictive permissions, returns a bounded draft id and summary, and the target project `.hek/plugins/skills/` tree and global installed Skill tree remain unchanged

#### Scenario: Unsafe or malformed draft rejected before persistence
- **WHEN** a draft includes path traversal, absolute paths, symlinks, `.env*`/`secrets/` files, unsupported extensions, too many files, oversized content, missing manifest/SKILL.md, or invalid frontmatter
- **THEN** Core returns a blocked envelope with the corresponding `skill.*` diagnostic and writes no draft or target files

#### Scenario: Name conflict and scope validation
- **WHEN** a draft uses a reserved built-in name, an invalid identifier, an existing installed name in the selected scope, or project scope without a valid project root
- **THEN** Core rejects it with `skill.name-reserved`, `skill.name-invalid`, `skill.name-conflict`, or a project-root diagnostic and preserves all existing Skills and drafts

### Requirement: Draft Validation and Static Safety Analysis
Core SHALL validate every draft before proposal and again before install planning. Validation MUST run manifest/file structural checks and safety checks, MUST require an approved production policy matrix when any production-level environment is declared, MUST require every script bound to a production environment to declare `risk: read` unless the policy explicitly routes it through an approval-only non-production path, and MUST reject drafts whose declared scripts contain static dangerous operation patterns for production-bound scripts (DDL/DML write statements such as INSERT/UPDATE/DELETE/DROP/ALTER/TRUNCATE, process restart/kill/systemctl stop, destructive shell/remove operations, or undeclared shell execution helpers). Static analysis MUST report deterministic diagnostics `skill.static-risk` with file, line or matched pattern metadata and MUST NOT execute draft code. Scripts requesting raw arbitrary SQL or shell input for a production-bound action MUST be rejected unless represented as bounded check ids/enums in `args_schema`.

#### Scenario: Production troubleshooting draft passes safety validation
- **WHEN** a draft defines test/prod environments, production read-only + approval policies with bounded limits, fixed diagnostic script actions with enums/limits, no write operations, and environment-specific credential variable names
- **THEN** validation succeeds, returns no blocking diagnostics, and includes the production safety summary and file manifest in the plan preview

#### Scenario: Production write or dangerous script rejected
- **WHEN** a production-bound script is declared `risk: write`, contains forbidden write/restart/kill/delete/shell patterns, or accepts arbitrary SQL/shell strings in production arguments
- **THEN** Core rejects the draft with `skill.static-risk` or `skill.safety-invalid` diagnostics identifying the script and reason and never installs or executes it

#### Scenario: Static check never executes draft code
- **WHEN** a draft contains a Python script with side effects at import or top level
- **THEN** validation and static analysis inspect text/AST metadata only, do not spawn the script, and return validation results without running code

### Requirement: Skill Proposal MCP and Desktop Confirmation Request
HEK MCP SHALL expose `hek_skill_propose(scope, project_root?, files, summary?, conversation_id?)` that validates and stores a bounded draft and creates a session-bound Desktop `skill.create` request through `desktop_requests`; it MUST NOT install files or run scripts. The `skill.create` request MUST carry the draft id, scope, bounded file list/summary, validation diagnostics, and production safety summary; `desktop_requests` MUST accept only session-bound `skill.create` payloads conforming to the contract and MUST reject cross-session/expired/invalid payloads. Calling `hek_skill_propose` without a valid Desktop session MUST fail closed with `desktop.channel-unavailable` and write no request; an invalid draft MUST return the validation blocked envelope without creating a pending request. A rejected/cancelled `skill.create` request MUST clean up or mark the draft cancelled so it cannot later be installed without resubmission.

#### Scenario: Agent proposes draft and Desktop receives review request
- **WHEN** an Agent calls `hek_skill_propose` with a valid draft inside an active Desktop session
- **THEN** MCP returns an ok or pending envelope with draft id, validation summary, and request id; the draft exists only in the draft store and a pending `skill.create` request is visible to the bound Desktop session

#### Scenario: Invalid draft or missing session rejected
- **WHEN** `hek_skill_propose` is called with an invalid draft or without a valid Desktop session
- **THEN** Core returns a blocked envelope (`skill.*` diagnostics or `desktop.channel-unavailable`), creates no pending request, and writes no target Skill files

#### Scenario: Cancelled request cannot be installed
- **WHEN** the user cancels or the `skill.create` request expires and a later apply attempts to use the same draft/request
- **THEN** Core rejects it with a cancelled/expired diagnostic and no Skill files are installed

### Requirement: Skill Creation Install Transaction and Refresh
Core SHALL provide `skill.create.plan` and `skill.create.apply` (and corresponding Desktop channel/confirm semantics) that install a validated draft using the existing `Plan → Confirm → Apply → Receipt` transaction. Planning MUST verify the draft/request/session binding, rerun validation, verify target scope/collision rules, return a snapshot-bound `plan_id` with file list, digest, safety summary, scripts, actions, `env_required`, diagnostics, and MUST NOT modify target directories. Apply MUST require explicit confirmation, reject missing/unknown/stale plans with no changes, back up any explicitly allowed update target, install files atomically into the selected scope, update skill state/digest/version, record a receipt and operation log entry, consume/mark the draft and request, and preserve existing skill-pack enablement/action overrides. Successful install MUST refresh Desktop's skill catalog and `+` Skills actions without restart so `skills-creator` output appears immediately; failed apply MUST restore previous files/state and keep the draft available for retry or cancellation.

#### Scenario: Confirmed draft installs as effective Skill
- **WHEN** a user confirms a `skill.create.plan` derived from a valid pending draft and applies with explicit confirmation
- **THEN** Core verifies the snapshot, backs up existing files when applicable, installs the pack atomically into the chosen global or project scope, records the digest/state/receipt, marks the draft consumed, and the Skill appears in `hek_skill_list` and contributed actions after Desktop refresh

#### Scenario: Stale or unconfirmed plan rejected
- **WHEN** apply is called without explicit confirmation, with an unknown plan id, after target/state changed since planning, or from a different Desktop session than the `skill.create` request
- **THEN** Core returns a blocked envelope (`plan.changed`/`skill.approval-invalid`/`confirmation.required`), leaves targets unchanged, and keeps the draft uncorrupted

#### Scenario: Apply failure rolls back and allows retry
- **WHEN** an atomic write/state update fails during `skill.create.apply`
- **THEN** Core rolls back all written files and state, records the failure diagnostic/receipt outcome, preserves any previous pack, and the draft remains available for a new plan or cancellation

### Requirement: Production Safety Runtime Enforcement
When an effective Skill contains a valid `safety.yaml`, Core script execution (`hek_skill_run`/runner) MUST enforce that policy before spawning and during result handling. The call MUST require an explicit `env` selector argument when safety environments are declared; the selector MUST be validated against declared environments and the selected action/script bindings; `env_required` variables MUST be resolved only for the selected environment and only those values may be injected into the child environment (never credentials of other environments); `risk: write` scripts MUST be rejected in `read_only` environments; execution in environments marked `requires_approval` MUST require the existing Desktop-bound two-step approval bound to skill/script/environment/args/session/digest and single-use consumption; effective timeout MUST be the smaller of script timeout and environment limit; max concurrency/output limits and forbidden operations MUST be enforced or rejected before spawn; result envelopes and audit events MUST include the selected environment and policy outcome and MUST keep output truncated/redacted as before. Existing packs without `safety.yaml` MUST retain current runner behavior. Missing/invalid environment selector, forbidden environment/action binding, cross-environment variable request, or disallowed write risk MUST return blocked envelopes with `skill.environment-invalid`, `skill.safety-denied`, or `skill.env-missing` before spawning.

#### Scenario: Production read-only script requires approval and isolated environment
- **WHEN** an Agent calls `hek_skill_run` for a safety-governed Skill with `env: prod`, a declared read-only script and valid bounded arguments
- **THEN** Core validates the production policy, returns a pending `user.prompt` approval tied to the session/env/args/digest for the first call, injects only the production environment variables when confirmed, applies the smaller timeout/limits, truncates/redacts output, and records an audit event containing `environment: prod` and the policy outcome

#### Scenario: Write script or invalid environment rejected in production
- **WHEN** `env: prod` targets a `risk: write` script, a script/action not permitted for production, an unknown environment, or a missing env selector on a safety-governed Skill
- **THEN** Core returns `skill.safety-denied` or `skill.environment-invalid` without spawning the process or creating approval records

#### Scenario: Test and production credentials stay isolated
- **WHEN** a safety-governed Skill declares different environment variables for `test` and `prod` and executes with `env: test`
- **THEN** the child process receives only the test environment variables and never receives production variables; selecting `env: prod` resolves only production variables and missing names block with `skill.env-missing` listing names only

### Requirement: Desktop Skills Creator Entry and Draft Review UX
Desktop SHALL expose Skills Creator from both the `+` action bar's Skills category (`创建技能` / `skills-creator.create_skill`) and Settings → Skills & Extensions (`创建技能`), with global/project scope selection available for Settings entry and default project scope when a workspace project is active. Selecting the `+` action MUST use the existing tag mode (input tag showing the action, user can add a question, sending emits only the tag + user question in conversation display while the Agent receives the full skills-creator prompt). Pending `skill.create` drafts MUST render as a `skill_draft` card in the conversation feed showing name/version/scope/description, environment safety matrix, actions, scripts with risk and env variable names, validation diagnostics, expandable file tree and read-only file preview, and buttons for `安装技能`/`继续修改`/`取消`; installation MUST show the existing processing spinner/status while applying and show a final result/error in the feed. Confirming install MUST call the Core plan/apply transaction through the existing Qt-free Desktop service/async task pattern (monotonic sequence; discard stale results), refresh Skills settings and `+` actions (`skills_changed`), and never directly write Skill files or call Core engine from a widget. All new user-facing text MUST be localized in English and 简体中文 with `retranslate()`.

#### Scenario: User creates a skill from the plus action bar
- **WHEN** a user opens the `+` action bar, chooses `创建技能`, describes a test/production troubleshooting need, and sends the message
- **THEN** the input shows the `创建技能` tag, the conversation shows tag + user question without internal prompt text, the Agent uses `skills-creator` to ask safety questions, and no file is installed until the draft is proposed and confirmed

#### Scenario: Draft review card previews and installs with progress
- **WHEN** a pending `skill.create` draft arrives for the active conversation and the user expands file preview and clicks `安装技能`
- **THEN** the card shows the environment safety matrix and validation diagnostics, the feed displays processing spinner/status during apply, and on success shows a receipt summary, refreshes the Skills list and `+` Skills actions, and marks the draft installed

#### Scenario: Cancel, reject, or edit draft does not modify installed Skills
- **WHEN** the user chooses `取消` or continues editing a draft, or installation validation/apply fails
- **THEN** installed Skill files remain unchanged (previous pack restored on apply failure), cancellation cleans the pending request/draft state, and any error diagnostic is surfaced in the card/feed with retry or close affordance

### Requirement: Skills Creator API and Compatibility Surface
Core SHALL expose `skill.draft.validate`, `skill.create.plan`, and `skill.create.apply` through the JSON-RPC API using `api-envelope.v1` and consistent diagnostics/exit codes. Requests that install or mutate Skill state MUST enforce Desktop-channel/confirm rules consistent with existing `skill.*` operations; invalid/unknown draft or plan ids, cross-session requests, unsafe drafts, and unconfirmed applies MUST fail closed with no target writes. Existing `skill.catalog`, `skill.import.*`, `skill.set-enabled.*`, `skill.remove.*`, `hek_skill_list`, `hek_skill_read`, `hek_skill_run`, `hek://skill/*` resource behavior, and `skill-pack.v1` compatibility MUST remain unchanged. Public diagnostics/error catalog additions MUST cover `skill.safety-invalid`, `skill.static-risk`, `skill.draft-invalid`, `skill.draft-not-found`, `skill.environment-invalid`, and `skill.safety-denied` with localized remediation metadata.

#### Scenario: API validates and plans without side effects
- **WHEN** a caller uses the API to validate a draft or create a plan for a valid draft
- **THEN** the response uses the standard envelope with validation diagnostics, draft/plan ids and safety summary, and no installed Skill directory or state changes

#### Scenario: API enforces confirmation and Desktop channel boundaries
- **WHEN** an API caller tries to apply a creation plan without explicit confirmation, from a non-Desktop channel where required, with an unknown/stale plan, or with a cross-session draft binding
- **THEN** Core returns the corresponding blocked envelope and preserves all Skill files, state, and drafts

#### Scenario: Existing skill surface remains compatible
- **WHEN** existing Skill catalog/import/run/MCP/resource tests run after this change
- **THEN** legacy `skill-pack.v1` packs without safety policy, built-in `workspace-actions`/`engineering`, and existing MCP/API/CLI methods continue to behave as before with no forced migration
