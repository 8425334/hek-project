"""Uniform response envelope for Core API and CLI JSON modes."""

from __future__ import annotations

from typing import Any

from ..contracts import ensure_valid


def ok(operation: str, data: Any = None, *, status: str = "ok", exit_code: int = 0) -> dict[str, Any]:
    envelope: dict[str, Any] = {
        "schema_version": 1,
        "operation": operation,
        "status": status,
        "data": data,
        "errors": [],
        "error_code": None,
        "exit_code": exit_code,
    }
    ensure_valid("api-envelope.v1", envelope)
    return envelope


def error(
    operation: str,
    errors: list[str] | str,
    *,
    error_code: str = "operation.error",
    status: str = "error",
    exit_code: int = 2,
    data: Any = None,
) -> dict[str, Any]:
    messages = [errors] if isinstance(errors, str) else list(errors)
    envelope: dict[str, Any] = {
        "schema_version": 1,
        "operation": operation,
        "status": status,
        "data": data,
        "errors": messages,
        "error_code": error_code,
        "exit_code": exit_code,
    }
    ensure_valid("api-envelope.v1", envelope)
    return envelope
