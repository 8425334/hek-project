"""Shared compact tag helpers for environment tag rows."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QWidget

from ..ui.spinner import RingSpinner
from ..ui.style import make_label
from .tool_icons import tool_pixmap

TAG_ICON_SIZE = 14


def make_tag_label(text: str, parent: QWidget, tooltip: str = "") -> QLabel:
    tag = make_label(text, "label_medium", parent=parent)
    tag.setObjectName("envTag")
    if tooltip:
        tag.setToolTip(tooltip)
    return tag


def tag_text(widget: QWidget) -> str:
    """Return the logical, accessible tag text (icon tags hide the tool name)."""
    getter = getattr(widget, "tag_text", None)
    if callable(getter):
        return str(getter())
    if hasattr(widget, "property"):
        value = widget.property("tagText")
        if isinstance(value, str) and value:
            return value
    if hasattr(widget, "text"):
        return str(widget.text())
    return ""


class _IconLabel(QLabel):
    def __init__(self, tool_key: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("envToolIcon")
        self.setFixedSize(TAG_ICON_SIZE, TAG_ICON_SIZE)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setPixmap(tool_pixmap(tool_key, TAG_ICON_SIZE))


class ToolTag(QFrame):
    """Detected tool tag: brand icon plus version or status text."""

    def __init__(
        self,
        tool_key: str,
        name: str,
        status_text: str,
        parent: QWidget | None = None,
        tooltip: str = "",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("envToolTag")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.tool_key = tool_key
        self.name = name
        self.status_text = status_text
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.setSpacing(5)
        self.icon_label = _IconLabel(tool_key, self)
        self.text_label = make_label(status_text, "label_medium", parent=self)
        self.text_label.setObjectName("envToolText")
        layout.addWidget(self.icon_label)
        layout.addWidget(self.text_label)
        if tooltip:
            self.setToolTip(tooltip)
        self.setAccessibleName(f"{name} {status_text}")

    def tag_text(self) -> str:
        return f"{self.name} {self.status_text}"

    def text(self) -> str:
        return self.status_text


class LoadingTag(QFrame):
    """Environment icon tag with an inline mini spinner while detecting."""

    def __init__(self, tool_key: str, name: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("envLoadingTag")
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.tool_key = tool_key
        self.name = name
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 2, 8, 2)
        layout.setSpacing(4)
        self.icon_label = _IconLabel(tool_key, self)
        self.spinner = RingSpinner(12, 2.0, self)
        self.spinner.start()
        layout.addWidget(self.icon_label)
        layout.addWidget(self.spinner)
        self.setToolTip(name)
        self.setAccessibleName(name)

    def tag_text(self) -> str:
        return self.name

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
