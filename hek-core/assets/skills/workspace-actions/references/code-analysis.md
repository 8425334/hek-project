# Code analysis flow

This flow is read-only unless the user explicitly asks for edits afterwards.

1. Inspect the repository layout and the project facts (`.hek/context/AI.md`, `.hek/context/ai.json`, `.hek/project/agent-policy.yaml`, `.hek/project/profile.yaml`) to understand the stack, entry points and declared commands.
2. Map the overall structure: modules, key runtime flows, data boundaries and external integrations.
3. Identify risks and improvement opportunities with concrete file and symbol references (for example: missing error handling, unclear boundaries, fragile configuration, untested paths, performance or security concerns).
4. When verification is useful and safe, run read-only commands or the project's declared checks; do not modify code, configuration or project facts during analysis.
5. Return a structured report: structure summary, key flows, risks (with severity and evidence), recommendations and open questions.
