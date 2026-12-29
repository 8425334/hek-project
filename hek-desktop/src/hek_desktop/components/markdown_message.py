"""Auto-sizing rich Markdown message widget for the agent chat feed."""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QFrame, QSizePolicy, QTextBrowser, QTextEdit, QWidget


class MarkdownMessageView(QTextBrowser):
    """Read-only QTextBrowser that grows to fit its rendered Markdown body."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("agentReplyText")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setReadOnly(True)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setLineWrapMode(QTextEdit.LineWrapMode.WidgetWidth)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.viewport().setAutoFillBackground(False)
        self.setStyleSheet("QTextBrowser { background: transparent; border: none; }")
        self._sync_pending = False
        self._syncing = False
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(
            self._schedule_sync
        )
        QTimer.singleShot(0, self._sync_height)

    def set_markdown_html(self, html: str) -> None:
        self.setHtml(str(html or ""))
        self.document().setDocumentMargin(0)
        self._schedule_sync()

    def wheelEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        event.ignore()  # let the parent feed QScrollArea scroll

    def resizeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._schedule_sync()

    def _schedule_sync(self, *_args: object) -> None:
        if self._sync_pending:
            return
        self._sync_pending = True
        QTimer.singleShot(0, self._sync_height)

    def _sync_height(self) -> None:
        self._sync_pending = False
        if self._syncing:
            return
        self._syncing = True
        try:
            width = max(1, int(self.viewport().width()))
            doc = self.document()
            if abs(doc.textWidth() - width) > 0.5:
                doc.setTextWidth(width)
            height = max(18, int(doc.size().height()) + 2)
            if (
                self.minimumHeight() != height
                or self.maximumHeight() != height
            ):
                self.setFixedHeight(height)
        finally:
            self._syncing = False


__all__ = ["MarkdownMessageView"]
