"""Workspace settings section: guidance pointing to the overview header settings entry."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QVBoxLayout, QWidget

from ...i18n import tr
from ...ui.style import make_label, make_notice


class WorkspaceSettingsSection(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(12)

        self.heading_label = make_label(
            tr("settings.workspace_heading"), "title_medium", parent=self
        )
        layout.addWidget(self.heading_label)

        card = QFrame(self)
        card.setObjectName("card")
        card.setMaximumWidth(680)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 16, 20, 16)
        card_layout.setSpacing(10)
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
