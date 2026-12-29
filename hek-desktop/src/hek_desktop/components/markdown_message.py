"""Auto-sizing rich Markdown message widget for the agent chat feed."""

from __future__ import annotations

from PySide6.QtCore import QTimer, Qt
from PySide6.QtWidgets import QFrame, QSizePolicy, QTextBrowser, QTextEdit, QWidget
from shiboken6 import isValid

from ..ui import metrics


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
        # Parented single-shot timer: destroyed together with this widget so a
        # pending sync never fires after the C++ object is gone.
        self._sync_timer = QTimer(self)
        self._sync_timer.setSingleShot(True)
        self._sync_timer.setInterval(0)
        self._sync_timer.timeout.connect(self._sync_height)
        self.document().setDocumentMargin(0)
        self.document().documentLayout().documentSizeChanged.connect(
            self._schedule_sync
        )
        self._schedule_sync()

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
        if not isValid(self):
            return
        if self._sync_pending:
            return
        self._sync_pending = True
        self._sync_timer.start()

    def _sync_height(self) -> None:
        self._sync_pending = False
        if not isValid(self) or self._syncing:
            return
        self._syncing = True
        try:
            width = max(1, int(self.viewport().width()))
            doc = self.document()
            if abs(doc.textWidth() - width) > 0.5:
                doc.setTextWidth(width)
            height = max(metrics.px(18), int(doc.size().height()) + metrics.px(2))
            if (
                self.minimumHeight() != height
                or self.maximumHeight() != height
            ):
                self.setFixedHeight(height)
        finally:
            self._syncing = False


__all__ = ["MarkdownMessageView"]
