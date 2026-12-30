## ADDED Requirements

### Requirement: Skill-Driven Auxiliary Action Catalog
Core SHALL build the effective auxiliary action catalog exclusively from the `actions` declarations of effective enabled Skills (the built-in `workspace-actions` Skill plus enabled imported Skills), with no separate hardcoded built-in action list in Core or Desktop. Every action MUST expose a qualified id `<skill_name>.<action_id>`, source Skill name/version/source (`builtin`/`global`/`project`), resolved title and description, icon, order, kind (`prompt` in v1), resolved prompt text, and source metadata; actions of disabled Skills, disabled action overrides, and Skills excluded by catalog diagnostics MUST NOT appear; the catalog MUST be ordered by `order` ascending and then by qualified id.

#### Scenario: Default catalog contains the built-in actions only
- **WHEN** Core resolves the auxiliary action catalog for a project with no imported Skills and no action overrides
- **THEN** the catalog contains exactly `workspace-actions.requirement_create`, `workspace-actions.requirement_explore`, and `workspace-actions.code_analysis` in order 10/20/30 with icons `add_task`/`explore`/`code`

#### Scenario: Imported Skill contributes an action
- **WHEN** an enabled imported Skill declares an action `investigate`
- **THEN** the catalog lists `internal-troubleshoot.investigate` with its source metadata alongside the built-in actions and places it according to its `order`

#### Scenario: Disabled Skill or action excluded
- **WHEN** an imported Skill is disabled or a specific action id is disabled in the effective state
- **THEN** the corresponding action(s) are absent from the catalog and the remaining actions keep their order

### Requirement: Action Label Localization Prompt Expansion and Conditions
Core SHALL resolve action presentation against the requested locale and context: built-in actions MUST resolve labels and prompts declared with `i18n_key` fields through Desktop translations (`tr()`) while external Skill actions MUST use inline locale maps with fallback order current locale, `en`, then the first available locale; unknown icons MUST fall back to a default icon during rendering. Prompt templates SHALL support variables `{input}`, `{project}`, `{project_name}`, `{root}`, `{workspace}`, and `{language}` expanded by a Core pure function from the supplied context, and actions MAY declare `when` conditions limited to `project_markers`, `agent`, and `language`; Core MUST evaluate those conditions against the request context and exclude actions whose conditions do not match, and configuration referencing unknown predicates or prompt variables MUST be rejected earlier by manifest validation.

#### Scenario: Localized labels and fallback
- **WHEN** the catalog is requested with locale `zh-CN` for a built-in action using `i18n_key` and an external action declaring `en` and `zh-CN` labels
- **THEN** the built-in action exposes the i18n keys for Desktop translation, the external action resolves the `zh-CN` label, and a locale missing from the external map falls back to `en`

#### Scenario: Prompt variables expanded
- **WHEN** an external action prompt contains `{project_name}`, `{root}`, and `{workspace}` and the catalog is requested with that context
- **THEN** Core returns the prompt with the variables replaced by the supplied values and leaves the other declared variables available for later input composition

#### Scenario: Condition filters actions
- **WHEN** an action declares `when.project_markers: [openspec]` and the project has no `openspec` directory
- **THEN** Core omits that action from the catalog, while the same action is included when the marker exists

#### Scenario: Agent condition filters actions
- **WHEN** an action declares `when.agent: [claude]` and the request context reports agent `opencode`
- **THEN** Core omits that action from the catalog for that context

### Requirement: Auxiliary Action Selection and Prompt Composition
Desktop SHALL allow selecting an auxiliary action from the `+` skill selector below the composer input, displaying a tag with the action title and icon above the composer, clearing the selection with the tag remove control, and sending with `prompt + "\n" + typed input` when input text exists or `prompt` alone when input is empty, followed by clearing the selection and the input field. Selecting an action MUST validate the id against the currently loaded catalog, and the selected action MUST be cleared automatically when a new conversation message set is loaded, when the catalog changes and the action is no longer present, or when the composer is busy; sending MUST be blocked while the agent is busy or the conversation has no working project, and busy/blocked states MUST NOT send a stale action id.

