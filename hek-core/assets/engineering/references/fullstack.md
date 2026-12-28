# Fullstack Profile

Read both `references/backend.md` and `references/frontend.md` (via `hek_skill_read`) plus `.hek/project/agent-policy.yaml`, `.hek/project/profile.yaml`, `.hek/context/AI.md`, and `references/context.md`. Do not create project-local `.hek/kit/**` copies or `engineering` Skill copies.

The coordinator owns one shared behavior contract covering versioning, nullability, validation, errors, authorization, idempotency, retry/timeouts, timezone/precision, and observability. Produce backend Model and frontend Decompose sections in one Design artifact. The topology must show both sides, shared/generated contracts, external dependencies, and ownership. Runtime flows must show the end-to-end success path and material error, permission, retry, and timeout paths.

Represent backend, frontend, generated-contract, and integration work as dependency-ordered OpenSpec tasks in `tasks.md`. Parallel execution is optional and belongs in the execution evidence; use isolated worktrees or non-overlapping file scopes. Before Review passes, verify request/response fields, enums, errors, permissions, routes, generated types or consumer tests, both sides' project gates, and the `hek_project_check` / `hek_gates_run` (`stage: "review"`, `tier: "normal"` or the project's configured tier) MCP tools.
