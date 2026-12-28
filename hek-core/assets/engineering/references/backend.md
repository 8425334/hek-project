# Backend Profile

Read the applicable project instructions first, then `.hek/project/agent-policy.yaml`, `.hek/project/profile.yaml`, `.hek/context/AI.md`, and `references/context.md` (via `hek_skill_read` with `path: "references/context.md"` or MCP resource `hek://skill/engineering/references/context.md`). Canonical HEK docs live in HEK Core and the global HEK directory, not `.hek/kit/**`; do not create project-local kit copies.

During Design, define contracts, invariants, ownership, dependencies, persistence boundaries, compatibility, and implementation order (Model). Expose ports/adapters, trust boundaries, authorization, transaction/concurrency scope, schema evolution, idempotency, failure handling, and observability when applicable. During Apply, perform only scoped drift checks before implementation. Run the backend commands declared in `.hek/project/agent-policy.yaml`; do not invent framework conventions or commands.

Required review evidence is selected by actual risk: contract tests for public APIs, migration rehearsal for schema changes, negative tests for authorization/data changes, and concurrency or performance evidence when relevant. Before finishing call the `hek_project_check` and `hek_gates_run` (`stage: "review"`, `tier: "normal"` or the project's configured tier) MCP tools.
