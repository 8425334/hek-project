"""Horizontal step indicator for the onboarding wizard."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLabel, QWidget

from ...i18n import tr
from ...theme import M3, icon_font
from ...ui import metrics
from ...ui.style import make_label, set_label_color

STEP_KEYS = (
    "onboarding.step_configure",
    "onboarding.step_review",
    "onboarding.step_result",
)


class OnboardingStepper(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._current = 0
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(layout, 8)
        self.labels: list[QLabel] = []
        for index, _key in enumerate(STEP_KEYS):
            label = make_label("", "label_large", parent=self)
            self.labels.append(label)
            layout.addWidget(label)
            if index < len(STEP_KEYS) - 1:
                arrow = QLabel("chevron_right", self)
                arrow.setFont(icon_font(18))
                arrow.setProperty("m3Color", "outline")
                layout.addWidget(arrow)
        layout.addStretch(1)
        self.retranslate()
        self.set_current(0)

    def set_current(self, index: int) -> None:
        self._current = index
        self._apply_style()

    def _apply_style(self) -> None:
        for index, label in enumerate(self.labels):
            if index == self._current:
                color = M3["primary"]
            elif index < self._current:
                color = M3["on_surface"]
            else:
                color = M3["on_surface_variant"]
            set_label_color(label, color)

    def retranslate(self, *_args: object) -> None:
        for index, (label, key) in enumerate(zip(self.labels, STEP_KEYS)):
            label.setText(f"{index + 1}. {tr(key)}")
