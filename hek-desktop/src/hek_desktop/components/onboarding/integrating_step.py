"""Step 4 of onboarding: integrating (apply + automatic agent + check).

The agent terminal is embedded inline through the reusable
:class:`TerminalPanel` component instead of opening a separate dialog.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import tr
from ...theme import M3
from ...ui.spinner import RingSpinner
from ...ui.style import make_button, make_label, set_label_color
from ..terminal.panel import TerminalPanel
from ..terminal.widget import SessionFactory, TerminalWidget


class IntegratingStep(QWidget):
    retry_requested = Signal()
    expand_changed = Signal(bool)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        terminal_session_factory: SessionFactory | None = None,
    ) -> None:
        super().__init__(parent)
        self._expanded = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self.title_label = make_label(
            tr("onboarding.integrating_title"), "title_large", parent=self
        )
        self.summary_label = make_label(
            tr("onboarding.integrating_summary"),
            "body_medium",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        layout.addWidget(self.title_label)
        layout.addWidget(self.summary_label)

        self.spinner = RingSpinner(22, 2.6, self)
        self.status_label = make_label("", "body_medium", parent=self, wrap=True)
        status_row = QHBoxLayout()
        status_row.setContentsMargins(0, 0, 0, 0)
        status_row.setSpacing(10)
        status_row.addWidget(self.spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        status_row.addWidget(self.status_label, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(status_row)

        self.terminal_panel = TerminalPanel(
            self,
            session_factory=terminal_session_factory,
            show_header=True,
        )
        self.terminal_panel.setMinimumHeight(260)
        self.terminal_panel.expand_toggled.connect(self._on_expand_toggled)
        layout.addWidget(self.terminal_panel, 1)

        self.failure_reasons_label = make_label(
            "", "body_small", color=M3["error"], parent=self, wrap=True
        )
        self.failure_reasons_label.setVisible(False)
        layout.addWidget(self.failure_reasons_label)

        self.retry_button = make_button(
            tr("common.retry"),
            "outlined",
            self.retry_requested.emit,
            parent=self,
            object_name="onboardingRetryAgent",
        )
        self.retry_button.setVisible(False)
        layout.addWidget(self.retry_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.set_busy(tr("onboarding.applying"))

    # ── reusable terminal access ──────────────────────────────────────────
    @property
    def terminal(self) -> TerminalWidget:
        return self.terminal_panel.terminal

    @property
    def expanded(self) -> bool:
        return self._expanded

    def set_terminal_expanded(self, expanded: bool) -> None:
        self._expanded = bool(expanded)
        self.title_label.setVisible(not self._expanded)
        self.summary_label.setVisible(not self._expanded)
        self.terminal_panel.set_expanded(self._expanded)

    def _on_expand_toggled(self, expanded: bool) -> None:
        self.set_terminal_expanded(expanded)
        self.expand_changed.emit(expanded)

    # ── states ────────────────────────────────────────────────────────────
    def _set_status(self, text: str, color: str) -> None:
        self.status_label.setText(text)
        set_label_color(self.status_label, color)
        self.status_label.setVisible(bool(text))

    def set_busy(self, text: str) -> None:
        self.spinner.show()
        self.spinner.start()
        self._set_status(text, M3["primary"])
        self.failure_reasons_label.setVisible(False)
        self.retry_button.setVisible(False)

    def set_failure(self, text: str, reasons: list[str]) -> None:
        self.spinner.stop()
        self.spinner.setVisible(False)
        self._set_status(text, M3["error"])
        self.failure_reasons_label.setText("\n".join(f"• {reason}" for reason in reasons))
        self.failure_reasons_label.setVisible(bool(reasons))
        self.retry_button.setVisible(True)

    def set_waiting(self, text: str) -> None:
        self.spinner.stop()
        self.spinner.setVisible(False)
        self._set_status(text, M3["warning"])
        self.failure_reasons_label.setVisible(False)
        self.retry_button.setVisible(False)

    def set_success(self, text: str) -> None:
        self.spinner.stop()
        self.spinner.setVisible(False)
        self._set_status(text, M3["primary"])
        self.failure_reasons_label.setVisible(False)
        self.retry_button.setVisible(False)

    def retranslate(self, *_args: object) -> None:
        self.title_label.setText(tr("onboarding.integrating_title"))
        self.summary_label.setText(tr("onboarding.integrating_summary"))
        self.retry_button.setText(tr("common.retry"))
