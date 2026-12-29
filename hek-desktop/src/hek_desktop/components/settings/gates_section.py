"""Settings section for global general gates defaults (Desktop GUI only)."""

from __future__ import annotations

from PySide6.QtWidgets import QVBoxLayout, QWidget

from ...i18n import tr
from ...ui import metrics
from ...ui.style import make_label
from ..gates.panel import GatesConfigPanel


class GatesSettingsSection(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        metrics.margins(layout, 24, 16, 24, 24)
        metrics.spacing(layout, 10)
        self.heading_label = make_label(tr("gates.settings.heading"), "title_medium", parent=self)
        self.hint_label = make_label(tr("gates.settings.hint"), "body_small", parent=self, wrap=True)
        layout.addWidget(self.heading_label)
        layout.addWidget(self.hint_label)
        self.panel = GatesConfigPanel(self, project_mode=False, combo_size="small")
        layout.addWidget(self.panel, 1)

    def retranslate(self, *_args: object) -> None:
        self.heading_label.setText(tr("gates.settings.heading"))
        self.hint_label.setText(tr("gates.settings.hint"))
