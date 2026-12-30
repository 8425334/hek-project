## ADDED Requirements

### Requirement: Skill Pack Manifest Contract
Core SHALL define the `skill-pack.v1` contract for built-in and externally imported Skill packs through `contracts/schemas/skill-pack.v1.json` plus engine semantic validation, and MUST reject manifests that violate the contract without writing any installed files. A pack MUST contain `manifest.yaml` and a non-empty `SKILL.md` with YAML frontmatter declaring `name` and `description` whose `name` matches the manifest; `schema_version` MUST be `1`; `name` MUST match `^[a-z0-9][a-z0-9-]{0,63}$` and MUST NOT use reserved names (built-in Skill names such as `engineering` and `workspace-actions`, or any `openspec-*` name); `version` MUST be a bounded SemVer string; `description` MUST be a non-empty bounded string; `entry` defaults to `SKILL.md` and MUST reference a Markdown file inside the pack. Unknown top-level, script, action, label, or condition fields MUST fail validation.

#### Scenario: Valid Skill pack accepted
- **WHEN** a pack provides `schema_version: 1`, a valid unique `name`, `version`, `description`, `SKILL.md` frontmatter matching the name, and optional well-formed `scripts` and `actions`
- **THEN** Core accepts the manifest, computes the pack file manifest and digest, and exposes the pack metadata for planning

#### Scenario: Reserved or invalid Skill name rejected
- **WHEN** a pack uses a name that fails the identifier pattern or equals a built-in name or starts with `openspec-`
- **THEN** Core rejects it with a blocked envelope and a `skill.name-reserved` or `skill.name-invalid` diagnostic and no files are installed

#### Scenario: Unsupported schema version or unknown fields rejected
- **WHEN** `schema_version` is missing or not `1`, or the manifest or nested script/action/label/`when` objects contain unknown fields
- **THEN** Core rejects the pack with `skill.manifest-invalid` or `skill.schema-unsupported` diagnostics without writing any files

#### Scenario: Script and action declarations validated
- **WHEN** a script uses an unsupported `runtime` (anything other than `python`), a `risk` outside `read`/`write`, an `env_required` entry that is not an environment variable name, an invalid `args_schema`, or an action uses `kind` other than `prompt`, invalid identifiers, duplicate ids, a prompt variable outside `{input}`, `{project}`, `{project_name}`, `{root}`, `{workspace}`, `{language}`, or a `when` predicate outside `project_markers`/`agent`/`language`
- **THEN** Core rejects the pack with structured `skill.manifest-invalid` or `skill.action-kind-unsupported` or `skill.prompt-invalid` diagnostics and lists the offending fields

#### Scenario: Unsafe pack content rejected
- **WHEN** the pack contains symlinks, path traversal segments, files with unsupported extensions, credential-like files (`.env*` or files under `secrets/`), more than 200 files, a single file larger than 512 KiB, or more than 2 MiB of unpacked content
- **THEN** Core rejects the pack with `skill.path-invalid`, `skill.symlink-rejected`, `skill.file-type-unsupported`, `skill.credentials-rejected`, `skill.pack-too-large`, or `skill.pack-too-many-files` diagnostics and installs nothing

### Requirement: Built-in Workspace Actions Skill
Core SHALL ship the built-in Skill `workspace-actions` under `hek-core/assets/skills/workspace-actions/` with `manifest.yaml`, `SKILL.md`, and reference documents, and that Skill SHALL declare the original three auxiliary actions: `requirement_create` (icon `add_task`, order 10, labels/prompt keys `workspace.chat.aux_requirement_create`, `workspace.chat.aux_requirement_create_desc`, `workspace.chat.prompt_requirement_create`, reference `references/requirement-create.md`), `requirement_explore` (icon `explore`, order 20, keys `workspace.chat.aux_requirement_explore`, `workspace.chat.aux_requirement_explore_desc`, `workspace.chat.prompt_requirement_explore`, reference `references/requirement-explore.md`), and `code_analysis` (icon `code`, order 30, keys `workspace.chat.aux_code_analysis`, `workspace.chat.aux_code_analysis_desc`, `workspace.chat.prompt_code_analysis`, reference `references/code-analysis.md`). The built-in Skill MUST use `skill-pack.v1` validation, MUST be hosted read-only through Core assets and HEK MCP, MUST NOT be removable, overwritable, or disabled as a whole, and its prompts MUST direct the Agent to read the corresponding reference via `hek_skill_read(skill="workspace-actions", path="references/<file>.md")`.

