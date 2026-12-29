# Requirement Draft (Pre-Creation Discussion)

Before a requirement exists, do not create it yourself. Requirement creation is a HEK Desktop user-confirmed operation: HEK Desktop hosts the requirement creation page, starts a Desktop-bound agent session for discussion, and only the user's confirmation writes `openspec/changes/<id>/` and `governance.json`.

## Rules before a requirement exists

- Discuss and clarify the user's intent first. Read the workspace and project files read-only; ask structured questions through the active agent protocol (ACP elicitation or Claude built-in questions).
- Do **not** run `openspec new change`, `openspec-propose`, or any command that creates or modifies files under `openspec/changes/`, `.hek/project/`, or `.hek/state/`. Do not write `governance.json` or `.openspec.yaml`. Do not call removed MCP tools such as `hek_requirement_create`.
- Do not choose or pin a workflow profile. You may suggest `simple`, `standard`, or `strict` in the draft, but the Desktop user selects and pins the actual profile.
- When the intent is clear enough, call `hek_requirement_propose` once with a structured draft:
  - `change_id`: ASCII slug (lowercase letters, digits, `.`, `_`, `-`; max 64; not `archive`; no `..`; no trailing `.`). Generate an ASCII slug even when the user speaks Chinese.
  - `description`: short requirement description (max 2000 chars).
  - `summary`: confirmed discussion summary handed off after creation (max 4000 chars).
  - `goal` (optional, max 1000 chars), suggested `profile` (optional), `workspace_id` (optional), `member_paths` (optional absolute paths of other participating projects, max 32).
- The tool is available only in a Desktop-launched terminal session. Manual CLI sessions get `desktop.channel-unavailable`; fall back to normal conversation and do not pretend a draft was submitted.
- After a successful proposal the request is `pending` until the user acts in Desktop. It is not created. Poll `hek_desktop_request_status` if you need the outcome; observe the user's confirmation, rejection, or cancellation.
- If the user edits or rejects the draft, continue clarifying; submit a new draft only after the previous request is no longer pending.

## After Desktop confirms and creates the requirement

Once the requirement exists (with its selected workflow profile pinned in `governance.json`), follow the normal engineering Skill and native OpenSpec lifecycle for that change: query the effective profile with `hek_workflow_profile`, then create the OpenSpec artifacts in schema order (`proposal`, `specs`, `design`, `tasks`) as required by the profile. Do not write artifacts before the requirement exists.
