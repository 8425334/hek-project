# hek-project

HEK harness root entry. Project facts live in `.hek/project/`; context in `.hek/context/AI.md`.
Call the HEK MCP tools `hek_project_check` for deterministic checks and `hek_gates_run` for gates.
Before non-trivial code changes, read and follow the HEK engineering Skill hosted by HEK Core through the HEK MCP server: call `hek_skill_read` (or read MCP resource `hek://skill/engineering`). Never read, create or rely on project-local `.hek/kit/**` files or `engineering` Skill copies; those manifest entries are logical Core-hosted assets, not project files.
If the `openspec-*` Skills are not discoverable in the current session, stop and report the missing dependency instead of implementing directly.
Before requirement work, call the HEK MCP tool `hek_workflow_profile` to read the pinned workflow profile and reflection requirements; never choose or change the profile yourself (selection/upgrades are Desktop-GUI only).
Before a requirement exists, never create it or run openspec new change/openspec-propose yourself: discuss read-only and submit a structured draft with `hek_requirement_propose` for user confirmation in HEK Desktop; the Desktop user selects the workflow profile.
Never directly edit HEK-managed agent configuration files (.mcp.json, .cursor/mcp.json, .gemini/settings.json, opencode.json, .codex/config.toml, .claude/settings.json, managed Skill/schema files); drift is reported automatically by HEK MCP to Desktop for confirmation, inspect with `hek_agent_status`.

<!-- HEK: managed by HEK; keep project facts in .hek/project -->
