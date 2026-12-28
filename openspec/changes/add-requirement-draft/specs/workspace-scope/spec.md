## ADDED Requirements

### Requirement: Requirement Creation Discussion Page

The workspace overview requirement creation entry SHALL navigate to a dedicated requirement creation page (`PageKey.REQUIREMENT_CREATE`) scoped to the active workspace. The page MUST combine a Desktop-hosted agent discussion panel with an editable draft form (suggested `change_id`, multi-line description, optional goal, workflow profile selector, member repositories, and confirmed summary) and MUST allow creation without an agent when the agent CLI is unavailable or the user skips discussion.

#### Scenario: Creation entry opens the discussion page

- **WHEN** the user clicks the new requirement action on the workspace overview
- **THEN** navigation lands on `PageKey.REQUIREMENT_CREATE` with the active workspace scope, member repository options from the workspace, and an initialized agent discussion panel

#### Scenario: Agent suggestion populates editable form

- **WHEN** the discussion agent calls `hek_requirement_propose` and the pending `requirement.draft` request reaches the page
- **THEN** the page shows the suggested summary and fields as an applyable proposal card; applying it fills the editable form and never creates the requirement automatically or silently overwrites fields the user already edited

#### Scenario: Direct creation without discussion

- **WHEN** the agent CLI is missing, fails to start, or the user chooses not to discuss
- **THEN** the editable form remains usable with localized validation and the create action still creates the requirement through the existing Core service

#### Scenario: Localized and accessible page behavior

- **WHEN** the language changes while the creation page is open
- **THEN** all page, form, proposal, dock, and error texts switch between English and Simplified Chinese while preserving draft fields and conversation state

#### Scenario: Page navigation and lifecycle reuse

- **WHEN** the user confirms a draft and creation succeeds, fails, cancels, or navigates back
- **THEN** the controller stops the agent session on leave, navigates to the requirement detail with handoff on success, keeps the draft on failure, and returns to the workspace overview on cancel without repository changes
