"""Read-only agent output viewer components.

The structured agent runtime emits typed events; Desktop renders their raw text
through :class:`OutputLogView` (a read-only plain-text log) hosted by
:class:`OutputLogPanel` when a header/expand control is needed. These widgets
never spawn processes, emulate a terminal, or accept terminal input.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QFont, QTextCursor
from PySide6.QtWidgets import (
    QHBoxLayout,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..i18n import language_manager, tr
from ..theme import M3, current_families, current_scale
from ..ui import metrics
from ..ui.style import make_icon_button, make_label


class OutputLogView(QPlainTextEdit):
    """Read-only scrollable log view for structured agent output."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("agentOutputLog")
        self.setReadOnly(True)
        self.setUndoRedoEnabled(False)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMaximumBlockCount(5000)
        self.setAccessibleName(tr("workflow.agent.output_log"))

        font = QFont()
        cjk_fallback = [str(name) for name in current_families() if name != "sans-serif"]
        font.setFamilies(
            [
                "Cascadia Mono",
                "JetBrains Mono",
                "Consolas",
                "DejaVu Sans Mono",
                "Courier New",
                *cjk_fallback,
                "Segoe UI Symbol",
                "Segoe UI Emoji",
                "monospace",
            ]
        )
        font.setStyleHint(QFont.StyleHint.Monospace)
        font.setPixelSize(max(1, int(round(13 * current_scale()))))
        font.setWeight(QFont.Weight.Medium)
        self.setFont(font)

    def append_text(self, text: str) -> None:
        payload = str(text or "")
        if not payload:
            return
        normalized = payload.replace("\r\n", "\n").replace("\r", "\n")
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.setTextCursor(cursor)
        self.insertPlainText(normalized)
        cursor = self.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.setTextCursor(cursor)
        scrollbar = self.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(scrollbar.maximum())

    def set_text(self, text: str) -> None:
        normalized = str(text or "").replace("\r\n", "\n").replace("\r", "\n")
        self.setPlainText(normalized)
        scrollbar = self.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(scrollbar.maximum())

    def text(self) -> str:
        return self.toPlainText()


class OutputLogPanel(QWidget):
    """Reusable log panel with optional header and expand/collapse control."""

    expand_toggled = Signal(bool)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        show_header: bool = True,
        title: str = "",
        subtitle: str = "",
    ) -> None:
        super().__init__(parent)
        self._expanded = False
        self._show_header = bool(show_header)
        self._expand_visible = bool(show_header)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(layout, 6)

        self.title_label = make_label(title, "title_small", parent=self)
        self.subtitle_label = make_label(
            subtitle,
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        self.expand_button = make_icon_button(
            "fullscreen",
            tr("output.expand"),
            self._toggle_expanded,
            parent=self,
            object_name="outputExpand",
        )
        metrics.fixed_size(self.expand_button, 32, 32)
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header_row, 8)
        header_row.addWidget(self.title_label, 1)
        header_row.addWidget(self.expand_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header_row)
        layout.addWidget(self.subtitle_label)

        self.view = OutputLogView(self)
        self.view.setObjectName("outputLogView")
        layout.addWidget(self.view, 1)

        language_manager.language_changed.connect(self.retranslate)
        self.set_header_visible(self._show_header)
        self._sync_expand_button()

    # ── public API ────────────────────────────────────────────────────────
    @property
    def expanded(self) -> bool:
        return self._expanded

    def append_text(self, text: str) -> None:
        self.view.append_text(text)

    def clear(self) -> None:
        self.view.clear()

    def set_text(self, text: str) -> None:
        self.view.set_text(text)

    def text(self) -> str:
        return self.view.text()

    def set_header(self, title: str | None = None, subtitle: str | None = None) -> None:
        if title is not None:
            self.title_label.setText(title)
        if subtitle is not None:
            self.subtitle_label.setText(subtitle)

    def set_header_visible(self, visible: bool) -> None:
        self._show_header = bool(visible)
        self.title_label.setVisible(self._show_header)
        self.subtitle_label.setVisible(self._show_header)
        self.expand_button.setVisible(self._show_header and self._expand_visible)

    def set_expand_visible(self, visible: bool) -> None:
        self._expand_visible = bool(visible)
        self.expand_button.setVisible(self._show_header and self._expand_visible)

    def set_expanded(self, expanded: bool) -> None:
        """Programmatically set expanded state without emitting a signal."""
        self._expanded = bool(expanded)
        self._sync_expand_button()

    def _toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        self._sync_expand_button()
        self.expand_toggled.emit(self._expanded)

    def _sync_expand_button(self) -> None:
        icon = "fullscreen_exit" if self._expanded else "fullscreen"
        tooltip = tr("output.restore" if self._expanded else "output.expand")
        self.expand_button.setText(icon)
        self.expand_button.setToolTip(tooltip)
        self.expand_button.setAccessibleName(tooltip)

    def retranslate(self, *_args: object) -> None:
        self._sync_expand_button()
        self.view.setAccessibleName(tr("workflow.agent.output_log"))


__all__ = ["OutputLogPanel", "OutputLogView"]
