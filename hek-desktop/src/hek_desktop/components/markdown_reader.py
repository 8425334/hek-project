"""Markdown document reader panel for the workspace agent workbench.

The panel is presentation-only: it renders the file list and Markdown content
provided by the controller and emits intent signals for refresh, file
selection, link activation and closing.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from ..i18n import language_manager, tr
from ..markdown_render import markdown_document_html, render_markdown
from ..theme import M3, icon_font
from ..ui.style import make_icon_button, make_label, set_label_color


class MarkdownView(QTextBrowser):
    """Read-only rendered Markdown view with themed HTML styling."""

    link_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("markdownView")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setReadOnly(True)
        self.setOpenLinks(False)
        self.setOpenExternalLinks(False)
        self.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        self.anchorClicked.connect(lambda url: self.link_clicked.emit(url.toString()))
        self._markdown_text = ""
        self._markdown_title = ""
        self._base_dir = ""

    @property
    def markdown_text(self) -> str:
        return self._markdown_text

    def set_markdown(
        self,
        text: str,
        *,
        title: str = "",
        base_dir: str = "",
    ) -> None:
        self._markdown_text = str(text or "")
        self._markdown_title = str(title or "")
        self._base_dir = str(base_dir or "")
        self._render()

    def clear_document(self) -> None:
        self._markdown_text = ""
        self._markdown_title = ""
        self._base_dir = ""
        self.clear()

    def refresh_style(self) -> None:
        if self._markdown_text:
            self._render()

    def _render(self) -> None:
        body = render_markdown(self._markdown_text)
        self.setHtml(markdown_document_html(body, M3))


class MarkdownReaderPanel(QFrame):
    """Side panel listing project Markdown files and rendering the selection."""

    close_requested = Signal()
    refresh_requested = Signal()
    file_requested = Signal(str)
    link_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("markdownReaderPanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setFixedWidth(360)
        self._files: list[dict[str, Any]] = []
        self._current_path = ""
        self._suppress_file_signal = False
        self._state_kind = "empty"
        self._state_text = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        self.icon_label = QLabel("description", self)
        self.icon_label.setObjectName("markdownReaderIcon")
        self.icon_label.setFont(icon_font(16))
        self.icon_label.setFixedSize(20, 20)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_label_color(self.icon_label, M3["primary"])
        header.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title_label = make_label(
            "",
            "label_medium",
            parent=self,
            object_name="markdownReaderTitle",
        )
        header.addWidget(self.title_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.count_label = make_label(
            "",
            "body_small",
            color=M3["workspace_muted"],
            parent=self,
            object_name="markdownReaderCount",
        )
        header.addWidget(self.count_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.refresh_button = make_icon_button(
            "refresh",
            "",
            self.refresh_requested.emit,
            parent=self,
            object_name="markdownRefreshButton",
            icon_size=16,
        )
        self.refresh_button.setFixedSize(26, 26)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.close_button = make_icon_button(
            "close",
            "",
            self.close_requested.emit,
            parent=self,
            object_name="markdownCloseButton",
            icon_size=16,
        )
        self.close_button.setFixedSize(26, 26)
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(8)
        self.file_list = QListWidget(self)
        self.file_list.setObjectName("markdownFileList")
        self.file_list.setFrameShape(QFrame.Shape.NoFrame)
        self.file_list.setFixedWidth(132)
        self.file_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.file_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.file_list.setWordWrap(False)
        self.file_list.currentItemChanged.connect(self._on_current_item_changed)
        body.addWidget(self.file_list, 0)

        self.stack = QStackedWidget(self)
        self.stack.setObjectName("markdownStack")
        self.state_label = make_label(
            "",
            "body_small",
            color=M3["workspace_muted"],
            parent=self.stack,
            object_name="markdownStateLabel",
            wrap=True,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        self.state_label.setContentsMargins(12, 12, 12, 12)
        self.view = MarkdownView(self.stack)
        self.view.link_clicked.connect(self.link_requested.emit)
        self.stack.addWidget(self.state_label)
        self.stack.addWidget(self.view)
        self.stack.setCurrentWidget(self.state_label)
        body.addWidget(self.stack, 1)
        layout.addLayout(body, 1)

        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── public API ────────────────────────────────────────────────────────
    @property
    def files(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._files]

    def current_path(self) -> str:
        item = self.file_list.currentItem()
        if item is not None:
            value = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(value, str) and value:
                return value
        return self._current_path

    def set_files(self, files: list[dict[str, Any]]) -> None:
        normalized: list[dict[str, Any]] = []
        for item in files or []:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            normalized.append(
                {
                    "path": path,
                    "name": str(item.get("name") or path.rsplit("/", 1)[-1]),
                    "title": str(item.get("title") or ""),
                }
            )
        self._files = normalized
        self._suppress_file_signal = True
        try:
            self.file_list.clear()
            selected_row = -1
            for index, item in enumerate(self._files):
                row = QListWidgetItem(item["path"])
                row.setData(Qt.ItemDataRole.UserRole, item["path"])
                row.setToolTip(item["path"])
                row.setSizeHint(QSize(0, 28))
                self.file_list.addItem(row)
                if item["path"] == self._current_path:
                    selected_row = index
            if selected_row >= 0:
                self.file_list.setCurrentRow(selected_row)
            else:
                self._current_path = ""
        finally:
            self._suppress_file_signal = False
        self._update_count()
        if not self._files:
            self._show_state(tr("workspace.docs.empty"), kind="empty")
        elif not self._current_path:
            self._show_state(tr("workspace.docs.select_hint"), kind="select")

    def set_document(self, document: dict[str, Any]) -> None:
        if not isinstance(document, dict):
            return
        path = str(document.get("path") or "")
        title = str(document.get("title") or document.get("name") or path)
        content = str(document.get("content") or "")
        if bool(document.get("truncated")):
            content = (
                content
                + "\n\n---\n\n"
                + tr("workspace.docs.truncated", size=len(content))
            )
        self._current_path = path
        self._select_path(path)
        self.view.set_markdown(content, title=title, base_dir=path)
        self.stack.setCurrentWidget(self.view)
        self._state_kind = "document"
        self._state_text = ""

    def set_error(self, message: str) -> None:
        self._show_state(
            tr("workspace.docs.error", error=str(message or tr("common.unknown_error"))),
            kind="error",
        )

    def set_loading(self, loading: bool) -> None:
        if loading:
            self._show_state(tr("workspace.docs.loading"), kind="loading")
        elif self._state_kind == "loading":
            if self._current_path and self.view.markdown_text:
                self.stack.setCurrentWidget(self.view)
                self._state_kind = "document"
            elif self._files:
                self._show_state(tr("workspace.docs.select_hint"), kind="select")
            else:
                self._show_state(tr("workspace.docs.empty"), kind="empty")

    def select_path(self, path: str) -> None:
        self._current_path = str(path or "")
        self._select_path(self._current_path)

    def set_enabled(self, enabled: bool) -> None:
        self.file_list.setEnabled(bool(enabled))
        self.refresh_button.setEnabled(bool(enabled))

    def clear(self) -> None:
        self._current_path = ""
        self._files = []
        self._suppress_file_signal = True
        try:
            self.file_list.clear()
        finally:
            self._suppress_file_signal = False
        self.view.clear_document()
        self._update_count()
        self._show_state(tr("workspace.docs.empty"), kind="empty")

    def refresh_style(self) -> None:
        self.view.refresh_style()

    def retranslate(self, *_args: object) -> None:
        self.title_label.setText(tr("workspace.docs.title"))
        self.refresh_button.setToolTip(tr("workspace.docs.refresh"))
        self.refresh_button.setAccessibleName(tr("workspace.docs.refresh"))
        self.close_button.setToolTip(tr("workspace.docs.close"))
        self.close_button.setAccessibleName(tr("workspace.docs.close"))
        self._update_count()
        if self._state_kind == "empty":
            self._show_state(tr("workspace.docs.empty"), kind="empty")
        elif self._state_kind == "select":
            self._show_state(tr("workspace.docs.select_hint"), kind="select")
        elif self._state_kind == "loading":
            self._show_state(tr("workspace.docs.loading"), kind="loading")
        elif self._state_kind == "error" and self._state_text:
            self.state_label.setText(self._state_text)

    # ── internals ─────────────────────────────────────────────────────────
    def _update_count(self) -> None:
        self.count_label.setText(
            tr("workspace.docs.files_count", count=len(self._files))
        )

    def _show_state(self, text: str, *, kind: str) -> None:
        self._state_kind = kind
        self._state_text = str(text or "")
        self.state_label.setText(self._state_text)
        self.stack.setCurrentWidget(self.state_label)

    def _select_path(self, path: str) -> None:
        self._suppress_file_signal = True
        try:
            for index in range(self.file_list.count()):
                item = self.file_list.item(index)
                if item is not None and item.data(Qt.ItemDataRole.UserRole) == path:
                    self.file_list.setCurrentRow(index)
                    break
        finally:
            self._suppress_file_signal = False

    def _on_current_item_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        if self._suppress_file_signal or current is None:
            return
        value = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(value, str) and value:
            self._current_path = value
            self.file_requested.emit(value)


__all__ = ["MarkdownReaderPanel", "MarkdownView"]
