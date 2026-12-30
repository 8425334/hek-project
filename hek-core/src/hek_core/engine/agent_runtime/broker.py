"""Desktop-backed permission broker for structured agent drivers.

Drivers call the broker synchronously from a worker thread. The broker creates
a session-bound ``agent.permission`` request in the durable Desktop queue, then
waits for Desktop to answer, cancel or expire it and returns a typed decision.
"""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any

from .. import desktop_requests, operation_policy, oplog
from .models import (
    PermissionDecision,
    PermissionRequest,
    UserPromptDecision,
    UserPromptRequest,
    permission_decision_allows,
)

DEFAULT_PERMISSION_TIMEOUT_SECONDS = 600
DEFAULT_PERMISSION_POLL_SECONDS = 0.05
DEFAULT_PROMPT_TIMEOUT_SECONDS = 600


def _json_safe(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        return {}
    try:
        encoded = json.dumps(value, ensure_ascii=False, default=str)
        return json.loads(encoded)
    except (TypeError, ValueError):
        return {"value": str(value)}


class DesktopPermissionBroker:
    """Synchronous permission callback routed through Core's Desktop queue."""

    def __init__(
        self,
        root: str | Path,
        *,
        session_id: str,
        session_token: str,
        timeout_seconds: int = DEFAULT_PERMISSION_TIMEOUT_SECONDS,
        poll_interval: float = DEFAULT_PERMISSION_POLL_SECONDS,
        stop_event: threading.Event | None = None,
        requester: str = "agent-runtime",
    ) -> None:
        self._root = Path(root)
        self._session_id = str(session_id or "")
        self._session_token = str(session_token or "")
        self._timeout_seconds = max(10, min(3600, int(timeout_seconds or 0)))
        self._poll_interval = max(0.01, float(poll_interval))
        self._stop_event = stop_event
        self._requester = str(requester or "agent-runtime")

    def _deny(self, message: str = "") -> PermissionDecision:
        return PermissionDecision(
            option_id="deny",
            allowed=False,
            message=message or "permission denied",
        )

    def _record_policy(self, request: PermissionRequest, outcome: dict[str, Any]) -> None:
        try:
            oplog.record_operation(
                self._root,
                operation="agent.permission.policy",
                status="ok",
                extra={
                    "tool_name": str(request.tool_name or "")[:200],
                    "tier": str(outcome.get("tier") or ""),
                    "decision": str(outcome.get("decision") or ""),
                    "rule": str(outcome.get("rule") or ""),
                },
            )
        except Exception:  # noqa: BLE001 - audit must never block permissions
            pass

    def _policy_decision(self, request: PermissionRequest) -> PermissionDecision | None:
        """Apply the deterministic operation policy before queueing a prompt."""
        try:
            outcome = operation_policy.evaluate_policy(request.tool_name, request.input)
        except operation_policy.OperationPolicyError as exc:
            self._record_policy(request, {"decision": "deny", "tier": "", "rule": "invalid-policy"})
            return self._deny(f"HEK operation policy is invalid: {exc}")
        if not outcome.get("enabled"):
            return None
        decision = str(outcome.get("decision") or "ask")
        if decision not in ("allow", "deny"):
            return None
        self._record_policy(request, outcome)
        if decision == "allow":
            option_id = operation_policy.allow_option_id(list(request.options))
            return PermissionDecision(
                option_id=option_id,
                allowed=True,
                message=f"Allowed by HEK operation policy ({outcome.get('tier')})",
            )
        reason = str(outcome.get("reason") or "denied by policy")
        return self._deny(
            f"Denied by HEK operation policy ({outcome.get('tier')}): {reason}"
        )

    def build_params(self, request: PermissionRequest) -> dict[str, Any]:
        options: list[dict[str, Any]] = []
        for option in request.options:
            item = {
                "id": option.id,
                "label": option.label or option.id,
                "description": option.description,
            }
            if option.kind:
                item["kind"] = option.kind
            options.append(item)
        params: dict[str, Any] = {
            "title": request.title or f"Allow {request.tool_name or 'tool'}?",
            "message": request.message or "",
            "options": options,
            "timeout_seconds": self._timeout_seconds,
        }
        if request.tool_name:
            params["tool_name"] = request.tool_name
        if request.input:
            params["tool_input"] = _json_safe(request.input)
        return params

    def __call__(self, request: PermissionRequest) -> PermissionDecision:
        if not self._session_id or not self._session_token:
            return self._deny("Desktop permission channel is unavailable")
        policy_decision = self._policy_decision(request)
        if policy_decision is not None:
            return policy_decision
        try:
            record = desktop_requests.create_request(
                self._root,
                "agent.permission",
                self.build_params(request),
                requester=self._requester,
                session_id=self._session_id,
                session_token=self._session_token,
            )
        except desktop_requests.RequestError as exc:
            return self._deny(exc.message)
        except Exception as exc:  # noqa: BLE001 - permission boundary is fail-closed
            return self._deny(str(exc) or "cannot create permission request")
        request_id = str(record.get("request_id") or "")
        deadline = time.monotonic() + self._timeout_seconds + 5.0
        while True:
            if self._stop_event is not None and self._stop_event.is_set():
                try:
                    desktop_requests.cancel_request(
                        self._root, request_id, actor="agent-runtime"
                    )
                except Exception:  # noqa: BLE001
                    pass
                return self._deny("cancelled")
            try:
                current = desktop_requests.get_request(self._root, request_id)
            except desktop_requests.RequestError as exc:
                return self._deny(exc.message)
            status = str(current.get("status") or "")
            if status == "answered":
                result = current.get("result")
                selected = (
                    result.get("selected")
                    if isinstance(result, dict) and isinstance(result.get("selected"), list)
                    else []
                )
                option_id = str(selected[0]) if selected else ""
                allowed = permission_decision_allows(option_id, request.options)
                return PermissionDecision(
                    option_id=option_id or "deny",
                    allowed=allowed,
                    message="" if allowed else "Denied by user in HEK Desktop",
                )
            if status in ("cancelled", "expired", "failed"):
                return self._deny(str(current.get("error") or status))
            if time.monotonic() >= deadline:
                try:
                    desktop_requests.decide_request(
                        self._root,
                        request_id,
                        "expired",
                        error="permission request expired before user answered",
                        actor="system",
                    )
                except Exception:  # noqa: BLE001
                    pass
                return self._deny("permission request expired")
            time.sleep(self._poll_interval)


class DesktopUserPromptBroker:
    """Synchronous user-prompt callback routed through Core's Desktop queue."""

    def __init__(
        self,
        root: str | Path,
        *,
        session_id: str,
        session_token: str,
        timeout_seconds: int = DEFAULT_PROMPT_TIMEOUT_SECONDS,
        poll_interval: float = DEFAULT_PERMISSION_POLL_SECONDS,
        stop_event: threading.Event | None = None,
        requester: str = "agent-runtime",
    ) -> None:
        self._root = Path(root)
        self._session_id = str(session_id or "")
        self._session_token = str(session_token or "")
        self._timeout_seconds = max(10, min(3600, int(timeout_seconds or 0)))
        self._poll_interval = max(0.01, float(poll_interval))
        self._stop_event = stop_event
        self._requester = str(requester or "agent-runtime")

    def build_params(self, request: UserPromptRequest) -> dict[str, Any]:
        timeout = max(
            10,
            min(
                3600,
                int(request.timeout_seconds or self._timeout_seconds),
            ),
        )
        params: dict[str, Any] = {
            "kind": request.kind,
            "title": request.title or "Agent needs your input",
            "message": request.message or "",
            "timeout_seconds": timeout,
        }
        if request.kind in ("single", "multi"):
            params["options"] = [
                {
                    "id": option.id,
                    "label": option.label or option.id,
                    "description": option.description,
                    "default": bool(option.default),
                }
                for option in request.options
            ]
        if request.kind == "multi":
            params["min_selected"] = int(request.min_selected or 0)
            params["max_selected"] = int(
                request.max_selected or len(request.options)
            )
        elif request.kind == "text":
            if request.placeholder:
                params["placeholder"] = request.placeholder
            if request.default:
                params["default"] = request.default
            params["max_length"] = int(request.max_length or 4000)
        elif request.kind == "form":
            fields: list[dict[str, Any]] = []
            for field in request.fields:
                item: dict[str, Any] = {
                    "id": field.id,
                    "type": field.type,
                    "label": field.label or field.id,
                    "required": bool(field.required),
                }
                if field.description:
                    item["description"] = field.description
                if field.placeholder:
                    item["placeholder"] = field.placeholder
                if field.default is not None:
                    item["default"] = field.default
                if field.options:
                    item["options"] = [
                        {
                            "id": option.id,
                            "label": option.label or option.id,
                            "description": option.description,
                            "default": bool(option.default),
                        }
                        for option in field.options
                    ]
                if field.min_value is not None:
                    item["min_value"] = field.min_value
                if field.max_value is not None:
                    item["max_value"] = field.max_value
                if field.min_length is not None:
                    item["min_length"] = field.min_length
                if field.max_length is not None:
                    item["max_length"] = field.max_length
                if field.type == "multi":
                    item["min_selected"] = int(field.min_selected or 0)
                    item["max_selected"] = int(
                        field.max_selected or len(field.options)
                    )
                fields.append(item)
            params["fields"] = fields
        return params

    def __call__(self, request: UserPromptRequest) -> UserPromptDecision:
        if not self._session_id or not self._session_token:
            return UserPromptDecision(
                status="failed",
                error="Desktop prompt channel is unavailable",
            )
        try:
            record = desktop_requests.create_request(
                self._root,
                "user.prompt",
                self.build_params(request),
                requester=self._requester,
                session_id=self._session_id,
                session_token=self._session_token,
            )
        except desktop_requests.RequestError as exc:
            return UserPromptDecision(status="failed", error=exc.message)
        except Exception as exc:  # noqa: BLE001 - prompt boundary fails closed
            return UserPromptDecision(
                status="failed",
                error=str(exc) or "cannot create user prompt request",
            )
        request_id = str(record.get("request_id") or "")
        deadline = time.monotonic() + self._timeout_seconds + 5.0
        while True:
            if self._stop_event is not None and self._stop_event.is_set():
                try:
                    desktop_requests.cancel_request(
                        self._root, request_id, actor="agent-runtime"
                    )
                except Exception:  # noqa: BLE001
                    pass
                return UserPromptDecision(status="cancelled", error="cancelled")
            try:
                current = desktop_requests.get_request(self._root, request_id)
            except desktop_requests.RequestError as exc:
                return UserPromptDecision(status="failed", error=exc.message)
            status = str(current.get("status") or "")
            if status == "answered":
                result = current.get("result")
                return UserPromptDecision(
                    status="answered",
                    result=dict(result) if isinstance(result, dict) else {},
                )
            if status in ("cancelled", "expired", "failed"):
                return UserPromptDecision(
                    status=status,
                    error=str(current.get("error") or status),
                )
            if time.monotonic() >= deadline:
                try:
                    desktop_requests.decide_request(
                        self._root,
                        request_id,
                        "expired",
                        error="prompt expired before user answered",
                        actor="system",
                    )
                except Exception:  # noqa: BLE001
                    pass
                return UserPromptDecision(
                    status="expired", error="prompt request expired"
                )
            time.sleep(self._poll_interval)


__all__ = [
    "DEFAULT_PERMISSION_POLL_SECONDS",
    "DEFAULT_PERMISSION_TIMEOUT_SECONDS",
    "DEFAULT_PROMPT_TIMEOUT_SECONDS",
    "DesktopPermissionBroker",
    "DesktopUserPromptBroker",
]
