## ADDED Requirements

### Requirement: Single Agent Descriptor Registry for Stable Platforms
HEK Core SHALL define a single data-driven descriptor registry for exactly five managed (stable) agent platforms: `claude`, `codex`, `opencode`, `cursor`, and `gemini`. Each descriptor MUST declare its label, kind, probe command, root entry file and template mapping, project Skill root, OpenSpec schema assets, MCP configuration adapter/path, governance hook capability and settings path, and launch argv recipe. The registry MUST keep resolving `workbuddy` and `trae-work` for compatibility but MUST mark them as unmanaged; they MUST NOT be offered as managed targets or normalized. `environment.agents` SHALL return these descriptors (including `managed`, capabilities and launch data) while preserving its existing response fields, and Desktop agent services, selectors, environment probing, session launch and wizard options MUST derive from the Core descriptor rather than maintaining duplicate agent literal tables (only UI icon asset mapping may remain Desktop-local).

#### Scenario: Descriptor drives Desktop agent choices and launch
- **WHEN** Desktop lists agents for onboarding selection, environment probing, or agent CLI launch
- **THEN** the managed agent list, labels, probe commands, root files, Skill roots and launch argv come from the Core descriptor, and no separate hardcoded agent list is used in Desktop services or pages

#### Scenario: Unmanaged agent resolves but is excluded from normalization
- **WHEN** an agent id or alias for `workbuddy` or `trae-work` is looked up in the registry or supplied to a normalization request
- **THEN** the registry still resolves the legacy entry with `managed: false`, normalization reports `agent.unsupported` and produces no actions, and the managed selection only exposes the five stable platforms

#### Scenario: Legacy environment API fields remain compatible
- **WHEN** a caller of `environment.agents` reads `id`, `label`, `kind`, `command`, `available`, `root_file`, `skill_root`, or `openspec_tool` for a managed agent
- **THEN** all those fields keep their previous meanings and the response additionally includes `managed`, capabilities, and launch data

### Requirement: Unified Normalized Drift Detection and Capability Matrix
Core SHALL provide a single read-only agent normalization engine that computes, for an explicit target agent set or for supported agents detected by project evidence, a normalized drift model containing per-agent detection evidence, capability matrix, categorized findings, desired actions summary, and a deterministic drift `fingerprint`. Drift categories MUST cover: managed root entry documents (with HEK marker), platform OpenSpec Skills and Claude commands, bundled OpenSpec schemas, HEK MCP server configuration, governance hooks according to the capability matrix, retired `engineering` Skill copies, and invalid configuration files. Hook capability MUST be reported honestly: only platforms with a verified native hook format (currently `claude`) are installed/checked as native hooks, while other managed platforms MUST be reported as `unsupported` without fabricating configuration files or findings. Existing unmarked user root entry files MUST be preserved (no forced sync action), shared `AGENTS.md` MUST be generated once for co-existing agents, and invalid JSON/TOML configuration MUST be reported as manual findings without destructive actions. Detection and fingerprint computation MUST be deterministic and side-effect-free (no project writes, plans, requests or events).

#### Scenario: Multi-agent project detects drift per agent with shared files deduplicated
- **WHEN** a project has evidence of two managed agents (for example Claude and Codex) with missing or stale MCP/Skill/root-entry assets
- **THEN** drift detection reports per-agent evidence and findings, emits a single `AGENTS.md` desired action shared by relevant agents, and computing the same state twice yields the same fingerprint

#### Scenario: Unmanaged or unsupported agent produces no actions
- **WHEN** normalization is requested for `workbuddy`, `trae-work`, or an unknown agent id
- **THEN** the result includes an `agent.unsupported` finding or status and generates no create/sync/remove actions for it

#### Scenario: Non-native hook platform is reported without fabricated hooks
- **WHEN** a project uses `codex`, `opencode`, `cursor`, or `gemini`
- **THEN** the capability matrix reports hooks as `unsupported` for that agent, and detection produces no hook settings file, hook finding, or hook action for it

