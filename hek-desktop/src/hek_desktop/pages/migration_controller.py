"""Controller for the Desktop migration dialog (preflight → plan → apply → rollback)."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.migration_dialog import MigrationDialog
from ..i18n import tr
from ..services.core_i18n import localize_diagnostic
from ..services.migration_service import MigrationService


class MigrationController(QObject):
    migrated = Signal()

    def __init__(
        self,
        parent_widget: QWidget,
        service: MigrationService | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._service = service or MigrationService()
        self._dialog: MigrationDialog | None = None
        self._root = ""
        self._plan_id = ""
        self._seq = 0
        self._signals = AsyncTaskSignals(self)
        self._signals.finished.connect(self._on_finished)
        self._signals.failed.connect(self._on_failed)
        self._stage = "preflight"

    @property
    def dialog(self) -> MigrationDialog | None:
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
                if isinstance(item, dict) and item.get("level", "blocked") == "blocked":
                    text = localize_diagnostic(item)
                    if text:
                        messages.append(text)
        if not messages and payload.get("message"):
            messages.append(str(payload["message"]))
        unique = list(dict.fromkeys(message for message in messages if message))
        return "; ".join(unique) or tr("common.unknown_error")

    def open(self, project_root: str, name: str = "") -> None:
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        dialog = MigrationDialog(self._parent, project_name=name)
        dialog.preflight_requested.connect(self.preflight)
        dialog.plan_requested.connect(self.plan)
        dialog.apply_requested.connect(self.apply)
        dialog.rollback_requested.connect(self.rollback)
        dialog.cancel_requested.connect(self.cancel)
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_closed(d))
        self._root = str(project_root)
        self._plan_id = ""
        self._dialog = dialog
        dialog.open()
        self.preflight()

    def close(self) -> None:
        dialog = self._dialog
        self._dialog = None
        self._root = ""
        self._plan_id = ""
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

    def _on_dialog_closed(self, dialog: MigrationDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None
            self._root = ""
            self._plan_id = ""
        self._seq += 1
        dialog.deleteLater()

    def preflight(self) -> None:
        dialog = self._dialog
        if dialog is None or not self._root:
            return
        self._stage = "preflight"
        dialog.set_busy(True, "migration_ui.loading")
        self._seq += 1
        seq = self._seq
        root = self._root
        submit(seq, lambda: self._service.preflight(root), self._signals)

    def plan(self, confirmations: list) -> None:
        dialog = self._dialog
        if dialog is None or not self._root:
            return
        self._stage = "plan"
        dialog.set_busy(True, "migration_ui.planning")
        self._seq += 1
        seq = self._seq
        root = self._root
        ids = [str(item) for item in confirmations if item]
        submit(seq, lambda: self._service.plan(root, confirmations=ids), self._signals)

    def apply(self) -> None:
        dialog = self._dialog
        if dialog is None or not self._root or not self._plan_id:
            return
        self._stage = "apply"
        dialog.set_busy(True, "migration_ui.applying")
        self._seq += 1
        seq = self._seq
        root = self._root
        plan_id = self._plan_id
        submit(seq, lambda: self._service.apply(root, plan_id), self._signals)

    def rollback(self) -> None:
        dialog = self._dialog
        if dialog is None or not self._root:
            return
        backup_id = getattr(dialog, "backup_id", "")
        if not backup_id:
            return
        self._stage = "rollback"
        dialog.set_busy(True, "migration_ui.rolling_back")
        self._seq += 1
        seq = self._seq
        root = self._root
        submit(seq, lambda: self._service.rollback(root, backup_id), self._signals)

    def _on_finished(self, seq: int, payload: object) -> None:
        if seq != self._seq or self._dialog is None:
            return
        dialog = self._dialog
        if not isinstance(payload, dict):
            dialog.set_error(tr("detail.invalid_data"))
            return
        status = str(payload.get("status") or "")
        if self._stage == "preflight":
            dialog.set_preflight(payload)
            return
        if self._stage == "plan":
            if status == "confirmation-required":
                dialog.set_plan_required(payload)
                return
            if status == "preview" and payload.get("plan_id"):
                self._plan_id = str(payload.get("plan_id"))
                dialog.set_preview(payload)
                return
            dialog.set_error(self._errors(payload))
            return
        if self._stage == "apply":
            if status == "ok":
                self._plan_id = ""
                dialog.set_applied(payload)
                self.migrated.emit()
                return
            message = self._errors(payload)
            if payload.get("rolled_back"):
                message = f"{tr('migration_ui.rolled_back_after_failure')}: {message}"
            dialog.set_error(message)
            return
        if self._stage == "rollback":
            if status == "ok":
                self._plan_id = ""
                dialog.set_rolled_back(payload)
                self.migrated.emit()
                return
            dialog.set_error(self._errors(payload))

    def _on_failed(self, seq: int, error: object) -> None:
        if seq != self._seq or self._dialog is None:
            return
        self._dialog.set_error(str(error) or tr("common.unknown_error"))

    def cancel(self) -> None:
        if self._dialog is None:
            return
        self._seq += 1
        self._dialog.set_cancelled()


__all__ = ["MigrationController"]
