"""Workflow profile chip used by requirement views."""

from __future__ import annotations

from PySide6.QtWidgets import QLabel, QWidget

from ...i18n import language_manager, tr
from ...theme import make_font
from ...ui.style import repolish

PROFILE_IDS = ("simple", "standard", "strict")
PROFILE_TONES = {
    "simple": "success",
    "standard": "info",
    "strict": "warning",
    "legacy": "neutral",
}


def normalize_profile(value: object) -> str:
    profile = str(value or "").strip().lower()
    return profile if profile in PROFILE_IDS else "legacy"


class ProfileBadge(QLabel):
    """Small outlined chip showing the pinned workflow profile."""

    def __init__(
        self, profile: str = "legacy", parent: QWidget | None = None
    ) -> None:
        super().__init__(parent)
        self._profile = "legacy"
        self.setObjectName("statusTag")
        self.setFont(make_font("label_medium"))
        language_manager.language_changed.connect(self.retranslate)
        self.set_profile(profile)

    @property
    def profile(self) -> str:
        return self._profile

    def set_profile(self, profile: str) -> None:
        self._profile = normalize_profile(profile)
        self.setProperty("statusTagTone", PROFILE_TONES.get(self._profile, "neutral"))
        self.setText(self._text())
        repolish(self)

    def _text(self) -> str:
        if self._profile == "legacy":
            return tr("workflow.profile.legacy_chip")
        return tr(f"workflow.profile.{self._profile}_chip")

    def retranslate(self, *_args: object) -> None:
        self.setText(self._text())
