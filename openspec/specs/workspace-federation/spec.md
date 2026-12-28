# workspace-federation Specification

## Purpose
定义 hek_core 的多仓协同模型：同一项目可加入多个 workspace，使用主仓 coordinator 总体规划与各仓本地 SDD，工作区 Agent 仅从主仓启动并可跨绑定成员仓读写，边界由 guard 保护，Desktop 看板聚合展示。

## Requirements

### Requirement: Multi-Workspace Identity and Primary Selection
Each unit SHALL declare its memberships in `identity.yaml` v2 with one `primary` flag per workspace membership, and each workspace SHALL have exactly one primary repository that records coordinator planning.

#### Scenario: Multiple workspace memberships
- **WHEN** a project belongs to two workspaces
- **THEN** its identity lists both memberships and each workspace resolves its own primary and projection

#### Scenario: Invalid primary state
- **WHEN** a workspace has no primary or multiple primaries among visible members
- **THEN** diagnostics report `workspace.primary-missing` or `workspace.primary-duplicate` as blocked

### Requirement: Main Repository Coordinator and Local SDD
A workspace change SHALL use a coordinator change in the primary repository for overall planning and one independent implementation change with at least one local spec per participating unit; the workspace root SHALL NOT own specs or lifecycle artifacts.

#### Scenario: Coordinator with implementation changes
- **WHEN** the primary repository also implements code
- **THEN** it has a separate coordinator change and implementation change, and all implementation changes link to the coordinator via `governance.workspace.related_changes`

#### Scenario: Coordinator archive completeness
- **WHEN** the coordinator change is archived before all related implementation changes are complete
- **THEN** the operation is blocked with `coordinator.incomplete`

### Requirement: Single Workspace Agent Session
A workspace Agent session SHALL be launched only from the primary repository and MAY read/write bound member repositories; the guard SHALL allow targets inside bound members and block targets outside the workspace, unbound repositories, or nested repositories.

#### Scenario: Write inside bound member
- **WHEN** a workspace session writes a target inside a bound member repository
- **THEN** the guard permits the write and the target repository's own gates and approvals still apply

#### Scenario: Write outside workspace
- **WHEN** a workspace session targets an unbound repository or an outside path
- **THEN** the guard blocks with `boundary.outside-workspace` and exit code 2

### Requirement: Brief Projection and Board
Core SHALL generate gitignored workspace briefs per member repository from local bindings and identities, and the Desktop board SHALL present main-repo planning, members, contracts, sessions, approvals, gates and commit state without becoming an authority.

#### Scenario: Stale brief detection
- **WHEN** a member path moves or its identity digest changes
- **THEN** the brief is marked stale and the GUI offers relinking and regeneration

#### Scenario: Uninitialized member association
- **WHEN** a user adds a project that is not onboarded to HEK
- **THEN** the GUI routes to the initialization wizard before associating it with the workspace
