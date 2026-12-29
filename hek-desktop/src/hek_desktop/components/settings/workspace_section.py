"""Workspace settings section: guidance pointing to the overview header settings entry."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QVBoxLayout, QWidget

from ...i18n import tr
from ...ui import metrics
from ...ui.style import make_label, make_notice


class WorkspaceSettingsSection(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        metrics.margins(layout, 24, 16, 24, 24)
        metrics.spacing(layout, 12)

        self.heading_label = make_label(
            tr("settings.workspace_heading"), "title_medium", parent=self
        )
        layout.addWidget(self.heading_label)

        card = QFrame(self)
        card.setObjectName("card")
        metrics.max_width(card, 680)
        card_layout = QVBoxLayout(card)
        metrics.margins(card_layout, 20, 16, 20, 16)
        metrics.spacing(card_layout, 10)
        self.card_title = make_label(tr("settings.card_workspace"), "title_small", parent=card)
        card_layout.addWidget(self.card_title)
        self.notice_label = make_notice(tr("settings.workspace_notice"), "info", card)
        card_layout.addWidget(self.notice_label)
        layout.addWidget(card)
        layout.addStretch(1)

    def retranslate(self, *_args: object) -> None:
        self.heading_label.setText(tr("settings.workspace_heading"))
        self.card_title.setText(tr("settings.card_workspace"))
        self.notice_label.setText(tr("settings.workspace_notice"))
