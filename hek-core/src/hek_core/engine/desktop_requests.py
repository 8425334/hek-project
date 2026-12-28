"""Durable pending-request queue bridging HEK MCP agents to the Desktop GUI.

Operations that are Desktop-GUI-only (HEK onboarding apply, approval
decisions) cannot be executed directly from MCP. Instead the agent creates a
sanitized, permission-scoped request here; the Desktop GUI polls pending
requests for the current project, shows a confirmation dialog, executes the
operation with the desktop channel and writes the result back. The agent can
poll the request status with ``hek_desktop_request_status``.

Records live under the global HEK directory (``<global>/requests/<project>``)
so creating a request never writes into an uninitialized project.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path
from typing import Any

from ..adapters.agents import find_agent
from ..config import global_dir
from ..kernel.versioning import utc_now
from .approval.config import SCOPES as APPROVAL_SCOPES

REQUEST_SCHEMA_VERSION = 1
REQUEST_ID_RE = re.compile(r"^req-[a-z0-9-]{8,80}$")
_WORKSPACE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_UNIT_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,63}$")
_CHANGE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
MAX_FACTS_BYTES = 8192
MAX_REASON = 500
MAX_REQUEST_FILES = 200

OPERATIONS = ("onboarding.install", "approval.apply")


class RequestError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _norm_root(root: Path | str) -> Path:
    return Path(root).resolve()


def root_key(root: Path) -> str:
    normalized = os.path.normcase(str(_norm_root(root)))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:16]


def requests_dir(root: Path | str) -> Path:
    return global_dir() / "requests" / root_key(_norm_root(root))


def _request_path(root: Path | str, request_id: str) -> Path:
    if not isinstance(request_id, str) or not REQUEST_ID_RE.match(request_id):
        raise RequestError("request.id-invalid", f"invalid request id: {request_id!r}")
    return requests_dir(root) / f"{request_id}.json"


def _write_record(root: Path | str, record: dict[str, Any]) -> Path:
    path = _request_path(root, str(record["request_id"]))
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temp, path)
    except OSError as exc:
        raise RequestError("request.write-failed", f"cannot write request: {exc}") from exc
    return path


def _read_record(path: Path) -> dict[str, Any] | None:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if not isinstance(payload, dict):
        return None
    if payload.get("schema_version") != REQUEST_SCHEMA_VERSION:
        return None
    request_id = payload.get("request_id")
    if not isinstance(request_id, str) or not REQUEST_ID_RE.match(request_id):
        return None
    if path.stem != request_id:
        return None
    if payload.get("operation") not in OPERATIONS:
        return None
    return payload


def _clean_project_facts(value: Any) -> dict[str, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise RequestError("request.params-invalid", "project_facts must be an object")
    try:
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True)
    except (TypeError, ValueError) as exc:
        raise RequestError("request.params-invalid", f"project_facts is not JSON-serializable: {exc}") from exc
    if len(encoded.encode("utf-8")) > MAX_FACTS_BYTES:
        raise RequestError("request.params-invalid", "project_facts is too large")
    return json.loads(encoded)


def _default_unit_id(root: Path) -> str:
    cleaned = re.sub(r"[^a-z0-9-]+", "-", root.name.strip().lower()).strip("-")
    if not cleaned:
        cleaned = "unit"
    if len(cleaned) < 2:
        cleaned = cleaned + "1"
    return cleaned[:64]


def _validate_onboarding_install(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    allowed = {"agent", "tier", "unit_id", "workspace_id", "primary", "project_facts"}
    unknown = sorted(set(params) - allowed)
    if unknown:
        raise RequestError("request.params-invalid", f"unknown parameter(s): {', '.join(unknown)}")
    agent = params.get("agent")
    if not isinstance(agent, str) or not agent.strip():
        raise RequestError("request.params-invalid", "agent is required")
    agent = agent.strip()
    if find_agent(agent) is None:
        raise RequestError("request.params-invalid", f"unsupported agent: {agent}")
    tier = params.get("tier", 2)
    if isinstance(tier, bool) or tier not in (1, 2):
        raise RequestError("request.params-invalid", "tier must be 1 or 2")
    workspace_id = params.get("workspace_id")
    if not isinstance(workspace_id, str) or not _WORKSPACE_ID_RE.match(workspace_id.strip()):
        raise RequestError(
            "request.params-invalid",
            "workspace_id is required (2-64 lowercase letters, digits or hyphens)",
        )
    workspace_id = workspace_id.strip()
    raw_unit = params.get("unit_id")
    unit_id = _default_unit_id(root) if raw_unit is None else str(raw_unit).strip()
    if not _UNIT_ID_RE.match(unit_id):
        raise RequestError(
            "request.params-invalid",
            "unit_id must be 2-64 lowercase letters, digits or hyphens",
        )
    primary = params.get("primary", True)
    if not isinstance(primary, bool):
        raise RequestError("request.params-invalid", "primary must be a boolean")
    facts = _clean_project_facts(params.get("project_facts"))
    return {
        "agent": agent,
        "tier": int(tier),
        "unit_id": unit_id,
        "workspace_id": workspace_id,
        "primary": primary,
        "project_facts": facts,
    }


def _validate_approval_apply(root: Path, params: dict[str, Any]) -> dict[str, Any]:
    allowed = {"scope", "change_id", "subject_id", "requester", "reason"}
    unknown = sorted(set(params) - allowed)
    if unknown:
        raise RequestError("request.params-invalid", f"unknown parameter(s): {', '.join(unknown)}")
    scope = params.get("scope")
    if not isinstance(scope, str) or scope not in APPROVAL_SCOPES:
        raise RequestError(
            "request.params-invalid",
            f"scope must be one of: {', '.join(APPROVAL_SCOPES)}",
        )
    change_id = params.get("change_id")
    if change_id is not None:
        if not isinstance(change_id, str) or not _CHANGE_ID_RE.match(change_id) or ".." in change_id:
            raise RequestError("request.params-invalid", "invalid change_id")
    subject_id = params.get("subject_id")
    if subject_id is not None:
        if not isinstance(subject_id, str) or not subject_id.strip() or len(subject_id) > 200:
            raise RequestError("request.params-invalid", "invalid subject_id")
        subject_id = subject_id.strip()
    if not change_id and not subject_id:
        raise RequestError("request.params-invalid", "change_id or subject_id is required")
    if scope in ("design", "coordinator") and not change_id:
        raise RequestError("request.params-invalid", f"change_id is required for scope {scope}")
    requester = params.get("requester")
    if requester is None:
        requester = "mcp-agent"
    if not isinstance(requester, str) or not requester.strip() or len(requester) > 120:
        raise RequestError("request.params-invalid", "invalid requester")
    reason = params.get("reason")
    if reason is not None:
        if not isinstance(reason, str) or len(reason) > MAX_REASON:
            raise RequestError("request.params-invalid", "reason must be a short string")
        reason = reason.strip() or None
    return {
        "scope": scope,
        "change_id": change_id,
        "subject_id": subject_id or change_id,
        "requester": requester.strip(),
        "reason": reason,
    }


def _validate_params(root: Path, operation: str, params: Any) -> dict[str, Any]:
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise RequestError("request.params-invalid", "params must be an object")
    if operation == "onboarding.install":
        return _validate_onboarding_install(root, params)
    if operation == "approval.apply":
        return _validate_approval_apply(root, params)
    raise RequestError("request.operation-invalid", f"unsupported operation: {operation}")


def create_request(
    root: Path | str,
    operation: str,
    params: dict[str, Any] | None = None,
    *,
    requester: str | None = None,
) -> dict[str, Any]:
    """Create a pending Desktop-confirmation request (never executes anything)."""
    root_path = _norm_root(root)
    if not root_path.is_dir():
        raise RequestError("project.root-missing", f"project directory does not exist: {root_path}")
    if operation not in OPERATIONS:
        raise RequestError("request.operation-invalid", f"unsupported operation: {operation}")
    cleaned = _validate_params(root_path, operation, params or {})
    request_id = f"req-{int(time.time() * 1000)}-{secrets.token_hex(4)}"
    now = utc_now()
    record: dict[str, Any] = {
        "schema_version": REQUEST_SCHEMA_VERSION,
        "request_id": request_id,
        "operation": operation,
        "status": "pending",
        "project_root": str(root_path),
        "requester": str(requester or "mcp-agent"),
        "params": cleaned,
        "created_at": now,
        "updated_at": now,
        "decided_at": None,
        "decided_by": None,
        "result": None,
        "error": None,
    }
    path_dir = requests_dir(root_path)
    if path_dir.is_dir():
        existing = sorted(path_dir.glob("req-*.json"))
        if len(existing) >= MAX_REQUEST_FILES:
            for old in existing[: len(existing) - MAX_REQUEST_FILES + 1]:
                try:
                    old.unlink()
                except OSError:
                    pass
    _write_record(root_path, record)
    from .events import emit_event

    emit_event(
        root_path,
        "desktop_request",
        {
            "action": "created",
            "request_id": request_id,
            "operation": operation,
            "status": "pending",
            "requester": record["requester"],
        },
    )
    return record


def list_requests(root: Path | str, *, status: str | None = None) -> list[dict[str, Any]]:
    root_path = _norm_root(root)
    directory = requests_dir(root_path)
    if not directory.is_dir():
        return []
    expected_root = os.path.normcase(str(root_path))
    items: list[dict[str, Any]] = []
    for path in sorted(directory.glob("req-*.json")):
        record = _read_record(path)
        if record is None:
            continue
        recorded_root = record.get("project_root")
        if not isinstance(recorded_root, str):
            continue
        if os.path.normcase(str(_norm_root(recorded_root))) != expected_root:
            continue
        if status is not None and record.get("status") != status:
            continue
        items.append(record)
    items.sort(key=lambda item: (str(item.get("created_at") or ""), str(item.get("request_id") or "")))
    return items


def get_request(root: Path | str, request_id: str) -> dict[str, Any]:
    path = _request_path(_norm_root(root), request_id)
    record = _read_record(path) if path.is_file() else None
    if record is None:
        raise RequestError("request.not-found", f"request not found: {request_id}")
    return record


def _transition(
    root: Path | str,
    request_id: str,
    *,
    allowed_from: tuple[str, ...],
    target: str,
    result: Any = None,
    error: str | None = None,
    actor: str | None = None,
) -> dict[str, Any]:
    root_path = _norm_root(root)
    record = get_request(root_path, request_id)
    current = str(record.get("status") or "")
    if current not in allowed_from:
        raise RequestError(
            "request.not-pending",
            f"request {request_id} is already {current}",
        )
    now = utc_now()
    record["status"] = target
    record["updated_at"] = now
    record["decided_at"] = now
    record["decided_by"] = actor
    record["result"] = result
    record["error"] = error
    _write_record(root_path, record)
    from .events import emit_event

    emit_event(
        root_path,
        "desktop_request",
        {
            "action": "decided",
            "request_id": request_id,
            "operation": record.get("operation"),
            "status": target,
            "error": error,
        },
    )
    return record


def decide_request(
    root: Path | str,
    request_id: str,
    status: str,
    *,
    result: Any = None,
    error: str | None = None,
    actor: str = "desktop-gui",
) -> dict[str, Any]:
    """Record the Desktop decision/result for a pending request."""
    if status not in ("approved", "rejected", "failed"):
        raise RequestError("request.status-invalid", f"invalid decision status: {status}")
    return _transition(
        root,
        request_id,
        allowed_from=("pending",),
        target=status,
        result=result,
        error=error,
        actor=actor,
    )


def cancel_request(root: Path | str, request_id: str, *, actor: str = "mcp-agent") -> dict[str, Any]:
    """Cancel a pending request from the requesting agent side."""
    return _transition(
        root,
        request_id,
        allowed_from=("pending",),
        target="cancelled",
        error="cancelled by requester",
        actor=actor,
    )


__all__ = [
    "OPERATIONS",
    "REQUEST_SCHEMA_VERSION",
    "RequestError",
    "cancel_request",
    "create_request",
    "decide_request",
    "get_request",
    "list_requests",
    "requests_dir",
    "root_key",
]
