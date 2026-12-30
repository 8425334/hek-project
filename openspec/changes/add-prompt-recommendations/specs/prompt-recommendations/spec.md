## ADDED Requirements

### Requirement: Prompt Purpose and Approval Semantics
Core `user.prompt` SHALL accept an optional `purpose` in `input|approval` defaulting to `input`. A prompt with `purpose: approval` MUST use `waiting_policy: required`, MUST reject defaults/recommended answers, and MUST NOT be auto-answered by timeout, cancellation, rejection, session end or system actor; only an explicit approved user decision for the matching request/session counts as approval. Generic `user.prompt` approval MUST NOT replace dedicated protected Desktop-GUI flows such as `skill.create`, `skill.update`, onboarding/upgrade apply or other protected operations.

#### Scenario: Approval prompt rejects optional/recommended/default shortcuts
- **WHEN** a caller creates a `purpose: approval` prompt with `waiting_policy: optional` or a recommendation/default shortcut
- **THEN** Core rejects the request with `request.params-invalid` and writes no prompt record

#### Scenario: Approval timeout/cancel is not approval
- **WHEN** an approval prompt expires, is cancelled, is answered with rejection, or the owning session ends
- **THEN** the request transitions to the terminal non-answered status, contains no approved value/source, and the Agent cannot treat it as approval

#### Scenario: Protected operation boundary remains
- **WHEN** an Agent tries to install/update a Skill or apply another protected Desktop operation using generic `user.prompt` approval
- **THEN** Core does not authorize that protected operation and existing dedicated request/confirm flows remain required

### Requirement: Waiting Policy, Recommendation and Fixed Timeout
Core SHALL support `waiting_policy` on `user.prompt`: `required` (default, waits indefinitely within existing prompt lifetime rules) or `optional` with a mandatory `recommendation` that satisfies the prompt kind/schema (for single/multi: valid option ids within selection bounds; text: non-empty bounded text; confirm: explicit boolean; form: all fields satisfying required/bounds). Optional prompts MUST receive a server-computed fixed `expires_at` at creation within configured bounds; UI/client MUST NOT extend it. When an optional prompt reaches its deadline unanswered, Core MUST persist the recommendation as the answer with `response_source: timeout_recommendation`; a valid user answer accepted before the deadline MUST take precedence, and late submissions after resolution MUST NOT override the stored answer.

#### Scenario: Optional prompt applies recommendation on timeout
- **WHEN** an `optional` single/multi/text/form prompt with a valid recommendation reaches its fixed deadline with no accepted user answer
- **THEN** Core transitions it to answered with the recommendation, records `response_source: timeout_recommendation` and the original recommendation metadata, and emits a decision event

#### Scenario: User answer before deadline wins
- **WHEN** a user submits a valid answer before the optional prompt deadline
- **THEN** Core fixes the user's answer/source, cancels the pending timeout work, and ignores any later timeout/duplicate event

#### Scenario: Required prompt never auto-answers
- **WHEN** a `required` prompt has no user answer for any length of time (within existing expiry/cancel rules)
- **THEN** Core never generates an answer from recommendation/default values and leaves it pending or cancels/expires it without a fabricated answer

#### Scenario: Invalid/incomplete recommendation rejected
- **WHEN** an optional prompt lacks a recommendation, or a recommendation violates the prompt kind/fields/options/min-max/length constraints
- **THEN** Core rejects creation with `request.params-invalid` and creates no request

#### Scenario: Deadline is immutable
- **WHEN** a client/controller updates/reads/submits an optional pending prompt or reopens the UI
- **THEN** the original `expires_at` remains unchanged and editing/focus/draft/reopen does not extend the deadline

### Requirement: Idempotent Delivery and Race Safety
Core/Desktop persistence SHALL record `response_source` and freeze the first accepted answer in a transaction so duplicate user submissions, timeout scanning, retries and repeated background delivery never change the answer or advance/duplicate the waiting turn more than once. Delivery failures after an answer is fixed MUST keep the chosen answer for retry with the same request id and MUST NOT replay the Agent turn or replace the answer. Cancelled/expired/stopped requests MUST NOT be delivered as answers.

