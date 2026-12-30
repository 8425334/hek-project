"""Runtime handlers for HEK-installed agent hooks (Claude Code PreToolUse / Stop).

Claude Code passes a JSON payload on stdin (``tool_name``, ``tool_input``,
``cwd`` ...). Exit code 0 allows the action, exit code 2 blocks it and shows
stderr to the agent, any other non-zero code is a non-blocking hook error.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .governance import evaluate_requirement_governance, is_agent_protected_control_path, is_governed_source

WRITE_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}


def _parse_payload(text: str) -> dict[str, Any]:
    if not text.strip():
        return {}
    payload = json.loads(text)
    if not isinstance(payload, dict):
        raise ValueError("hook payload must be a JSON object")
    return payload


def _project_root(payload: dict[str, Any]) -> Path | None:
    cwd = payload.get("cwd")
    if not isinstance(cwd, str) or not cwd:
        cwd = os.getcwd()
    try:
        start = Path(cwd).resolve()
    except OSError:
        return None
    for candidate in (start, *start.parents):
        hek_dir = candidate / ".hek"
        if hek_dir.is_dir() and ((hek_dir / "VERSION").is_file() or (hek_dir / "project").is_dir()):
            return candidate
    return None


def _block_message(outcome: dict[str, Any]) -> str:
    lines = ["HEK governance blocked this action:"]
    for diag in outcome.get("diagnostics", []):
        if diag.get("level") != "blocked":
            continue
        line = f"- [{diag.get('code', 'governance')}] {diag.get('message', 'governance violation')}"
        remedy = diag.get("remedy")
        if remedy:
            line += f" | remedy: {remedy}"
        lines.append(line)
    lines.append(
        "Read the engineering Skill via HEK MCP (resource hek://skill/engineering or tool hek_skill_read) and query the effective workflow profile via hek_workflow_profile and hek_requirement_overview: before a requirement exists discuss read-only and submit a draft with hek_requirement_propose for Desktop confirmation; after creation follow openspec-explore -> openspec-propose -> design confirmation -> openspec-apply-change. Never directly edit HEK-managed agent configuration files; inspect agent drift read-only with hek_agent_status and wait for Desktop confirmation."
    )
    return "\n".join(lines) + "\n"


def run_claude_pre_tool(stdin_text: str) -> tuple[int, str, str]:
    """PreToolUse handler: block source edits without a complete active change."""
    try:
        payload = _parse_payload(stdin_text)
    except (ValueError, json.JSONDecodeError):
        return 0, "", ""
    tool_name = str(payload.get("tool_name") or "")
    tool_input_value = payload.get("tool_input")
    tool_input = tool_input_value if isinstance(tool_input_value, dict) else {}
    try:
        from . import operation_policy

        policy = operation_policy.evaluate_policy(tool_name, tool_input)
    except Exception as exc:  # noqa: BLE001 - policy boundary fails closed
        return 2, "", f"HEK operation policy is invalid: {exc}\n"
    if policy.get("enabled") and policy.get("decision") == "deny":
        message = (
            f"HEK operation policy denied this tool call ({policy.get('tier')}): "
            f"{policy.get('reason')}\n"
        )
        return 2, "", message
    if tool_name not in WRITE_TOOLS:
        return 0, "", ""
    if not isinstance(tool_input_value, dict):
        return 0, "", ""
    raw_path = tool_input.get("file_path") or tool_input.get("notebook_path")
    if not isinstance(raw_path, str) or not raw_path:
        return 0, "", ""
    root = _project_root(payload)
    if root is None:
        return 0, "", ""
    target = Path(raw_path)
    if not target.is_absolute():
        target = root / target
    try:
        relative = target.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return 0, "", ""
    if is_agent_protected_control_path(relative):
        return 2, "", _block_message(
            {
                "diagnostics": [
                    {
                        "code": "governance.control-path-protected",
                        "level": "blocked",
                        "message": f"agent edits to protected HEK control file are blocked: {relative}",
                        "remedy": "Use HEK CLI/Desktop flows instead of editing HEK-owned files",
                    }
                ]
            }
        )
    try:
        from .federation.session import guard_path

        guard = guard_path(target, session_root=root)
    except Exception as exc:  # noqa: BLE001 - hook boundary, non-blocking error
        return 1, "", f"HEK workspace hook error: {exc}\n"
    if not guard.get("allowed", False):
        diagnostics = list(guard.get("diagnostics") or [])
        if not diagnostics:
            diagnostics = [
                {
                    "code": guard.get("code") or "boundary.outside-workspace",
                    "level": "blocked",
                    "message": guard.get("message") or "write target violates workspace boundary",
                }
            ]
        return 2, "", _block_message({"diagnostics": diagnostics})
    if not is_governed_source(relative):
        return 0, "", ""
    try:
        outcome = evaluate_requirement_governance(
            root,
            commit_paths=[relative],
            allow_archived=False,
        )
    except Exception as exc:  # noqa: BLE001 - hook boundary, non-blocking error
        return 1, "", f"HEK governance hook error: {exc}\n"
    if outcome["status"] == "failed":
        return 2, "", _block_message(outcome)
    return 0, "", ""


def run_claude_stop(stdin_text: str) -> tuple[int, str, str]:
    """Stop handler: block turn end when source changes lack governance coverage."""
    try:
        payload = _parse_payload(stdin_text)
    except (ValueError, json.JSONDecodeError):
        return 0, "", ""
    root = _project_root(payload)
    if root is None:
        return 0, "", ""
    try:
        outcome = evaluate_requirement_governance(root)
    except Exception as exc:  # noqa: BLE001 - hook boundary, non-blocking error
        return 1, "", f"HEK governance hook error: {exc}\n"
    if outcome["status"] == "failed":
        return 2, "", _block_message(outcome)
    return 0, "", ""


def dispatch_claude_hook(event: str, stdin_text: str) -> tuple[int, str, str]:
    if event == "claude-pre-tool":
        return run_claude_pre_tool(stdin_text)
    if event == "claude-stop":
        return run_claude_stop(stdin_text)
    return 1, "", f"unknown hook event: {event}\n"


__all__ = [
    "WRITE_TOOLS",
    "dispatch_claude_hook",
    "run_claude_pre_tool",
    "run_claude_stop",
]
