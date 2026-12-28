"""Maintenance dialog: diagnostics cards, backup list and restore progress."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import (
    apply_style,
    make_button,
    make_icon_button,
    make_label,
    make_progress,
    set_label_color,
)
from .backup_row import BackupRow
from .diagnostic_card import DiagnosticCard
from .restore_confirm_dialog import RestoreConfirmDialog


def _clear_layout(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.deleteLater()


class MaintenanceDialog(QDialog):
    refresh_requested = Signal()
    restore_requested = Signal(str)
    cancel_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("maintenanceDialog")
        self.setModal(True)
        self.setMinimumSize(720, 600)
        apply_style(self)
        self._diagnostics: list[dict[str, Any]] = []
        self._backups: list[dict[str, Any]] = []
        self._cards: list[DiagnosticCard] = []
        self._rows: list[BackupRow] = []
        self._busy = False
        self._busy_key = "maintenance.loading"
        self._status_text = ""
        self._status_error = False
        self._restore_dialog: RestoreConfirmDialog | None = None

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(10)
        self.heading_label = make_label("", "headline_small", parent=self)
        root.addWidget(self.heading_label)

        progress_row = QHBoxLayout()
        progress_row.setContentsMargins(0, 0, 0, 0)
        progress_row.setSpacing(8)
        self.progress_bar = make_progress(self)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        progress_row.addWidget(self.progress_bar, 1)
        self.progress_label = make_label("", "body_small", parent=self)
        progress_row.addWidget(self.progress_label)
        self.cancel_button = make_button(
            "", "ghost", self.cancel_requested.emit, parent=self, object_name="maintenanceCancel"
        )
        self.cancel_button.setVisible(False)
        progress_row.addWidget(self.cancel_button)
        root.addLayout(progress_row)

        self.status_label = make_label("", "body_small", parent=self, wrap=True)
        self.status_label.setVisible(False)
        root.addWidget(self.status_label)

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        container = QWidget(scroll)
        body = QVBoxLayout(container)
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(14)

        diag_header = QHBoxLayout()
        diag_header.setContentsMargins(0, 0, 0, 0)
        diag_header.setSpacing(8)
        self.diagnostics_title = make_label("", "title_medium", parent=container)
        diag_header.addWidget(self.diagnostics_title)
        diag_header.addStretch(1)
        self.diagnostics_refresh_button = make_icon_button(
            "refresh",
            "",
            self.refresh_requested.emit,
            parent=container,
            object_name="maintenanceDiagnosticsRefresh",
        )
        diag_header.addWidget(self.diagnostics_refresh_button)
        body.addLayout(diag_header)
        self._diagnostics_host = QWidget(container)
        self._diagnostics_layout = QVBoxLayout(self._diagnostics_host)
        self._diagnostics_layout.setContentsMargins(0, 0, 0, 0)
        self._diagnostics_layout.setSpacing(8)
        body.addWidget(self._diagnostics_host)
        self.empty_diagnostics_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=container
        )
        body.addWidget(self.empty_diagnostics_label)

        backup_header = QHBoxLayout()
        backup_header.setContentsMargins(0, 0, 0, 0)
        backup_header.setSpacing(8)
        self.backups_title = make_label("", "title_medium", parent=container)
        backup_header.addWidget(self.backups_title)
        backup_header.addStretch(1)
        self.backups_refresh_button = make_icon_button(
            "refresh",
            "",
            self.refresh_requested.emit,
            parent=container,
            object_name="maintenanceBackupsRefresh",
        )
        backup_header.addWidget(self.backups_refresh_button)
        body.addLayout(backup_header)
        self._backups_host = QWidget(container)
        self._backups_layout = QVBoxLayout(self._backups_host)
        self._backups_layout.setContentsMargins(0, 0, 0, 0)
        self._backups_layout.setSpacing(6)
        body.addWidget(self._backups_host)
        self.empty_backups_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=container
        )
        body.addWidget(self.empty_backups_label)
        body.addStretch(1)
        scroll.setWidget(container)
        root.addWidget(scroll, 1)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.close_button = make_button(
            "", "ghost", self.accept, parent=self, object_name="maintenanceClose"
        )
        actions.addWidget(self.close_button)
        root.addLayout(actions)

        self.retranslate()
        language_manager.language_changed.connect(self.retranslate)

    # ── public state ──────────────────────────────────────────────────────
    @property
    def diagnostic_cards(self) -> list[DiagnosticCard]:
        return list(self._cards)

    @property
    def backup_rows(self) -> list[BackupRow]:
        return list(self._rows)

    @property
    def busy(self) -> bool:
        return self._busy

    def set_busy(self, busy: bool, message_key: str = "maintenance.loading") -> None:
        self._busy = bool(busy)
        self._busy_key = message_key
        self.progress_bar.setVisible(self._busy)
        self.cancel_button.setVisible(self._busy)
        self.cancel_button.setEnabled(self._busy)
        self.progress_label.setText(tr(message_key) if self._busy else "")
        self.diagnostics_refresh_button.setEnabled(not self._busy)
        self.backups_refresh_button.setEnabled(not self._busy)
        for row in self._rows:
            row.restore_button.setEnabled(not self._busy)
        if self._busy:
            self.set_status("")

    def set_cancelled(self) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.diagnostics_refresh_button.setEnabled(True)
        self.backups_refresh_button.setEnabled(True)
        for row in self._rows:
            row.restore_button.setEnabled(True)
        self.set_status(tr("maintenance.cancelled"), error=False)

    def set_status(self, message: str, *, error: bool = False) -> None:
        self._status_text = message
        self._status_error = bool(error)
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))
        set_label_color(
            self.status_label,
            M3["error"] if error else M3["on_surface_variant"],
        )

    def set_error(self, message: str) -> None:
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.diagnostics_refresh_button.setEnabled(True)
        self.backups_refresh_button.setEnabled(True)
        for row in self._rows:
            row.restore_button.setEnabled(True)
        self.set_status(message, error=True)

    def set_data(
        self,
        diagnostics: list[dict[str, Any]],
        backups: list[dict[str, Any]],
    ) -> None:
        self._diagnostics = [dict(item) for item in diagnostics if isinstance(item, dict)]
        self._backups = [dict(item) for item in backups if isinstance(item, dict)]
        self._busy = False
        self.progress_bar.setVisible(False)
        self.cancel_button.setVisible(False)
        self.progress_label.setText("")
        self.set_status("")
        self._render()

    def _render(self) -> None:
        _clear_layout(self._diagnostics_layout)
        _clear_layout(self._backups_layout)
        self._cards = []
        self._rows = []
        for finding in self._diagnostics:
            card = DiagnosticCard(finding, self._diagnostics_host)
            card.remedy_copy_requested.connect(self._copy_remedy)
            self._diagnostics_layout.addWidget(card)
            self._cards.append(card)
        self.empty_diagnostics_label.setVisible(not self._cards)
        for backup in self._backups:
            row = BackupRow(backup, self._backups_host)
            row.restore_requested.connect(self._request_restore)
            row.restore_button.setEnabled(not self._busy)
            self._backups_layout.addWidget(row)
            self._rows.append(row)
        self.empty_backups_label.setVisible(not self._rows)
        self.retranslate()

    def _copy_remedy(self, text: str) -> None:
        clipboard = QGuiApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(text)
        self.set_status(tr("maintenance.remedy_copied"), error=False)

    def _request_restore(self, backup_id: str) -> None:
        backup = next(
            (item for item in self._backups if str(item.get("id") or "") == backup_id),
            None,
        )
        if backup is None or self._busy:
            return
        if self._restore_dialog is not None:
            self._restore_dialog.raise_()
            self._restore_dialog.activateWindow()
            return
        dialog = RestoreConfirmDialog(self, backup)
        dialog.confirmed.connect(lambda bid=backup_id: self.restore_requested.emit(bid))
        dialog.finished.connect(lambda _result, d=dialog: self._on_restore_dialog_closed(d))
        self._restore_dialog = dialog
        dialog.open()

    def _on_restore_dialog_closed(self, dialog: RestoreConfirmDialog) -> None:
        if self._restore_dialog is dialog:
            self._restore_dialog = None
        dialog.deleteLater()

    def reject(self) -> None:  # noqa: N802 - Qt API
        if self._restore_dialog is not None:
            self._restore_dialog.reject()
        super().reject()

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("maintenance.title"))
        self.heading_label.setText(tr("maintenance.title"))
        self.diagnostics_title.setText(tr("maintenance.diagnostics_title"))
        self.backups_title.setText(tr("maintenance.backups_title"))
        for button in (self.diagnostics_refresh_button, self.backups_refresh_button):
            button.setToolTip(tr("maintenance.refresh"))
            button.setAccessibleName(tr("maintenance.refresh"))
        self.empty_diagnostics_label.setText(tr("maintenance.no_diagnostics"))
        self.empty_backups_label.setText(tr("maintenance.no_backups"))
        self.cancel_button.setText(tr("common.cancel"))
        self.close_button.setText(tr("common.close"))
        if self._busy:
            self.progress_label.setText(tr(self._busy_key))
        for card in self._cards:
            card.retranslate()
        for row in self._rows:
            row.retranslate()


__all__ = ["MaintenanceDialog"]