#### Scenario: Send with typed text composes prompt and input
- **WHEN** the user selects `workspace-actions.requirement_create`, types `订单支付失败`, and sends
- **THEN** the dock emits `send_requested` with the action prompt followed by a newline and the typed text, and clears both the selected action tag and the input field

#### Scenario: Send with empty input uses prompt alone
- **WHEN** the user selects an action, leaves the input empty, and sends
- **THEN** the dock emits the action prompt alone and clears the selection

#### Scenario: Unavailable action cleared
- **WHEN** the currently selected action disappears after a catalog refresh, the conversation messages are replaced, or the dock becomes busy
- **THEN** the tag is hidden and the stored selection is cleared so a later send cannot use the stale action

#### Scenario: Tag remove clears selection
- **WHEN** the user clicks the tag remove control
- **THEN** the selection is cleared, the tag hides, and composer send enablement recomputes from the remaining input content

### Requirement: Desktop Skill Selector
`AgentDock` SHALL render the skill selector dynamically from the descriptor list supplied via `set_auxiliary_actions(actions)` and MUST NOT contain hardcoded action titles, descriptions, icons, prompt keys, or action id lists. The old auxiliary action popup triggered by the composer input MUST be removed. The composer toolbar below the input MUST provide a `+` button that is disabled while busy/blocked or when the descriptor list is empty; activating it SHALL open a two-step selector whose first step is the `技能`/`Skills` category and whose expanded skill list shows the supplied descriptors in catalog order with titles, descriptions as tooltips, and icons (unknown icon falls back to a default), and clicking an entry SHALL emit `auxiliary_action_requested` with its qualified id. The selector MUST reflect `set_auxiliary_actions` updates, clear a selection that no longer exists after a catalog refresh, update the `+` button tooltip/accessible name and the selected tag text on `retranslate()`, and the dock MUST only emit intent signals (`auxiliary_action_requested`, `send_requested`) and MUST NOT call services.

#### Scenario: Selector reflects dynamic descriptors
- **WHEN** `set_auxiliary_actions` is called with two descriptors after three were previously loaded
- **THEN** the skill submenu contains exactly those two actions in the given order with matching titles and icons, and clicking each emits `auxiliary_action_requested` with its qualified id

#### Scenario: Empty catalog disables selector
- **WHEN** the descriptor list is empty
- **THEN** the `+` button is disabled and no skill selector opens

#### Scenario: All actions reachable
- **WHEN** six actions are supplied across skills
- **THEN** every action is reachable in the expanded skill list and clicking each emits `auxiliary_action_requested` with its qualified id

#### Scenario: Language change retranslates selector
- **WHEN** the application language changes while descriptors are loaded
- **THEN** the `+` tooltip/accessible name, selector category label, selected action tag, and accessible names update to the new locale without restarting

#### Scenario: Unknown icon falls back
- **WHEN** an action descriptor references an icon name not present in the icon set
- **THEN** the selector entry renders with the default fallback icon and still functions normally

### Requirement: Desktop Catalog Loading Refresh and Settings Management
Desktop SHALL load and refresh the auxiliary action catalog asynchronously from Core through a Qt-free service adapter (`services/chat_actions_service.py` and `services/skills_service.py` or equivalent) using `async_task.submit` with monotonic sequence tokens and MUST discard stale responses. `WorkspaceChatController` SHALL request the catalog with context (`root`, project name, workspace, agent, current language) on conversation activation, project switch, language change, and after Skill/extension settings changes, and pass the resolved descriptors to the dock. `SettingsDialog` SHALL add a Skills and extensions section (`components/settings/skills_section.py` with navigation entry in `settings/nav.py` and async orchestration in a dedicated controller) listing built-in (read-only, actions individually toggleable) and imported (global/project) Skills with source, version, description, scripts, `env_required` names, contributed actions, and enable/disable controls; it SHALL provide an import flow (choose zip file or directory → `skill.import.plan` → preview dialog showing files, scripts, risk, `env_required`, actions, conflicts, and previous version on update → confirmation → `skill.import.apply` → receipt summary and catalog refresh), a remove flow with confirmation, and a refresh after enable/disable/remove; missing environment variables MUST be shown as warnings without blocking import; all user-facing strings MUST be localized via `i18n.py` with `retranslate()`, components MUST only emit intent signals, and failures MUST surface Core diagnostics instead of failing silently.

