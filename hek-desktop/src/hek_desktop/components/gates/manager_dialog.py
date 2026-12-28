"""Project gates management dialog (custom gates + overrides + runs)."""

from __future__ import annotations

from PySide6.QtWidgets import QDialog, QHBoxLayout, QTabWidget, QVBoxLayout, QWidget

from ...i18n import tr
from ...ui.style import apply_style, make_button, make_label
from .panel import GatesConfigPanel
from .run_panel import GatesRunPanel


class GatesManagerDialog(QDialog):
    def __init__(self, parent: QWidget | None, *, project_name: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("gatesManagerDialog")
        self.setModal(True)
        self.setMinimumSize(920, 640)
        self.resize(1020, 720)
        apply_style(self)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 18)
        root.setSpacing(10)
        self.title_label = make_label(tr("gates.dialog.title"), "headline_small", parent=self)
        self.subtitle_label = make_label(
            tr("gates.dialog.subtitle", project=project_name) if project_name else tr("gates.dialog.subtitle_generic"),
            "body_small",
            parent=self,
            wrap=True,
        )
        root.addWidget(self.title_label)
        root.addWidget(self.subtitle_label)
        self.tabs = QTabWidget(self)
        self.config_panel = GatesConfigPanel(self, project_mode=True)
        self.run_panel = GatesRunPanel(self)
        self.tabs.addTab(self.config_panel, tr("gates.tab.config"))
        self.tabs.addTab(self.run_panel, tr("gates.tab.run"))
        root.addWidget(self.tabs, 1)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.close_button = make_button(tr("common.close"), "ghost", self.accept, parent=self, object_name="gatesManagerClose")
        actions.addWidget(self.close_button)
        root.addLayout(actions)
