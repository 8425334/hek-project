"""HEK MCP server: newline-delimited JSON-RPC 2.0 over stdio.

Implements the Model Context Protocol subset needed by coding agents:
``initialize``, ``ping``, ``tools/list``, ``tools/call``, ``resources/list``,
``resources/read`` and ``notifications/*``.
"""

from __future__ import annotations

import json
import sys
from typing import Any, TextIO

from .. import KIT_VERSION
from .protocol import (
    INTERNAL_ERROR,
    INVALID_PARAMS,
    INVALID_REQUEST,
    JSONRPC,
    METHOD_NOT_FOUND,
    PARSE_ERROR,
    SERVER_NAME,
    encode_message,
    error_response,
    negotiate_protocol_version,
    result_response,
)
from .resources import ResourceNotFound, list_resources, read_resource
from .tools import UnknownTool, call_tool, list_tools

INSTRUCTIONS = (
    "HEK v2 governance tools are bound to the api-envelope.v1 response shape "
    "(status/data/errors/error_code/exit_code). Use hek_project_inspect and "
    "hek_onboarding_check to read project state, drive installation progress through "
    "hek_onboarding_state_begin/state_set (finish at `ready` only after hek_project_check passes), "
    "read the Core-hosted engineering Skill via hek_skill_read or resource hek://skill/engineering (never read project-local .hek/kit/** files; those manifest entries are logical Core-hosted assets, not project files), "
    "preview plans before applying them, and use hek_lifecycle_* / hek_workspace_board for "
    "requirement lifecycle state. Query the pinned workflow profile and reflection requirements "
    "with hek_workflow_profile before deciding the next OpenSpec action (never choose or edit the "
    "profile yourself; profile selection/upgrades are Desktop-GUI only). Agent configuration drift "
    "is discovered automatically by this MCP server and reported to HEK Desktop for confirmation: "
    "never directly edit HEK-managed agent configuration files (.mcp.json, .cursor/mcp.json, "
    ".gemini/settings.json, opencode.json, .codex/config.toml, .claude/settings.json, managed "
    "root entry content, managed OpenSpec Skill/schema files); inspect status with hek_agent_status "
    "and wait for the user to confirm normalization in Desktop. Before a requirement exists, "
    "never create the requirement or run openspec new change yourself: discuss and clarify intent, then "
    "in a Desktop-launched terminal session call hek_requirement_propose to submit a structured "
    "requirement draft for user confirmation in the Desktop creation page (manual CLI sessions return "
    "desktop.channel-unavailable). In a Desktop-launched terminal session use hek_ask_user for "
    "structured confirm/single/multi user choices when the Desktop channel is available, and end "
    "every turn by calling hek_agent_reply with the complete final answer you show the user so the "
    "Desktop conversation list and completion state stay in sync; manual CLI sessions must fall "
    "back instead of waiting. HEK initialization/apply, requirement creation, agent normalization "
    "apply and approvals remain Desktop GUI only."
)


def _maybe_orchestrate(kind: str, tool_name: str | None = None, arguments: dict[str, Any] | None = None) -> None:
    try:
        from ..engine.agent_management import orchestrator

        orchestrator.maybe_after_event(kind, tool_name, arguments)
    except Exception:  # noqa: BLE001 - orchestration must never break MCP responses
        pass


def _require_params(params: object) -> dict[str, Any]:
    if params is None:
        return {}
    if not isinstance(params, dict):
        from ..api.server import RpcError

        raise RpcError(INVALID_PARAMS, "params must be an object")
    return params


def handle_mcp_message(message: Any) -> dict[str, Any] | None:
    """Handle one JSON-RPC message; returns None for notifications."""
    from ..api.server import RpcError

    if not isinstance(message, dict):
        return error_response(None, INVALID_REQUEST, "Invalid Request")
    jsonrpc_id = message.get("id")
    is_notification = "id" not in message
    if message.get("jsonrpc") != JSONRPC or not isinstance(message.get("method"), str):
        response = error_response(jsonrpc_id, INVALID_REQUEST, "Invalid Request")
        return None if is_notification else response
    method = str(message["method"])
    if method.startswith("notifications/"):
        # notifications/initialized, notifications/cancelled, ... have no reply.
        return None
    try:
        params = _require_params(message.get("params"))
        if method == "initialize":
            client_version = params.get("protocolVersion")
            result: dict[str, Any] = {
                "protocolVersion": negotiate_protocol_version(client_version),
                "capabilities": {
                    "tools": {"listChanged": False},
                    "resources": {"subscribe": False, "listChanged": False},
                },
                "serverInfo": {"name": SERVER_NAME, "version": KIT_VERSION},
                "instructions": INSTRUCTIONS,
            }
            _maybe_orchestrate("initialize")
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            result = {"tools": list_tools()}
        elif method == "tools/call":
            name = params.get("name")
            if not isinstance(name, str) or not name:
                raise RpcError(INVALID_PARAMS, "tools/call requires a tool name")
            arguments = params.get("arguments")
            if arguments is None:
                arguments = {}
            if not isinstance(arguments, dict):
                raise RpcError(INVALID_PARAMS, "arguments must be an object")
            try:
                envelope = call_tool(name, arguments)
            except UnknownTool:
                raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}") from None
            _maybe_orchestrate("tools/call", name, arguments)
            status = str(envelope.get("status") or "")
            is_error = status in (
                "error",
                "blocked",
                "conflict",
                "timeout",
                "plan-changed",
                "partially-applied",
            )
            result = {
                "content": [
                    {
                        "type": "text",
                        "text": json.dumps(envelope, ensure_ascii=False, indent=2),
                    }
                ],
                "structuredContent": envelope,
                "isError": is_error,
            }
        elif method == "resources/list":
            result = {"resources": list_resources()}
        elif method == "resources/templates/list":
            result = {"resourceTemplates": []}
        elif method == "resources/read":
            uri = params.get("uri")
            if not isinstance(uri, str) or not uri:
                raise RpcError(INVALID_PARAMS, "resources/read requires a uri")
            try:
                result = read_resource(uri)
            except ResourceNotFound as exc:
                raise RpcError(INVALID_PARAMS, str(exc)) from None
        elif method == "logging/setLevel":
            result = {}
        else:
            response = error_response(
                jsonrpc_id, METHOD_NOT_FOUND, f"Method not found: {method}"
            )
            return None if is_notification else response
    except RpcError as exc:
        response = error_response(jsonrpc_id, exc.code, exc.message, exc.data)
        return None if is_notification else response
    except Exception as exc:  # noqa: BLE001 - protocol boundary must not crash
        response = error_response(
            jsonrpc_id, INTERNAL_ERROR, f"Internal error: {exc}"
        )
        return None if is_notification else response
    response = result_response(jsonrpc_id, result)
    return None if is_notification else response


def serve_stdio(
    in_stream: TextIO | None = None,
    out_stream: TextIO | None = None,
) -> int:
    """Serve MCP over newline-delimited JSON until EOF."""
    reader = in_stream or sys.stdin
    writer = out_stream or sys.stdout
    for raw_line in reader:
        line = raw_line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            writer.write(
                encode_message(
                    error_response(None, PARSE_ERROR, f"Parse error: {exc.msg}")
                )
            )
            writer.flush()
            continue
        response = handle_mcp_message(message)
        if response is not None:
            writer.write(encode_message(response))
            writer.flush()
    return 0


__all__ = [
    "INSTRUCTIONS",
    "handle_mcp_message",
    "serve_stdio",
]
