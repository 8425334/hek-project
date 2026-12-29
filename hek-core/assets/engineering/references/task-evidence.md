# Task Evidence and Execution Evidence

OpenSpec `tasks.md` is the sole task definition and progress source. HEK never maintains a second task graph or repairs checkboxes. V1 required a per-task `execution-evidence.json` with `check_execution.py`; v2 keeps the same evidence contract as a lifecycle check for `standard`/`strict` changes at REVIEW/SYNC/ARCHIVE.

## Template and required fields

Use `assets/templates/workflow/execution-evidence.json.tmpl` at `openspec/changes/<id>/execution-evidence.json`:

- `schema_version: 1`, `strategy` (`parallel` | `sequential`), `fallback_reason` (required for sequential);
- `coordinator`, timezone-aware ordered `started_at` / `completed_at`;
- `capability`: `agent_parallelism` (bool), `isolation` (`worktree` | `disjoint-write-scope` | `single-workspace`), `max_concurrency` (parallel requires `agent_parallelism=true` and `max_concurrency >= 2`; sequential requires `max_concurrency=1`);
- `task_runs[]`: one completed run per checked OpenSpec task (`task_id` matches `X.Y` in `tasks.md`), `status: "completed"`, `actor`, `workspace`, `result_ref`, `isolation` matching capability, ordered timestamps, project-relative `changed_files`, non-empty `commands` each with `command`, integer `exit_code: 0`, `evidence`;
- `integration`: `actor` equal to coordinator, `status: "passed"`, `order` containing every completed task exactly once, `changed_files`, `commands`.

Validation rules (`engine/lifecycle/execution.py`): all `tasks.md` tasks must be checked before review; `task_runs` must cover exactly the checked tasks; unknown/duplicate tasks, non-zero commands, escaping paths and missing fields fail closed with `execution.invalid`. Standard/strict changes require this file at REVIEW/SYNC/ARCHIVE; legacy changes are validated only when the file exists.

## v2 replacement boundaries for v1 evidence files

- v1 `review-evidence.json` (file map + report digest): replaced by `reflection.v1` review reflection (`review-reflection.json`) plus `gate-report v1` `inputs_digest` (change artifacts + governed source snapshot) validated by `check_gate_evidence`.
- v1 `sync-evidence.json` (pre-sync snapshots + source/target digests): supported as an optional validated artifact at `openspec/changes/<id>/sync-evidence.json` (schema v1–v3; template `assets/templates/workflow/sync-evidence.json.tmpl`). Use Core `capture_pre_sync_snapshot(root, change_id)` before OpenSpec sync to copy current canonical specs into `evidence/pre-sync/<capability>/spec.md`, then fill `destination_sha256` after sync; `check_phase(SYNC)` validates the file when present (`sync-evidence.invalid`). Sync gate evidence remains `gate-report v1` stage sync with `inputs_digest`.
- v1 `archive-evidence.json`: replaced by lifecycle ARCHIVE phase checks (gate evidence, reflections, coordinator archive, lesson closure, optional production closure).
- v1 approval/`execution`/`review`/`sync`/`archive` templates: v2 uses `assets/templates/workflow/execution-evidence.json.tmpl`, `self-refine-evidence.json.tmpl`, and schemas in `hek-core/contracts/schemas/`.

Related: `references/self-refine.md`, `references/workflow-profiles.md`, `references/methodology-governance.md`.
