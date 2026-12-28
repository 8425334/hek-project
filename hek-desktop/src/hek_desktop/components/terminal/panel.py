"""Reusable embedded terminal panel (header + TerminalWidget).

This component can be placed inline inside any step/page flow (e.g. the
onboarding Integrating step) while keeping process lifecycle signals,
expand/collapse state and the terminal widget self-contained.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import make_icon_button, make_label
from .widget import SessionFactory, TerminalWidget


class TerminalPanel(QWidget):
    running_changed = Signal(bool)
    process_finished = Signal()
    expand_toggled = Signal(bool)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        session_factory: SessionFactory | None = None,
        show_header: bool = True,
        title: str = "",
        subtitle: str = "",
    ) -> None:
        super().__init__(parent)
        self._was_running = False
        self._expanded = False
        self._show_header = show_header
        self._expand_visible = show_header
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.title_label = make_label(title, "title_small", parent=self)
        self.subtitle_label = make_label(
            subtitle, "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.expand_button = make_icon_button(
            "fullscreen",
            tr("terminal.expand"),
            self._toggle_expanded,
            parent=self,
            object_name="terminalExpand",
        )
        self.expand_button.setFixedSize(32, 32)
        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)
        header_row.addWidget(self.title_label, 1)
        header_row.addWidget(self.expand_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header_row)
        layout.addWidget(self.subtitle_label)

        self.terminal = TerminalWidget(self, session_factory=session_factory)
        self.terminal.setObjectName("terminalWidget")
        layout.addWidget(self.terminal, 1)

        self.terminal.running_changed.connect(self._on_running_changed)
        language_manager.language_changed.connect(self.retranslate)
        self.set_header_visible(show_header)

    # ── public API ────────────────────────────────────────────────────────
    @property
    def expanded(self) -> bool:
        return self._expanded

    def set_header(self, title: str | None = None, subtitle: str | None = None) -> None:
        if title is not None:
            self.title_label.setText(title)
        if subtitle is not None:
            self.subtitle_label.setText(subtitle)

    def set_header_visible(self, visible: bool) -> None:
        self._show_header = visible
        self.title_label.setVisible(visible)
        self.subtitle_label.setVisible(visible)
        self.expand_button.setVisible(visible)
        self._expand_visible = bool(visible)

    def set_expand_visible(self, visible: bool) -> None:
        self._expand_visible = bool(visible)
        self.expand_button.setVisible(self._show_header and self._expand_visible)

    def set_expanded(self, expanded: bool) -> None:
        """Programmatically set the expanded state without emitting a signal."""
        self._expanded = bool(expanded)
        self._sync_expand_button()

    def _toggle_expanded(self) -> None:
        self._expanded = not self._expanded
        self._sync_expand_button()
        self.expand_toggled.emit(self._expanded)

    def _sync_expand_button(self) -> None:
        icon = "fullscreen_exit" if self._expanded else "fullscreen"
        tooltip = tr("terminal.restore" if self._expanded else "terminal.expand")
        self.expand_button.setText(icon)
        self.expand_button.setToolTip(tooltip)
        self.expand_button.setAccessibleName(tooltip)

    def retranslate(self, *_args: object) -> None:
        self._sync_expand_button()

    def start(
        self,
        argv: list[str],
        cwd: str,
        env: dict[str, str] | None = None,
        *,
        title: str | None = None,
        subtitle: str | None = None,
    ) -> bool:
        self.set_header(title, subtitle)
        if title is not None:
            self.setWindowTitle(title)
        self._was_running = False
        return self.terminal.start_process(argv, cwd, env)

    def stop(self) -> None:
        self.terminal.stop_process()

    def _on_running_changed(self, running: bool) -> None:
        self.running_changed.emit(running)
        if running:
            self._was_running = True
            return
        if self._was_running:
            self._was_running = False
            self.process_finished.emit()
