## ADDED Requirements

### Requirement: Focus-Preserving Submission and IME Safety
Desktop composer/prompt/form inputs (at minimum AgentDock main composer, ChoiceDialog, SessionWorkspacePanel pending forms, Skills credential forms and Skill update dialog) SHALL preserve input focus during async submission by using read-only/locked editing semantics instead of disabling the focused input control. Explicit send/submit MUST return focus to the input when appropriate; async completion, progress ticks or status updates MUST NOT steal focus. IME composition MUST be guarded so composition text is not submitted, cleared or overwritten mid-composition; Enter and button/click send behavior MUST remain consistent and duplicate submissions prevented while a request is in flight.

#### Scenario: Focus stays in composer while sending
- **WHEN** a user clicks Send or presses Enter to submit and the request is in flight
- **THEN** the input remains focused (read-only/locked as needed) rather than disabled/losing focus, duplicate sends are ignored, and the user can continue editing immediately after the submit completes

#### Scenario: Async completion does not steal focus
- **WHEN** a background save/apply/answer response completes while the user is focused in another control
- **THEN** focus stays where the user placed it and no delayed callback moves focus back to the input

#### Scenario: IME composition is protected
- **WHEN** a user is composing Chinese/Japanese text with an input method and presses Enter/space or clicks while composition is active
- **THEN** Desktop does not submit or clear the composing text prematurely, and after composition ends the text remains intact for explicit send

### Requirement: Per-Target Draft Isolation and Recovery
Each conversation/target input context SHALL own an independent draft (main chat per conversation; each pending prompt/form/update/annotation review per request/target; Skills credential fields per Skill). Switching conversations/pages, reopening a still-applicable non-secret dialog/review, or restarting/refreshing the Desktop state MUST restore the applicable draft without auto-submitting it; a new/unrelated conversation or another target MUST NOT inherit or overwrite another target's draft. Credential secret value fields MAY keep unsaved input only in memory while the form is open for retry/language-switch continuity and MUST NOT be persisted to disk, conversation state, logs or events; closing the form discards unsaved secret input while saved bindings/statuses remain. Completed/cancelled targets MUST clear only their own draft, while failed targets MUST retain it for retry.

#### Scenario: Conversation switch restores draft
- **WHEN** a user types a draft in conversation A, switches to conversation B without sending, and returns to A
- **THEN** A's input is restored exactly, B has its own independent draft/empty state, and no draft was auto-sent

#### Scenario: Reopen pending form/update review restores target draft
- **WHEN** a user closes and reopens a still-pending prompt/form or an active update review that supports local drafts
- **THEN** the same target's unsaved non-secret input/annotations are restored (where local draft is applicable) without resetting to defaults or auto-submitting, while unsaved credential secret fields are never persisted and are discarded on close

#### Scenario: Completed/cancelled target clears only its draft
- **WHEN** a prompt/form/update completes successfully or is cancelled
- **THEN** only that target's draft/input is cleared; drafts of other conversations, other prompts and other Skill cards remain unchanged

### Requirement: Failure, Latency and Stale Response Safety
Submit failures (validation error, permission/write/network error, timeout, service unavailable) MUST retain the user's latest input and show a localized inline error with retry/close affordance; no page navigation/reset of unrelated state may occur. Async results MUST be matched with a monotonic sequence token/request id so stale responses cannot overwrite newer status/draft/error. A delayed success for an old request MUST NOT clear a draft the user modified/replaced after that request; only an accepted response matching the current target/request may clear it. Navigation/403/404/expired errors in embedded dialogs/reviews MUST remain local to that target (with retry/close) and keep the parent page/conversation and its draft intact.

#### Scenario: Failed submit retains latest input
- **WHEN** a composer/form submission fails validation or service write
- **THEN** the user's latest typed content remains in the input, an inline localized error appears with retry/close, and existing unrelated drafts/state are not reset

#### Scenario: Delayed success does not clear newer draft
- **WHEN** request A succeeds after the user has already written/restored a newer draft B for that same target (or reopened the dialog)
- **THEN** only matching request A's stale cleanup is ignored/limited; draft B remains intact and can still be edited/submitted

#### Scenario: Stale response does not overwrite newer state
- **WHEN** an older async submit/save/reload response arrives after a newer request started or completed
- **THEN** Desktop discards the older response using sequence/request matching and does not overwrite newer input, annotations, statuses or errors

#### Scenario: Embedded target error stays local
- **WHEN** an embedded prompt/review/conversation target becomes inaccessible (403/404/expired/closed)
- **THEN** the target shows a local error with retry/close and the parent conversation/page remains on its current view with its draft preserved

### Requirement: Long Content and Selection Backfill Integrity
Quote/selection/summary backfill into any composer/form (including Skill draft annotations and revision feedback) SHALL preserve the full selected content/code unless an explicit bounded-question limit applies only to the user's question, and MUST NOT silently truncate long selected answers/code at the end. Backfilled text MUST remain editable, copyable and bounded at render time via scroll/collapse rather than lossy truncation; copying/plain-text transfer retains the full readable content.

#### Scenario: Long selected code backfills completely
- **WHEN** a user selects a long answer/code block for quote/revision feedback beyond the normal question length limit
- **THEN** the composed draft contains the complete selected content (displayed with scroll/collapse as needed), not a silently truncated tail

#### Scenario: Copy/plain text preserves readable full content
- **WHEN** a user copies a long backfilled draft/preview or exports plain text
- **THEN** the copied/readable text includes the full content without internal UI truncation markers dropping user content

### Requirement: Unified State Matrix, Accessibility, i18n and Layering
All targeted input/form surfaces SHALL share consistent loading/submitting/disabled/error/success semantics, inline validation, keyboard navigation and visible focus, reduced-motion-safe feedback, long-translation wrapping, and localized English/简体中文 text with `retranslate()`. Components MUST keep drafts/UI state locally or via controller-provided state and emit intent signals only; controllers/services own persistence/async matching/error mapping. Existing Skill/chat/prompt/update/wizard behaviors and zero-third-party/runtime constraints MUST remain backward compatible; no new Desktop UI test suite is added (verify via `compileall` and temporary offscreen scripts/manual smoke).

#### Scenario: Language switch preserves input and error state
- **WHEN** the user switches between English and 简体中文 while an input/form has drafts and an inline error
- **THEN** labels/placeholders/buttons/errors retranslate without clearing drafts, changing selection or losing the error context

#### Scenario: Keyboard-only operation and accessibility
- **WHEN** a user operates composer, choice dialog, pending prompt/setup form or update review with keyboard only
- **THEN** focus order is logical/visible, actions/fields are reachable, dialog escape/cancel behavior is safe, and reduced-motion/status feedback remains understandable

#### Scenario: Components stay intent-only and existing flows stay compatible
- **WHEN** existing AgentDock/ChoiceDialog/SessionWorkspacePanel/Skills/update/draft UI flows run after this change
- **THEN** components do not directly call Core engines/write files, existing flows remain compatible, and new resilience behavior is shared without breaking existing envelopes/statuses
