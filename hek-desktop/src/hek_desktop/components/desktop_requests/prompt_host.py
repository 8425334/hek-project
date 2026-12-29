"""Reusable host for session-bound Desktop user prompts.

Terminal-running dialogs (onboarding wizard, upgrade dialog and future agent
terminal pages) create one host per Desktop terminal session. The host watches
for `desktop_request` events, polls pending `user.prompt` requests filtered by
the active session id, shows `ChoiceDialog`, and writes the result back through
Core's desktop request queue.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from PySide6.QtCore import QObject, QTimer
from PySide6.QtWidgets import QWidget

from ...i18n import tr
from ...ui.project_events import ProjectEventWatcher
from .choice_dialog import ChoiceDialog


class PromptHost(QObject):
    def __init__(
        self,
        parent_widget: QWidget,
        service: Any,
        *,
        session_id: str,
        project_root: str,
    ) -> None:
        super().__init__(parent_widget)
        self._parent_widget = parent_widget
        self._service = service
        self._session_id = str(session_id or "")
        self._root = str(project_root or "")
        self._dialog: ChoiceDialog | None = None
        self._request: dict[str, Any] | None = None
        self._active = False
        self._expiry_timer = QTimer(self)
        self._expiry_timer.setSingleShot(True)
        self._expiry_timer.timeout.connect(self._on_expired)
        self._watcher = ProjectEventWatcher(
            parent_widget, lambda: self._root, self._on_events
        )

    # ── public state ──────────────────────────────────────────────────────
    @property
    def dialog(self) -> ChoiceDialog | None:
        return self._dialog

    @property
    def session_id(self) -> str:
        return self._session_id

    @property
    def request_id(self) -> str:
        request = self._request
        return str(request.get("request_id") or "") if isinstance(request, dict) else ""

    # ── lifecycle ─────────────────────────────────────────────────────────
    def start(self) -> None:
        if not self._session_id or not self._root:
            return
        self._active = True
        self._watcher.start()
        self.poll()

    def stop(self) -> None:
        self._active = False
        self._expiry_timer.stop()
        self._watcher.stop()
        self._dismiss_dialog()
        self._request = None

    def poll(self) -> None:
        if not self._active or self._dialog is not None or not self._session_id:
            return
        raw: list[Any] = []
        lister = getattr(self._service, "list_session_prompts", None)
        if callable(lister):
            try:
                raw = lister(
                    self._root, session_id=self._session_id, status="pending"
                )
            except Exception:  # noqa: BLE001 - request lookup is best-effort
                raw = []
        else:
            for method_name in ("list_user_prompts", "list_agent_permissions"):
                method = getattr(self._service, method_name, None)
                if not callable(method):
                    continue
                try:
                    items = method(
                        self._root, session_id=self._session_id, status="pending"
                    )
                except Exception:  # noqa: BLE001
                    items = []
                if isinstance(items, list):
                    raw.extend(items)
        prompts: list[dict[str, Any]] = []
        for item in raw if isinstance(raw, list) else []:
            if not isinstance(item, dict):
                continue
            if item.get("operation") not in ("user.prompt", "agent.permission"):
                continue
            if str(item.get("session_id") or "") != self._session_id:
                continue
            prompts.append(dict(item))
        if not prompts:
            return
        prompts.sort(
            key=lambda item: (
                str(item.get("created_at") or ""),
                str(item.get("request_id") or ""),
            )
        )
        self._open(prompts[0])

    @staticmethod
    def _dialog_request(request: dict[str, Any]) -> dict[str, Any]:
        if request.get("operation") != "agent.permission":
            return dict(request)
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        options = params.get("options") if isinstance(params.get("options"), list) else []
        display = dict(request)
        display["params"] = {
            "kind": "single",
            "title": str(params.get("title") or ""),
            "message": str(params.get("message") or ""),
            "options": [
                {
                    "id": str(item.get("id") or ""),
                    "label": str(item.get("label") or item.get("id") or ""),
                    "description": str(item.get("description") or ""),
                }
                for item in options
                if isinstance(item, dict) and item.get("id")
            ],
        }
        return display

    def _open(self, request: dict[str, Any]) -> None:
        dialog = ChoiceDialog(self._parent_widget)
        dialog.set_request(self._dialog_request(request))
        dialog.answer_submitted.connect(self._on_answer)
        dialog.rejected.connect(self._on_rejected)
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_finished(d))
        self._dialog = dialog
        self._request = dict(request)
        self._arm_expiry(request)
        dialog.open()

    def _arm_expiry(self, request: dict[str, Any]) -> None:
        self._expiry_timer.stop()
        expires_at = request.get("expires_at")
        delay_ms = 600_000
        if isinstance(expires_at, str) and expires_at:
            try:
                expiry = datetime.strptime(expires_at, "%Y-%m-%dT%H:%M:%SZ").replace(
                    tzinfo=timezone.utc
                )
                delay_ms = max(
                    0,
                    int((expiry - datetime.now(timezone.utc)).total_seconds() * 1000),
                )
            except ValueError:
                delay_ms = 600_000
        self._expiry_timer.start(min(max(0, delay_ms), 2_147_000_000))

    # ── events ────────────────────────────────────────────────────────────
    def _on_events(self, events: list[dict[str, Any]]) -> None:
        if not self._active:
            return
        if any(
            isinstance(event, dict) and event.get("type") == "desktop_request"
            for event in events
        ):
            self.poll()

    # ── answers / cancellation / timeout ──────────────────────────────────
    def _on_answer(self, result: dict[str, Any]) -> None:
        dialog = self._dialog
        request = self._request
        if dialog is None or request is None:
            return
        request_id = str(request.get("request_id") or "")
        if request.get("operation") == "agent.permission":
            reply = self._service.answer_agent_permission(
                self._root, request_id, result
            )
        else:
            reply = self._service.answer_user_prompt(self._root, request_id, result)
        if isinstance(reply, dict) and reply.get("status") == "answered":
            dialog.accept()
            return
        message = tr("common.unknown_error")
        if isinstance(reply, dict):
            errors = reply.get("errors")
            if isinstance(errors, list) and errors:
                message = "; ".join(str(item) for item in errors if item)
            elif reply.get("error_code"):
                message = str(reply["error_code"])
            elif reply.get("status") and reply.get("status") != "error":
                dialog.accept()
                return
        dialog.set_error(message)

    def _on_rejected(self) -> None:
        request = self._request
        if request is None:
            return
        request_id = str(request.get("request_id") or "")
        try:
            if request.get("operation") == "agent.permission" and callable(
                getattr(self._service, "cancel_agent_permission", None)
            ):
                self._service.cancel_agent_permission(self._root, request_id)
            else:
                self._service.cancel_user_prompt(self._root, request_id)
        except Exception:  # noqa: BLE001 - decision is best-effort
            pass

    def _on_expired(self) -> None:
        request = self._request
        if not self._active or request is None:
            return
        request_id = str(request.get("request_id") or "")
        try:
            if request.get("operation") == "agent.permission" and callable(
                getattr(self._service, "expire_agent_permission", None)
            ):
                self._service.expire_agent_permission(self._root, request_id)
            else:
                self._service.expire_user_prompt(self._root, request_id)
        except Exception:  # noqa: BLE001 - expiry is best-effort
            pass
        dialog = self._dialog
        self._request = None
        self._dialog = None
        if dialog is not None:
            dialog.dismiss()
            dialog.deleteLater()
        QTimer.singleShot(0, self.poll)

    def _on_dialog_finished(self, dialog: ChoiceDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None
            self._request = None
            self._expiry_timer.stop()
            dialog.deleteLater()
            QTimer.singleShot(0, self.poll)

    def _dismiss_dialog(self) -> None:
        dialog = self._dialog
        self._dialog = None
        if dialog is not None:
            dialog.dismiss()
            dialog.deleteLater()


__all__ = ["PromptHost"]
