## ADDED Requirements

### Requirement: Legacy PTY Terminal Removal
Desktop MUST NOT ship or invoke a PTY-backed Agent terminal after the structured runtime migration. Agent execution MUST go only through Core structured drivers, and Desktop MUST NOT provide process launch, keystroke injection, screen scraping, or terminal emulation APIs for Agents.

#### Scenario: Production Agent execution path has no PTY
- **WHEN** a workspace Agent turn, onboarding Agent turn, or upgrade verification turn runs in Desktop
- **THEN** it starts through `agent_runtime.create_agent_turn()` and never creates a `TerminalSession`, PTY process, or `TerminalWidget.start_process()` call

#### Scenario: Legacy terminal modules are absent
- **WHEN** the Desktop package is imported and inspected
- **THEN** `components/terminal/`, `services/terminal_session.py`, and `AgentTerminalDialog` do not exist, and no production module imports or references `TerminalWidget`, `TerminalPanel`, `TerminalSession`, `create_pty_session`, or `terminal_session_factory`

#### Scenario: Agent prompt path remains structured
- **WHEN** an Agent requires user confirmation, permission, or selection
- **THEN** Desktop continues to consume `user.prompt`/`agent.permission` requests and render them as inline `AgentDock` cards or `PromptHost`/`ChoiceDialog` prompts, with no terminal screen parsing or keystroke fallback

### Requirement: Read-Only Agent Output Viewer
Desktop SHALL provide a reusable read-only output viewer component (`OutputLogView`/`OutputLogPanel`) for displaying raw structured Agent events. The viewer MUST append text without executing commands, spawning processes, accepting terminal input, or emulating a PTY, and MUST support clear, copy, and optional expand/collapse behavior.

#### Scenario: Append structured output text
- **WHEN** `AgentRunMonitor` or `AgentSessionController` receives structured `message`, `tool`, `status`, or `error` events
- **THEN** it appends readable text to the output viewer without blocking the UI thread and without creating any process or session

#### Scenario: Read-only behavior
- **WHEN** the user focuses or types into the output viewer
- **THEN** the viewer remains read-only, emits no terminal input, and allows copying existing output text

#### Scenario: Optional panel header and expand
- **WHEN** the output panel is used inline in onboarding or upgrade flows with header and expand controls enabled
- **THEN** it shows the supplied title/subtitle, toggles expanded state through `expand_toggled`, and preserves the appended output

### Requirement: Agent Output Integration Across Desktop Flows
Desktop SHALL use the read-only output viewer in every surface that previously displayed Agent terminal output: workspace Agent output dialog, onboarding integrate/result views, and upgrade verification/result views. Existing user-facing entry points and retained-log behavior MUST remain available with output-oriented naming and i18n.

#### Scenario: Workspace output dialog
- **WHEN** the user activates the agent output toggle in `AgentDock`
- **THEN** `AgentOutputDialog` opens non-modally, shows the current raw output from structured events, and closing while a turn is busy hides the dialog without discarding the running turn

#### Scenario: Onboarding integrate and complete views
- **WHEN** the onboarding wizard runs the selected Agent and later verifies completion
- **THEN** live structured events append to the inline `OutputLogPanel`, and after success the same panel is retained on the complete view with its title and expand behavior intact

#### Scenario: Upgrade verification and result views
- **WHEN** the upgrade or reinstall dialog runs Agent verification and then reaches the result page
- **THEN** structured events append to `OutputLogPanel`, and the result page retains the output panel with its header/expand controls instead of a terminal panel

### Requirement: Desktop Dependency and Test Cleanup
Desktop SHALL remove `pyte` and `pywinpty` runtime dependencies together with PTY session modules, terminal widget tests, and `terminal_session_factory` injection wiring. Documentation and packaging metadata MUST describe the structured runtime and read-only output viewer rather than an embedded PTY terminal.

#### Scenario: Dependency metadata cleanup
- **WHEN** `hek-desktop/pyproject.toml` and `hek-desktop/packaging/runtime/README.md` are inspected
- **THEN** they do not declare or document `pyte` or `pywinpty`, and Desktop imports succeed with only `PySide6-Essentials`, `hek-core`, and stdlib dependencies

#### Scenario: Constructor and window plumbing cleanup
- **WHEN** `MainWindow`, `ProjectHubController`, `WorkspaceChatController`, `AgentSessionController`, `OnboardingWizard`, `UpgradeDialog`, or `IntegratingStep` are constructed
- **THEN** they do not accept or forward `terminal_session_factory` and their focused GUI tests pass without any fake PTY session factory

#### Scenario: Documentation reflects output viewer
- **WHEN** `docs/desktop-v2-ui.md`, `README.md`, and the change documentation are reviewed
- **THEN** they describe `OutputLogView`/`OutputLogPanel` and `AgentOutputDialog` as read-only structured-event output viewers and no longer describe an embedded PTY terminal runner
