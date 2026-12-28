"""Shared compact tag helpers for environment tag rows."""

from __future__ import annotations

from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QWidget

from ..theme import M3
from ..ui.spinner import RingSpinner
from ..ui.style import make_label

def make_tag_label(text: str, parent: QWidget, tooltip: str = "") -> QLabel:
    tag = make_label(text, "label_medium", parent=parent)
    tag.setObjectName("envTag")
    if tooltip:
        tag.setToolTip(tooltip)
    return tag


class LoadingTag(QFrame):
    """Environment name tag with an inline mini spinner while detecting."""

    def __init__(self, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("envLoadingTag")
        self.name = name
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.setSpacing(4)
        self.name_label = make_label(name, "label_medium", parent=self)
        self.spinner = RingSpinner(12, 2.0, self)
        self.spinner.start()
        layout.addWidget(self.name_label)
        layout.addWidget(self.spinner)

    def text(self) -> str:
        return self.name

    def stop(self) -> None:
        self.spinner.stop()


def clear_layout(layout: QHBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            stop = getattr(widget, "stop", None)
            if callable(stop):
                stop()
            widget.deleteLater()
