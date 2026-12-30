# Requirement Creation in Agent Chat

HEK Desktop has no requirement management page or draft confirmation dialog. Requirements are created directly from the active workspace Agent conversation, with the user confirming the summary and workflow profile in chat.

## Before a requirement exists

- Discuss and clarify only the minimum needed to create the requirement: goal, scope, acceptance criteria and exclusions, participating projects, and the workflow profile choice. Read the workspace and project files read-only; ask structured questions through the active agent protocol (ACP elicitation or Claude built-in questions).
- Defer detailed design interrogation until after the requirement exists (`references/plan-grill.md`). If the user asks to be grilled or to stress-test the plan/design before a requirement exists, confirm only this minimum summary and profile, create the requirement, then run the interrogation inside the active SDD phase. Explore the codebase and artifacts yourself before asking the user.
- Do **not** run `openspec new change`, `openspec-propose`, or any command that creates or modifies files under `openspec/changes/`, `.hek/project/`, or `.hek/state/` before the requirement is created. Do not write `governance.json` or `.openspec.yaml`. Do not call removed MCP tools such as `hek_requirement_create`.
- Do not choose or pin a workflow profile yourself. Explain the trade-offs briefly and ask the user to choose `simple`, `standard`, or `strict` via the native question tool.
- Before calling the creation tool, present a concise summary for confirmation: `change_id`, description, goal, scope and acceptance criteria, participating projects (`member_paths`), and the user-selected workflow profile. Wait for the user to explicitly confirm.
- Then call `hek_requirement_propose` once with:
  - `path`: project root.
  - `change_id`: ASCII slug (lowercase letters, digits, `.`, `_`, `-`; max 64; not `archive`; no `..`; no trailing `.`).
  - `description`: short requirement description (max 2000 chars).
  - `summary`: confirmed discussion summary handed off after creation (max 4000 chars).
  - `profile`: the workflow profile chosen by the user (`simple`, `standard`, or `strict`).
  - `confirm: true` after the user confirmed the summary and profile.
  - optional `goal` (max 1000 chars), `workspace_id`, `member_paths` (absolute paths of other participating projects, max 32).
- The tool validates the structured draft and creates the requirement in one step (single-project change, or a multi-repo coordinator + linked member changes, with `governance.json` and the workflow profile pin). It only works inside an active Desktop-launched session; manual CLI sessions return `desktop.channel-unavailable`.
- There is no Desktop `requirement.draft` request to poll. The result envelope is the creation outcome: on `ok` the requirement exists; on `blocked`/`error`, report the diagnostics to the user and adjust with them before retrying. Never silently change the user's profile or create the files yourself.
- If the user edits or rejects the summary before confirmation, continue clarifying; do not call the tool until they confirm.

## After the requirement is created

Once the requirement exists (with the user-selected workflow profile pinned in `governance.json`), follow the normal engineering Skill and native OpenSpec lifecycle for that change: query the effective profile with `hek_workflow_profile`, then create the OpenSpec artifacts in schema order (`proposal`, `specs`, `design`, `tasks`) as required by the profile. Do not create a second requirement for the same intent and do not write artifacts before creation.

When the user asked to be grilled or the design has unresolved material branches, read `references/plan-grill.md` and apply it inside the active SDD phase (EXPLORE/PROPOSE/DESIGN as the profile allows; `simple` uses it during PROPOSE). Capture the confirmed outcomes only through the normal artifacts (`design.md` `D<n>` decisions and `C<n>` confirmation items, `reflection.v1` `open_question` findings where required); never write a separate grill record file or bypass explicit developer confirmation.
