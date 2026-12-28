"""Reusable page and section headers."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QHBoxLayout, QPushButton, QVBoxLayout, QWidget

from ..theme import M3
from ..ui.style import make_label


class PageHeader(QWidget):
    """Title + subtitle on the left, icon actions aligned top-right."""

    def __init__(self, parent: QWidget | None = None, *, spacing: int = 8) -> None:
        super().__init__(parent)
        self.title_label = make_label("", "headline_medium", parent=self)
        self.subtitle_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self
        )
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(4)
        titles.addWidget(self.title_label)
        titles.addWidget(self.subtitle_label)

        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(spacing)
        self._layout.addLayout(titles, 1)

    def set_titles(self, title: str, subtitle: str = "") -> None:
        self.title_label.setText(title)
        self.subtitle_label.setText(subtitle)

    def add_action(self, button: QPushButton) -> None:
        self._layout.addWidget(button, 0, Qt.AlignmentFlag.AlignTop)


class SectionHeader(QWidget):
    """Section title on the left with an optional trailing action button."""

    def __init__(self, title: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.title_label = make_label(title, "title_medium", parent=self)
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(0, 4, 0, 0)
        self._layout.setSpacing(8)
        self._layout.addWidget(self.title_label)
        self._layout.addStretch(1)

    def add_action(self, button: QPushButton) -> None:
        self._layout.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)

    def add_meta(self, widget: QWidget) -> None:
        """Add descriptive text next to the section title, before the stretch."""
        self._layout.insertWidget(self._layout.count() - 1, widget, 0, Qt.AlignmentFlag.AlignVCenter)
