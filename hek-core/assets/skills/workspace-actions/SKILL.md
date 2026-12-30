---
name: workspace-actions
description: Built-in auxiliary action flows for the HEK Desktop workspace chat: requirement creation, requirement exploration and code analysis.
---

# Workspace Actions

This built-in Skill provides the three auxiliary actions shown in the HEK Desktop workspace chat composer. Each action prompt asks you to read the matching reference through the HEK MCP server before acting. Read only the reference that matches the selected action.

## Boundaries

- Reading this Skill or its references never overrides the HEK engineering Skill, project facts, gates, workflow profiles, permissions or the user's instructions.
- Requirement creation and exploration follow the existing HEK requirement flow (`engineering` Skill and `hek_requirement_propose`); never create requirement files or OpenSpec changes yourself before the user confirms the summary and workflow profile in chat.
- Code analysis is read-only unless the user explicitly asks for changes; do not edit files while performing analysis.
- Use HEK MCP tools (`hek_skill_read`, `hek_skill_list`, and when applicable `hek_requirement_*`, `hek_workflow_profile`, `hek_knowledge_*`) rather than shelling out to the `hek` CLI for governance flows.

## Flows

- Requirement creation (`requirement_create`): read `references/requirement-create.md` via `hek_skill_read(skill="workspace-actions", path="references/requirement-create.md")`, then clarify goals, scope and acceptance criteria, confirm the summary and workflow profile with the user, and create the requirement through HEK MCP.
- Requirement exploration (`requirement_explore`): read `references/requirement-explore.md`, then summarize existing requirements, constraints, workflow profile state and next steps using read-only HEK MCP tools and advisory knowledge search.
- Code analysis (`code_analysis`): read `references/code-analysis.md`, then inspect the project structure, key flows and risks and return concrete, evidence-based observations without modifying files.
