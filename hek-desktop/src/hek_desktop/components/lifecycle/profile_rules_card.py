"""Compact profile rule summary card (used for Simple and Legacy)."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...theme import M3, icon_font
from ...ui.style import make_label, set_label_color
from .profile_badge import ProfileBadge, normalize_profile


class ProfileRulesCard(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._profile = "legacy"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.title_label = make_label("", "title_medium", parent=self)
        header.addWidget(self.title_label)
        header.addStretch(1)
        self.badge = ProfileBadge("legacy", self)
        header.addWidget(self.badge)
        layout.addLayout(header)

        self.hint_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.hint_label)
        self._rows: list[tuple[QLabel, QLabel]] = []
        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    def set_profile(self, profile: str) -> None:
        self._profile = normalize_profile(profile)
        self.badge.set_profile(self._profile)
        self._render()

    def _rule_keys(self) -> list[str]:
        if self._profile == "legacy":
            return ["workflow.rules.legacy_1", "workflow.rules.legacy_2"]
        return [
            f"workflow.rules.{self._profile}_1",
            f"workflow.rules.{self._profile}_2",
            f"workflow.rules.{self._profile}_3",
        ]

    def _render(self) -> None:
        self.title_label.setText(tr("workflow.rules.title"))
        self.hint_label.setText(tr(f"workflow.rules.{self._profile}_hint"))
        layout = self.layout()
        while len(self._rows) < 3:
            row_widget = QWidget(self)
            row_layout = QHBoxLayout(row_widget)
            row_layout.setContentsMargins(0, 0, 0, 0)
            row_layout.setSpacing(8)
            icon = QLabel("check_small", row_widget)
            icon.setFont(icon_font(16))
            icon.setFixedWidth(18)
            set_label_color(icon, M3["primary"])
            text = make_label("", "body_small", parent=row_widget, wrap=True)
            row_layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
            row_layout.addWidget(text, 1)
            layout.addWidget(row_widget)
            self._rows.append((icon, text))
        keys = self._rule_keys()
        for index, (icon, text) in enumerate(self._rows):
            widget = text.parentWidget()
            if index < len(keys):
                icon.setText("check_small")
                text.setText(tr(keys[index]))
                if widget is not None:
                    widget.setVisible(True)
            elif widget is not None:
                widget.setVisible(False)

    def retranslate(self, *_args: object) -> None:
        self._render()
