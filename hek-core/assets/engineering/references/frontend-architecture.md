# AI-Native Frontend Architecture

Frontend development is a three-party contract: the human defines boundaries and "what good looks like", automated checks/gates verify quality, and the Agent implements inside those boundaries. This reference complements RADIR (`references/frontend.md`); it is a method checklist inside SDD, not a separate lifecycle.

## Abstraction-first protocol (frontend)

Before UI code, write the abstract model:

1. **Contract** — routes, page/component ownership, props/inputs/outputs, API types, state and events, error/empty/loading contracts.
2. **Infrastructure** — data access/services, store/state wiring, theme tokens, i18n keys; keep framework/transport details out of presentational components.
3. **Logic** — state machines, validation, derived state; avoid hidden side effects in render paths.
4. **UI** — compose presentational components from the design system; pages primarily compose components and wire controllers.

## Architecture boundary contract

- Define layer boundaries and dependency direction (e.g. `theme → ui → components → pages/controllers → windows` for HEK Desktop; `pages/views → components → api/services` for Vue/React).
- Components expose intent (signals/callbacks/events) and must not navigate or call services directly; orchestration belongs to controllers/services/hooks.
- Keep components small and focused (size/props thresholds are enforced by frontend gates where configured); reuse design-system tokens instead of ad-hoc colors/spacing/typography.
- User-visible states: loading, empty, error (and disabled/permission states) must be explicit; avoid silent failures.
- All user-facing text goes through i18n (HEK Desktop: English default + 简体中文 with `retranslate()`); accessibility and keyboard paths are part of acceptance.

## Implementation workflow

1. Generate/confirm the contract and boundary model in `design.md`.
2. Build infrastructure/API/state wiring with typed contracts.
3. Implement logic and interaction states with focused verification.
4. Generate/refine UI using the design system; reuse existing components before creating new ones.

## Constraints and self-correction

- Record rejected implementation patterns (e.g. cross-layer imports, hardcoded strings, oversized components, unsafe HTML injection) and verify them with project gates (`frontend.*` gates, HEK Desktop rules in `docs/desktop-v2-ui.md`).
- When tests/gates fail, perform a bounded self-critique and fix only reported issues; do not weaken validation or bypass gates.
- For HEK Desktop specifics (PySide6/Qt, `theme/ui/components/pages/windows` layering, `metrics`/QSS scaling, `async_task.submit` sequence tokens, offscreen smoke), follow `references/frontend.md` and `docs/desktop-v2-ui.md`; for Vue/React follow the project's declared commands and gates.

Related: `references/frontend.md`, `references/design-review.md`, `references/abstraction-first.md`.
