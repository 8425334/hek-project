"""Confirmation dialog showing the restore diff of one backup."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import apply_style, make_button, make_label


class RestoreConfirmDialog(QDialog):
    confirmed = Signal()

    def __init__(self, parent: QWidget | None, backup: dict[str, Any]) -> None:
        super().__init__(parent)
        self.backup = dict(backup)
        self.backup_id = str(backup.get("id") or "")
        self.operation = str(backup.get("operation") or "-")
        self.entries = [
            item
            for item in (backup.get("entries") if isinstance(backup.get("entries"), list) else [])
            if isinstance(item, dict)
        ]
        self.setObjectName("restoreConfirmDialog")
        self.setModal(True)
        self.setMinimumWidth(480)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 20)
        root.setSpacing(10)
        self.heading_label = make_label("", "headline_small", parent=self)
        root.addWidget(self.heading_label)
        self.message_label = make_label("", "body_medium", parent=self, wrap=True)
        root.addWidget(self.message_label)

        self.diff_entries: list[tuple[str, str]] = []
        for entry in self.entries:
            target = str(entry.get("target") or "")
            existed = bool(entry.get("existed"))
            action = "restore" if existed else "remove"
            self.diff_entries.append((action, target))
            self._diff_label = make_label(
                "", "body_medium", parent=self, wrap=True
            )
            self._diff_label.setProperty("diffAction", action)
            self._diff_label.setProperty("diffTarget", target)
            set_attached = getattr(self, "_diff_labels", None)
            if set_attached is None:
                self._diff_labels = []
            self._diff_labels.append(self._diff_label)
            root.addWidget(self._diff_label)

        self.warning_label = make_label(
            "", "body_small", color=M3["error"], parent=self, wrap=True
        )
        root.addWidget(self.warning_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.cancel_button = make_button(
            "", "ghost", self.reject, parent=self, object_name="restoreConfirmCancel"
        )
        actions.addWidget(self.cancel_button)
        self.confirm_button = make_button(
            "", "danger", self._confirm, parent=self, object_name="restoreConfirmButton"
        )
        actions.addWidget(self.confirm_button)
        root.addLayout(actions)

        self.retranslate()
        language_manager.language_changed.connect(self.retranslate)

    @property
    def diff_labels(self) -> list:
        return list(getattr(self, "_diff_labels", []))

    def _confirm(self) -> None:
        self.confirmed.emit()
        self.accept()

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("maintenance.restore_title"))
        self.heading_label.setText(tr("maintenance.restore_title"))
        self.message_label.setText(
            tr(
                "maintenance.restore_message",
                backup_id=self.backup_id,
                operation=self.operation,
            )
        )
        for label in self.diff_labels:
            action = str(label.property("diffAction") or "restore")
            target = str(label.property("diffTarget") or "")
            key = (
                "maintenance.restore_entry_restore"
                if action == "restore"
                else "maintenance.restore_entry_remove"
            )
            label.setText(tr(key, target=target))
        self.warning_label.setText(tr("maintenance.restore_warning"))
        self.cancel_button.setText(tr("common.cancel"))
        self.confirm_button.setText(tr("maintenance.restore_confirm"))


__all__ = ["RestoreConfirmDialog"]
