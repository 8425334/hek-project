# gates-engine Specification

## Purpose
定义 hek_core 的统一门禁体系：按通用/前端/后端分组并细分为 Java/Python/Vue/React 等栈，支持 GUI 配置、标准预设、执行报告与高风险审批，并完成旧 Fitness 规则的一次性迁移替换。

## Requirements

### Requirement: Gate Catalog and Stack Taxonomy
The gate catalog SHALL organize gates into `common`, `frontend`, and `backend` groups, with frontend stacks `vue`/`react` and backend stacks `java`/`python`, and SHALL allow additional language/framework packs to be registered without changing Core code.

#### Scenario: Filter by stack
- **WHEN** a caller requests the catalog for backend Java
- **THEN** only applicable Java and common gates are returned

#### Scenario: Common gates always available
- **WHEN** a project has a detected stack
- **THEN** common gates remain available regardless of stack

### Requirement: Gate Configuration and Standard Preset
The system SHALL resolve effective gates from profile, `standard` preset defaults, gate manifests, and `.hek/project/gates.yaml` overrides; the first release SHALL include the full common/frontend/backend gate list with configurable default thresholds.

#### Scenario: High-risk configuration requires approval
- **WHEN** a configuration change disables a default hard gate or relaxes its threshold without an approval record
- **THEN** gate plan is blocked with a remedy describing the required GUI approval

#### Scenario: Effective config is fingerprinted
- **WHEN** gates run for a stage
- **THEN** the report records the digest of the effective gate configuration and parameters

### Requirement: Gate Execution and Report
`gates.run` SHALL execute enabled gates in dependency order by stage and tier, produce a `gate-report v1`, and exit with code 2 when any enabled hard gate fails, times out, or errors.

#### Scenario: Hard gate failure blocks
- **WHEN** an enabled hard gate exits non-zero during the review stage
- **THEN** the report summary status is `blocked` and the command exits with code 2

#### Scenario: Soft gate failure warns only
- **WHEN** only enabled soft gates fail
- **THEN** the report summary status is `passed_with_warnings` and the command exits with code 0

### Requirement: One-Time Legacy Fitness Migration
Upgrading a legacy installation SHALL convert legacy `.hek/fitness` rules, checkers, and scripts into gate configuration and gate packs, archive the old executor and rules, and reject un-migrated legacy active files after migration.

#### Scenario: Legacy rules converted
- **WHEN** a project with legacy Fitness rules is migrated
- **THEN** known rules map to gate IDs, custom rules map to `custom.<name>`, and the migration plan lists any unmapped rule for manual review

#### Scenario: No dual-run after migration
- **WHEN** a migrated project runs gates
- **THEN** only the gate engine executes and legacy `fitness.py` reports are not accepted