#### Scenario: Built-in workspace-actions Skill available
- **WHEN** Core resolves the effective Skill catalog with no imported Skills
- **THEN** `workspace-actions` is listed with source `builtin`, version from its manifest, one `SKILL.md`, the three reference files, and actions `workspace-actions.requirement_create`, `workspace-actions.requirement_explore`, `workspace-actions.code_analysis` in that order

#### Scenario: Built-in Skill reference readable through MCP
- **WHEN** an Agent calls `hek_skill_read` with `skill="workspace-actions"` and `path="references/requirement-create.md"`
- **THEN** MCP returns the reference content with `skill`, `version`, and `path` metadata

#### Scenario: Built-in Skill protected from import and removal
- **WHEN** an import or remove plan targets a built-in Skill name such as `workspace-actions` or `engineering`
- **THEN** Core rejects it with a `skill.name-reserved` or `skill.builtin-readonly` diagnostic and no files change

#### Scenario: Engineering Skill compatibility preserved
- **WHEN** a caller reads the existing `engineering` Skill through `hek_skill_read(path="SKILL.md")` or resource `hek://skill/engineering`
- **THEN** the existing content, version, file list, and resource URIs remain available, `engineering` is listed as builtin read-only with no scripts or auxiliary actions, and its existing manifest validation is unchanged

### Requirement: Effective Skill Catalog and Scope Precedence
Core SHALL resolve the effective Skill catalog from built-in assets (registered `engineering` plus `assets/skills/*`), global installed packs under `<global>/plugins/skills/<name>/`, and optional project installed packs under `<project>/.hek/plugins/skills/<name>/`, with precedence project > global > builtin and built-in names reserved from import. Effective skills SHALL expose name, version, description, source (`builtin`/`global`/`project`), scope, enabled flag, digest, scripts metadata (id, runtime, risk, timeout, `env_required` names, description — never environment values), and actions metadata. Installation state and overrides SHALL be stored in `<global>/v2/skills.json` and project `.hek/skills.yaml` (`schema_version: 1`); packs that are disabled, lack a state record, or whose files no longer match the recorded digest MUST be excluded from the effective catalog with a diagnostic while all other Skills remain available.

#### Scenario: Layers merge with project precedence
- **WHEN** the same Skill name is installed globally and in the active project scope and both are enabled
- **THEN** the catalog lists only the project entry for that name and does not expose the shadowed global copy

#### Scenario: Disabled Skill excluded
- **WHEN** an imported Skill is disabled in the effective scope state
- **THEN** it is omitted from the effective catalog, from MCP skill lookup and run, and from contributed auxiliary actions

#### Scenario: Tampered or unmanaged pack isolated
- **WHEN** installed pack files differ from the recorded digest or a directory exists under `plugins/skills/` without a matching state record
- **THEN** Core excludes that Skill with `skill.digest-mismatch` or `skill.state-missing` diagnostics and continues listing and serving all valid Skills

#### Scenario: Invalid pack does not break catalog
- **WHEN** one installed pack fails validation during catalog resolution
- **THEN** Core reports a diagnostic for that pack, excludes it, and still returns the remaining built-in and imported Skills

#### Scenario: Project scope requires existing project root
- **WHEN** a catalog or import request specifies the project scope for a path that is not an existing project directory
- **THEN** Core returns a blocked envelope with a project-root diagnostic and does not write into the project

### Requirement: Skill Pack Import Update and Removal Transactions
Core SHALL provide plan/apply operations for importing, updating, enabling/disabling, and removing Skill packs that follow `Plan → Confirm → Apply → Receipt` semantics. An import plan MUST accept a directory or zip source, materialize and validate it in a temporary directory outside the project repository, prompt/zip-slip/symlink/size/type checks, return a snapshot-bound `plan_id` with a preview of files, digest, scripts, `env_required`, actions, conflicts, and previous version/digest on update, and MUST NOT write to `<global>/plugins/skills/` or `<project>/.hek/plugins/skills/` before apply. Apply MUST require the `plan_id` and explicit confirmation, verify the target snapshot, back up an existing pack before update/removal, install or remove atomically, roll back on failure, record the new digest/version/state and a receipt/operation log entry, delete the consumed plan, and preserve existing enable/disable overrides for identifiers that still exist on update. Same-name updates MUST be planned explicitly with the previous version shown; unconfirmed, stale (`plan.changed`), or unknown plans MUST be rejected without changes.

#### Scenario: Import plan previews without side effects
- **WHEN** a user plans an import from a valid zip or directory for the global or project scope
- **THEN** Core returns `plan_id`, file list with digests, pack digest, scripts, `env_required` names, actions, and conflict status, and the install directory and state files remain unchanged until apply

