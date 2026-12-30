# Requirement creation flow

1. Read the project context first (`.hek/context/AI.md`, `.hek/context/ai.json`, `.hek/project/agent-policy.yaml`, `.hek/project/profile.yaml`) without editing any file.
2. Clarify the goal, scope, constraints, non-goals and acceptance criteria with the user. Ask concise questions through the active agent protocol when information is missing.
3. Follow the `engineering` Skill requirement-draft guidance (`hek_skill_read(skill="engineering", path="references/requirement-draft.md")`).
4. Summarize the proposed requirement and ask the user to confirm it and choose a workflow profile (simple / standard / strict) in chat. Never choose or bypass the profile yourself.
5. Only after explicit confirmation call `hek_requirement_propose` with `confirm=true` and the chosen profile. Do not write requirement files or OpenSpec changes directly.
6. Report the created requirement id, selected profile and the suggested next action.

Do not invent project facts, commands or permissions. If the project is not initialized or preflight has not passed, report the blocking state instead of creating files manually.