#### Scenario: User submission and timeout race
- **WHEN** a user submission and timeout scanner attempt to resolve the same prompt concurrently
- **THEN** exactly one answer/source is stored transactionally, the other path observes the resolved state and does nothing, and the Agent receives one result

#### Scenario: Duplicate submit does not change answer
- **WHEN** the same prompt result is submitted twice (double click, retry or second client)
- **THEN** Core rejects/ignores the duplicate after the first accepted answer and preserves the original result/source

#### Scenario: Delivery failure retains answer without replaying turn
- **WHEN** delivering a fixed answer to the waiting execution fails
- **THEN** the stored answer/source remains, retries reuse the same request id, and no duplicate execution/turn is started; an already stopped request is not delivered

### Requirement: Desktop Recommendation, Countdown and Form UX
Desktop `ChoiceDialog` and `SessionWorkspacePanel` pending forms SHALL render optional recommendations clearly (banner/hint and prefilled editable controls or a `使用推荐答案` action), show a localized countdown/deadline for optional prompts, and allow users to edit/skip/accept recommendation. The UI MUST NOT auto-submit drafts on focus/close/refresh; reopening while the request is still pending restores current pending state and user draft where the target supports it; after resolution it displays the `response_source` indicator (user submitted vs timeout recommendation) and resolved values. Loading/submitting/error states MUST preserve draft/error retry behavior and components MUST only emit intent signals.

#### Scenario: User edits prefilled recommendation
- **WHEN** an optional prompt opens with recommendation values prefilled
- **THEN** Desktop lets the user modify single/multi/text/form/custom values, submit the modified valid answer before the deadline, and records `response_source: user`

#### Scenario: User accepts recommendation directly
- **WHEN** the user clicks `使用推荐答案` on an optional prompt
- **THEN** Desktop submits the exact valid recommendation before the deadline with an explicit user action/source, not as an automatic timeout result

#### Scenario: Countdown reaches timeout
- **WHEN** the optional prompt countdown reaches the fixed deadline without an accepted user submission
- **THEN** Desktop shows the timeout-recommended resolved state/source, disables further input/submission, and does not allow a late local submission to overwrite it

#### Scenario: Close/reopen pending form preserves state
- **WHEN** a user closes a form dialog/page without submitting and reopens while the request is still pending
- **THEN** Desktop reloads the same pending prompt/deadline/recommendation state and preserves any supported local draft without auto-submitting it

### Requirement: Prompt Surface Compatibility, Diagnostics and Audit
Existing prompt kinds `confirm/single/multi/text/form`, custom content support, session-bound `user.prompt` validation, Desktop request methods, MCP/API envelopes and old requests without `purpose`/`waiting_policy` MUST remain backward compatible (default `purpose: input`, `waiting_policy: required`). Optional/recommendation metadata and `response_source` MUST be included in status/decision events/audit with no secret values; new invalid purpose/policy/recommendation diagnostics MUST be registered with remediation metadata.

#### Scenario: Legacy prompt behaves as required input
- **WHEN** an existing caller creates a prompt without `purpose`, `waiting_policy` or `recommendation`
- **THEN** Core validates/stores it as `purpose: input`, `waiting_policy: required`, preserves existing result validation/statuses, and does not auto-answer on timeout

#### Scenario: Prompt audit records source without leaking secrets
- **WHEN** a prompt is answered by user or timeout recommendation
- **THEN** the request/decision/audit records the request id, prompt kind/purpose, status, `response_source`, timestamps and non-secret metadata, and never stores unrelated secret values

#### Scenario: MCP/API/CLI compatibility
- **WHEN** existing Desktop prompt/MCP/API flows call old methods/fields
- **THEN** they return backward-compatible envelopes/statuses; new optional fields are additive and old clients ignore them safely
