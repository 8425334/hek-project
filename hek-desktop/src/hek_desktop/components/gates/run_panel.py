"""Gate run controls and result/report history panel."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...i18n import tr
from ...ui import metrics
from ...ui.style import make_button, make_label, make_progress, set_label_color
from ...ui.time_format import format_display_time
from ...ui.widgets import MaterialLineEdit


class GatesRunPanel(QWidget):
    run_requested = Signal(str, str, str)
    cancel_requested = Signal()
    report_view_requested = Signal(str)
    refresh_reports_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._running = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(layout, 10)
        controls = QHBoxLayout()
        metrics.spacing(controls, 8)
        self.stage_combo = QComboBox(self)
        for stage in ("review", "sync"):
            self.stage_combo.addItem(stage, stage)
        controls.addWidget(make_label(tr("gates.run.stage"), "body_medium", parent=self))
        controls.addWidget(self.stage_combo)
        self.tier_combo = QComboBox(self)
        for tier in ("fast", "normal", "deep"):
            self.tier_combo.addItem(tier, tier)
        self.tier_combo.setCurrentIndex(1)
        controls.addWidget(make_label(tr("gates.run.tier"), "body_medium", parent=self))
        controls.addWidget(self.tier_combo)
        self.change_edit = MaterialLineEdit(
            self, size="medium", placeholder=tr("gates.run.change_placeholder")
        )
        controls.addWidget(self.change_edit, 1)
        self.run_button = make_button(tr("gates.run.start"), "primary", self._start, parent=self, object_name="gatesRunButton")
        controls.addWidget(self.run_button)
        self.cancel_button = make_button(tr("gates.run.cancel"), "outlined", self.cancel_requested.emit, parent=self, object_name="gatesRunCancel")
        self.cancel_button.setVisible(False)
        controls.addWidget(self.cancel_button)
        layout.addLayout(controls)

        self.progress_label = make_label("", "body_small", parent=self)
        self.progress_label.setVisible(False)
        layout.addWidget(self.progress_label)
        self.progress_bar = make_progress(self)
        self.progress_bar.setVisible(False)
        layout.addWidget(self.progress_bar)
        self.status_label = make_label("", "body_small", parent=self, wrap=True)
        self.status_label.setVisible(False)
        layout.addWidget(self.status_label)
        self.results_table = QTableWidget(0, 4, self)
        self.results_table.setHorizontalHeaderLabels(
            [tr("gates.result.gate"), tr("gates.result.status"), tr("gates.result.exit"), tr("gates.result.message")]
        )
        self.results_table.horizontalHeader().setStretchLastSection(True)
        self.results_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.results_table, 1)

        history_header = QHBoxLayout()
        history_header.addWidget(make_label(tr("gates.reports.title"), "title_small", parent=self), 1)
        self.refresh_reports_button = make_button(tr("gates.action.refresh"), "ghost", self.refresh_reports_requested.emit, parent=self)
        self.view_report_button = make_button(tr("gates.reports.view"), "tonal", self._view_selected_report, parent=self)
        history_header.addWidget(self.view_report_button)
        history_header.addWidget(self.refresh_reports_button)
        layout.addLayout(history_header)
        self.reports_list = QListWidget(self)
        metrics.fixed_height(self.reports_list, 110)
        layout.addWidget(self.reports_list)

    def _start(self) -> None:
        if self._running:
            return
        self.run_requested.emit(
            str(self.stage_combo.currentData() or "review"),
            str(self.tier_combo.currentData() or "normal"),
            self.change_edit.text().strip(),
        )

    def set_running(self, running: bool) -> None:
        self._running = bool(running)
        self.run_button.setEnabled(not self._running)
        self.cancel_button.setVisible(self._running)
        self.progress_bar.setVisible(self._running)
        self.progress_bar.setRange(0, 0)
        self.progress_label.setVisible(self._running)
        if self._running:
            self.status_label.setVisible(False)
            self.results_table.setRowCount(0)
            self.progress_label.setText(tr("gates.run.running"))

    def set_progress(self, payload: object) -> None:
        if not isinstance(payload, dict):
            return
        gate = str(payload.get("gate") or payload.get("target") or "")
        status = str(payload.get("status") or "")
        step = payload.get("step")
        total = payload.get("total")
        if step is not None and total is not None:
            self.progress_bar.setRange(0, int(total))
            self.progress_bar.setValue(int(step))
        self.progress_label.setText(tr("gates.run.progress", gate=gate, status=status))

    def set_result(self, payload: dict[str, Any]) -> None:
        self.set_running(False)
        status = str(payload.get("status") or "error")
        summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else (payload.get("report") or {}).get("summary") or {}
        report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
        gates = report.get("gates") if isinstance(report.get("gates"), list) else []
        self.results_table.setRowCount(len(gates))
        for row, gate in enumerate(gates):
            if not isinstance(gate, dict):
                continue
            self.results_table.setItem(row, 0, QTableWidgetItem(str(gate.get("id") or "")))
            self.results_table.setItem(row, 1, QTableWidgetItem(str(gate.get("status") or "")))
            self.results_table.setItem(row, 2, QTableWidgetItem(str(gate.get("exit_code", ""))))
            message = str(gate.get("message") or "")
            diagnostics = gate.get("diagnostics") or []
            for item in diagnostics:
                if isinstance(item, dict) and item.get("message"):
                    message = f"{message} {item['message']}".strip()
            self.results_table.setItem(row, 3, QTableWidgetItem(message))
        path = str(payload.get("report_path") or "")
        text = tr(
            "gates.run.done",
            status=status,
            passed=summary.get("passed", 0),
            failed=summary.get("failed", 0),
            skipped=summary.get("skipped", 0),
            path=path or "-",
        )
        if status == "cancelled":
            text = tr("gates.run.cancelled")
        elif payload.get("errors"):
            text = f"{text} · {'; '.join(str(e) for e in payload.get('errors') or [])}"
        self.status_label.setText(text)
        self.status_label.setVisible(True)
        set_label_color(self.status_label, "")
        if status in ("blocked", "error"):
            self.status_label.setStyleSheet("color: #BA1A1A;")
        else:
            self.status_label.setStyleSheet("")

    def set_error(self, message: str) -> None:
        self.set_running(False)
        self.status_label.setText(message)
        self.status_label.setVisible(True)
        self.status_label.setStyleSheet("color: #BA1A1A;")

    def set_reports(self, reports: list[dict[str, Any]]) -> None:
        self.reports_list.clear()
        for report in reports:
            if not isinstance(report, dict):
                continue
            item = QListWidgetItem(
                tr(
                    "gates.reports.item",
                    stage=report.get("stage") or "-",
                    status=report.get("status") or "-",
                    time=format_display_time(report.get("completed_at")),
                    path=report.get("path") or "",
                )
            )
            item.setData(Qt.ItemDataRole.UserRole, str(report.get("path") or ""))
            self.reports_list.addItem(item)

    def _view_selected_report(self) -> None:
        item = self.reports_list.currentItem()
        if item is not None:
            path = str(item.data(Qt.ItemDataRole.UserRole) or "")
            if path:
                self.report_view_requested.emit(path)

    def show_report(self, payload: dict[str, Any]) -> None:
        if str(payload.get("status") or "") == "blocked":
            self.set_error("; ".join(str(e) for e in (payload.get("errors") or [tr("common.unknown_error")])))
            return
        report = payload.get("report") if isinstance(payload.get("report"), dict) else {}
        self.set_result({"status": (report.get("summary") or {}).get("status"), "report": report, "summary": report.get("summary") or {}, "report_path": payload.get("path")})
