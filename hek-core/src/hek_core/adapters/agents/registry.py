"""Supported Agent platforms and their native entry/Skill locations."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentSpec:
    id: str
    label: str
    kind: str  # terminal | desktop | manual
    command: str | None
    root_file: str
    skill_root: str | None
    openspec_tool: str | None
    aliases: tuple[str, ...] = ()


AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec("claude", "Claude Code", "terminal", "claude", "CLAUDE.md", ".claude/skills", "claude"),
    AgentSpec("codex", "Codex", "terminal", "codex", "AGENTS.md", ".agents/skills", "codex"),
    AgentSpec("opencode", "OpenCode", "terminal", "opencode", "AGENTS.md", ".opencode/skills", "opencode"),
    AgentSpec("cursor", "Cursor", "desktop", "cursor", "AGENTS.md", ".cursor/skills", "cursor"),
    AgentSpec("gemini", "Gemini CLI", "terminal", "gemini", "GEMINI.md", ".gemini/skills", "gemini"),
    AgentSpec("workbuddy", "WorkBuddy", "manual", None, "AGENTS.md", None, None, ("work-buddy",)),
    AgentSpec("trae-work", "Trae Work", "manual", None, "AGENTS.md", ".trae/skills", "trae", ("trae", "trae work")),
)


def normalize(value: str) -> str:
    return value.strip().lower().replace("_", "-").replace(" ", "-")


def find_agent(value: str | None) -> AgentSpec | None:
    if not value:
        return None
    wanted = normalize(value)
    for agent in AGENTS:
        names = {agent.id, *(agent.aliases or ())}
        if agent.command:
            names.add(agent.command)
        if wanted in {normalize(name) for name in names}:
            return agent
    return None
