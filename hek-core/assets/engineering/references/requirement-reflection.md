# Requirement Reflection and Clarification

Requirement Reflection is the response-level quality gate: before sending a consequential answer or taking a side effect, check whether the user's goal is clear enough, consistent with repository evidence, and authorized. It is a conclusion checklist, not a request for private chain-of-thought. Do not confuse it with the `reflection.v1` design/review JSON artifacts (`requirement-reflection.json` / `review-reflection.json`), which record design and review reflections in the SDD lifecycle.

## Outcomes

| Outcome | Condition | Agent action |
|---|---|---|
| `ready` | goal, scope, acceptance criteria, constraints and authority are clear | state material assumptions and proceed within authorized scope |
| `clarify` | an ambiguity could change implementation, result, cost, safety or verification | stop writes/external side effects; ask focused questions with a recommendation |
| `correct` | request conflicts with repository evidence, declared constraints or invariants | show evidence and conflict; propose the smallest viable correction and ask confirmation |
| `blocked` | missing authorization, unavailable evidence or unsafe decision | explain blocker, identify owner/evidence needed, give safest next plan |

Do not silently choose between materially different interpretations. Wait for confirmation before consequential actions when ambiguity affects outcome.

## Checklist

- **Intent**: what outcome, for whom, why?
- **Scope**: which files, systems, users, environments and exclusions?
- **Acceptance**: what observable result makes the work complete?
- **Constraints**: technology, compatibility, security, data, time, process?
- **Evidence**: what is repository/tool fact versus assumption?
- **Consistency**: conflicts with existing contracts, policy, dependencies or feasibility?
- **Authority and risk**: is the agent authorized, and could the change be irreversible/high-impact?

Ask only about details that can change plan, behavior, safety or completion claims; group related questions and ask at most three blocking questions per response when possible.

## Clarification response order

When outcome is `clarify`, `correct` or `blocked`:

1. **Current understanding** — summarize intended outcome in one or two sentences.
2. **Finding** — name the ambiguity, conflict, missing authorization or evidence gap.
3. **Evidence** — cite repository facts/constraints/unknown; never present an assumption as fact.
4. **Recommendation** — best option, trade-off and short executable plan.
5. **Confirmation** — the smallest question that lets the user choose or confirm.

Until confirmation arrives, do not modify consequential files or claim completion. If the user confirms a changed requirement, update the plan and re-run this reflection. Requirement Reflection decides whether to act or ask; Self-Refine (quality feedback) and deterministic gates decide whether a draft/implementation is good enough. Neither authorizes bypassing gates or protected controls.

Related: `references/design-review.md`, `references/workflow-profiles.md`.
