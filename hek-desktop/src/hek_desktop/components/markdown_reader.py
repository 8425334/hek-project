"""Markdown document reader panel for the workspace agent workbench.

The panel is presentation-only: it renders the file list and Markdown content
provided by the controller and emits intent signals for refresh, file
selection, link activation and closing.  The document view uses an embedded
Qt WebEngine page when available for rich GFM rendering (syntax highlighting,
KaTeX math, Mermaid diagrams, outline and copy buttons), with a themed
QTextBrowser fallback for minimal environments.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, QSize, QUrl, Signal
from PySide6.QtGui import QColor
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
from ..markdown_render import (
    markdown_document_html,
    render_rich_markdown,
    render_rich_markdown_fragment,
)
from ..theme import (
    M3,
    current_families,
    current_scale,
    current_theme,
    font_manager,
    icon_font,
)
from ..ui import metrics
from ..ui.style import (
    make_icon_button,
    make_label,
    repolish,
    set_label_color,
)


@lru_cache(maxsize=1)
def _web_engine_modules() -> tuple[Any, Any, Any] | None:
    """Import QtWebEngine lazily so minimal installs keep working."""
    try:
        from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView

        return QWebEngineView, QWebEnginePage, QWebEngineSettings
    except Exception:  # noqa: BLE001 - optional dependency fallback
        return None


class MarkdownView(QWidget):
    """Read-only rendered Markdown view with rich WebEngine rendering."""

    link_clicked = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("markdownView")
        self.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True
        )
        self._layout = QVBoxLayout(self)
        self._layout.setContentsMargins(0, 0, 0, 0)
        self._layout.setSpacing(0)
        self._markdown_text = ""
        self._markdown_title = ""
        self._base_dir = ""
        self._root_dir = ""
        self._doc_path = ""
        self._modified = ""
        self._web: Any | None = None
        self._text: QTextBrowser | None = None

    @property
    def markdown_text(self) -> str:
        return self._markdown_text

    @property
    def backend(self) -> str:
        if self._web is not None:
            return "web"
        if self._text is not None:
            return "text"
        return "web" if _web_engine_modules() is not None else "text"

    def _ensure_view(self) -> None:
        if self._web is not None or self._text is not None:
            return
        self._build_view(self._layout)

    def _build_view(self, layout: QVBoxLayout) -> None:
        modules = _web_engine_modules()
        if modules is not None:
            QWebEngineView, QWebEnginePage, QWebEngineSettings = modules
            outer = self

            class _MarkdownPage(QWebEnginePage):
                def acceptNavigationRequest(  # noqa: N802 - Qt API
                    self, url: QUrl, nav_type: object, is_main_frame: bool
                ) -> bool:
                    del nav_type
                    return outer._handle_navigation(url, bool(is_main_frame))

            view = QWebEngineView(self)
            view.setObjectName("markdownWebView")
            page = _MarkdownPage(view)
            view.setPage(page)
            view.setZoomFactor(current_scale())
            settings = view.settings()
            settings.setAttribute(
                QWebEngineSettings.WebAttribute.JavascriptEnabled, True
            )
            settings.setAttribute(
                QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls,
                True,
            )
            settings.setAttribute(
                QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls,
                True,
            )
            settings.setAttribute(
                QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False
            )
            layout.addWidget(view)
            self._web = view
            self._page = page
            return
        text_view = QTextBrowser(self)
        text_view.setObjectName("markdownTextFallback")
        text_view.setFrameShape(QFrame.Shape.NoFrame)
        text_view.setReadOnly(True)
        text_view.setOpenLinks(False)
        text_view.setOpenExternalLinks(False)
        text_view.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.LinksAccessibleByMouse
        )
        text_view.anchorClicked.connect(self._on_anchor_clicked)
        layout.addWidget(text_view)
        self._text = text_view

    # ── document API ──────────────────────────────────────────────────────
    def set_markdown(
        self,
        text: str,
        *,
        title: str = "",
        base_dir: str = "",
        root_dir: str = "",
        doc_path: str = "",
        modified: str = "",
    ) -> None:
        self._ensure_view()
        self._markdown_text = str(text or "")
        self._markdown_title = str(title or "")
        self._base_dir = str(base_dir or "")
        self._root_dir = str(root_dir or "")
        self._doc_path = str(doc_path or "")
        self._modified = str(modified or "")
        self._render()

    def clear_document(self) -> None:
        self._markdown_text = ""
        self._markdown_title = ""
        self._base_dir = ""
        self._root_dir = ""
        self._doc_path = ""
        self._modified = ""
        if self._web is not None:
            self._web.setHtml("", QUrl("about:blank"))
        elif self._text is not None:
            self._text.clear()

    def refresh_style(self) -> None:
        if self._markdown_text:
            self._ensure_view()
            self._render()

    # ── rendering ─────────────────────────────────────────────────────────
    def _labels(self) -> dict[str, str]:
        return {
            "copy": tr("workspace.docs.copy_code"),
            "copied": tr("workspace.docs.copied_code"),
            "outline": tr("workspace.docs.outline"),
            "code": tr("workspace.docs.code_label"),
            "mermaid_error": tr("workspace.docs.mermaid_error"),
        }

    def _meta_labels(self) -> dict[str, str]:
        labels = {
            "reading_template": tr("workspace.docs.reading_minutes"),
            "chars_template": tr("workspace.docs.char_count"),
        }
        date = self._modified.strip()[:10]
        if date:
            labels["modified"] = tr("workspace.docs.updated_at", date=date)
        return labels

    def _render(self) -> None:
        if self._web is not None:
            theme = current_theme()
            # The WebEngine view zooms the whole document (typography and
            # spacing together) by the global UI scale; keep the CSS at its
            # 100% design size so nothing is scaled twice.
            self._web.setZoomFactor(current_scale())
            result = render_rich_markdown(
                self._markdown_text,
                title=self._markdown_title or self._doc_path or tr("workspace.docs.title"),
                path=self._doc_path or self._markdown_title,
                theme=theme,
                palette=M3,
                families=list(current_families()),
                scale=1.0,
                labels=self._labels(),
                meta_labels=self._meta_labels(),
            )
            base = self._base_dir or self._root_dir
            if base:
                try:
                    base_path = Path(base).resolve()
                    base_url = QUrl.fromLocalFile(str(base_path) + os.sep)
                except OSError:
                    base_url = QUrl("about:blank")
            else:
                base_url = QUrl("about:blank")
            background = M3.get("workspace_panel") or M3.get("surface") or "#FAFAFA"
            try:
                self._page.setBackgroundColor(QColor(str(background)))
            except Exception:  # noqa: BLE001 - cosmetic only
                pass
            self._web.setHtml(str(result.get("html") or ""), base_url)
            return
        if self._text is not None:
            fragment, _toc, _flags = render_rich_markdown_fragment(
                self._markdown_text, interactive=False
            )
            body = fragment
            if self._base_dir:
                try:
                    self._text.setSearchPaths([str(Path(self._base_dir).resolve())])
                except OSError:
                    pass
            self._text.setHtml(markdown_document_html(body, M3))

    # ── navigation / links ────────────────────────────────────────────────
    def _current_file(self) -> Path | None:
        if not self._root_dir or not self._doc_path:
            return None
        try:
            return (Path(self._root_dir) / self._doc_path).resolve()
        except OSError:
            return None

    def _root_path(self) -> Path | None:
        if not self._root_dir:
            return None
        try:
            return Path(self._root_dir).resolve()
        except OSError:
            return None

    def _handle_navigation(self, url: QUrl, is_main_frame: bool) -> bool:
        if not is_main_frame:
            return True
        scheme = url.scheme().lower()
        if scheme in ("http", "https", "mailto"):
            self.link_clicked.emit(url.toString())
            return False
        if url.isLocalFile():
            try:
                target = Path(url.toLocalFile()).resolve()
            except OSError:
                return False
            current = self._current_file()
            if url.hasFragment() and current is not None and target == current:
                return True
            root = self._root_path()
            if root is not None:
                try:
                    relative = target.relative_to(root).as_posix()
                except ValueError:
                    relative = ""
                if relative:
                    if relative.lower().endswith((".md", ".markdown")):
                        base = current.parent if current is not None else root
                        try:
                            href = os.path.relpath(str(target), str(base)).replace(
                                os.sep, "/"
                            )
                        except ValueError:
                            href = relative
                        self.link_clicked.emit(href)
                    return False
            if url.fragment():
                return True
            return False
        if scheme in ("about", "data", "blob", "javascript"):
            return True
        return False

    def _on_anchor_clicked(self, url: QUrl) -> None:
        href = url.toString()
        if href.startswith("#"):
            anchor = href[1:]
            if self._text is not None and anchor:
                self._text.scrollToAnchor(anchor)
            return
        self.link_clicked.emit(href)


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
        metrics.min_width(self, 430)
        self.resize(metrics.px(640), metrics.px(600))
        self._files: list[dict[str, Any]] = []
        self._current_path = ""
        self._suppress_file_signal = False
        self._state_kind = "empty"
        self._state_text = ""
        self._files_open = False

        layout = QVBoxLayout(self)
        metrics.margins(layout, 10, 10, 10, 10)
        metrics.spacing(layout, 8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 4)
        self.icon_label = QLabel("description", self)
        self.icon_label.setObjectName("markdownReaderIcon")
        self.icon_label.setFont(icon_font(16))
        metrics.fixed_size(self.icon_label, 20, 20)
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
        self.files_button = make_icon_button(
            "folder_open",
            tr("workspace.docs.toggle_files"),
            self._toggle_files,
            parent=self,
            object_name="markdownFilesButton",
            icon_size=16,
        )
        metrics.fixed_size(self.files_button, 26, 26)
        header.addWidget(self.files_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.refresh_button = make_icon_button(
            "refresh",
            "",
            self.refresh_requested.emit,
            parent=self,
            object_name="markdownRefreshButton",
            icon_size=16,
        )
        metrics.fixed_size(self.refresh_button, 26, 26)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.close_button = make_icon_button(
            "close",
            "",
            self.close_requested.emit,
            parent=self,
            object_name="markdownCloseButton",
            icon_size=16,
        )
        metrics.fixed_size(self.close_button, 26, 26)
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(body, 8)
        self.file_list = QListWidget(self)
        self.file_list.setObjectName("markdownFileList")
        self.file_list.setFrameShape(QFrame.Shape.NoFrame)
        metrics.fixed_width(self.file_list, 172)
        self.file_list.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.file_list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.file_list.setWordWrap(False)
        self.file_list.currentItemChanged.connect(self._on_current_item_changed)
        self.file_list.setVisible(False)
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
        pad = metrics.px(12)
        self.state_label.setContentsMargins(pad, pad, pad, pad)
        self.view = MarkdownView(self.stack)
        self.view.link_clicked.connect(self.link_requested.emit)
        self.stack.addWidget(self.state_label)
        self.stack.addWidget(self.view)
        self.stack.setCurrentWidget(self.state_label)
        body.addWidget(self.stack, 1)
        layout.addLayout(body, 1)

        language_manager.language_changed.connect(self.retranslate)
        font_manager.font_changed.connect(self.refresh_style)
        font_manager.font_scale_changed.connect(self.refresh_style)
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
                row.setSizeHint(QSize(0, metrics.px(30)))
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
            if self._files_open:
                self._toggle_files()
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
        self.view.set_markdown(
            content,
            title=title,
            base_dir=str(document.get("base_dir") or ""),
            root_dir=str(document.get("root") or ""),
            doc_path=path,
            modified=str(document.get("modified") or ""),
        )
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
        self.files_button.setEnabled(bool(enabled))

    def clear(self) -> None:
        self._current_path = ""
        self._files = []
        self._suppress_file_signal = True
        try:
            self.file_list.clear()
        finally:
            self._suppress_file_signal = False
        if self._files_open:
            self._toggle_files()
        self.view.clear_document()
        self._update_count()
        self._show_state(tr("workspace.docs.empty"), kind="empty")

    def refresh_style(self) -> None:
        self.view.refresh_style()

    def retranslate(self, *_args: object) -> None:
        self.title_label.setText(tr("workspace.docs.title"))
        self.files_button.setToolTip(tr("workspace.docs.toggle_files"))
        self.files_button.setAccessibleName(tr("workspace.docs.toggle_files"))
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
    def _toggle_files(self, _checked: bool = False) -> None:
        self._files_open = not self._files_open
        self.file_list.setVisible(self._files_open)
        self.files_button.setProperty(
            "active", "true" if self._files_open else "false"
        )
        repolish(self.files_button)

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
