"""Compact horizontal info card with captioned fields."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QSizePolicy, QVBoxLayout, QWidget

from ..i18n import tr
from ..theme import M3
from ..ui.style import make_label, repolish, set_chip_tone


class InfoField:
    """A caption + value pair inside an :class:`InfoCard`."""

    def __init__(
        self,
        caption_key: str,
        value_role: str,
        parent: QWidget,
        *,
        wrap: bool = False,
    ) -> None:
        self.caption_key = caption_key
        self.caption = make_label(
            tr(caption_key), "body_small", color=M3["on_surface_variant"], parent=parent
        )
        self.value = make_label("-", value_role, parent=parent, wrap=wrap)
        self.column = QVBoxLayout()
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(1)
        self.column.addWidget(self.caption)
        self.column.addWidget(self.value)
        self._tag: QLabel | None = None
        self._value_row: QHBoxLayout | None = None

    @property
    def tag(self) -> QLabel | None:
        return self._tag

    def set_tag(self, text: str = "", tone: str = "neutral", tooltip: str = "") -> None:
        """Show an unfilled status tag next to the value (created lazily)."""
        if self._tag is None:
            parent = self.value.parentWidget()
            self.column.removeWidget(self.value)
            self._value_row = QHBoxLayout()
            self._value_row.setContentsMargins(0, 0, 0, 0)
            self._value_row.setSpacing(6)
            self._value_row.addWidget(self.value)
            self._tag = make_label("", "label_medium", parent=parent)
            self._tag.setObjectName("statusTag")
            self._value_row.addWidget(self._tag, 0, Qt.AlignmentFlag.AlignVCenter)
            self._value_row.addStretch(1)
            self.column.addLayout(self._value_row)
        self._tag.setText(text)
        self._tag.setToolTip(tooltip)
        self._tag.setProperty("statusTagTone", tone or "neutral")
        self._tag.setVisible(bool(text))
        repolish(self._tag)

    def clear_tag(self) -> None:
        if self._tag is None:
            return
        self._tag.setText("")
        self._tag.setToolTip("")
        self._tag.setProperty("statusTagTone", "neutral")
        self._tag.setVisible(False)
        repolish(self._tag)

    def retranslate(self) -> None:
        self.caption.setText(tr(self.caption_key))

    def set_value(self, text: str) -> None:
        self.value.setText(text)

    def set_chip_tone(self, tone: str) -> None:
        self.value.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred)
        set_chip_tone(self.value, tone)

    def set_chip(self, background: str, foreground: str) -> None:
        from ..ui.style import m3_role_for

        pairs = {
            ("success_container", "on_success_container"): "success",
            ("warning_container", "on_warning_container"): "warning",
            ("error_container", "on_error_container"): "danger",
            ("primary_container", "on_primary_container"): "info",
            ("surface_container_high", "on_surface_variant"): "neutral",
        }
        tone = pairs.get(
            (m3_role_for(background), m3_role_for(foreground)), "neutral"
        )
        self.set_chip_tone(tone)

    def clear_chip(self) -> None:
        self.value.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Preferred)
        self.value.setProperty("chipTone", "")
        if self.value.styleSheet():
            self.value.setStyleSheet("")
        from ..ui.style import repolish

        repolish(self.value)


class InfoCard(QFrame):
    def __init__(self, parent: QWidget | None = None, *, spacing: int = 24) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self._layout = QHBoxLayout(self)
        self._layout.setContentsMargins(16, 12, 16, 12)
        self._layout.setSpacing(spacing)
        self._fields: dict[str, InfoField] = {}

    def add_field(
        self,
        name: str,
        caption_key: str,
        value_role: str = "body_medium",
        *,
        stretch: int = 1,
        wrap: bool = False,
    ) -> InfoField:
        field = InfoField(caption_key, value_role, self, wrap=wrap)
        self._layout.addLayout(field.column, stretch)
        self._fields[name] = field
        return field

    def field(self, name: str) -> InfoField:
        return self._fields[name]

    def add_trailing(
        self,
        widget: QWidget,
        *,
        alignment: Qt.AlignmentFlag = Qt.AlignmentFlag.AlignVCenter,
        stretch: int = 0,
    ) -> None:
        self._layout.addWidget(widget, stretch, alignment)

    def set_values(self, values: dict[str, str]) -> None:
        for name, value in values.items():
            self._fields[name].set_value(value)

    def reset(self) -> None:
        for field in self._fields.values():
            field.clear_chip()
            field.clear_tag()
            field.set_value("-")

    def retranslate(self) -> None:
        for field in self._fields.values():
            field.retranslate()
