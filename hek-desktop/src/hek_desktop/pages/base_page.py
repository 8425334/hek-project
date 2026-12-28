"""Base class shared by all stack pages."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QWidget

from ..i18n import language_manager
from ..theme import theme_manager
from ..navigation import Navigator


class Page(QWidget):
    def __init__(self, navigator: Navigator, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.navigator = navigator
        language_manager.language_changed.connect(self.retranslate)
        theme_manager.theme_changed.connect(self.retranslate)

    def on_enter(self, **kwargs: Any) -> None:
        """Called by the Navigator right after this page becomes visible."""

    def on_leave(self) -> None:
        """Called by the Navigator right before another page becomes visible."""

    def retranslate(self, *_args: object) -> None:
        """Refresh all visible texts after a language change."""
