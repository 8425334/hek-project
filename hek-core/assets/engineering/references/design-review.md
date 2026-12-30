# Implementation-Ready Design Review

`design.md` is a developer-facing approval packet, not a short list of internal thoughts. Use the OpenSpec `harness-engineering` design template and answer every section from repository evidence. The DESIGN phase completes this packet before implementation; material changes after confirmation require renewed confirmation.

## Required packet content

1. recommendation, scope, non-goals, constraints, material assumptions;
2. current-state entrypoints, owners, dependencies, limitations and evidence paths;
3. target architecture and relationship-topology Mermaid diagram (boundaries and dependency direction);
4. responsibility table: component/module, owns, depends on, must not own, change type;
5. runtime sequence/data-flow Mermaid diagram(s) for the main path and materially different failure/async paths;
6. interfaces and data: fields, types, nullability, validation, errors, versioning, persistence, compatibility;
7. quality and operations: security/authorization, reliability/concurrency/idempotency, observability, performance, UX/accessibility (use `Not applicable — <reason>` when genuinely not applicable, never silent omission);
8. implementation order, migration/rollout, rollback, explicit stop conditions;
9. numbered decisions `### D1: ...` with choice, reason, rejected alternatives, consequences, owner;
10. verification traceability table mapping risks/acceptance to exact commands or evidence;
11. risks/open questions and numbered developer confirmation items `C1...`.

## Structural gate

The `common.design-review` gate validates active design-requiring changes for:

- all required template sections present;
- no unresolved `{{PLACEHOLDER}}` tokens;
- at least one Mermaid diagram;
- at least one numbered `D<n>` decision;
- at least one `- [ ] C<n>` confirmation item.

The gate runs at review/sync stages; it checks structure, not whether the design is semantically sufficient — follow this checklist when authoring `design.md`.

## Resolving open decisions

When the user asks to be grilled/stress-test the plan or material design branches stay unresolved before confirmation, apply `references/plan-grill.md` (opt-in, read-only interrogation inside the active phase). Record each resolved branch as a `D<n>` decision with its rejected alternatives, and each deferred or accepted-assumption item as an open question, a `C<n>` confirmation item, or a `reflection.v1` `open_question` finding where the profile requires reflection. Attach project-relative `evidence` file/line references to reflection findings that depend on repository facts (Core verifies they exist). Grilling never replaces explicit developer confirmation; review-stage judgments must not be self-approved with the same model where an independent review model is available.

## Diagram rules

Use Mermaid fenced blocks so designs stay diffable; show boundaries and dependency direction in topology diagrams and the primary success plus material failure branches in runtime flows. Keep decisions evidence-based and traceable to verification.

Related: `references/abstraction-first.md`, `references/ddd-modeling.md`, `references/backend.md`, `references/frontend.md`, `references/plan-grill.md`.
