"""Non-modal dialog hosting the raw terminal output of the workspace agent session."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QWidget

from ..terminal.panel import TerminalPanel
from ...ui.style import apply_style


class AgentTerminalDialog(QDialog):
    """Frameless-content dialog that hides instead of closing while running."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        session_factory: object | None = None,
        title: str = "",
        subtitle: str = "",
        window_title: str = "",
    ) -> None:
        super().__init__(parent)
        self.setModal(False)
        self.setWindowTitle(window_title or title)
        self.resize(780, 520)
        self.setWindowFlag(Qt.WindowType.WindowContextHelpButtonHint, False)
        apply_style(self)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)
        self.panel = TerminalPanel(
            self,
            session_factory=session_factory,  # type: ignore[arg-type]
            title=title,
            subtitle=subtitle,
        )
        layout.addWidget(self.panel, 1)

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self.panel.terminal.running:
            event.ignore()  # type: ignore[attr-defined]
            self.hide()
            return
        super().closeEvent(event)  # type: ignore[arg-type]
