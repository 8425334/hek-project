"""Tool-call visibility rules for Desktop operation logs.

HEK's own MCP governance tools (for example ``mcp__hek__hek_skill_read``) are
internal plumbing and must not clutter the session workspace.  Raw tool-result
identifiers such as ``call_00e8814f...`` are also not tool calls.
"""

from __future__ import annotations

import re

_HEK_TOOL_PREFIXES = ("mcp__hek__", "mcp_hek_", "hek__", "hek_")
_TOOL_RESULT_RE = re.compile(r"^(?:call|toolu)_[A-Za-z0-9_-]+$", re.IGNORECASE)


def normalize_tool_label(name: object) -> str:
    return str(name or "").strip()


def is_tool_result_id(name: object) -> bool:
    text = normalize_tool_label(name)
    return bool(text and _TOOL_RESULT_RE.match(text))


def is_hek_tool_call(name: object) -> bool:
    text = normalize_tool_label(name).lower()
    if not text:
        return False
    if text.startswith(_HEK_TOOL_PREFIXES):
        return True
    if text.startswith("mcp__"):
        parts = text.split("__")
        if len(parts) >= 3:
            server = parts[1]
            tool = "__".join(parts[2:])
            if server == "hek" or tool.startswith("hek_"):
                return True
    return False


def should_hide_tool_call(name: object) -> bool:
    """Return True when a tool label should stay out of visible operation logs."""
    return is_tool_result_id(name) or is_hek_tool_call(name)


def visible_tool_labels(labels: list[object]) -> list[str]:
    result: list[str] = []
    for label in labels:
        text = normalize_tool_label(label)
        if text and not should_hide_tool_call(text):
            result.append(text)
    return result


__all__ = [
    "is_hek_tool_call",
    "is_tool_result_id",
    "normalize_tool_label",
    "should_hide_tool_call",
    "visible_tool_labels",
]
