# Production Change Control

Production control is **opt-in** per project. Enable it in `.hek/project/profile.yaml`:

```yaml
production:
  required: true
```

When enabled (or when a change already contains `production-record.json`), lifecycle ARCHIVE requires `openspec/changes/<id>/production-record.json` to exist and be valid and `CLOSED` (`production.invalid` otherwise). This is the v2 migration of v1 production readiness / change-state controls; it records release evidence explicitly without reintroducing the removed approval center.

## Record contract

Create the record from `assets/templates/workflow/production-record.json.tmpl`:

- identity: `schema_version: 1`, `change_id` matching the OpenSpec change, `environment: "production"`, `profile` (`standard` or `strict`), `risk` (`low|medium|high|critical`), `owner`, `service`, `title`;
- readiness: `technical_done`, `operational_done` booleans (both true before `RELEASE_READY`/`DEPLOYED`/`OBSERVING`/`CLOSED`);
- evidence: `spec`, `tests[]`, `gates[]`, `review`; `threat_model` and `audit` become required for `high`/`critical` risk;
- observability: dashboard, alerts[], baseline, correlation, positive `observation_window_minutes`;
- rollout: strategy, non-empty unique `stages[]` (e.g. canary `1%`, `5%`, `25%`, `100%`), `stop_conditions[]`, operator;
- rollback: strategy, runbook, owner, tested_at, data_plan, positive `target_minutes`;
- sign-off: `approvals.reviewer` / `approvals.approved_at` (local release record);
- `audit_log` project-relative path (e.g. `.hek/state/production/audit/<id>.jsonl`), `events[]`.

## Lifecycle states

`INTAKE → CLASSIFIED → CONTEXT_READY → CONTRACT_READY → PLAN_APPROVED → IMPLEMENTING → VERIFYING → REVIEW_REQUIRED → RELEASE_READY → DEPLOYED (per stage) → OBSERVING → CLOSED` with `REMEDIATING` and `ROLLED_BACK` branches.

Transitions are performed by `hek_core.engine.lifecycle.production.transition_production_record(root, change_id, state, actor=..., rollout_stage=..., evidence=...)`:

- `DEPLOYED` requires `rollout_stage` equal to the next declared stage; a rollback resets the cycle so it must restart from the first stage;
- `OBSERVING` requires all rollout stages completed in order;
- `RELEASE_READY`/`DEPLOYED`/`OBSERVING`/`ROLLED_BACK`/`CLOSED` require evidence;
- `CLOSED` requires all stages deployed in the current cycle plus a CLOSED event with evidence; ARCHIVE then passes.

Related: `references/methodology-governance.md`, `references/workflow-profiles.md`.
