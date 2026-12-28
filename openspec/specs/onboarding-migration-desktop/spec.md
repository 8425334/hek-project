# onboarding-migration-desktop Specification

## Purpose
定义 hek_core 的 GUI-only 接入与迁移体验：Desktop 初始化向导、初始化/升级/修复/卸载引擎、初始化预设、目标主版本一次性强制迁移以及精简且不出现特定版本字样的界面约束。

## Requirements

### Requirement: GUI-Only Initialization and Maintenance
Project initialization, upgrade, repair, and uninstall SHALL be initiated only from the Desktop GUI and SHALL follow read-only inspection, plan preview, explicit confirmation, apply, and deterministic check.

#### Scenario: Fresh project initialization
- **WHEN** a user opens a fresh Git repository in Desktop and confirms the initialization plan
- **THEN** Core applies the plan, writes a receipt, runs checks, and returns any placeholder or prerequisite blockers without silently overwriting project facts

#### Scenario: Invalid target is blocked
- **WHEN** the selected target is not a Git repository or is a workspace container used as a single project
- **THEN** the operation is blocked with a remediation message and no writes occur

### Requirement: Initialization Preset Import and Export
The GUI SHALL support importing and exporting declarative initialization presets containing tier, agent, gate, identity and project-fact configuration; presets SHALL NOT contain absolute paths, executable code, or secrets, and SHALL NOT bypass preview, `plan_id`, backup, or checks.

#### Scenario: Preset prefill
- **WHEN** a user imports a valid preset in the Desktop wizard
- **THEN** wizard fields are prefilled and editable, and the normal plan preview is still required before apply

#### Scenario: Invalid preset rejected
- **WHEN** a preset contains unsupported fields or secret-like values
- **THEN** import is blocked with a validation error

### Requirement: One-Time Forced Migration
The target major release SHALL perform a one-time mandatory migration of active identity, governance, approval, legacy Fitness, assets, version and fingerprints, with pre-migration backup and full rollback on failure; legacy formats SHALL be read only by the migration path.

#### Scenario: Successful migration
- **WHEN** a legacy project passes preflight and the user confirms the migration plan
- **THEN** backups are created, artifacts are migrated, post-checks pass, and a migration receipt is written

#### Scenario: Unmigrated legacy active data rejected
- **WHEN** an un-migrated legacy active configuration is used after migration
- **THEN** the system blocks with `migration.required` and routes to the migration wizard

### Requirement: Compact Desktop Pages and Version-Neutral Copy
Desktop prototype and implementation pages SHALL stay compact (core table/form plus minimal actions and necessary modals) and MUST NOT display version strings of the form `2.0`, `2.x`, or `2.0.0`; version status SHALL use labels such as current version, Kit-aligned, legacy, or upgraded.

#### Scenario: Prototype page compliance
- **WHEN** prototype pages under `prototype-ui-project-main/src/views/hek/ui/` are checked
- **THEN** no page contains `2.0` or `2.x` text and each page keeps only core content and essential modals
