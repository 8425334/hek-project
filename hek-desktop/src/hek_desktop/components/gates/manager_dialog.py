"""Project gates management dialog (custom gates + overrides + runs)."""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QHBoxLayout, QTabWidget, QVBoxLayout, QWidget

from ...i18n import tr
from ...ui import metrics
from ...ui.style import apply_style, make_button, make_label
from .panel import GatesConfigPanel
from .run_panel import GatesRunPanel


class GatesManagerDialog(QDialog):
    def __init__(self, parent: QWidget | None, *, project_name: str = "") -> None:
        super().__init__(parent)
        self.setObjectName("gatesManagerDialog")
        self.setModal(True)
        min_w, min_h = metrics.px(920), metrics.px(640)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            min_w = min(min_w, max(metrics.px(480), available.width() - metrics.px(48)))
            min_h = min(min_h, max(metrics.px(360), available.height() - metrics.px(48)))
        self.setMinimumSize(min_w, min_h)
        self.resize(min(metrics.px(1020), min_w), min(metrics.px(720), min_h))
        apply_style(self)
        root = QVBoxLayout(self)
        metrics.margins(root, 24, 20, 24, 18)
        metrics.spacing(root, 10)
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
