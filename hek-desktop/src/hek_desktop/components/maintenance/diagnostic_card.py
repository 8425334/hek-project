"""Diagnostic finding card with a copyable remedy."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...i18n import tr
from ...services.core_i18n import localize_diagnostic
from ...theme import M3
from ...ui.style import make_icon_button, make_label

_SEVERITY_KEYS = {
    "repairable": "maintenance.severity_repairable",
    "manual": "maintenance.severity_manual",
    "informational": "maintenance.severity_informational",
    "blocked": "maintenance.severity_blocked",
}
_SEVERITY_COLORS = {
    "repairable": "primary",
    "manual": "error",
    "informational": "on_surface_variant",
    "blocked": "error",
}


class DiagnosticCard(QFrame):
    remedy_copy_requested = Signal(str)

    def __init__(self, finding: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.finding = dict(finding)
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(4)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        severity = str(finding.get("severity") or "informational")
        self.severity_label = make_label("", "label_medium", parent=self)
        header.addWidget(self.severity_label)
        code = str(finding.get("code") or "")
        area = str(finding.get("area") or "")
        meta = " · ".join(part for part in (code, area) if part)
        self.code_label = make_label(meta, "body_small", color=M3["on_surface_variant"], parent=self)
        header.addWidget(self.code_label)
        header.addStretch(1)
        layout.addLayout(header)

        message = str(finding.get("message") or finding.get("id") or "")
        self.message_label = make_label(
            localize_diagnostic(finding) or message,
            "body_medium",
            parent=self,
            wrap=True,
        )
        layout.addWidget(self.message_label)

        self.remedy_text = str(finding.get("remedy") or "").strip()
        self.remedy_label: QLabel | None = None
        self.copy_button = None
        if self.remedy_text:
            remedy_row = QHBoxLayout()
            remedy_row.setContentsMargins(0, 0, 0, 0)
            remedy_row.setSpacing(6)
            self.remedy_label = make_label(
                self.remedy_text,
                "body_small",
                color=M3["on_surface_variant"],
                parent=self,
                wrap=True,
            )
            remedy_row.addWidget(self.remedy_label, 1)
            self.copy_button = make_icon_button(
                "content_copy",
                tr("maintenance.copy_remedy"),
                lambda: self.remedy_copy_requested.emit(self.remedy_text),
                parent=self,
                object_name="diagnosticCopyButton",
            )
            remedy_row.addWidget(self.copy_button)
            layout.addLayout(remedy_row)
        self.retranslate()

    def retranslate(self, *_args: object) -> None:
        raw_message = str(self.finding.get("message") or self.finding.get("id") or "")
        self.message_label.setText(localize_diagnostic(self.finding) or raw_message)
        severity = str(self.finding.get("severity") or "informational")
        key = _SEVERITY_KEYS.get(severity, "maintenance.severity_unknown")
        self.severity_label.setText(tr(key))
        color_role = _SEVERITY_COLORS.get(severity, "on_surface_variant")
        from ...ui.style import set_label_color

        set_label_color(self.severity_label, M3[color_role])
        if self.copy_button is not None:
            self.copy_button.setToolTip(tr("maintenance.copy_remedy"))
            self.copy_button.setAccessibleName(tr("maintenance.copy_remedy"))


__all__ = ["DiagnosticCard"]
