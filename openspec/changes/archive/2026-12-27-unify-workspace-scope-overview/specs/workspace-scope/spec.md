## ADDED Requirements

### Requirement: Unified Workspace Entry
Every Desktop workspace SHALL enter the same workspace overview page regardless of whether it contains one repository or multiple repositories; project-count based auto-forwarding and hidden sections MUST NOT exist.

#### Scenario: Single-repo workspace entry
- **WHEN** the user enters a workspace whose working directory contains exactly one Git repository
- **THEN** navigation lands on `PageKey.WORKSPACE_OVERVIEW` with one project row, the project list section and (when the primary project is initialized) the requirement lifecycle hub visible

#### Scenario: Multi-repo workspace entry
- **WHEN** the user enters a workspace whose working directory contains multiple Git repositories
- **THEN** navigation lands on `PageKey.WORKSPACE_OVERVIEW` with the same sections and one row per project

### Requirement: Pure Project Detail View
The project detail page SHALL present only per-project facts and HEK operations (onboarding, upgrade, reinstall, uninstall); it MUST always be reached from the workspace overview project list and MUST always provide a back action returning to the workspace overview.

#### Scenario: Opening a project from either scope
- **WHEN** the user opens a project row from a single-repo or multi-repo workspace overview
- **THEN** `PageKey.PROJECT_DETAIL` loads the same page with a visible back button, HEK status, action bar, and no embedded requirement lifecycle or pending-request controllers

### Requirement: Workspace-Scoped Requirement Lifecycle
Requirement lifecycle operations SHALL be owned by the workspace overview page, scoped to the whole workspace (`WorkspaceScope.projects` and `core_workspace_id`), and forwarded to the unified Core requirement service for both single-repo and multi-repo workspaces.

#### Scenario: Workspace scope listing
- **WHEN** the workspace overview loads requirements for a workspace
- **THEN** requirements involving any project in the workspace are shown by default without switching to a per-project filter

#### Scenario: Requirement operations forward workspace id
- **WHEN** the controller calls requirement overview/create/validate/run-gates/archive
- **THEN** the Desktop lifecycle service passes `workspace_id` through to Core

### Requirement: Aggregated Pending Requests and Events
Pending MCP desktop requests and project events SHALL be aggregated across all project roots in the workspace scope, with a single-repo scope behaving as a one-element root list.

#### Scenario: Request queue aggregation
- **WHEN** a pending request exists in any project root of the active workspace scope
- **THEN** the overview page displays the confirmation dialog using that project root for execution and decision

#### Scenario: Single event hub
- **WHEN** an event is emitted for any project root in the workspace scope
- **THEN** the page's single `ProjectEventHub` delivers it to subscribed controllers

### Requirement: Metadata Behind Info Entries
Workspace and project metadata SHALL NOT occupy the primary content area; it MUST be available from a header info entry that opens a read-only details dialog with localized captions and selectable values.

#### Scenario: Workspace details entry
- **WHEN** the user opens the workspace info entry
- **THEN** a dialog shows workspace name, working directory, owner, and created time, localized on language change

#### Scenario: Project details entry
- **WHEN** the user opens the project info entry on the project detail page
- **THEN** a dialog shows project path, workspace name, and HEK status while the inline card keeps only HEK status and actions
