"""Selectable workflow profile cards (simple / standard / strict)."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QRadioButton,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3, icon_font
from ...ui.style import make_label, repolish, set_chip_tone, set_label_color

PROFILE_IDS = ("simple", "standard", "strict")
PROFILE_SCHEMAS = {
    "simple": "harness-quick",
    "standard": "harness-engineering",
    "strict": "harness-engineering",
}


class _ProfileCard(QFrame):
    def __init__(self, profile: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.profile = profile
        self.setObjectName("workflowProfileCard")
        self.setProperty("profileId", profile)
        self.setProperty("selected", False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setSizePolicy(self.sizePolicy().horizontalPolicy(), self.sizePolicy().verticalPolicy())

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)

        top = QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        self.indicator = QLabel("radio_button_unchecked", self)
        self.indicator.setFont(icon_font(18))
        self.indicator.setFixedWidth(20)
        set_label_color(self.indicator, M3["on_surface_variant"])
        top.addWidget(self.indicator, 0, Qt.AlignmentFlag.AlignVCenter)

        self.radio = QRadioButton(self)
        self.radio.setObjectName(f"workflowProfileRadio_{profile}")
        self.radio.setText("")
        self.radio.setCursor(Qt.CursorShape.PointingHandCursor)
        self.radio.setAccessibleName("")
        top.addWidget(self.radio)
        self.title_label = make_label("", "title_small", parent=self)
        top.addWidget(self.title_label)
        self.badge_label = make_label("", "label_small", parent=self)
        self.badge_label.setVisible(False)
        set_chip_tone(self.badge_label, "info")
        top.addWidget(self.badge_label)
        top.addStretch(1)
        layout.addLayout(top)

        self.desc_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.desc_label)
        self.meta_label = make_label(
            "", "label_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.meta_label)

    def mousePressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        self.radio.setChecked(True)
        super().mousePressEvent(event)  # type: ignore[arg-type]

    def set_selected(self, selected: bool) -> None:
        self.setProperty("selected", bool(selected))
        self.indicator.setText(
            "radio_button_checked" if selected else "radio_button_unchecked"
        )
        set_label_color(
            self.indicator, M3["primary"] if selected else M3["on_surface_variant"]
        )
        repolish(self)

    def retranslate(self) -> None:
        self.title_label.setText(tr(f"workflow.profile.{self.profile}.title"))
        self.desc_label.setText(tr(f"workflow.profile.{self.profile}.desc"))
        self.meta_label.setText(tr(f"workflow.profile.{self.profile}.meta"))
        badge_key = f"workflow.profile.{self.profile}.badge"
        badge_text = tr(badge_key)
        self.badge_label.setText(badge_text if badge_text != badge_key else "")
        self.badge_label.setVisible(bool(self.badge_label.text()))
        self.radio.setAccessibleName(tr(f"workflow.profile.{self.profile}.title"))


class WorkflowProfileSelector(QWidget):
    """Three-card exclusive selector for the requirement workflow profile."""

    profile_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._selected = "standard"
        self._cards: dict[str, _ProfileCard] = {}
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)
        for profile in PROFILE_IDS:
            card = _ProfileCard(profile, self)
            self._cards[profile] = card
            self._group.addButton(card.radio)
            card.radio.toggled.connect(
                lambda checked, name=profile: self._on_toggled(name, bool(checked))
            )
            layout.addWidget(card)
        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()
        self.set_selected_profile("standard", emit=False)

    @property
    def selected_profile(self) -> str:
        return self._selected

    def card(self, profile: str) -> _ProfileCard:
        return self._cards[profile]

    def set_selected_profile(self, profile: str, *, emit: bool = True) -> None:
        value = profile if profile in PROFILE_IDS else "standard"
        changed = value != self._selected
        self._selected = value
        for name, card in self._cards.items():
            selected = name == value
            card.radio.blockSignals(True)
            card.radio.setChecked(selected)
            card.radio.blockSignals(False)
            card.set_selected(selected)
        if emit and changed:
            self.profile_changed.emit(value)

    def _on_toggled(self, profile: str, checked: bool) -> None:
        if checked and profile != self._selected:
            self.set_selected_profile(profile)

    def retranslate(self, *_args: object) -> None:
        for card in self._cards.values():
            card.retranslate()
