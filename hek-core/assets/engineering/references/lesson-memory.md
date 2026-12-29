# Project Lesson Memory

Lesson memory turns recurring change failures into reviewed, retrievable prevention guidance. It is advisory, never an automatic authority source or replacement for gates.

## Closed loop

```text
Failure → Capture → Distill → Approve → Activate → Retrieve → Preflight → Verify
```

| Location | Meaning | Authority |
|---|---|---|
| `openspec/changes/<id>/evidence/failure-events.jsonl` | Immutable failure observations (gate/test/reflection/diff/manual) | Evidence only |
| `openspec/changes/<id>/lesson-candidate.json` | Agent-proposed pattern, root cause, prevention, verification | Pending review |
| `.hek/state/lessons/<lesson-id>.json` | Explicitly approved project lesson | Advisory prevention |
| `openspec/changes/<id>/lesson-preflight.json` | Recorded Explore preflight query + matched/no-match result | Evidence only |

## MCP tools (HEK v2)

- `hek_lesson_record_failure`: append a failure observation (`change_id`, `rule`, `category`, `message`, optional `paths`/`evidence`).
- `hek_lesson_propose`: write `lesson-candidate.json` after Self-Refine identifies a reusable pattern (pattern, root_cause, prevention, verification, source_failure_ids).
- `hek_lesson_approve`: promote the candidate to `.hek/state/lessons/` after explicit user approval (`confirm: true`, `approver`, optional `reference`); the tool checks the candidate digest and is idempotent for identical content.
- `hek_lesson_preflight`: retrieve active lessons matching keywords/paths/scope and write `lesson-preflight.json` before Explore closes (records explicit `no_match`).
- `hek_lesson_decide`: close recorded failures that should not become reusable lessons with `lesson-decision.json` (`not-generalizable` or `deferred`).

When a change has recorded failure events, ARCHIVE requires either a valid `lesson-candidate.json` (digest checked) or a closed `lesson-decision.json`; otherwise `lesson.invalid` blocks archive.

## Operating contract

- Run `hek_lesson_preflight` for every non-trivial change before implementation planning closes and feed matched lessons into design/verification.
- Lessons remain advisory until promoted to deterministic gates/policy through the normal gates plan/apply flow; never edit `.hek/project/gates.yaml` directly.
- Approval binds the candidate digest; changing the candidate requires a new approval. Approved lessons keep their `approver`/`reference` for audit.

Related: `references/self-refine.md`, `references/methodology-governance.md`, `references/workflow-profiles.md`.
