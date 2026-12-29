# core-runtime-contracts Specification

## Purpose
定义 hek_core Core 的契约校验、Kernel 安全原语、JSON-RPC/CLI 边界、OpenSpec Node CLI 管控方式以及独立 Python CLI 发行约束，确保 GUI、CLI、脚本和测试共享同一份权威契约与错误模型。

## Requirements

### Requirement: Centralized Versioned Contracts
All persistent records and cross-boundary messages SHALL conform to versioned JSON Schemas under `hek-core/src/hek_core/contracts/schemas/`, validated by a single fail-closed contract entry point.

#### Scenario: Valid envelope accepted
- **WHEN** a caller validates a well-formed `api-envelope.v1` object with a supported status
- **THEN** the validator returns no errors

#### Scenario: Unsupported or invalid data rejected
- **WHEN** data violates a schema field type, enum, required field, or uses an unknown schema identifier
- **THEN** validation fails closed with a structured contract error

### Requirement: Plan Apply Receipt Safety
Every mutating Core operation SHALL execute through `Plan → Confirm → Apply → Receipt`, binding confirmation to a `plan_id` computed from the plan and target snapshots, with backup and rollback on failure.

#### Scenario: Target changes after preview
- **WHEN** a target file changes between plan generation and apply
- **THEN** apply rejects the stale plan with `plan.changed` and exits with code 2

#### Scenario: Apply fails midway
- **WHEN** an apply action raises an error after modifying targets
- **THEN** previously created files are removed, overwritten files are restored, moved content returns to its origin, and the operation reports rollback

### Requirement: OpenSpec Node CLI Under Python Control
HEK SHALL preserve OpenSpec's Node CLI invocation, detect Node ≥ 20.19 and OpenSpec 1.12 in the GUI prerequisite check, and control OpenSpec subprocesses from Python Core; HEK SHALL NOT expose `node`, `npm`, or `npx` commands.

#### Scenario: Prerequisites missing
- **WHEN** Node or a supported OpenSpec version is absent
- **THEN** the prerequisite probe reports an unavailable item with a reason and blocks operations that depend on OpenSpec

#### Scenario: Controlled OpenSpec execution
- **WHEN** Core invokes OpenSpec in isolated mode
- **THEN** telemetry is disabled, UTF-8 and an isolated HOME are supplied, and timeout/cancellation are enforced by Core

### Requirement: Python CLI Without Initialization
The `hek` command SHALL be provided by Python Core and SHALL NOT expose an initialization command; initialization is available only through the Desktop GUI and its internal API.

#### Scenario: Initialization CLI absent
- **WHEN** a user runs `hek` with an initialization command such as `init`
- **THEN** the command is not recognized and no project writes occur

#### Scenario: Independent CLI distribution
- **WHEN** a CI or Agent environment has no Desktop installation
- **THEN** it can install and run the standalone Python CLI with the same protocol and version reporting