#### Scenario: Import apply installs and records receipt
- **WHEN** apply runs with the returned `plan_id` and explicit confirmation
- **THEN** Core verifies the snapshot, installs the pack atomically into the selected scope, records digest/version and default enabled state, writes a receipt and operation log entry, and the Skill appears in the effective catalog

#### Scenario: Confirmation and stale plan rejected
- **WHEN** apply is called without explicit confirmation, with an unknown `plan_id`, or after a target changed since planning
- **THEN** Core rejects with a blocked envelope (`plan.changed` for stale plans) and leaves installed files and state unchanged

#### Scenario: Update requires explicit plan and preserves overrides
- **WHEN** a pack with an existing name is imported with a different version or digest
- **THEN** the plan reports the update with previous version/digest, apply backs up the previous pack before replacing it, a disabled Skill stays disabled after update, disabled action ids that still exist stay disabled, and a failure restores the previous pack

#### Scenario: Remove with backup and state cleanup
- **WHEN** a remove plan for an imported Skill is confirmed and applied
- **THEN** Core backs up the pack, removes its files and state entries from the selected scope, records a receipt, and the Skill no longer appears in the catalog or MCP

#### Scenario: Unsafe archive rejected before any write
- **WHEN** a zip source contains traversal paths, absolute paths, symlinks, credential-like files, or exceeds size/file/type limits
- **THEN** the plan is blocked with the corresponding diagnostic, the temporary extraction is cleaned up, and no install or state write occurs

### Requirement: Skill Enablement and Action Disable Overrides
Core SHALL persist Skill-level enablement for imported Skills and per-action disable overrides (including actions of built-in Skills such as `workspace-actions`) through plan/apply state changes, rejecting unknown skill or action identifiers and rejecting attempts to disable or remove built-in Skills themselves. Disabling an imported Skill MUST remove it from the effective catalog, MCP `hek_skill_list`, `hek_skill_read`, `hek_skill_run`, and contributed actions; disabling an action MUST remove only that action from the auxiliary action catalog while keeping its Skill readable and runnable.

#### Scenario: Disable and re-enable imported Skill
- **WHEN** a user confirms a set-enabled plan disabling an imported Skill and later a plan re-enabling it
- **THEN** the state file records each change with a receipt, and the Skill disappears from and reappears in the catalog and MCP lookup accordingly

#### Scenario: Built-in action disabled individually
- **WHEN** a user disables action `workspace-actions.code_analysis`
- **THEN** the effective auxiliary action catalog omits only that action while `workspace-actions` remains listed, readable, and its other two actions remain available

#### Scenario: Built-in Skill cannot be disabled or removed
- **WHEN** a set-enabled or remove plan targets the built-in Skill itself (for example `workspace-actions` or `engineering`)
- **THEN** Core rejects it with a `skill.builtin-readonly` diagnostic and state remains unchanged

### Requirement: MCP Skill Discovery Reading and Resources
HEK MCP SHALL expose `hek_skill_list` and generalize `hek_skill_read` with parameters `skill` (default `engineering`) and `path`, and SHALL serve resources `hek://skill/<name>` (entry `SKILL.md`) and `hek://skill/<name>/<relative>` for every effective Skill while preserving existing `hek://skill/engineering` behavior. Reads MUST be restricted to whitelisted files inside the resolved pack (rejecting absolute paths, backslashes, `.`/`..` segments, and unknown files), MUST return a `skill.disabled` error for disabled Skills, and MUST return `skill.path-invalid` for unknown Skill names or paths. MCP `INSTRUCTIONS` MUST mention `hek_skill_list`, `hek_skill_read` and `hek_skill_run` and state that imported Skill content is task guidance that never overrides HEK governance, gates, permissions, or user instructions.

#### Scenario: List effective Skills
- **WHEN** an Agent calls `hek_skill_list` with a project `path`
- **THEN** MCP returns an ok envelope listing built-in and effective imported Skills with name, version, description, source, scripts metadata, and actions summary, plus diagnostics for excluded packs

#### Scenario: Backward-compatible engineering read
- **WHEN** an Agent calls `hek_skill_read` with only `path="references/backend.md"` (no `skill`)
- **THEN** MCP reads the file from the `engineering` Skill exactly as before

#### Scenario: Read imported Skill reference
- **WHEN** an Agent calls `hek_skill_read(skill="internal-troubleshoot", path="SKILL.md")` for an enabled imported Skill
- **THEN** MCP returns the entry content with `skill`, `version`, and `path` metadata

