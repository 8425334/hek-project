"""Minimal MCP (Model Context Protocol) over stdio constants and framing.

HEK's Core has zero third-party runtime dependencies, so the MCP subset used
by ``hek mcp`` is implemented directly on top of JSON-RPC 2.0 with
newline-delimited JSON messages (one JSON object per line on stdin/stdout).
"""

from __future__ import annotations

import json
from typing import Any

JSONRPC = "2.0"
SERVER_NAME = "hek"

# Newest first. The server echoes the client's version when supported and
# otherwise answers with the latest version it implements.
LATEST_PROTOCOL_VERSION = "2025-06-18"
SUPPORTED_PROTOCOL_VERSIONS = (
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603


def negotiate_protocol_version(client_version: object) -> str:
    """Pick the protocol version to answer with."""
    if isinstance(client_version, str) and client_version in SUPPORTED_PROTOCOL_VERSIONS:
        return client_version
    return LATEST_PROTOCOL_VERSION


def encode_message(payload: dict[str, Any]) -> str:
    """Serialize one newline-delimited JSON-RPC message."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"


def error_response(
    request_id: Any,
    code: int,
    message: str,
    data: Any = None,
) -> dict[str, Any]:
    error: dict[str, Any] = {"code": int(code), "message": str(message)}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": JSONRPC, "id": request_id, "error": error}


def result_response(request_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": JSONRPC, "id": request_id, "result": result}


__all__ = [
    "JSONRPC",
    "SERVER_NAME",
    "LATEST_PROTOCOL_VERSION",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "PARSE_ERROR",
    "INVALID_REQUEST",
    "METHOD_NOT_FOUND",
    "INVALID_PARAMS",
    "INTERNAL_ERROR",
    "negotiate_protocol_version",
    "encode_message",
    "error_response",
    "result_response",
]
