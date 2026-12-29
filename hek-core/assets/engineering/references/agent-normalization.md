# HEK Agent Management Normalization

HEK manages configuration for the five stable agent platforms: `claude`, `codex`, `opencode`, `cursor`, and `gemini`.

## Boundaries

- Never directly edit HEK-managed agent configuration files: `.mcp.json`, `.cursor/mcp.json`, `.gemini/settings.json`, `opencode.json`, `.codex/config.toml`, `.claude/settings.json`, managed root entry content, managed OpenSpec Skills and bundled OpenSpec schemas.
- Agent configuration drift is discovered automatically by the HEK MCP server. The MCP server only queues a project-level `agent.normalize` request in the global HEK Desktop request queue; it never writes project files.
- Normalization apply is Desktop-GUI only: the user reviews the grouped drift findings in HEK Desktop and confirms the transactional Plan → Confirm → Apply → Receipt flow with backup and rollback. Agents have no MCP tool to plan or apply normalization writes.
- Inspect current drift read-only with the MCP tool `hek_agent_status` (`path`, optional `agents` filter). The response includes per-agent findings, drift fingerprint, capability summary and pending normalization request summaries.
- A changed drift fingerprint supersedes a pending request; an ignored/rejected/cancelled/failed/approved request with the same fingerprint is not regenerated until the drift fingerprint or the HEK version context (Core, Desktop or installed project version) changes.
- `workbuddy` and `trae-work` are not managed platforms; requests for them report `agent.unsupported` and produce no actions.

## Capabilities

| Agent | Root entry | Skills | Commands | MCP config | Governance hooks |
|---|---|---|---|---|---|
| `claude` | `CLAUDE.md` | `.claude/skills` | `.claude/commands/opsx` | `.mcp.json` | native `.claude/settings.json` |
| `codex` | `AGENTS.md` | `.agents/skills` | - | `.codex/config.toml` | unsupported |
| `opencode` | `AGENTS.md` | `.opencode/skills` | - | `opencode.json` | unsupported |
| `cursor` | `AGENTS.md` | `.cursor/skills` | - | `.cursor/mcp.json` | unsupported |
| `gemini` | `GEMINI.md` | `.gemini/skills` | - | `.gemini/settings.json` | unsupported |

Unsupported hook capability means no fabricated hook configuration is created; HEK governance still applies through MCP tools and instructions. Shared `AGENTS.md` is generated once, unmarked user root entries are preserved, and invalid configuration files are reported as manual findings without destructive writes.