#### Scenario: User-owned root entry and invalid configuration are preserved
- **WHEN** a project has a root entry file without the HEK managed marker, or an agent MCP settings file containing invalid JSON/TOML
- **THEN** the root entry is preserved without a sync action and the invalid configuration is reported as a manual finding with no destructive write action

#### Scenario: Agents without evidence are not given new configs
- **WHEN** auto-detection runs for a project whose only evidence is a Claude configuration
- **THEN** the detected target set includes Claude (and any explicitly recorded supported agent), excludes unmanaged and evidence-free managed agents, and no configuration file is created for an evidence-free agent

### Requirement: Unified Pipeline Reused by Installation and Maintenance Flows
Onboarding, upgrade, reinstall, repair, and migration SHALL obtain all agent-related desired files, actions, and findings from the unified normalization engine instead of re-implementing per-agent assembly. Existing installation and maintenance flows MUST preserve their recorded/selected single-agent default semantics, existing plan output structure, existing finding ids/codes and remediation behavior, and existing public Python helper exports (`desired_agent_mcp_settings`, `inspect_agent_mcp`, `desired_claude_hook_settings`, `inspect_claude_hooks`, platform Skill helpers, root entry helpers). Adding a new managed asset category or platform rule MUST require changing the shared engine only.

#### Scenario: Onboarding plan and repair produce consistent agent assets
- **WHEN** an onboarding plan and a repair diagnosis are generated for the same project and agent with the same drift
- **THEN** both derive their agent desired files, targets, and finding codes from the unified normalization engine and do not diverge in content or reason classification

#### Scenario: Upgrade and reinstall keep recorded agent semantics
- **WHEN** an installed project recorded agent `codex` and an upgrade, reinstall, repair, or migration plan is built without an explicit agent override
- **THEN** the plan targets the recorded agent through the unified engine and yields the same compatible action/finding structure as before this change

#### Scenario: Existing helper imports remain compatible
- **WHEN** existing code or tests import the previous agent MCP, hook, platform Skill, or root entry helper functions
- **THEN** the imports still work with unchanged behavior and findings, delegated to or kept consistent with the unified engine

### Requirement: Transactional Normalize Plan and Apply
Core SHALL expose read-only `agent.status`, Desktop-channel-only `agent.normalize.plan`, and Desktop-channel-only `agent.normalize.apply` operations. Planning MUST recompute drift, reject a stale expectation with diagnostic `agent.drift-changed` when an `expected_fingerprint` does not match the current drift, otherwise return a snapshot-bound `plan_id` with the normalized actions (or an `up_to_date` result with no actions). Applying MUST require the Desktop channel, a stored `plan_id` and explicit `confirm: true`, MUST run through the existing Plan → Confirm → Apply → Receipt transaction (operation lock, pre-apply backup, rollback on failure, receipt) with operation `agent.normalize`, and on success MUST emit an `agent.normalized` project event carrying `plan_id`, `receipt_id`, agent ids and fingerprint. MCP MUST NOT expose any normalization write/apply tool.

#### Scenario: Non-Desktop channel cannot plan or apply normalization
- **WHEN** a caller without the Desktop channel invokes `agent.normalize.plan` or `agent.normalize.apply`, or an agent attempts to apply normalization through MCP
- **THEN** the request is rejected, no plan is stored, no file is written, and no MCP write tool exists for normalization

#### Scenario: Plan binds snapshot and rejects changed drift
- **WHEN** a normalization plan is requested with `expected_fingerprint` that no longer matches the current drift
- **THEN** planning returns blocked status with diagnostic `agent.drift-changed`, does not store an applicable plan, and does not modify files

#### Scenario: Apply rolls back on failure and emits receipt event
- **WHEN** applying a valid normalization plan fails while writing a later target file
- **THEN** the existing kernel backup/rollback restores previously modified or created files, the operation reports `agent.normalize-failed`/rollback status, and no `agent.normalized` success event is emitted; on success a receipt is written and `agent.normalized` carries `plan_id` and `receipt_id`

