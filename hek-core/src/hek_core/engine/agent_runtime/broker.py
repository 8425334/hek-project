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

from .. import desktop_requests
from .models import PermissionDecision, PermissionRequest, permission_decision_allows

DEFAULT_PERMISSION_TIMEOUT_SECONDS = 600
DEFAULT_PERMISSION_POLL_SECONDS = 0.05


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


__all__ = [
    "DEFAULT_PERMISSION_POLL_SECONDS",
    "DEFAULT_PERMISSION_TIMEOUT_SECONDS",
    "DesktopPermissionBroker",
]
