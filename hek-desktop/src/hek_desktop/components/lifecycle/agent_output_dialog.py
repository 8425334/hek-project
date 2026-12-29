"""Non-modal dialog hosting the raw output of the workspace agent session."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QDialog, QVBoxLayout, QWidget

from ..output_log import OutputLogPanel
from ...ui.style import apply_style


class AgentOutputDialog(QDialog):
    """Output viewer dialog that hides on close instead of discarding logs."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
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
        self.panel = OutputLogPanel(
            self,
            show_header=True,
            title=title,
            subtitle=subtitle,
        )
        layout.addWidget(self.panel, 1)

    def closeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        event.ignore()  # type: ignore[attr-defined]
        self.hide()


__all__ = ["AgentOutputDialog"]
