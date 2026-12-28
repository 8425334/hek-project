# Frontend Profile

Read the applicable project instructions first, then `.hek/project/agent-policy.yaml`, `.hek/project/profile.yaml`, `.hek/context/AI.md`, and `references/context.md` (via `hek_skill_read` with `path: "references/context.md"` or MCP resource `hek://skill/engineering/references/context.md`). Canonical HEK docs live in HEK Core and the global HEK directory, not `.hek/kit/**`; do not create project-local kit copies.

During Design, use Decompose to define route/component ownership, state/event/data flow, API/type contracts, design-system reuse, responsive behavior, accessibility, and loading/empty/error states. Make state ownership and user-visible failure paths explicit. During Apply, perform only scoped drift checks before implementation. Run the frontend commands declared in `.hek/project/agent-policy.yaml`; framework and design-system conventions come from project/path instructions.

Required review evidence includes applicable typecheck, focused tests, build, accessibility checks, and API contract alignment. Before finishing call the `hek_project_check` and `hek_gates_run` (`stage: "review"`, `tier: "normal"` or the project's configured tier) MCP tools.
