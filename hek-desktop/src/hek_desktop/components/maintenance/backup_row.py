"""Row for one pre-apply backup with a restore entry."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import tr
from ...theme import M3
from ...ui.style import make_button, make_label
from ...ui.time_format import format_display_time


class BackupRow(QFrame):
    restore_requested = Signal(str)

    def __init__(self, backup: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.backup = dict(backup)
        self.backup_id = str(backup.get("id") or "")
        self.setObjectName("backupRow")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(12)

        texts = QVBoxLayout()
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(2)
        self.id_label = make_label(self.backup_id, "body_medium", parent=self)
        texts.addWidget(self.id_label)
        self.meta_label = make_label("", "body_small", color=M3["on_surface_variant"], parent=self)
        texts.addWidget(self.meta_label)
        layout.addLayout(texts, 1)

        self.restore_button = make_button(
            tr("maintenance.restore"),
            "tonal",
            lambda: self.restore_requested.emit(self.backup_id),
            parent=self,
            object_name=f"restoreBackup_{self.backup_id}",
        )
        layout.addWidget(self.restore_button)
        self.retranslate()

    @property
    def entries(self) -> list[dict[str, Any]]:
        entries = self.backup.get("entries")
        return [item for item in entries if isinstance(item, dict)] if isinstance(entries, list) else []

    def retranslate(self, *_args: object) -> None:
        self.meta_label.setText(
            tr(
                "maintenance.backup_meta",
                operation=str(self.backup.get("operation") or "-"),
                created_at=format_display_time(self.backup.get("created_at")),
                count=len(self.entries),
            )
        )
        self.restore_button.setText(tr("maintenance.restore"))


__all__ = ["BackupRow"]
