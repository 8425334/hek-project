"""Generic loading / empty / error state views used inside pages."""

from __future__ import annotations

from PySide6.QtCore import Signal, Qt
from PySide6.QtWidgets import QVBoxLayout, QWidget

from ..theme import M3
from ..ui.style import make_button, make_label, make_notice, make_progress


class LoadingState(QWidget):
    def __init__(self, caption: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addStretch(1)
        self.progress = make_progress(self)
        layout.addWidget(self.progress, 0, Qt.AlignmentFlag.AlignHCenter)
        self.label = make_label(
            caption,
            "body_medium",
            color=M3["on_surface_variant"],
            parent=self,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        layout.addWidget(self.label)
        layout.addStretch(1)

    def set_text(self, text: str) -> None:
        self.label.setText(text)


class ErrorState(QWidget):
    retry_requested = Signal()

    def __init__(
        self,
        message: str = "",
        retry_text: str = "",
        parent: QWidget | None = None,
        *,
        retry_object_name: str | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(16)
        layout.addStretch(1)
        self.message_label = make_notice(message, "error", self)
        self.message_label.setMaximumWidth(560)
        layout.addWidget(self.message_label, 0, Qt.AlignmentFlag.AlignHCenter)
        self.retry_button = make_button(
            retry_text,
            "primary",
            self.retry_requested.emit,
            parent=self,
            object_name=retry_object_name,
        )
        layout.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)

    def set_message(self, text: str) -> None:
        self.message_label.setText(text)

    def set_retry_text(self, text: str) -> None:
        self.retry_button.setText(text)


class EmptyState(QWidget):
    action_requested = Signal()

    def __init__(
        self,
        title: str = "",
        hint: str = "",
        *,
        action_text: str | None = None,
        action_object_name: str | None = None,
        title_role: str = "title_large",
        title_color: str | None = None,
        hint_role: str = "body_medium",
        hint_color: str | None = M3["on_surface_variant"],
        spacing: int = 12,
        top_margin: int = 0,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, top_margin, 0, 0)
        layout.setSpacing(spacing)
        layout.addStretch(1)
        self.title_label = make_label(
            title,
            title_role,
            color=title_color,
            parent=self,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        self.hint_label = make_label(
            hint,
            hint_role,
            color=hint_color,
            parent=self,
            align=Qt.AlignmentFlag.AlignCenter,
            wrap=True,
        )
        layout.addWidget(self.title_label)
        layout.addWidget(self.hint_label)
        self.action_button = None
        if action_text is not None:
            layout.addSpacing(8)
            self.action_button = make_button(
                action_text,
                "primary",
                self.action_requested.emit,
                parent=self,
                object_name=action_object_name,
            )
            layout.addWidget(self.action_button, 0, Qt.AlignmentFlag.AlignHCenter)
        layout.addStretch(1)

    def set_title(self, text: str) -> None:
        self.title_label.setText(text)

    def set_hint(self, text: str) -> None:
        self.hint_label.setText(text)

    def set_action_text(self, text: str) -> None:
        if self.action_button is not None:
            self.action_button.setText(text)
