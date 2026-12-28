"""Controller for the approval.yaml configuration dialog (plan/apply)."""

from __future__ import annotations

import json
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.approval_config_dialog import ApprovalConfigDialog
from ..i18n import tr
from ..services.approval_config_service import ApprovalConfigService
from ..services.core_i18n import localize_diagnostic


class ApprovalConfigController(QObject):
    applied = Signal()
    closed = Signal()

    def __init__(
        self,
        parent_widget: QWidget,
        service: ApprovalConfigService | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._service = service or ApprovalConfigService()
        self._dialog: ApprovalConfigDialog | None = None
        self._root = ""
        self._plan_id = ""
        self._pending_status = ""
        self._get_seq = 0
        self._plan_seq = 0
        self._apply_seq = 0
        self._get_signals = AsyncTaskSignals(self)
        self._get_signals.finished.connect(self._on_get_finished)
        self._get_signals.failed.connect(self._on_get_failed)
        self._plan_signals = AsyncTaskSignals(self)
        self._plan_signals.finished.connect(self._on_plan_finished)
        self._plan_signals.failed.connect(self._on_plan_failed)
        self._apply_signals = AsyncTaskSignals(self)
        self._apply_signals.finished.connect(self._on_apply_finished)
        self._apply_signals.failed.connect(self._on_apply_failed)

    @property
    def dialog(self) -> ApprovalConfigDialog | None:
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

    def open(self, project_root: str, name: str = "") -> None:
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        dialog = ApprovalConfigDialog(self._parent, project_name=name)
        dialog.plan_requested.connect(self.plan)
        dialog.apply_requested.connect(self.apply)
        dialog.refresh_requested.connect(self.refresh)
        dialog.cancel_requested.connect(self.cancel)
        dialog.config_edited.connect(self.config_edited)
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_closed(d))
        self._root = str(project_root)
        self._plan_id = ""
        self._pending_status = ""
        self._dialog = dialog
        dialog.open()
        self.refresh()

    def close(self) -> None:
        dialog = self._dialog
        self._dialog = None
        self._root = ""
        self._plan_id = ""
        self._pending_status = ""
        self._get_seq += 1
        self._plan_seq += 1
        self._apply_seq += 1
        if dialog is None:
            return
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _on_dialog_closed(self, dialog: ApprovalConfigDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None
            self._root = ""
            self._plan_id = ""
            self._pending_status = ""
        self._get_seq += 1
        self._plan_seq += 1
        self._apply_seq += 1
        dialog.deleteLater()
        self.closed.emit()

    # ── get ───────────────────────────────────────────────────────────────
    def refresh(self) -> None:
        dialog = self._dialog
        if dialog is None or not self._root:
            return
        self._plan_id = ""
        dialog.set_busy(True, "approval_config.loading")
        self._get_seq += 1
        seq = self._get_seq
        root = self._root
        submit(seq, lambda: self._service.get(root), self._get_signals)

    def _on_get_finished(self, seq: int, payload: object) -> None:
        if seq != self._get_seq or self._dialog is None:
            return
        dialog = self._dialog
        if not isinstance(payload, dict):
            dialog.set_error(tr("detail.invalid_data"))
            return
        status = self._pending_status
        self._pending_status = ""
        dialog.set_loaded(payload, status_text=status or None)

    def _on_get_failed(self, seq: int, error: object) -> None:
        if seq != self._get_seq or self._dialog is None:
            return
        self._pending_status = ""
        self._dialog.set_error(str(error) or tr("common.unknown_error"))

    # ── table config ──────────────────────────────────────────────────────
    @staticmethod
    def _fallback_serialize(config: dict[str, Any]) -> str:
        # Flow-style JSON is accepted by Core's YAML subset parser; tests may
        # inject lightweight service fakes without a ``serialize`` method.
        return json.dumps(config, ensure_ascii=False, separators=(",", ":"))

    def config_edited(self, config: object) -> None:
        dialog = self._dialog
        if dialog is None or not isinstance(config, dict):
            return
        try:
            serialize = getattr(self._service, "serialize", None)
            text = (
                str(serialize(config))
                if callable(serialize)
                else self._fallback_serialize(config)
            )
        except Exception as exc:  # noqa: BLE001 - surface as dialog error
            dialog.set_error(str(exc) or tr("common.unknown_error"))
            return
        self._plan_id = ""
        dialog.set_yaml_text(text)

    # ── plan ──────────────────────────────────────────────────────────────
    def plan(self, yaml_text: str) -> None:
        dialog = self._dialog
        if dialog is None or not self._root:
            return
        self._plan_id = ""
        dialog.set_busy(True, "approval_config.planning")
        self._plan_seq += 1
        seq = self._plan_seq
        root = self._root
        submit(
            seq,
            lambda: self._service.plan(root, str(yaml_text)),
            self._plan_signals,
        )

    def _on_plan_finished(self, seq: int, payload: object) -> None:
        if seq != self._plan_seq or self._dialog is None:
            return
        dialog = self._dialog
        if not isinstance(payload, dict):
            dialog.set_error(tr("detail.invalid_data"))
            return
        if str(payload.get("status") or "") != "preview":
            dialog.set_error(self._errors(payload))
            return
        self._plan_id = (
            "" if payload.get("unchanged") else str(payload.get("plan_id") or "")
        )
        dialog.set_preview(payload)

    def _on_plan_failed(self, seq: int, error: object) -> None:
        if seq != self._plan_seq or self._dialog is None:
            return
        self._dialog.set_error(str(error) or tr("common.unknown_error"))

    # ── apply ─────────────────────────────────────────────────────────────
    def apply(self) -> None:
        dialog = self._dialog
        if dialog is None or not self._root or not self._plan_id:
            return
        dialog.set_busy(True, "approval_config.applying")
        self._apply_seq += 1
        seq = self._apply_seq
        root = self._root
        plan_id = self._plan_id
        submit(seq, lambda: self._service.apply(root, plan_id), self._apply_signals)

    def _on_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._apply_seq or self._dialog is None:
            return
        dialog = self._dialog
        if not isinstance(payload, dict):
            dialog.set_error(tr("detail.invalid_data"))
            return
        if str(payload.get("status") or "") != "ok":
            dialog.set_error(self._errors(payload))
            return
        audit = payload.get("audit") if isinstance(payload.get("audit"), dict) else {}
        digest = str(payload.get("digest") or audit.get("digest") or "-")
        backup_id = str(payload.get("backup_id") or "-")
        self._plan_id = ""
        self._pending_status = tr(
            "approval_config.applied", digest=digest, backup_id=backup_id
        )
        self.refresh()
        self.applied.emit()

    def _on_apply_failed(self, seq: int, error: object) -> None:
        if seq != self._apply_seq or self._dialog is None:
            return
        self._dialog.set_error(str(error) or tr("common.unknown_error"))

    # ── cancel ────────────────────────────────────────────────────────────
    def cancel(self) -> None:
        if self._dialog is None:
            return
        self._get_seq += 1
        self._plan_seq += 1
        self._apply_seq += 1
        self._plan_id = ""
        self._pending_status = ""
        self._dialog.set_cancelled()


__all__ = ["ApprovalConfigController"]
