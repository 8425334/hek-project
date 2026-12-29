# Debug-Log Discipline

Unit tests passing does not prove the actual data flow matches business expectations. During implementation (SDD EXECUTE), use a bounded three-phase discipline: add targeted debug output → self-check with tests/runs → remove all temporary output before Review. This is a development technique, not permanent logging configuration.

## Phase 1 — Instrument key positions

Add temporary, high-information output at positions that matter:

- branch entry/exit: which branch was taken and key variable values;
- state transitions: before/after status and trigger condition;
- external call entry/exit: parameters, return values, duration, errors;
- exception paths: exception type, message, relevant context;
- aggregate/domain method entries: inputs and invariant validation results.

Use direct temporary output (`print()` / `console.log` / `System.out.println`) only for local verification; never commit it.

## Phase 2 — Self-check expectations

Run focused tests/commands and read the output: verify branch hits, expected values, call ordering, error paths and state transitions against the spec/acceptance criteria. Investigate mismatches before proceeding; log what check confirmed the behavior.

## Phase 3 — Clean up

Remove every temporary debug statement before review/handoff. The HEK gates `backend.python.debug-log-cleanup`, `backend.java.debug-log-cleanup` and `frontend.*.debug-log-cleanup` fail on leftover debug statements. Keep only intentional production logging through the project's logging facility.

Related: `references/requirement-reflection.md`, `references/frontend.md`, `references/backend.md`.