### Requirement: MCP Orchestrator Auto-Discovery and Request Generation
The HEK MCP server SHALL act as a lazy orchestrator that automatically discovers agent configuration drift and generates Desktop confirmation requests, without writing project files and without breaking MCP tool responses. Detection MUST run during `initialize` for a candidate installed project root and after eligible `tools/call` invocations using the project root from tool arguments or the current working directory, MUST be throttled per process and project root (with a deterministic injectable clock/interval), MUST force re-detection after state-observing or state-changing tools (`hek_project_check`, `hek_onboarding_check`, `hek_repair_diagnose`, `hek_upgrade_apply`, `hek_repair_apply`, `hek_agent_status`), and MUST skip projects that are not installed (no `.hek/VERSION`) or require legacy migration. When repairable drift exists, the orchestrator MUST create a project-level (non-session-bound) `agent.normalize` request in the global Desktop request queue with bounded sanitized parameters `{agents, fingerprint, findings: [{agent, category, code, status, target}]}` containing no file contents, unless a request with the same fingerprint already exists in any status; a pending `agent.normalize` request with a different fingerprint MUST be superseded (cancelled) before creating the new one. A terminated request (`rejected`, `cancelled`, `failed`, or `approved`) with the same fingerprint MUST suppress automatic regeneration until the drift fingerprint changes. Orchestration errors MUST fail open and never alter the normal MCP protocol or tool result.

#### Scenario: Drift creates one project-level request and deduplicates
- **WHEN** an agent session starts in an installed non-legacy project with repairable agent drift and no matching request exists
- **THEN** the MCP server creates one pending `agent.normalize` request under the project request queue with sanitized findings/fingerprint and requester `mcp-orchestrator`, does not bind it to a Desktop session, and subsequent detections with the same fingerprint create no additional request

#### Scenario: Changed drift supersedes pending request
- **WHEN** a pending `agent.normalize` request exists for fingerprint A and the next detection computes repairable drift with fingerprint B
- **THEN** the old pending request is cancelled/superseded and a new pending request with fingerprint B is created

#### Scenario: Terminal request suppresses same fingerprint but not new drift
- **WHEN** a user rejects or cancels a request for fingerprint A, or an apply fails for fingerprint A
- **THEN** later detections with fingerprint A do not create another request, while a changed project state producing fingerprint B does create a new request

#### Scenario: Uninstalled, legacy, or clean projects create nothing
- **WHEN** the detected root is not an installed HEK project, requires legacy migration, or has no repairable drift
- **THEN** no `agent.normalize` request is created and no project file is written by the orchestrator

#### Scenario: Orchestration failure never breaks MCP responses
- **WHEN** drift detection or request creation raises an unexpected error during `initialize` or `tools/call`
- **THEN** the MCP server still returns the normal protocol or tool response and writes no project files

### Requirement: Read-Only Agent Status Tool and Agent Guidance
The MCP server SHALL expose a read-only `hek_agent_status` tool accepting a project `path` and optional `agents` filter that returns the normalized drift model, managed descriptor capability summary, and summary of related pending `agent.normalize` requests. MCP instructions, onboarding guide, handoff prompt and the Core-hosted engineering Skill MUST instruct agents that HEK-managed agent configuration files (MCP settings, hook settings, managed root entry content, managed OpenSpec Skill files and schemas) must not be edited directly, that drift is discovered and reported to Desktop for confirmation, and that `hek_agent_status` shows current status; agents MUST NOT be able to trigger normalization writes.

#### Scenario: Agent queries agent drift status
- **WHEN** an agent calls `hek_agent_status` for a project
- **THEN** the tool returns the per-agent drift findings, fingerprint, capability summary and pending request summary without writing files, plans, or requests

#### Scenario: Agent guidance forbids direct managed configuration edits
- **WHEN** an agent reads MCP instructions, the onboarding guide/handoff, or the engineering Skill
- **THEN** it is instructed not to edit HEK-managed agent configuration files directly and to rely on MCP automatic drift reporting, Desktop confirmation, and `hek_agent_status` for inspection
