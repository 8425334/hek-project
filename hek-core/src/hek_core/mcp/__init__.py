"""HEK MCP (Model Context Protocol) stdio server for coding agents."""

from .protocol import LATEST_PROTOCOL_VERSION, SUPPORTED_PROTOCOL_VERSIONS
from .resources import GUIDE_URI, SKILL_URI, list_resources, read_resource
from .server import handle_mcp_message, serve_stdio
from .tools import call_tool, list_tools

__all__ = [
    "LATEST_PROTOCOL_VERSION",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "GUIDE_URI",
    "SKILL_URI",
    "handle_mcp_message",
    "serve_stdio",
    "list_tools",
    "call_tool",
    "list_resources",
    "read_resource",
]
