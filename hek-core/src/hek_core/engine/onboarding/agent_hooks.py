"""Claude Code governance hooks installed in ``.claude/settings.json``.

HEK's engineering Skill is prompt-level guidance; an agent that skips it can
still write source files. These hooks add a deterministic gate in front of the
agent runtime:

* ``PreToolUse`` (``Write``/``Edit``/``MultiEdit``/``NotebookEdit``) denies
  edits to governed source paths unless a complete active OpenSpec change and
  its current design approval cover them; a missing or invalid
  ``approval.yaml`` fails closed, and direct agent edits to HEK approval/control
  files are always blocked.
* ``Stop`` re-checks the working tree so source changes made outside those
  tools (Bash, sub-agents) are reported before the turn ends.

The hook commands are ``hek hook claude-pre-tool`` and ``hek hook claude-stop``;
the runtime logic lives in :mod:`hek_core.engine.hooks`. The settings file is
merged rather than overwritten so user-owned settings (permissions, other
hooks, ...) are preserved.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...adapters.agents.registry import find_agent

_claude_spec = find_agent("claude")
CLAUDE_SETTINGS_REL = (
    _claude_spec.hooks_path
    if _claude_spec is not None and _claude_spec.hooks_path
    else ".claude/settings.json"
)
CLAUDE_PRE_TOOL_COMMAND = "hek hook claude-pre-tool"
CLAUDE_STOP_COMMAND = "hek hook claude-stop"
CLAUDE_HOOK_PREFIX = "hek hook claude"
PRE_TOOL_MATCHER = "Write|Edit|MultiEdit|NotebookEdit"


def _hook_specs() -> dict[str, list[dict[str, Any]]]:
    return {
        "PreToolUse": [
            {
                "matcher": PRE_TOOL_MATCHER,
                "hooks": [{"type": "command", "command": CLAUDE_PRE_TOOL_COMMAND}],
            }
        ],
        "Stop": [
            {
                "hooks": [{"type": "command", "command": CLAUDE_STOP_COMMAND}],
            }
        ],
    }


def _is_hek_hook(entry: Any) -> bool:
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("command"), str)
        and entry["command"].strip().startswith(CLAUDE_HOOK_PREFIX)
    )


def _merge_existing(existing: dict[str, Any]) -> dict[str, Any]:
    merged = dict(existing)
    raw_hooks = existing.get("hooks")
    if raw_hooks is None:
        hooks: dict[str, Any] = {}
    elif isinstance(raw_hooks, dict):
        hooks = dict(raw_hooks)
    else:
        raise ValueError("settings 'hooks' must be a JSON object")
    specs = _hook_specs()
    for event, our_groups in specs.items():
        current = hooks.get(event)
        if current is None:
            current_list: list[Any] = []
        elif isinstance(current, list):
            current_list = list(current)
        else:
            raise ValueError(f"settings 'hooks.{event}' must be a JSON array")
        cleaned: list[Any] = []
        for group in current_list:
            if isinstance(group, dict) and isinstance(group.get("hooks"), list):
                kept = [item for item in group["hooks"] if not _is_hek_hook(item)]
                if len(kept) != len(group["hooks"]):
                    if kept:
                        updated = dict(group)
                        updated["hooks"] = kept
                        cleaned.append(updated)
                    continue
            cleaned.append(group)
        cleaned.extend(our_groups)
        hooks[event] = cleaned
    merged["hooks"] = hooks
    return merged


def desired_claude_hook_settings(root: Path | str, agent: str | None) -> dict[str, Any]:
    """Compute the merged ``.claude/settings.json`` content for the Claude agent."""
    root = Path(root)
    path = root / CLAUDE_SETTINGS_REL
    if agent != "claude":
        return {"applicable": False, "path": CLAUDE_SETTINGS_REL, "needs_update": False, "content": None, "error": None}
    existing_text: str | None = None
    existing: dict[str, Any] = {}
    if path.is_file():
        try:
            existing_text = path.read_text(encoding="utf-8")
            parsed = json.loads(existing_text) if existing_text.strip() else {}
        except (OSError, json.JSONDecodeError) as exc:
            return {
                "applicable": True,
                "path": CLAUDE_SETTINGS_REL,
                "needs_update": False,
                "content": None,
                "error": f"{CLAUDE_SETTINGS_REL} is not valid JSON: {exc}",
            }
        if not isinstance(parsed, dict):
            return {
                "applicable": True,
                "path": CLAUDE_SETTINGS_REL,
                "needs_update": False,
                "content": None,
                "error": f"{CLAUDE_SETTINGS_REL} must be a JSON object",
            }
        existing = parsed
    try:
        merged = _merge_existing(existing)
    except ValueError as exc:
        return {
            "applicable": True,
            "path": CLAUDE_SETTINGS_REL,
            "needs_update": False,
            "content": None,
            "error": f"{CLAUDE_SETTINGS_REL}: {exc}",
        }
    content = json.dumps(merged, ensure_ascii=False, indent=2) + "\n"
    return {
        "applicable": True,
        "path": CLAUDE_SETTINGS_REL,
        "needs_update": content != existing_text,
        "content": content,
        "error": None,
    }


def inspect_claude_hooks(root: Path | str, agent: str | None) -> dict[str, Any]:
    """Check whether both governance hook commands are registered."""
    root = Path(root)
    path = root / CLAUDE_SETTINGS_REL
    base: dict[str, Any] = {
        "applicable": agent == "claude",
        "agent": agent,
        "path": CLAUDE_SETTINGS_REL,
        "present": path.is_file(),
        "valid": True,
        "current": True,
        "missing": [],
        "error": None,
    }
    if agent != "claude":
        return base
    if not path.is_file():
        base.update({"current": False, "missing": ["PreToolUse: " + CLAUDE_PRE_TOOL_COMMAND, "Stop: " + CLAUDE_STOP_COMMAND]})
        return base
    try:
        text = path.read_text(encoding="utf-8")
        parsed = json.loads(text) if text.strip() else {}
    except (OSError, json.JSONDecodeError) as exc:
        base.update({"valid": False, "current": False, "error": str(exc)})
        return base
    if not isinstance(parsed, dict):
        base.update({"valid": False, "current": False, "error": "settings must be a JSON object"})
        return base
    hooks = parsed.get("hooks")
    hooks_dict = hooks if isinstance(hooks, dict) else {}
    missing: list[str] = []
    for event, command in (("PreToolUse", CLAUDE_PRE_TOOL_COMMAND), ("Stop", CLAUDE_STOP_COMMAND)):
        groups = hooks_dict.get(event)
        found = False
        if isinstance(groups, list):
            for group in groups:
                if not isinstance(group, dict) or not isinstance(group.get("hooks"), list):
                    continue
                if any(isinstance(item, dict) and isinstance(item.get("command"), str) and item["command"].strip() == command for item in group["hooks"]):
                    found = True
                    break
        if not found:
            missing.append(f"{event}: {command}")
    base.update({"current": not missing, "missing": missing})
    return base


__all__ = [
    "CLAUDE_HOOK_PREFIX",
    "CLAUDE_PRE_TOOL_COMMAND",
    "CLAUDE_SETTINGS_REL",
    "CLAUDE_STOP_COMMAND",
    "PRE_TOOL_MATCHER",
    "desired_claude_hook_settings",
    "inspect_claude_hooks",
]