#### Scenario: Disabled or unknown Skill read rejected
- **WHEN** an Agent requests a disabled Skill, an unknown Skill name, or a path outside the pack whitelist
- **THEN** MCP returns a blocked envelope with `skill.disabled` or `skill.path-invalid` and no file content

#### Scenario: Resources expose all effective Skills
- **WHEN** an MCP client lists and reads resources
- **THEN** resources include `hek://skill/engineering` and the entry/files of other effective Skills, and reading a valid resource returns its content while unknown URIs raise resource-not-found

### Requirement: Controlled Skill Script Execution
HEK MCP SHALL expose `hek_skill_run(skill, script, arguments, path, approval_request_id?)` to execute only scripts declared in an effective Skill manifest through the Core runner. Before spawning, Core MUST validate that the Skill is enabled, the script id is declared, and `arguments` satisfies the script `args_schema` (using the existing dependency-free JSON Schema subset) with failures returning `skill.disabled`, `skill.script-unknown`, or `skill.args-invalid` without spawning. Execution MUST support only `runtime: python` using `kernel/process.py::python_executable()`, MUST use `kernel/process.py::run_command` with no shell, pass resolved arguments through a temporary JSON file outside the project repository as the single argv after the script path, set `cwd` to the project root, enforce the manifest timeout (default 60 seconds, bounds 1–300), cap captured output (65536 characters per stream with a truncation marker), and apply `kernel/redact.py::redact_text` with injected credential values in addition to built-in patterns. Environment variables MUST be limited to a minimal base environment plus values for declared `env_required` names resolved from the host environment or `<global>/secrets/<skill>.env`; missing required names MUST block with `skill.env-missing` before spawning and names only. The result envelope MUST include `stdout`, `stderr`, `exit_code`, `duration_ms`, `truncated`, and `redacted`; non-zero exit MUST return `skill.script-failed`, timeout MUST kill the process and return `skill.timeout`, and unsupported runtimes MUST return `skill.runtime-unsupported`.

#### Scenario: Declared script runs successfully
- **WHEN** an Agent calls `hek_skill_run` for an enabled Skill with a declared read-risk script and schema-valid arguments
- **THEN** Core writes the arguments JSON to a temporary file, spawns the Python script without a shell with cwd at the project root, returns an ok envelope containing stdout/stderr/exit code/duration/truncated/redacted, cleans up the temporary file, and records a `run` audit event

#### Scenario: Invalid arguments rejected before spawn
- **WHEN** `arguments` violates `args_schema` (missing required field, wrong type, unknown property, out-of-range value)
- **THEN** Core returns a blocked envelope with `skill.args-invalid` and never spawns the script

#### Scenario: Required environment missing blocks execution
- **WHEN** an `env_required` variable has no value in the host environment or `<global>/secrets/<skill>.env`
- **THEN** Core returns a blocked envelope with `skill.env-missing` listing only the missing variable names and does not spawn the script

#### Scenario: Timeout and failure handled
- **WHEN** the script exceeds its manifest timeout or exits with a non-zero code
- **THEN** Core terminates the process tree and returns a blocked envelope with `skill.timeout` or `skill.script-failed` including the structured output metadata, and records a `run-failed` audit event

#### Scenario: Output bounded and secrets redacted
- **WHEN** the script writes more than the output cap or echoes an injected credential value or secret-like text
- **THEN** Core truncates stdout/stderr with a marker, replaces secret values with `[REDACTED]`, sets `truncated`/`redacted` flags, and never records plaintext output in audit events

#### Scenario: Undeclared or unsupported script rejected
- **WHEN** `script` is not declared in the Skill manifest, the runtime is not `python`, or the Skill is disabled
- **THEN** Core returns a blocked envelope with `skill.script-unknown`, `skill.runtime-unsupported`, or `skill.disabled` and spawns nothing

### Requirement: Write-Risk Script Confirmation
Scripts with `risk: write` MUST NOT execute until a user explicitly confirms through the existing session-bound Desktop `user.prompt` confirm queue. When an Agent calls `hek_skill_run` for a write-risk script without a valid approval, Core MUST validate the call, verify the Desktop session from environment (`HEK_DESKTOP_SESSION_ID`/`HEK_DESKTOP_SESSION_TOKEN` via `desktop_requests.validate_desktop_session`), create a `user.prompt` confirm request bound to that session, persist a pending approval record binding Skill name, script id, script digest, arguments fingerprint, session id, and project root, and return a pending envelope with `request_id`, `requires_approval: true`, and polling guidance; no script process is started. After the user confirms and the Agent polls `hek_desktop_request_status` to see `answered`, a follow-up `hek_skill_run` with `approval_request_id` MUST verify the request is `answered` with `confirmed: true`, belongs to the same Desktop session and project, matches the current Skill/script/arguments fingerprint, and has not been consumed, then execute the script once and mark the approval consumed. Denied, cancelled, or expired approvals MUST return `skill.denied`; mismatched, reused, or consumed approvals MUST return `skill.approval-invalid`. Write-risk calls without a valid Desktop session (for example manual CLI) MUST fail closed with `desktop.channel-unavailable`. `risk: read` scripts MUST keep working without a Desktop session.