#### Scenario: Import refreshes selector without restart
- **WHEN** the user imports a valid Skill pack with an action through Settings and confirms apply
- **THEN** the controller refreshes the catalog, `AgentDock.set_auxiliary_actions` receives the new action list, and the `+` skill selector shows the imported action without restarting the app

#### Scenario: Stale catalog response discarded
- **WHEN** an earlier catalog request resolves after a newer conversation/project/language request has started
- **THEN** the earlier response is ignored by sequence token comparison and the dock keeps the latest descriptors

#### Scenario: Import preview requires confirmation
- **WHEN** the user selects a Skill pack source whose plan reports an update or conflict
- **THEN** the preview dialog shows the plan details and no files are installed until the user confirms and apply succeeds

#### Scenario: Missing environment variables warn only
- **WHEN** an imported Skill declares `env_required` variables that are not present and the user confirms import
- **THEN** the import completes, the Skill is listed with a warning for the missing variable names, and enabling/actions still work (write scripts fail with `skill.env-missing` at run time)

#### Scenario: Enable disable and remove update catalog
- **WHEN** the user disables an imported Skill, disables a built-in action, or removes an imported Skill in Settings
- **THEN** the state change goes through Core plan/apply, the catalog refreshes, and the affected action disappears from the `+` skill selector and any selected stale action is cleared

#### Scenario: Errors surfaced with diagnostics
- **WHEN** an import, remove, or toggle fails validation or is blocked by Core
- **THEN** the settings surface displays the returned error message/diagnostics, keeps the previous state, and does not silently ignore the failure

### Requirement: Built-in Behavior and Quick Prompt Compatibility
The three original auxiliary actions SHALL remain available by default with equivalent titles, descriptions, icons, order, tag display, selector execution semantics, and prompt-plus-input sending behavior, now sourced from the built-in `workspace-actions` Skill manifest and the existing Desktop i18n keys. The top quick prompt buttons (`_QUICK_PROMPTS`: explain, next step, check) and their `quick_prompt_requested` behavior MUST remain unchanged by this change, and the dock signals `send_requested`, `auxiliary_action_requested`, `quick_prompt_requested`, `stop_requested`, `option_selected`, `action_requested` MUST keep their existing names and emission semantics.

#### Scenario: Built-in actions look and behave as before
- **WHEN** the user opens the `+` skill selector in a default installation
- **THEN** the expanded skill list shows 需求创建/需求探索/代码分析 (localized via the existing keys) with their existing icons and order, and selecting and sending behaves as before

#### Scenario: Quick prompts unaffected
- **WHEN** the user clicks a quick prompt button
- **THEN** the dock emits `quick_prompt_requested` with the translated quick prompt text exactly as before, independent of Skill catalog changes

### Requirement: Extensible Action Kind Boundary
The action descriptor schema SHALL carry an explicit `kind` field defaulting to `prompt` so future action kinds (for example `run` for direct script execution cards with generated forms) can extend catalog and UI rendering without replacing Skill discovery, import, or the action catalog pipeline. In this change validation MUST accept only `kind: prompt` and MUST reject other kinds with a structured `skill.action-kind-unsupported` diagnostic; Desktop MUST NOT render or execute non-prompt action kinds in this change.

#### Scenario: Unsupported action kind rejected
- **WHEN** a Skill manifest declares an action with `kind: run` or any value other than `prompt`
- **THEN** Core rejects the pack validation with `skill.action-kind-unsupported` and installs nothing, while the schema keeps the `kind` field as the documented extension point for a future change

#### Scenario: Default kind is prompt
- **WHEN** an action omits `kind`
- **THEN** Core treats it as `prompt` and the catalog exposes `kind: prompt`
