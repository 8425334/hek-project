"""Create/edit dialog for an advisory knowledge entry with live preview."""

from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QPlainTextEdit,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...markdown_render import render_chat_markdown
from ...theme import (
    M3,
    current_families,
    current_scale,
    current_theme,
    font_manager,
    make_font,
    theme_manager,
)
from ...ui import metrics
from ...ui.style import apply_style, make_button, make_label
from ...ui.widgets import MaterialComboBox, MaterialLineEdit
from ..markdown_message import MarkdownMessageView

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")


def _split_list(text: str) -> list[str]:
    raw = str(text or "").replace("，", ",").replace("；", ",").replace(";", ",")
    parts = re.split(r"[,\n]", raw)
    result: list[str] = []
    for part in parts:
        value = part.strip()
        if value:
            result.append(value)
    return result


class KnowledgeEditorDialog(QDialog):
    """Modal form with Markdown source and real-time rendered preview."""

    save_requested = Signal(dict)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        scope: str = "global",
        target_path: str = "",
    ) -> None:
        super().__init__(parent)
        self._scope = str(scope or "global")
        self._target_path = str(target_path or "")
        self._editing = False
        self._saving = False
        self._id_manual = False
        self._loading_fields = False
        self._preview_timer = QTimer(self)
        self._preview_timer.setSingleShot(True)
        self._preview_timer.setInterval(120)
        self._preview_timer.timeout.connect(self._update_preview)

        self.setObjectName("knowledgeEditorDialog")
        self.setModal(True)
        apply_style(self)
        min_w = metrics.px(920)
        min_h = metrics.px(620)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            min_w = min(min_w, max(metrics.px(560), available.width() - metrics.px(48)))
            min_h = min(min_h, max(metrics.px(440), available.height() - metrics.px(48)))
        self.setMinimumSize(min_w, min_h)
        self.resize(min_w, min_h)

        root = QVBoxLayout(self)
        metrics.margins(root, 20, 14, 20, 14)
        metrics.spacing(root, 8)

        self.title_label = make_label("", "title_medium", parent=self)
        self.title_label.setObjectName("knowledgeEditorTitle")
        root.addWidget(self.title_label)
        self.target_label = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
            object_name="knowledgeEditorTarget",
        )
        self.target_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.target_label.setMinimumWidth(0)
        root.addWidget(self.target_label)

        # ── compact metadata form ──────────────────────────────────────────
        self.meta_panel = QFrame(self)
        self.meta_panel.setObjectName("knowledgeEditorMetaPanel")
        meta_layout = QVBoxLayout(self.meta_panel)
        metrics.margins(meta_layout, 12, 10, 12, 10)
        metrics.spacing(meta_layout, 6)

        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(row1, 10)
        self.title_field_label = make_label(
            "", "label_medium", parent=self.meta_panel
        )
        title_col = QVBoxLayout()
        title_col.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(title_col, 3)
        title_col.addWidget(self.title_field_label)
        self.title_edit = MaterialLineEdit(self.meta_panel, size="medium")
        self.title_edit.setObjectName("knowledgeEditorTitleEdit")
        self.title_edit.textChanged.connect(self._on_title_changed)
        title_col.addWidget(self.title_edit)
        row1.addLayout(title_col, 2)
        self.id_field_label = make_label(
            "", "label_medium", parent=self.meta_panel
        )
        id_col = QVBoxLayout()
        id_col.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(id_col, 3)
        id_col.addWidget(self.id_field_label)
        self.id_edit = MaterialLineEdit(self.meta_panel, size="medium")
        self.id_edit.setObjectName("knowledgeEditorIdEdit")
        self.id_edit.textEdited.connect(self._on_id_edited)
        id_col.addWidget(self.id_edit)
        row1.addLayout(id_col, 1)
        meta_layout.addLayout(row1)

        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(row2, 10)
        self.kind_field_label = make_label(
            "", "label_medium", parent=self.meta_panel
        )
        kind_col = QVBoxLayout()
        kind_col.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(kind_col, 3)
        kind_col.addWidget(self.kind_field_label)
        self.kind_combo = MaterialComboBox(self.meta_panel, size="medium")
        self.kind_combo.setObjectName("knowledgeEditorKindCombo")
        kind_col.addWidget(self.kind_combo)
        row2.addLayout(kind_col, 1)
        self.status_field_label = make_label(
            "", "label_medium", parent=self.meta_panel
        )
        status_col = QVBoxLayout()
        status_col.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(status_col, 3)
        status_col.addWidget(self.status_field_label)
        self.status_combo = MaterialComboBox(self.meta_panel, size="medium")
        self.status_combo.setObjectName("knowledgeEditorStatusCombo")
        status_col.addWidget(self.status_combo)
        row2.addLayout(status_col, 1)
        self.source_field_label = make_label(
            "", "label_medium", parent=self.meta_panel
        )
        source_col = QVBoxLayout()
        source_col.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(source_col, 3)
        source_col.addWidget(self.source_field_label)
        self.source_edit = MaterialLineEdit(self.meta_panel, size="medium")
        self.source_edit.setObjectName("knowledgeEditorSourceEdit")
        source_col.addWidget(self.source_edit)
        row2.addLayout(source_col, 1)
        meta_layout.addLayout(row2)

        row3 = QHBoxLayout()
        row3.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(row3, 10)
        # Keep compact hint labels as widget attributes for tests/a11y, but
        # show the hints via tooltips/placeholders to preserve editor height.
        self.id_hint_label = make_label("", "body_small", parent=self.meta_panel)
        self.id_hint_label.hide()
        self.tags_hint_label = make_label("", "body_small", parent=self.meta_panel)
        self.tags_hint_label.hide()
        self.paths_hint_label = make_label("", "body_small", parent=self.meta_panel)
        self.paths_hint_label.hide()
        self.tags_field_label = make_label(
            "", "label_medium", parent=self.meta_panel
        )
        tags_col = QVBoxLayout()
        tags_col.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(tags_col, 3)
        tags_col.addWidget(self.tags_field_label)
        self.tags_edit = MaterialLineEdit(self.meta_panel, size="medium")
        self.tags_edit.setObjectName("knowledgeEditorTagsEdit")
        tags_col.addWidget(self.tags_edit)
        row3.addLayout(tags_col, 1)
        self.paths_field_label = make_label(
            "", "label_medium", parent=self.meta_panel
        )
        paths_col = QVBoxLayout()
        paths_col.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(paths_col, 3)
        paths_col.addWidget(self.paths_field_label)
        self.paths_edit = MaterialLineEdit(self.meta_panel, size="medium")
        self.paths_edit.setObjectName("knowledgeEditorPathsEdit")
        paths_col.addWidget(self.paths_edit)
        row3.addLayout(paths_col, 1)
        meta_layout.addLayout(row3)
        root.addWidget(self.meta_panel)

        # ── source + live preview ─────────────────────────────────────────
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setObjectName("knowledgeEditorSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        root.addWidget(self.splitter, 1)

        self.source_panel = QFrame(self.splitter)
        self.source_panel.setObjectName("knowledgeEditorFormPanel")
        source_panel_layout = QVBoxLayout(self.source_panel)
        metrics.margins(source_panel_layout, 12, 10, 12, 12)
        metrics.spacing(source_panel_layout, 6)
        self.body_field_label = make_label(
            "", "label_medium", parent=self.source_panel
        )
        source_panel_layout.addWidget(self.body_field_label)
        self.body_edit = QPlainTextEdit(self.source_panel)
        self.body_edit.setObjectName("knowledgeEditorBodyEdit")
        self.body_edit.setFont(make_font("body_small"))
        self.body_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding
        )
        self.body_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.body_edit.textChanged.connect(self._schedule_preview)
        source_panel_layout.addWidget(self.body_edit, 1)
        # Retained compatibility alias.
        self.form_panel = self.source_panel
        self.form_scroll = None
        self.form_content = self.source_panel
        self.splitter.addWidget(self.source_panel)

        self.preview_panel = QFrame(self.splitter)
        self.preview_panel.setObjectName("knowledgeEditorPreviewPanel")
        preview_layout = QVBoxLayout(self.preview_panel)
        metrics.margins(preview_layout, 12, 10, 12, 12)
        metrics.spacing(preview_layout, 6)
        self.preview_title = make_label(
            "", "label_medium", parent=self.preview_panel
        )
        preview_layout.addWidget(self.preview_title)
        self.preview_scroll = QScrollArea(self.preview_panel)
        self.preview_scroll.setObjectName("knowledgeEditorPreviewScroll")
        self.preview_scroll.setWidgetResizable(True)
        self.preview_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.preview_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.preview_content = QWidget(self.preview_scroll)
        self.preview_content.setObjectName("knowledgeEditorPreviewContent")
        preview_content_layout = QVBoxLayout(self.preview_content)
        metrics.margins(preview_content_layout, 10, 8, 10, 12)
        metrics.spacing(preview_content_layout, 8)
        self.preview_empty_label = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self.preview_content,
            wrap=True,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        self.preview_empty_label.setContentsMargins(12, 30, 12, 12)
        preview_content_layout.addWidget(self.preview_empty_label)
        self.preview_view = MarkdownMessageView(self.preview_content)
        self.preview_view.setObjectName("knowledgeEditorPreview")
        preview_content_layout.addWidget(self.preview_view)
        self.preview_scroll.setWidget(self.preview_content)
        preview_layout.addWidget(self.preview_scroll, 1)
        self.splitter.addWidget(self.preview_panel)
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([metrics.px(450), metrics.px(450)])

        self.error_label = make_label(
            "",
            "body_small",
            color=M3["error"],
            parent=self,
            object_name="knowledgeEditorError",
            wrap=True,
        )
        self.error_label.setVisible(False)
        root.addWidget(self.error_label)

        footer = QHBoxLayout()
        footer.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(footer, 8)
        footer.addStretch(1)
        self.cancel_button = make_button(
            tr("common.cancel"),
            "ghost",
            self.reject,
            parent=self,
            object_name="knowledgeEditorCancelButton",
        )
        self.cancel_button.setFont(make_font("label_medium"))
        metrics.fixed_height(self.cancel_button, 32)
        footer.addWidget(self.cancel_button)
        self.save_button = make_button(
            tr("settings.knowledge_save"),
            "primary",
            self._handle_save,
            parent=self,
            object_name="knowledgeEditorSaveButton",
        )
        self.save_button.setFont(make_font("label_medium"))
        metrics.fixed_height(self.save_button, 32)
        footer.addWidget(self.save_button)
        root.addLayout(footer)

        self._rebuild_combos()
        self._set_scope_label()
        language_manager.language_changed.connect(self.retranslate)
        theme_manager.theme_changed.connect(self._on_appearance_changed)
        font_manager.font_changed.connect(self._on_appearance_changed)
        font_manager.font_scale_changed.connect(self._on_appearance_changed)
        self.retranslate()

    # ── public API ────────────────────────────────────────────────────────
    def load_entry(
        self,
        entry: dict[str, Any],
        content: str,
        *,
        scope: str,
        target_path: str,
    ) -> None:
        self._editing = True
        self._scope = str(scope or "global")
        self._target_path = str(target_path or "")
        self._loading_fields = True
        try:
            self.title_edit.setText(str(entry.get("title") or ""))
            self.id_edit.setText(str(entry.get("id") or ""))
            self.id_edit.setReadOnly(True)
            self._set_combo_data(self.kind_combo, str(entry.get("kind") or "reference"))
            self._set_combo_data(
                self.status_combo, str(entry.get("status") or "draft")
            )
            tags = [str(item) for item in entry.get("tags") or []]
            self.tags_edit.setText(", ".join(tags))
            paths = [str(item) for item in entry.get("paths") or []]
            self.paths_edit.setText(", ".join(paths))
            self.source_edit.setText(str(entry.get("source") or ""))
            self.body_edit.setPlainText(str(content or ""))
            self._id_manual = True
        finally:
            self._loading_fields = False
        self._set_scope_label()
        self._update_title()
        self._update_preview()

    def payload(self) -> dict[str, Any]:
        tags = [
            item.lstrip("#").strip()
            for item in _split_list(self.tags_edit.text())
            if item.lstrip("#").strip()
        ]
        paths = _split_list(self.paths_edit.text())
        return {
            "id": self.id_edit.text().strip(),
            "title": self.title_edit.text().strip(),
            "kind": str(self.kind_combo.currentData() or "reference"),
            "status": str(self.status_combo.currentData() or "draft"),
            "tags": tags,
            "paths": paths,
            "source": self.source_edit.text().strip(),
            "content": self.body_edit.toPlainText().strip(),
            "editing": bool(self._editing),
        }

    @property
    def editing(self) -> bool:
        return bool(self._editing)

    def set_saving(self, saving: bool) -> None:
        self._saving = bool(saving)
        self.meta_panel.setEnabled(not self._saving)
        self.splitter.setEnabled(not self._saving)
        self.cancel_button.setEnabled(not self._saving)
        self.save_button.setEnabled(not self._saving)
        self.save_button.setText(
            tr("settings.knowledge_saving")
            if self._saving
            else tr("settings.knowledge_save")
        )
        if self._saving:
            self.set_error_text("")

    def set_error(self, message: str) -> None:
        self.set_error_text(
            tr("settings.knowledge_save_failed", error=str(message or "")) if message else ""
        )

    def set_error_text(self, message: str) -> None:
        self.error_label.setText(str(message or ""))
        self.error_label.setVisible(bool(message))

    def reject(self) -> None:  # noqa: D401 - Qt API
        if self._saving:
            return
        super().reject()

    # ── internals ─────────────────────────────────────────────────────────
    def _scope_label(self, scope: str) -> str:
        key = str(scope or "global").strip().lower()
        if key in ("project", "workspace"):
            return tr("settings.knowledge_scope.project")
        return tr("settings.knowledge_scope.global")

    def _set_scope_label(self) -> None:
        self.target_label.setText(
            tr(
                "settings.knowledge_editor_target",
                scope=self._scope_label(self._scope),
                path=self._target_path or tr("settings.knowledge_meta_none"),
            )
        )

    def _update_title(self) -> None:
        self.title_label.setText(
            tr(
                "settings.knowledge_edit_title"
                if self._editing
                else "settings.knowledge_create_title"
            )
        )

    def _rebuild_combos(self) -> None:
        for combo, options, default in (
            (
                self.kind_combo,
                (
                    ("reference", "settings.knowledge_kind.reference"),
                    ("decision", "settings.knowledge_kind.decision"),
                    ("pattern", "settings.knowledge_kind.pattern"),
                    ("gotcha", "settings.knowledge_kind.gotcha"),
                ),
                "reference",
            ),
            (
                self.status_combo,
                (
                    ("draft", "settings.knowledge_status.draft"),
                    ("active", "settings.knowledge_status.active"),
                    ("archived", "settings.knowledge_status.archived"),
                ),
                "draft",
            ),
        ):
            current = str(combo.currentData() or default)
            combo.blockSignals(True)
            try:
                combo.clear()
                for value, key in options:
                    combo.addItem(tr(key), value)
                self._set_combo_data(combo, current)
            finally:
                combo.blockSignals(False)

    @staticmethod
    def _set_combo_data(combo: MaterialComboBox, value: str) -> None:
        index = combo.findData(value)
        combo.setCurrentIndex(index if index >= 0 else 0)

    def _on_id_edited(self, _text: str) -> None:
        if not self._loading_fields:
            self._id_manual = True

    @staticmethod
    def _slug_from_title(title: str) -> str:
        slug = re.sub(r"[^a-z0-9]+", "-", str(title or "").lower()).strip("-")
        return slug[:64].strip("-")

    def _on_title_changed(self, text: str) -> None:
        if self._loading_fields or self._editing or self._id_manual:
            return
        slug = self._slug_from_title(text)
        if slug:
            self.id_edit.setText(slug)
        elif not self.id_edit.text().strip():
            self.id_edit.clear()

    def _schedule_preview(self) -> None:
        if self._loading_fields:
            return
        self._preview_timer.start()

    def _update_preview(self) -> None:
        content = self.body_edit.toPlainText().strip()
        has_content = bool(content)
        self.preview_empty_label.setVisible(not has_content)
        self.preview_view.setVisible(has_content)
        if not has_content:
            self.preview_view.set_markdown_html("")
            return
        self.preview_view.set_markdown_html(
            render_chat_markdown(
                content,
                palette=M3,
                theme=current_theme(),
                families=list(current_families()),
                scale=current_scale(),
            )
        )

    def _handle_save(self) -> None:
        if self._saving:
            return
        entry_id = self.id_edit.text().strip()
        if not _ID_RE.match(entry_id):
            self.set_error_text(tr("settings.knowledge_id_invalid"))
            return
        if not self.title_edit.text().strip():
            self.set_error_text(tr("settings.knowledge_title_required"))
            return
        if not self.body_edit.toPlainText().strip():
            self.set_error_text(tr("settings.knowledge_content_required"))
            return
        self.set_error_text("")
        self.save_requested.emit(self.payload())

    def _on_appearance_changed(self, *_args: object) -> None:
        if self.isVisible():
            self._update_preview()

    def retranslate(self, *_args: object) -> None:
        if not hasattr(self, "title_edit"):
            return
        self._update_title()
        self.setWindowTitle(self.title_label.text())
        self._set_scope_label()
        self._rebuild_combos()
        self.kind_field_label.setText(tr("settings.knowledge_field_kind"))
        self.status_field_label.setText(tr("settings.knowledge_field_status"))
        self.title_field_label.setText(tr("settings.knowledge_field_title"))
        self.id_field_label.setText(tr("settings.knowledge_field_id"))
        self.tags_field_label.setText(tr("settings.knowledge_field_tags"))
        self.paths_field_label.setText(tr("settings.knowledge_field_paths"))
        self.source_field_label.setText(tr("settings.knowledge_field_source"))
        self.body_field_label.setText(tr("settings.knowledge_field_body"))
        self.title_edit.setPlaceholderText(
            tr("settings.knowledge_field_title_placeholder")
        )
        self.id_edit.setPlaceholderText(tr("settings.knowledge_field_id_placeholder"))
        self.id_edit.setToolTip(tr("settings.knowledge_field_id_hint"))
        self.id_hint_label.setText(tr("settings.knowledge_field_id_hint"))
        tags_hint = tr("settings.knowledge_field_tags_hint")
        self.tags_edit.setPlaceholderText(tags_hint)
        self.tags_edit.setToolTip(tags_hint)
        self.tags_hint_label.setText(tags_hint)
        paths_hint = tr("settings.knowledge_field_paths_hint")
        self.paths_edit.setPlaceholderText(paths_hint)
        self.paths_edit.setToolTip(paths_hint)
        self.paths_hint_label.setText(paths_hint)
        self.source_edit.setPlaceholderText(
            tr("settings.knowledge_field_source_placeholder")
        )
        self.body_edit.setPlaceholderText(
            tr("settings.knowledge_field_body_placeholder")
        )
        self.preview_title.setText(tr("settings.knowledge_preview_title"))
        self.preview_empty_label.setText(tr("settings.knowledge_preview_empty"))
        self.cancel_button.setText(tr("common.cancel"))
        self.save_button.setText(
            tr("settings.knowledge_saving")
            if self._saving
            else tr("settings.knowledge_save")
        )
        self._update_preview()


__all__ = ["KnowledgeEditorDialog"]
