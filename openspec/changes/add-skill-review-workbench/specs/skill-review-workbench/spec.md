## ADDED Requirements

### Requirement: Review Workbench Layout and Structured Preview
Desktop SHALL provide a review workbench form for Skill draft review and non-builtin Skill update review with a left file tree/diff panel and a right read-only preview/risk/safety/diagnostics panel. The workbench MUST display current/new revisions, `added`/`modified`/`deleted`/`unchanged_count`, file metadata, `skill-risk.v1` risk summary, environment safety matrix and validation diagnostics, and MUST support a keyboard-accessible resizable divider with minimum pane widths and stacked layout on narrow windows. Resizing, switching view tabs or expanding/collapsing panels MUST NOT clear user input, annotations or preview state, and preview MUST NOT execute scripts or write target directories.

#### Scenario: Draft review shows severity and files side by side
- **WHEN** a pending `skill_draft` with risk summary, environment matrix, diagnostics and files is opened in the workbench
- **THEN** the left panel lists files with diff/preview selection, the right panel shows the read-only file content/risk/safety/diagnostics, and the header shows the bound approval reference/content digest/expiry without any credential values

#### Scenario: Update review shows revision and file diff
- **WHEN** a `skill.update.plan` preview is available for an installed Skill
- **THEN** the workbench shows `mode`, `base_revision → new_revision`, the file-level `added`/`modified`/`deleted`/`unchanged_count`, and previews the candidate files while the installed Skill remains unchanged

#### Scenario: Accessible/responsive split preserves state
- **WHEN** the user resizes the workbench divider, uses keyboard arrows on the focused divider, switches tabs or narrows the window
- **THEN** pane widths remain usable/stack vertically as appropriate, focus stays visible, and pending edits/annotations/preview selection are preserved

### Requirement: Revision-Bound Numbered Annotations
The workbench SHALL support numbered review annotations attached to a specific file/line or preview selection. Users MUST be able to add annotation text, view numbered markers/list, locate, edit, delete, clear and send annotations as a batch. Every annotation MUST be bound to the current review scope/draft or candidate revision/content digest; while annotations are pending or annotation mode is active the workbench MUST freeze the reviewed preview/revision and reject stale submission with a re-annotation prompt instead of applying to changed content. Successful sending MUST clear only submitted annotations; failure MUST preserve them.

#### Scenario: Add and batch-send multiple annotations
- **WHEN** a user adds annotations with numbers on multiple files/lines and sends them as a batch
- **THEN** the workbench delivers all numbered requirements with their file/line/label context to the current review feedback flow, shows sending progress, and clears them only after an accepted delivery

#### Scenario: Annotation is bound to reviewed version
- **WHEN** the reviewed draft/candidate content/digest or revision changes while annotations exist
- **THEN** the workbench marks the review stale, blocks sending the old annotations, and asks the user to re-annotate/review the new version

#### Scenario: Failed or partial send preserves annotations
- **WHEN** sending annotations fails, is cancelled, or the target conversation is busy
- **THEN** the workbench preserves the unsent annotations (and offers retry/queue or prefill behavior) and does not falsely report success

#### Scenario: Edit/delete/clear annotations
- **WHEN** the user edits, deletes or clears annotations
- **THEN** numbering/labels update deterministically and other annotations' content and file/line bindings remain intact

### Requirement: Explicit Confirmation, Staleness and Progress
Review confirmation MUST require an explicit user action bound to the currently displayed fresh preview/plan/revision. Changing edited content, update source, annotations, expiry or revision MUST invalidate the prior preview/confirmation and disable confirm until a fresh preview succeeds. For draft install/update, confirmation MUST call Core through `SkillsService`/`DesktopRequestService` with the matching draft/plan/approval reference and MUST NOT directly write Skill files; progress/disabled/error/success states MUST be shown, and cancel/failure MUST leave installed Skills unchanged.

#### Scenario: Editing after preview invalidates confirmation
- **WHEN** a user previews an update or draft, then changes the edit content/source such that the reviewed revision/digest changes
- **THEN** confirm is disabled/invalidated, the old annotations/preview are marked stale, and the user must preview again before confirming

#### Scenario: Confirmed update applies only current preview
- **WHEN** the user explicitly confirms a fresh update preview
- **THEN** the controller sends the current `plan_id`/scope/project with `confirm=true`, shows applying progress, and on success refreshes Skills/Settings/`+` actions via `skills_changed`; on failure the previous Skill remains installed and usable

#### Scenario: Expired/cancelled draft cannot confirm
- **WHEN** a `skill_draft` expires or is cancelled while open in the workbench
- **THEN** confirm/install is disabled or rejected with localized expiry/cancel status, no apply call succeeds, and the target remains unchanged

### Requirement: Draft Revision Feedback Flow
For a pending Skill draft, batch annotation feedback and the explicit “continue editing” action MUST enter the existing conversation Skills Creator tag/revise flow without writing files or replacing the installed Skill. If the target conversation/controller is busy, the workbench MUST queue or prefill the composed feedback without losing annotations/input; it MUST NOT start a conflicting agent turn or silently drop the request. For an update review owned directly by the user, annotations remain local review notes while the dialog is active and cancellation discards them without writing target files.

#### Scenario: Batch annotations start a draft revision request
- **WHEN** a user sends annotations from a pending draft review while the conversation is idle
- **THEN** the feedback appears through the existing Skills Creator revision flow in that conversation, annotations are cleared after acceptance, and the installed Skills remain unchanged until a new draft is explicitly confirmed

#### Scenario: Busy conversation preserves feedback
- **WHEN** the user sends draft annotations while the owning conversation is busy
- **THEN** Desktop preserves the feedback/annotations and either queues it per the conversation’s pending-request behavior or prefills the composer for the user, without starting a duplicate turn

#### Scenario: Update review cancel writes nothing
- **WHEN** the user cancels an update review with local annotations or unsaved edits
- **THEN** the dialog closes without calling update apply and the installed Skill files/state remain unchanged

### Requirement: Workbench Accessibility, i18n and Compatibility
The workbench MUST keep `skill-risk.v1`/safety/diff data consistent with Core responses, present all new user-facing text in English and 简体中文 via `t()`/`retranslate()`, keep read-only preview copyable, support keyboard focus/navigation and reduced-motion-safe transitions, and handle long paths/text without overflow. It MUST retain existing `skill.create`/`skill.update` API/transaction semantics, legacy draft/update requests without new fields, and no new UI test suite (verify via compileall + temporary offscreen scripts/manual smoke).

#### Scenario: Language switch retranslates workbench without data loss
- **WHEN** the user switches language while the workbench has preview state and annotations
- **THEN** labels, tabs, buttons, risk/safety/diagnostic headings and error/success messages retranslate while the preview selection and annotations remain intact

#### Scenario: Long files/paths/text remain usable
- **WHEN** a Skill contains long file paths, long line references or large previews
- **THEN** file tree/list and preview remain scrollable/wrapped within their panes, control buttons remain reachable, and copying/selecting preview text preserves the full readable content

#### Scenario: Existing skill create/update compatibility preserved
- **WHEN** existing Skill draft/update API/UI flows and legacy requests run without annotations/new fields
- **THEN** they remain accepted and behave as before, with the workbench enhancements optional
