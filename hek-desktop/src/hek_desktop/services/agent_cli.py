"""Agent CLI invocation helpers shared by guided agent flows."""

from __future__ import annotations

AGENT_LABELS: dict[str, str] = {
    "claude": "Claude Code",
    "codex": "Codex",
    "opencode": "OpenCode",
    "cursor": "Cursor",
    "gemini": "Gemini CLI",
}

AGENT_SPECS: dict[str, tuple[str, str]] = {
    "claude": ("claude", "terminal"),
    "codex": ("codex", "terminal"),
    "opencode": ("opencode", "terminal"),
    "cursor": ("cursor", "desktop"),
    "gemini": ("gemini", "terminal"),
}


def agent_argv(agent_id: str, prompt: str, project_path: str) -> list[str] | None:
    """Return argv for launching the selected agent with a prompt, or None."""
    spec = AGENT_SPECS.get(agent_id)
    if spec is None:
        return None
    command, kind = spec
    if kind == "desktop":
        args = [prompt or project_path]
    elif agent_id == "opencode":
        args = ["run", prompt]
    else:
        args = [prompt]
    return [command, *args]


def agent_label(agent_id: str) -> str:
    return AGENT_LABELS.get(agent_id, agent_id or "Agent")
