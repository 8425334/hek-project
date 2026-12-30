---
name: skills-creator
description: Guide the user through creating a safe, production-aware HEK Skill pack draft and submit it for Desktop confirmation.
---

# Skills Creator

Use this Skill when the user asks to create a new HEK Skill, especially for operations scenarios with test and production servers or databases.

## Mandatory workflow

1. Read the relevant references through HEK MCP before drafting:
   - `hek_skill_read(skill="skills-creator", path="references/pack-format.md")`
   - `hek_skill_read(skill="skills-creator", path="references/safety-guide.md")`
   - For operations scenarios also read `references/ops-runbook.md`; for script scenarios read `references/script-guide.md`.
2. Clarify the scenario before generating files. Ask concise questions until you know:
   - the problem the Skill solves and the user's typical questions;
   - every environment involved (for example `test`, `prod`) and its risk level;
   - resources involved (servers, databases, logs, services, APIs);
   - forbidden actions and safety limits for each environment;
   - required credential environment variable names (names only, never values);
   - expected output and whether scripts are truly needed.
3. Do not generate a draft while critical environment or safety answers are missing. Prefer a prompt-only Skill or bounded fixed diagnostic checks over scripts. Never propose arbitrary SQL strings or shell commands for production.
4. Design capacity boundaries:
   - production environments must be `read_only: true`, `requires_approval: true`, forbid write/DDL/DML/restart/kill/shell mutation operations, and declare timeout/row/time-range/output/concurrency limits;
   - bind actions and scripts to allowed environments; declare environment-specific `env_required` names;
   - scripts must use bounded enum/check-id parameters, read-only operations, timeouts and row limits.
5. Generate a complete draft file map: `manifest.yaml`, `SKILL.md`, `references/*.md`, optional `safety.yaml`, optional `scripts/*.py`.
6. Submit the draft with `hek_skill_propose(scope=..., project_root=..., files=..., summary=...)`. Never write `<global>/plugins/skills`, `<project>/.hek/plugins/skills`, `.hek/skills.yaml`, or any Agent Skill root directly.
7. Wait for Desktop user review/confirmation. If validation fails, explain the diagnostics and revise the draft with the user.
8. After installation, verify with `hek_skill_list` and summarize what actions/scripts/environments were created.

## Safety boundaries

- Production safety is enforced by `safety.yaml`, Core validation, static analysis, read-only credentials, approvals, limits, redaction and audit. Never claim a script is safe merely because SKILL.md says so.
- Never place credentials, `.env` files or `secrets/` files in the pack.
- Never execute draft scripts during creation.
- Read only the reference for the current step when possible; follow `hek_skill_list`/`hek_skill_read` discovery instead of guessing.
