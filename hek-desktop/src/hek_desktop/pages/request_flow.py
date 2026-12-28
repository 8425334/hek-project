"""Page-level controller for pending Desktop confirmation requests.

Reacts to ``desktop_request`` events from the page event hub for the durable
request queues of every project in the current workspace scope (set by a HEK
MCP agent), performs one initial pending lookup on start, opens a confirmation
dialog, executes approved GUI-only operations through
``DesktopRequestService`` and writes the decision/result back. A single-repo
scope is just a one-element root list.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.desktop_requests import RequestDialog
from ..i18n import tr
from ..services.desktop_request_service import DesktopRequestService
from ..ui.project_events import ProjectEventHub, ProjectEventWatcher


class PendingRequestFlow(QObject):
    onboarding_requested = Signal(object)
    configure_approvers_requested = Signal(str)

    def __init__(
        self,
        parent: QWidget,
        service: DesktopRequestService,
        root_provider: Callable[[], str | Path | None],
        on_completed: Callable[[dict[str, Any], dict[str, Any]], None] | None = None,
        *,
        events: ProjectEventHub | None = None,
    ) -> None:
        super().__init__(parent)
        self._parent_widget = parent
        self._service = service
        self._root_provider = root_provider
        self._on_completed = on_completed
        self._dialog: RequestDialog | None = None
        self._request: dict[str, Any] | None = None
        self._root = ""
        self._roots: list[str] = []
        self._busy = False
        self._ignore_reject = False
        self._paused = False
        self._external_request_id = ""
        self._seq = 0
        self._signals = AsyncTaskSignals(self)
        self._signals.finished.connect(self._on_execute_finished)
        self._signals.failed.connect(self._on_execute_failed)
        self._hub = events
        self._watcher: ProjectEventWatcher | None = None
        if events is not None:
            events.subscribe(self._on_project_events)
        else:
            self._watcher = ProjectEventWatcher(
                parent, root_provider, self._on_project_events
            )

    # ── lifecycle ─────────────────────────────────────────────────────────
    def start(self) -> None:
        if self._watcher is not None:
            self._watcher.start()
        self.poll()

    def stop(self) -> None:
        if self._watcher is not None:
            self._watcher.stop()
        self._paused = False
        self._external_request_id = ""
        self._seq += 1
        self._close_dialog()

    def pause(self) -> None:
        self._paused = True
        self._close_dialog()

    def resume(self) -> None:
        self._paused = False
        self._external_request_id = ""
        self.poll()

    @property
    def dialog(self) -> RequestDialog | None:
        return self._dialog

    # ── events / pending lookup ───────────────────────────────────────────
    def _on_project_events(self, events: list[dict[str, Any]]) -> None:
        request = self._request
        dialog_open = self._dialog is not None
        for event in events:
            if not isinstance(event, dict) or event.get("type") != "desktop_request":
                continue
            data = event.get("data") if isinstance(event.get("data"), dict) else {}
            request_id = str(data.get("request_id") or "")
            status = str(data.get("status") or "")
            if dialog_open and request is not None and request_id == str(request.get("request_id") or ""):
                if status != "pending" and not self._busy:
                    self._close_dialog()
                return
        if not dialog_open and not self._busy:
            self.poll()

    def _resolve_roots(self) -> list[str]:
        try:
            raw = self._root_provider()
        except Exception:  # noqa: BLE001
            raw = None
        if not raw:
            return []
        if isinstance(raw, str):
            items: list[object] = [raw]
        elif isinstance(raw, (list, tuple, set)):
            items = list(raw)
        else:
            items = [raw]
        roots: list[str] = []
        for item in items:
            value = str(item or "").strip()
            if value and value not in roots:
                roots.append(value)
        return roots

    def poll(self) -> None:
        if self._paused or self._dialog is not None or self._busy:
            return
        roots = self._resolve_roots()
        self._roots = roots
        if not roots:
            return
        pending: list[dict[str, Any]] = []
        for root in roots:
            items = self._service.list_pending(root)
            if not isinstance(items, list):
                continue
            for item in items:
                if not isinstance(item, dict):
                    continue
                if str(item.get("request_id") or "") == self._external_request_id:
                    continue
                if str(item.get("operation") or "") == "user.prompt":
                    continue
                entry = dict(item)
                entry.setdefault("project_root", root)
                pending.append(entry)
        if not pending:
            return
        request = pending[0]
        root = str(request.get("project_root") or roots[0])
        self._open(request, root)

    def _open(self, request: dict[str, Any], root: str) -> None:
        dialog = RequestDialog(self._parent_widget)
        dialog.set_request(request)
        if str(request.get("operation") or "") == "approval.apply":
            preview = self._service.preview_approval(root, request)
            if isinstance(preview, dict) and preview.get("status") == "ok" and isinstance(preview.get("preview"), dict):
                dialog.set_preview(preview["preview"])
            else:
                message = tr("common.unknown_error")
                error_code = ""
                if isinstance(preview, dict):
                    error_code = str(preview.get("error_code") or "")
                    errors = preview.get("errors")
                    if isinstance(errors, list) and errors:
                        message = "; ".join(str(item) for item in errors if item)
                    elif error_code:
                        message = error_code
                dialog.set_preview_error(message, error_code=error_code)
        dialog.confirm_requested.connect(self._confirm)
        dialog.configure_approvers_requested.connect(
            self._configure_approvers
        )
        dialog.rejected.connect(self._on_rejected)
        dialog.finished.connect(self._on_dialog_finished)
        self._dialog = dialog
        self._request = dict(request)
        self._root = root
        self._ignore_reject = False
        dialog.open()

    # ── actions ───────────────────────────────────────────────────────────
    def _configure_approvers(self) -> None:
        root = self._root
        if self._dialog is None or not root:
            return
        # Keep the pending request undecided; pause polling until the approval
        # configuration dialog closes so the request reopens with a fresh preview.
        self.pause()
        self.configure_approvers_requested.emit(root)

    def _confirm(self) -> None:
        dialog = self._dialog
        request = self._request
        if self._busy or dialog is None or request is None:
            return
        if str(request.get("operation") or "") == "onboarding.install":
            deferred = dict(request)
            self._external_request_id = str(request.get("request_id") or "")
            self._close_dialog()
            self.onboarding_requested.emit(deferred)
            return
        approver_id = dialog.selected_approver_id() or None
        if str(request.get("operation") or "") == "approval.apply" and not approver_id:
            dialog.set_error(tr("desktop_request.no_approvers"))
            return
        self._busy = True
        dialog.set_busy(True)
        self._seq += 1
        seq = self._seq
        root = self._root
        payload = dict(request)
        submit(
            seq,
            lambda: self._service.execute(root, payload, approver_id=approver_id),
            self._signals,
        )

    def _on_execute_finished(self, seq: int, payload: object) -> None:
        if seq != self._seq:
            return
        self._busy = False
        dialog = self._dialog
        request = self._request
        if not isinstance(payload, dict) or str(payload.get("status") or "") not in ("ok", "preview"):
            message = tr("common.unknown_error")
            if isinstance(payload, dict):
                errors = payload.get("errors")
                if isinstance(errors, list) and errors:
                    message = "; ".join(str(item) for item in errors if item) or message
                elif payload.get("error_code"):
                    message = str(payload["error_code"])
            if dialog is not None:
                dialog.set_error(message)
            return
        if dialog is not None:
            dialog.accept()
        if request is not None and self._on_completed is not None:
            self._on_completed(dict(request), dict(payload))

    def _on_execute_failed(self, seq: int, error: object) -> None:
        if seq != self._seq:
            return
        self._busy = False
        dialog = self._dialog
        if dialog is not None:
            dialog.set_error(str(error) or tr("common.unknown_error"))

    def _on_rejected(self) -> None:
        if self._ignore_reject or self._busy:
            return
        request = self._request
        root = self._root
        if request is None or not root:
            return
        request_id = str(request.get("request_id") or "")
        if request_id:
            try:
                self._service.reject(root, request_id)
            except Exception:  # noqa: BLE001 - best-effort rejection
                pass

    def _on_dialog_finished(self, _result: int) -> None:
        dialog = self._dialog
        self._dialog = None
        self._request = None
        self._root = ""
        self._ignore_reject = False
        if dialog is not None:
            dialog.deleteLater()

    def _close_dialog(self) -> None:
        dialog = self._dialog
        if dialog is None:
            return
        self._ignore_reject = True
        self._dialog = None
        self._request = None
        self._root = ""
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass
