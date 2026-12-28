"""Per-agent MCP server configuration installed by HEK.

HEK's agent-facing protocol is MCP (``hek mcp`` over stdio). Onboarding,
upgrade, reinstall and repair install/refresh the HEK MCP server entry in the
selected agent's project configuration while preserving unrelated user
settings:

* claude  -> ``.mcp.json`` (``mcpServers.hek``)
* cursor  -> ``.cursor/mcp.json`` (``mcpServers.hek``)
* gemini  -> ``.gemini/settings.json`` (``mcpServers.hek``)
* opencode -> ``opencode.json`` (``mcp.hek`` local command)
* codex   -> ``.codex/config.toml`` (managed ``[mcp_servers.hek]`` block)
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...adapters.agents.registry import find_agent, managed_agents

MCP_SERVER_NAME = "hek"
MCP_COMMAND = "hek"
MCP_ARGS = ("mcp",)
MCP_SERVER_SPEC = {"command": MCP_COMMAND, "args": list(MCP_ARGS)}


def _mcp_path(agent_id: str) -> str:
    spec = find_agent(agent_id)
    return str(spec.mcp_path) if spec is not None and spec.mcp_path else ""


CLAUDE_MCP_REL = _mcp_path("claude")
CURSOR_MCP_REL = _mcp_path("cursor")
GEMINI_MCP_REL = _mcp_path("gemini")
OPENCODE_MCP_REL = _mcp_path("opencode")
CODEX_MCP_REL = _mcp_path("codex")

_MCP_JSON_REL = {
    spec.id: str(spec.mcp_path)
    for spec in managed_agents()
    if spec.mcp_mode == "json-mcpServers" and spec.mcp_path
}
_MCP_TOML_REL = {
    spec.id: str(spec.mcp_path)
    for spec in managed_agents()
    if spec.mcp_mode == "toml-block" and spec.mcp_path
}
_MCP_OPENCODE_REL = {
    spec.id: str(spec.mcp_path)
    for spec in managed_agents()
    if spec.mcp_mode == "json-mcp" and spec.mcp_path
}

_CODEX_BEGIN = "# >>> hek mcp >>>"
_CODEX_END = "# <<< hek mcp <<<"
_CODEX_BLOCK = (
    f"{_CODEX_BEGIN}\n"
    "[mcp_servers.hek]\n"
    f'command = "{MCP_COMMAND}"\n'
    'args = ["mcp"]\n'
    f"{_CODEX_END}\n"
)


def agent_mcp_path(agent: str | None) -> str | None:
    agent_id = str(agent or "")
    spec = find_agent(agent_id)
    if spec is not None and spec.managed:
        return spec.mcp_path
    if agent_id in _MCP_JSON_REL:
        return _MCP_JSON_REL[agent_id]
    if agent_id in _MCP_OPENCODE_REL:
        return _MCP_OPENCODE_REL[agent_id]
    if agent_id in _MCP_TOML_REL:
        return _MCP_TOML_REL[agent_id]
    return None


def _desired_json_entry(agent: str) -> dict[str, Any]:
    if agent == "opencode":
        return {
            "type": "local",
            "command": [MCP_COMMAND, *MCP_ARGS],
            "enabled": True,
        }
    entry: dict[str, Any] = {"type": "stdio", **MCP_SERVER_SPEC}
    return entry


def _entry_current(agent: str, existing: Any) -> bool:
    if not isinstance(existing, dict):
        return False
    desired = _desired_json_entry(agent)
    for key, value in desired.items():
        if existing.get(key) != value:
            return False
    return True


def _merge_json_config(agent: str, existing: dict[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    merged = dict(existing)
    desired = _desired_json_entry(agent)
    if agent == "opencode":
        container = merged.get("mcp")
        if container is None:
            container_map: dict[str, Any] = {}
        elif isinstance(container, dict):
            container_map = dict(container)
        else:
            return None, "settings 'mcp' must be a JSON object"
        previous = container_map.get(MCP_SERVER_NAME)
        entry = {**(previous if isinstance(previous, dict) else {}), **desired}
        container_map[MCP_SERVER_NAME] = entry
        merged["mcp"] = container_map
        return merged, None
    container = merged.get("mcpServers")
    if container is None:
        container_map = {}
    elif isinstance(container, dict):
        container_map = dict(container)
    else:
        return None, "settings 'mcpServers' must be a JSON object"
    previous = container_map.get(MCP_SERVER_NAME)
    entry = {**(previous if isinstance(previous, dict) else {}), **desired}
    container_map[MCP_SERVER_NAME] = entry
    merged["mcpServers"] = container_map
    return merged, None


def _merge_codex_toml(existing_text: str) -> tuple[str | None, str | None]:
    lines = existing_text.splitlines()
    begin_index = None
    end_index = None
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped == _CODEX_BEGIN:
            if begin_index is not None:
                return None, "duplicate HEK MCP marker block"
            begin_index = index
        elif stripped == _CODEX_END:
            if end_index is not None or begin_index is None:
                return None, "malformed HEK MCP marker block"
            end_index = index
    if begin_index is not None or end_index is not None:
        if begin_index is None or end_index is None or end_index < begin_index:
            return None, "malformed HEK MCP marker block"
        updated = "\n".join(lines[:begin_index] + _CODEX_BLOCK.rstrip("\n").splitlines() + lines[end_index + 1 :])
        return updated.rstrip("\n") + "\n", None
    base = existing_text.rstrip("\n")
    if base:
        return base + "\n\n" + _CODEX_BLOCK, None
    return _CODEX_BLOCK, None


def desired_agent_mcp_settings(root: Path | str, agent: str | None) -> dict[str, Any]:
    """Compute the merged MCP configuration content for the selected agent."""
    root = Path(root)
    agent_id = str(agent or "")
    relative = agent_mcp_path(agent_id)
    base: dict[str, Any] = {
        "applicable": relative is not None,
        "agent": agent_id,
        "path": relative or "",
        "needs_update": False,
        "content": None,
        "error": None,
        "server": {"name": MCP_SERVER_NAME, **MCP_SERVER_SPEC},
    }
    if relative is None:
        return base
    path = root / relative
    existing_text: str | None = None
    if path.is_file():
        try:
            existing_text = path.read_text(encoding="utf-8")
        except OSError as exc:
            base["error"] = f"cannot read {relative}: {exc}"
            return base
    if agent_id in _MCP_TOML_REL:
        updated, error = _merge_codex_toml(existing_text or "")
        if error or updated is None:
            base["error"] = f"{relative}: {error or 'invalid configuration'}"
            return base
        content = updated
    else:
        existing: dict[str, Any] = {}
        if existing_text is not None and existing_text.strip():
            try:
                parsed = json.loads(existing_text)
            except json.JSONDecodeError as exc:
                base["error"] = f"{relative} is not valid JSON: {exc}"
                return base
            if not isinstance(parsed, dict):
                base["error"] = f"{relative} must be a JSON object"
                return base
            existing = parsed
        merged, error = _merge_json_config(agent_id, existing)
        if error or merged is None:
            base["error"] = f"{relative}: {error or 'invalid configuration'}"
            return base
        content = json.dumps(merged, ensure_ascii=False, indent=2) + "\n"
    base["needs_update"] = content != existing_text
    base["content"] = content
    return base


def inspect_agent_mcp(root: Path | str, agent: str | None) -> dict[str, Any]:
    """Check whether the HEK MCP server entry is registered for the agent."""
    root = Path(root)
    agent_id = str(agent or "")
    relative = agent_mcp_path(agent_id)
    base: dict[str, Any] = {
        "applicable": relative is not None,
        "agent": agent_id,
        "path": relative or "",
        "present": False,
        "valid": True,
        "current": False,
        "error": None,
        "missing": [],
    }
    if relative is None:
        return base
    path = root / relative
    base["present"] = path.is_file()
    if not base["present"]:
        base["missing"] = [f"mcpServers.{MCP_SERVER_NAME}: hek mcp"]
        return base
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        base.update({"valid": False, "error": str(exc)})
        return base
    if agent_id in _MCP_TOML_REL:
        current = _CODEX_BEGIN in text and _CODEX_END in text and "[mcp_servers.hek]" in text
        base["current"] = current
        if not current:
            base["missing"] = [f"mcp_servers.{MCP_SERVER_NAME}: hek mcp"]
        return base
    if not text.strip():
        parsed: Any = {}
    else:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as exc:
            base.update({"valid": False, "error": str(exc)})
            return base
    if not isinstance(parsed, dict):
        base.update({"valid": False, "error": "settings must be a JSON object"})
        return base
    container = parsed.get("mcp" if agent_id == "opencode" else "mcpServers")
    entry = container.get(MCP_SERVER_NAME) if isinstance(container, dict) else None
    base["current"] = _entry_current(agent_id, entry)
    if not base["current"]:
        base["missing"] = [f"mcpServers.{MCP_SERVER_NAME}: hek mcp"]
    return base


__all__ = [
    "MCP_SERVER_NAME",
    "MCP_COMMAND",
    "MCP_ARGS",
    "MCP_SERVER_SPEC",
    "CLAUDE_MCP_REL",
    "CURSOR_MCP_REL",
    "GEMINI_MCP_REL",
    "OPENCODE_MCP_REL",
    "CODEX_MCP_REL",
    "agent_mcp_path",
    "desired_agent_mcp_settings",
    "inspect_agent_mcp",
]
