"""Core API: JSON-RPC over stdio, envelope and method registry."""

from .envelope import error, ok
from .server import HANDLERS, handle_message, methods, serve_stdio

__all__ = ["HANDLERS", "error", "handle_message", "methods", "ok", "serve_stdio"]
