## MODIFIED Requirements

### Requirement: Workspace-Scoped Requirement Lifecycle
Requirement lifecycle operations SHALL be owned by the workspace overview page, scoped to the whole workspace (`WorkspaceScope.projects` and `core_workspace_id`), and forwarded to the unified Core requirement service for both single-repo and multi-repo workspaces. The requirement creation dialog MUST offer the workflow profile selector (`simple`, `standard`, `strict`) with localized descriptions and pass the selected profile to Core; requirement lists/detail pages MUST display the pinned profile and drive their stage stepper, reflection status, gate actions and approval visibility from the pinned profile and its phase diagnostics. A Desktop-only upgrade action SHALL allow confirming `simple → standard` or `standard → strict` through the Core Plan → Confirm → Apply flow, and MUST NOT offer downgrades or upgrades for legacy changes.

#### Scenario: Workspace scope listing
- **WHEN** the workspace overview loads requirements for a workspace
- **THEN** requirements involving any project in the workspace are shown by default without switching to a per-project filter, including each requirement's workflow profile and next active phase

#### Scenario: Requirement operations forward workspace id
- **WHEN** the controller calls requirement overview/create/validate/run-gates/archive/workflow-upgrade
- **THEN** the Desktop lifecycle service passes `workspace_id` through to Core

#### Scenario: Creation dialog selects profile
- **WHEN** the user creates a requirement from the workspace overview
- **THEN** the create dialog shows the three profile options with descriptions (default `standard`), restricts `simple` to a single project, and the created requirement detail reflects that profile

#### Scenario: Detail page adapts operations to profile
- **WHEN** the user opens a requirement detail page
- **THEN** the stage stepper lists only the profile's active phases with passed/blocked state, reflection status is shown for profiles requiring it, gate actions are hidden or disabled for `simple`, and approval actions are available only for `strict` and legacy requirements

#### Scenario: Upgrade action confirms and refreshes
- **WHEN** the user confirms an available profile upgrade from the detail page
- **THEN** the controller plans and applies the upgrade with confirmation, handles failure without changing displayed profile, and reloads the requirement showing the new profile and updated phase requirements