#### Scenario: Write script requires confirmation
- **WHEN** an Agent calls `hek_skill_run` for a `risk: write` script in a valid Desktop session without an approval
- **THEN** Core creates a session-bound `user.prompt` confirm describing the Skill, script, and redacted arguments summary, creates no pending execution, and returns a pending envelope with the request id and polling guidance

#### Scenario: Confirmed approval executes once
- **WHEN** the user confirms the request and the Agent calls `hek_skill_run` again with `approval_request_id` and identical Skill, script, and arguments
- **THEN** Core verifies the approval record and fingerprint, executes the script once, marks the approval consumed, returns the execution envelope, and records a `run` audit event

#### Scenario: Denied approval does not execute
- **WHEN** the user rejects or cancels the confirm request, or it expires, and the Agent calls `hek_skill_run` with that `approval_request_id`
- **THEN** Core returns a blocked envelope with `skill.denied`, starts no process, and records a `run-denied` audit event

#### Scenario: Invalid or reused approval rejected
- **WHEN** `approval_request_id` is unknown, belongs to another session/project, has a different Skill/script/arguments fingerprint, or was already consumed
- **THEN** Core returns `skill.approval-invalid` and executes nothing

#### Scenario: Manual CLI write call fails closed
- **WHEN** a write-risk script is requested from an MCP process without a valid Desktop session environment
- **THEN** Core returns `desktop.channel-unavailable`, creates no request, and starts no process

### Requirement: Skill Audit and Metrics
Core SHALL extend the existing Skill audit record at `.hek/state/skill-events.jsonl` to accept `run`, `run-failed`, and `run-denied` events while preserving `loaded`, `selected`, `verified`, `fallback`, and `completed`, and SHALL aggregate them in `skill_metrics` by event, skill, version, and script id. Audit records MUST include only metadata such as Skill name/version, script id, exit code, duration, truncation/redaction flags, approval request id, actor, and error code, and MUST NOT contain plaintext stdout/stderr or secret values.

#### Scenario: Script run recorded
- **WHEN** a script execution finishes, fails, or is denied
- **THEN** Core appends a corresponding `run`, `run-failed`, or `run-denied` record to the project `.hek/state/skill-events.jsonl` and returns the record path

#### Scenario: Metrics aggregate script events
- **WHEN** `skill.metrics` or `skill_metrics` is queried for the project
- **THEN** the result includes counts of run events per Skill/version and script id together with existing skill event counts

#### Scenario: Audit contains no secrets or plaintext output
- **WHEN** a script outputs secret-like text or receives credential environment variables
- **THEN** the audit record stores only flags/metadata and never stores the output text or credential values

### Requirement: Core Skill API and CLI Surface
Core SHALL expose the Skill capabilities through JSON-RPC API operations `skill.catalog`, `skill.import.plan`, `skill.import.apply`, `skill.set-enabled.plan`, `skill.set-enabled.apply`, `skill.remove.plan`, and `skill.remove.apply`, and CLI subcommands `hek skills list|import|enable|disable|remove`, all returning the `api-envelope.v1` envelope and sharing the same engine validation, diagnostics, and plan/apply semantics used by Desktop. Existing operations `skill.verify`, `skill.record-event`, and `skill.metrics` MUST remain available and compatible.

#### Scenario: API returns effective catalog and diagnostics
- **WHEN** a client calls `skill.catalog` with a project root and locale
- **THEN** the API returns an ok envelope with effective Skills, auxiliary actions summary, and diagnostics for excluded packs

#### Scenario: CLI import follows plan and apply
- **WHEN** a user runs `hek skills import <source> --scope global` and then the apply command with the returned plan id and confirmation
- **THEN** the CLI outputs plan preview JSON first, applies only with confirmation, and returns the receipt envelope identical to the API/Desktop engine result

#### Scenario: CLI enable disable and remove
- **WHEN** a user runs `hek skills enable`, `hek skills disable`, or `hek skills remove` for an imported Skill
- **THEN** the CLI uses the same plan/apply contract, persists state changes, and returns the same diagnostics as the API for invalid or built-in targets
