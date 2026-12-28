"""Controller for the workspace board dialog (read-only aggregation)."""

from __future__ import annotations

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.board import WorkspaceBoardDialog
from ..i18n import tr
from ..services.board_service import BoardService
from ..services.core_i18n import localize_diagnostic


class WorkspaceBoardController(QObject):
    def __init__(self, parent_widget: QWidget, service: BoardService | None = None) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._service = service or BoardService()
        self._dialog: WorkspaceBoardDialog | None = None
        self._workspace_id = ""
        self._page = 1
        self._seq = 0
        self._signals = AsyncTaskSignals(self)
        self._signals.finished.connect(self._on_finished)
        self._signals.failed.connect(self._on_failed)

    @property
    def dialog(self) -> WorkspaceBoardDialog | None:
        return self._dialog

    @staticmethod
    def _errors(payload: object) -> str:
        if not isinstance(payload, dict):
            return tr("common.unknown_error")
        messages: list[str] = []
        errors = payload.get("errors")
        if isinstance(errors, list):
            messages.extend(str(item) for item in errors if item)
        diagnostics = payload.get("diagnostics")
        if isinstance(diagnostics, list):
            for item in diagnostics:
                if isinstance(item, dict) and item.get("level", "blocked") != "info":
                    text = localize_diagnostic(item)
                    if text:
                        messages.append(text)
        if not messages and payload.get("message"):
            messages.append(str(payload["message"]))
        unique = list(dict.fromkeys(message for message in messages if message))
        return "; ".join(unique) or tr("common.unknown_error")

    def open(self, workspace_id: str, workspace_name: str = "") -> None:
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        dialog = WorkspaceBoardDialog(self._parent, workspace_name=workspace_name)
        dialog.refresh_requested.connect(lambda: self.refresh(force=True))
        dialog.page_requested.connect(self._load_page)
        dialog.cancel_requested.connect(self.cancel)
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_closed(d))
        self._workspace_id = str(workspace_id)
        self._page = 1
        self._dialog = dialog
        dialog.open()
        self.refresh(force=True)

    def close(self) -> None:
        dialog = self._dialog
        self._dialog = None
        self._workspace_id = ""
        self._seq += 1
        if dialog is None:
            return
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _on_dialog_closed(self, dialog: WorkspaceBoardDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None
            self._workspace_id = ""
        self._seq += 1
        dialog.deleteLater()

    def _payload(self, workspace_id: str, page: int, force_refresh: bool) -> dict:
        board = self._service.board(
            workspace_id,
            page=page,
            page_size=50,
            force_refresh=force_refresh,
        )
        session: dict = {}
        if isinstance(board, dict) and board.get("status") == "ok":
            try:
                session = self._service.session(workspace_id)
            except Exception:  # noqa: BLE001 - session summary is best-effort
                session = {}
        return {"board": board, "session": session}

    def refresh(self, *, force: bool = False) -> None:
        dialog = self._dialog
        if dialog is None or not self._workspace_id:
            return
        dialog.set_busy(True, "board.loading")
        self._seq += 1
        seq = self._seq
        workspace_id = self._workspace_id
        page = self._page
        submit(seq, lambda: self._payload(workspace_id, page, force), self._signals)

    def _load_page(self, page: int) -> None:
        self._page = max(1, int(page))
        self.refresh(force=False)

    def _on_finished(self, seq: int, payload: object) -> None:
        if seq != self._seq or self._dialog is None:
            return
        dialog = self._dialog
        if not isinstance(payload, dict):
            dialog.set_busy(False)
            dialog.set_error(tr("detail.invalid_data"))
            return
        board = payload.get("board")
        if not isinstance(board, dict) or str(board.get("status") or "") != "ok" or not isinstance(board.get("data"), dict):
            dialog.set_busy(False)
            dialog.set_error(self._errors(board if isinstance(board, dict) else payload))
            return
        data = board["data"]
        pagination = data.get("pagination") if isinstance(data.get("pagination"), dict) else {}
        self._page = int(pagination.get("page") or self._page)
        session = payload.get("session") if isinstance(payload.get("session"), dict) else {}
        dialog.set_data(data, session)

    def _on_failed(self, seq: int, error: object) -> None:
        if seq != self._seq or self._dialog is None:
            return
        self._dialog.set_busy(False)
        self._dialog.set_error(str(error) or tr("common.unknown_error"))

    def cancel(self) -> None:
        if self._dialog is None:
            return
        self._seq += 1
        self._dialog.set_cancelled()


__all__ = ["WorkspaceBoardController"]
