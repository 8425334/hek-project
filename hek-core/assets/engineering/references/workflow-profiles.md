# Workflow Profiles and Lifecycle Reflection

Requirements created in HEK Desktop carry a pinned workflow profile in `openspec/changes/<id>/governance.json` under `workflow.profile`. Changes without that pin are legacy (pre-profile) changes. The workflow profile only selects HEK governance requirements; OpenSpec remains the lifecycle owner for artifacts, task progress, sync and archive.

## Query the effective profile

Before planning or applying work, call HEK MCP:

- `hek_workflow_profile` with `{path, change_id}` (and `workspace_id` for multi-repo) to get the effective profile, active phases, gate minimum tier, required reflection stages and reflection file paths.
- `hek_requirement_overview` for `workflow`, `reflections`, `next_phase` and `next_action`.
- `hek_requirement_check_phase` for deterministic phase exit criteria and diagnostics.

For `standard` and `strict` changes, REVIEW/SYNC/ARCHIVE additionally require a valid `openspec/changes/<id>/execution-evidence.json` (`execution.invalid` when missing/invalid; see `references/task-evidence.md`), and REVIEW validates `self-refine-evidence.json` according to the project `self_refine` policy. `simple` changes skip these requirements; legacy changes validate execution evidence only when the file exists. ARCHIVE also requires lesson closure when `evidence/failure-events.jsonl` recorded failures (a valid `lesson-candidate.json` or closed `lesson-decision.json`). When project `profile.yaml` sets `production.required: true` (or the change has `production-record.json`), ARCHIVE also requires a valid CLOSED production record (see `references/production-control.md`).

Do not select or change the workflow profile by editing `governance.json`, `.openspec.yaml` or MCP creation arguments. Profile selection and upgrades are Desktop-GUI only; agents cannot choose a relaxed profile.

## Profiles

| Profile | OpenSpec schema | Active phases | Gate evidence | Reflection |
| --- | --- | --- | --- | --- |
| `simple` | `harness-quick` (`proposal` + `tasks`) | `PROPOSE`, `EXECUTE`, `ARCHIVE` | none | none |
| `standard` | `harness-engineering` | all 7 phases | `review` and `sync` reports, minimum tier `normal` | design and review |
| `strict` | `harness-engineering` | all 7 phases | `review` and `sync` reports, minimum tier `normal` | design and review |
| legacy | `harness-engineering` | all 7 phases | existing behavior | none |

Protected control paths (`.hek/project/gates.yaml`, `.hek/state/**`, `governance.json`, `.openspec.yaml`; legacy `.hek/fitness/**` remains protected if still present) remain protected in every profile.

## Reflection artifacts (`reflection.v1`)

`standard` and `strict` changes must provide:

- Design reflection (at `DESIGN`): `openspec/changes/<id>/requirement-reflection.json` with `"stage": "design"`.
- Review reflection (at `REVIEW`): `openspec/changes/<id>/review-reflection.json` with `"stage": "review"`.

Required JSON fields:

```json
{
  "schema_version": 1,
  "kind": "reflection",
  "stage": "design",
  "change_id": "<change-id>",
  "summary": "one-paragraph conclusion after reflecting",
  "findings": [
    {
      "id": "F1",
      "category": "assumption | alternative | risk | open_question",
      "summary": "what was examined",
      "disposition": "resolved | accepted | deferred",
      "note": "evidence or decision note"
    }
  ],
  "acceptance_mapping": [
    {"criterion": "requirement acceptance criterion", "verification": "how it is verified"}
  ],
  "reviewed_digest": "sha256:<64 hex>"
}
```

- `findings` must contain at least one item with non-empty `id`, `category`, `summary`, `disposition`, `note`; ids must be unique.
- `acceptance_mapping` must contain at least one non-empty `criterion`/`verification` pair.
- `reviewed_digest` binds the reflection to the reviewed inputs and is validated by Core:
  - design: `proposal.md`, `specs/**/*.md`, `design.md` (sorted path + sha256 lines; `tasks.md` is intentionally excluded);
  - review: the same design inputs plus `evidence/gates-review.json` bytes.
- Any change to reviewed inputs makes the reflection stale (`reflection.stale`) until regenerated. Recompute and write the current digest after editing the artifacts or rerunning gates.
- Use `hek_requirement_check_phase` / `hek_workflow_profile` diagnostics to verify status (`ok`, `missing`, `invalid`, `stale`). Never edit `.openspec.yaml` or `governance.json` to bypass checks.
- Findings may include machine-verified evidence: `evidence: [{path, line?, excerpt?}]` with project-relative file paths (`line` is 1-based; `excerpt` must appear in that file). Core verifies these references when checking the reflection and reports `reflection.evidence-missing` / `reflection.evidence-invalid` as `invalid`; missing files, out-of-range lines or absent excerpts block until corrected. Attach evidence for resolved findings whenever the claim refers to repository files. When the agent runtime allows model selection, the review-stage reflection must be produced with an independent review model/context distinct from the implementation model; never self-approve with the same model.
