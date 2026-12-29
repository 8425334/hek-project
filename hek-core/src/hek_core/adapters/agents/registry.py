"""Supported Agent platforms and their normalized capabilities.

The registry is the single data source for agent paths, asset adapters and
launch recipes.  Only the five stable platforms are managed by the agent
normalization pipeline; legacy entries remain resolvable for compatibility.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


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
    managed: bool = False
    root_entry_template: str | None = None
    command_root: str | None = None
    mcp_mode: str | None = None  # json-mcpServers | json-mcp | toml-block
    mcp_path: str | None = None
    hooks_mode: str = "unsupported"  # native | unsupported
    hooks_path: str | None = None
    launch_mode: str = "prompt"  # prompt | opencode-run | desktop (legacy launch recipes)
    probe_command: str | None = None
    runtime: str = "unsupported"  # claude-sdk | acp | unsupported
    runtime_argv: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "label": self.label,
            "kind": self.kind,
            "command": self.command,
            "root_file": self.root_file,
            "skill_root": self.skill_root,
            "openspec_tool": self.openspec_tool,
            "managed": self.managed,
            "capabilities": capabilities_for(self),
            "launch": {
                "mode": self.launch_mode,
                "command": self.command,
            },
            "runtime": {
                "driver": self.runtime,
                "argv": list(self.runtime_argv) or (
                    [self.command] if self.command else []
                ),
            },
            "probe_command": self.probe_command or self.command,
        }


AGENTS: tuple[AgentSpec, ...] = (
    AgentSpec(
        "claude",
        "Claude Code",
        "terminal",
        "claude",
        "CLAUDE.md",
        ".claude/skills",
        "claude",
        managed=True,
        root_entry_template="root/claude.md.tmpl",
        command_root=".claude/commands/opsx",
        mcp_mode="json-mcpServers",
        mcp_path=".mcp.json",
        hooks_mode="native",
        hooks_path=".claude/settings.json",
        launch_mode="prompt",
        runtime="claude-sdk",
    ),
    AgentSpec(
        "codex",
        "Codex",
        "terminal",
        "codex",
        "AGENTS.md",
        ".agents/skills",
        "codex",
        managed=True,
        root_entry_template="root/agents.md.tmpl",
        mcp_mode="toml-block",
        mcp_path=".codex/config.toml",
        launch_mode="prompt",
        runtime="unsupported",
    ),
    AgentSpec(
        "opencode",
        "OpenCode",
        "terminal",
        "opencode",
        "AGENTS.md",
        ".opencode/skills",
        "opencode",
        managed=True,
        root_entry_template="root/agents.md.tmpl",
        mcp_mode="json-mcp",
        mcp_path="opencode.json",
        launch_mode="opencode-run",
        runtime="acp",
        runtime_argv=("opencode", "acp"),
    ),
    AgentSpec(
        "cursor",
        "Cursor",
        "desktop",
        "cursor",
        "AGENTS.md",
        ".cursor/skills",
        "cursor",
        managed=True,
        root_entry_template="root/agents.md.tmpl",
        mcp_mode="json-mcpServers",
        mcp_path=".cursor/mcp.json",
        launch_mode="desktop",
    ),
    AgentSpec(
        "gemini",
        "Gemini CLI",
        "terminal",
        "gemini",
        "GEMINI.md",
        ".gemini/skills",
        "gemini",
        managed=True,
        root_entry_template="root/gemini.md.tmpl",
        mcp_mode="json-mcpServers",
        mcp_path=".gemini/settings.json",
        launch_mode="prompt",
        runtime="acp",
        runtime_argv=("gemini", "--experimental-acp"),
    ),
    AgentSpec("workbuddy", "WorkBuddy", "manual", None, "AGENTS.md", None, None, ("work-buddy",)),
    AgentSpec(
        "trae-work",
        "Trae Work",
        "manual",
        None,
        "AGENTS.md",
        ".trae/skills",
        "trae",
        ("trae", "trae work"),
    ),
)

MANAGED_AGENT_IDS: tuple[str, ...] = tuple(spec.id for spec in AGENTS if spec.managed)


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


def managed_agents() -> tuple[AgentSpec, ...]:
    return tuple(spec for spec in AGENTS if spec.managed)


def capabilities_for(spec: AgentSpec) -> dict[str, Any]:
    """Normalized capability matrix for the desktop/API consumers."""
    hooks: dict[str, Any] = {"mode": spec.hooks_mode}
    if spec.hooks_mode == "native" and spec.hooks_path:
        hooks["path"] = spec.hooks_path
    mcp: dict[str, Any] = {"mode": spec.mcp_mode or "unsupported"}
    if spec.mcp_path:
        mcp["path"] = spec.mcp_path
    return {
        "root_entry": {
            "managed": bool(spec.root_entry_template),
            "path": spec.root_file,
            "template": spec.root_entry_template,
        },
        "platform_skills": {
            "skill_root": spec.skill_root,
            "command_root": spec.command_root,
        },
        "openspec_schema": True,
        "mcp": mcp,
        "hooks": hooks,
        "launch": {"mode": spec.launch_mode, "command": spec.command},
        "runtime": {
            "driver": spec.runtime,
            "argv": list(spec.runtime_argv) or (
                [spec.command] if spec.command else []
            ),
        },
        "probe": {"command": spec.probe_command or spec.command},
    }


def launch_argv(agent: str | AgentSpec, prompt: str, project_path: str) -> list[str] | None:
    """Return argv for launching a managed agent with a prompt, or None."""
    spec = agent if isinstance(agent, AgentSpec) else find_agent(agent)
    if spec is None or not spec.managed or not spec.command:
        return None
    if spec.launch_mode == "desktop":
        return [spec.command, prompt or project_path]
    if spec.launch_mode == "opencode-run":
        return [spec.command, "run", prompt]
    return [spec.command, prompt]
