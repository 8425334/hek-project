## MODIFIED Requirements

### Requirement: Aggregated Pending Requests and Events
Pending MCP desktop requests and project events SHALL be aggregated across all project roots in the workspace scope, with a single-repo scope behaving as a one-element root list. Generic `onboarding.install` and `approval.apply` requests SHALL be presented by the workspace overview pending-request flow, while session-bound `user.prompt` requests SHALL be consumed by the owning Desktop terminal prompt host and MUST NOT be shown as duplicate dialogs by the overview flow.

#### Scenario: Request queue aggregation
- **WHEN** a pending `onboarding.install` or `approval.apply` request exists in any project root of the active workspace scope
- **THEN** the overview page displays the confirmation dialog using that project root for execution and decision

#### Scenario: Session-bound user prompt routed to owning host
- **WHEN** a pending `user.prompt` request belongs to an active Desktop terminal session in the workspace
- **THEN** the owning terminal prompt host displays and answers it, and the workspace overview pending-request flow ignores that request without modifying its status

#### Scenario: Single event hub
- **WHEN** an event is emitted for any project root in the workspace scope
- **THEN** the page's single `ProjectEventHub` delivers it to subscribed controllers
