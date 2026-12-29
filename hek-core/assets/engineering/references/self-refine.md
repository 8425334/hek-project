# Self-Refine Feedback Loop

Self-Refine is the bounded inner quality loop run inside SDD phases (Explore, Design, Apply, Review): `Generate → Self-Critique → Refine → Re-check`. It improves draft/design/implementation quality; it never creates a second lifecycle and never replaces deterministic gates, requirements checks or human confirmation.

## Profile policy

Configured in `.hek/project/profile.yaml`:

```yaml
self_refine:
  policy: recommended   # disabled | recommended | required | required-independent
  max_iterations: 3     # 1..10
```

- `disabled`: no refinement record required; objective gates still apply.
- `recommended` (default): use when useful; record evidence when run.
- `required`: every change must provide `openspec/changes/<id>/self-refine-evidence.json` at REVIEW.
- `required-independent`: required plus an independent human/agent check recorded in the evidence.

A loop that cannot resolve a finding within `max_iterations` records the unresolved risk in `uncovered_risks` and escalates through the normal gate/owner; it must not hide the issue by claiming success.

## Evidence (`self-refine-evidence.json`)

Use `assets/templates/workflow/self-refine-evidence.json.tmpl`:

- `schema_version: 1`, `status: "passed"`, `actor`, `at`;
- `policy` matching profile, `iterations` between 1 and `max_iterations`;
- `artifacts[]` with project-relative `path`, concrete `findings`, and `resolution`;
- `uncovered_risks[]`;
- `independent_check` (`status`, `actor`, `evidence`) when policy is `required-independent`.

At REVIEW, `check_requirement_check_phase` / `check_phase` validates this evidence for `required` and `required-independent` policies (`self-refine.invalid` diagnostic when missing/invalid). Evidence is process evidence, not part of the requirement-reflection digest; changes to Spec/Design/Tasks still require renewed confirmation and reflection updates.

Related: `references/requirement-reflection.md`, `references/methodology-governance.md`, `references/workflow-profiles.md`.
