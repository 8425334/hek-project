"""Settings section for browsing advisory knowledge entries (read-only).

The section is reusable across scopes: the Settings dialog currently mounts it
with the global scope, while workspace/project knowledge can later mount the
same component with ``scope="project"`` and the workspace project root.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidgetItem,
    QScrollArea,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ...i18n import tr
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
from ...ui.style import (
    make_button,
    make_icon_button,
    make_label,
    make_notice,
    set_chip_tone,
    set_label_color,
)
from ...ui.widgets import (
    ElidedLabel,
    FitListWidget,
    MaterialComboBox,
    MaterialSearchField,
)
from ..markdown_message import MarkdownMessageView

_KIND_TONES = {
    "reference": "info",
    "decision": "processing",
    "pattern": "success",
    "gotcha": "warning",
}
_STATUS_TONES = {
    "draft": "warning",
    "active": "success",
    "archived": "neutral",
}


def _time_text(value: object) -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    return text.replace("T", " ").replace("Z", "")[:19]


class KnowledgeSettingsSection(QWidget):
    """Browse and inspect knowledge entries for one scope (global/project)."""

    refresh_requested = Signal()
    entry_selected = Signal(str)
    link_activated = Signal(str)
    create_requested = Signal()
    edit_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        scope: str = "global",
        heading_key: str = "settings.knowledge_heading",
        hint_key: str = "settings.knowledge_hint",
        empty_key: str = "settings.knowledge_empty",
        embedded: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("knowledgeSettingsSection")
        self._scope = str(scope or "global")
        self._heading_key = heading_key
        self._hint_key = hint_key
        self._empty_key = empty_key
        self._entries: list[dict[str, Any]] = []
        self._filtered: list[dict[str, Any]] = []
        self._current_entry_id = ""
        self._source_path = ""
        self._suppress_selection = False
        self._list_loading = False
        self._list_state_kind = "empty"
        self._detail_payload: dict[str, Any] | None = None
        self._detail_state_kind = "select"
        self._detail_error_text = ""

        layout = QVBoxLayout(self)
        if embedded:
            metrics.margins(layout, 0, 0, 0, 0)
        else:
            metrics.margins(layout, 24, 16, 24, 24)
        metrics.spacing(layout, 10)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 8)
        self.heading_label = make_label(
            tr(self._heading_key), "title_medium", parent=self
        )
        header.addWidget(self.heading_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.count_label = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
        )
        header.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch(1)
        self.new_button = make_button(
            tr("settings.knowledge_new"),
            "tonal",
            self.create_requested.emit,
            parent=self,
            object_name="knowledgeNewButton",
        )
        self.new_button.setFont(make_font("label_medium"))
        metrics.fixed_height(self.new_button, 28)
        header.addWidget(self.new_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.edit_button = make_button(
            tr("settings.knowledge_edit"),
            "outlined",
            self.edit_requested.emit,
            parent=self,
            object_name="knowledgeEditButton",
        )
        self.edit_button.setFont(make_font("label_medium"))
        metrics.fixed_height(self.edit_button, 28)
        self.edit_button.setEnabled(False)
        header.addWidget(self.edit_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.refresh_button = make_icon_button(
            "refresh",
            tr("settings.knowledge_refresh"),
            self.refresh_requested.emit,
            parent=self,
            object_name="knowledgeRefreshButton",
            icon_size=18,
        )
        metrics.fixed_size(self.refresh_button, 30, 30)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)

        self.hint_label = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        self.hint_label.setObjectName("knowledgeHintLabel")
        layout.addWidget(self.hint_label)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setObjectName("knowledgeSplitter")
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        layout.addWidget(self.splitter, 1)

        # ── left: filters + entry list ────────────────────────────────────
        self.list_panel = QFrame(self.splitter)
        self.list_panel.setObjectName("knowledgeListPanel")
        self.list_panel.setMinimumWidth(metrics.px(220))
        self.list_panel.setMaximumWidth(metrics.px(310))
        list_layout = QVBoxLayout(self.list_panel)
        metrics.margins(list_layout, 10, 10, 10, 10)
        metrics.spacing(list_layout, 8)

        self.search_field = MaterialSearchField(
            self.list_panel,
            size="small",
            placeholder=tr("settings.knowledge_search_placeholder"),
        )
        self.search_field.setObjectName("knowledgeSearchField")
        self.search_field.setClearButtonEnabled(False)
        self.search_field.textChanged.connect(self._on_filter_changed)
        list_layout.addWidget(self.search_field)

        filters = QHBoxLayout()
        filters.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(filters, 6)
        self.kind_combo = MaterialComboBox(self.list_panel, size="small")
        self.kind_combo.setObjectName("knowledgeKindFilter")
        self.kind_combo.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.kind_combo, 1)
        self.status_combo = MaterialComboBox(self.list_panel, size="small")
        self.status_combo.setObjectName("knowledgeStatusFilter")
        self.status_combo.currentIndexChanged.connect(self._on_filter_changed)
        filters.addWidget(self.status_combo, 1)
        list_layout.addLayout(filters)

        self.list_stack = QStackedWidget(self.list_panel)
        self.list_stack.setObjectName("knowledgeListStack")
        self.list_widget = FitListWidget(self.list_stack)
        self.list_widget.setObjectName("knowledgeEntryList")
        self.list_widget.setFrameShape(QFrame.Shape.NoFrame)
        self.list_widget.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.list_widget.setSelectionMode(
            FitListWidget.SelectionMode.SingleSelection
        )
        self.list_widget.currentItemChanged.connect(self._on_current_changed)
        self.list_stack.addWidget(self.list_widget)
        self.list_state_label = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self.list_stack,
            object_name="knowledgeListStateLabel",
            wrap=True,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        self.list_state_label.setContentsMargins(12, 24, 12, 24)
        self.list_stack.addWidget(self.list_state_label)
        self.list_stack.setCurrentWidget(self.list_state_label)
        list_layout.addWidget(self.list_stack, 1)
        self.splitter.addWidget(self.list_panel)

        # ── right: detail view ─────────────────────────────────────────────
        self.detail_panel = QFrame(self.splitter)
        self.detail_panel.setObjectName("knowledgeDetailPanel")
        self.detail_panel.setMinimumWidth(metrics.px(320))
        detail_layout = QVBoxLayout(self.detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(0)

        self.detail_stack = QStackedWidget(self.detail_panel)
        self.detail_stack.setObjectName("knowledgeDetailStack")
        self.detail_state_label = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self.detail_stack,
            object_name="knowledgeDetailStateLabel",
            wrap=True,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        self.detail_state_label.setContentsMargins(24, 24, 24, 24)
        self.detail_stack.addWidget(self.detail_state_label)

        self.detail_scroll = QScrollArea(self.detail_stack)
        self.detail_scroll.setObjectName("knowledgeDetailScroll")
        self.detail_scroll.setWidgetResizable(True)
        self.detail_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.detail_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.detail_content = QWidget(self.detail_scroll)
        self.detail_content.setObjectName("knowledgeDetailContent")
        self.detail_content.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        content_layout = QVBoxLayout(self.detail_content)
        metrics.margins(content_layout, 18, 16, 18, 18)
        metrics.spacing(content_layout, 10)

        self.detail_title = make_label(
            "",
            "title_medium",
            parent=self.detail_content,
            object_name="knowledgeDetailTitle",
            wrap=True,
        )
        self.detail_title.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.detail_title.setMinimumWidth(0)
        content_layout.addWidget(self.detail_title)

        self.detail_subtitle = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self.detail_content,
            object_name="knowledgeDetailSubtitle",
            wrap=True,
        )
        self.detail_subtitle.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        self.detail_subtitle.setMinimumWidth(0)
        self.detail_subtitle.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        content_layout.addWidget(self.detail_subtitle)

        badges = QHBoxLayout()
        badges.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(badges, 6)
        self.kind_badge = make_label("", "label_small", parent=self.detail_content)
        self.kind_badge.setObjectName("knowledgeKindBadge")
        badges.addWidget(self.kind_badge)
        self.status_badge = make_label("", "label_small", parent=self.detail_content)
        self.status_badge.setObjectName("knowledgeStatusBadge")
        badges.addWidget(self.status_badge)
        self.advisory_badge = make_label(
            tr("settings.knowledge_authority_advisory"),
            "label_small",
            parent=self.detail_content,
        )
        self.advisory_badge.setObjectName("knowledgeAdvisoryBadge")
        set_chip_tone(self.advisory_badge, "neutral")
        badges.addWidget(self.advisory_badge)
        badges.addStretch(1)
        content_layout.addLayout(badges)

        self.notice_label = make_notice(
            tr("settings.knowledge_readonly_notice"), "info", self.detail_content
        )
        self.notice_label.setObjectName("knowledgeReadonlyNotice")
        content_layout.addWidget(self.notice_label)

        self.meta_widget = QWidget(self.detail_content)
        self.meta_widget.setObjectName("knowledgeDetailMeta")
        self.meta_layout = QGridLayout(self.meta_widget)
        self.meta_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(self.meta_layout, 6)
        self.meta_layout.setColumnStretch(1, 1)
        self._meta_keys: list[str] = []
        self._meta_key_labels: dict[str, QLabel] = {}
        self._meta_value_labels: dict[str, QLabel] = {}
        for meta_key, label_key in (
            ("source", "settings.knowledge_meta_source"),
            ("paths", "settings.knowledge_meta_paths"),
            ("tags", "settings.knowledge_meta_tags"),
            ("created_at", "settings.knowledge_meta_created"),
            ("updated_at", "settings.knowledge_meta_updated"),
            ("approval", "settings.knowledge_meta_approval"),
        ):
            key_label = make_label(
                tr(label_key),
                "body_small",
                color=M3["on_surface_variant"],
                parent=self.meta_widget,
            )
            key_label.setObjectName("knowledgeMetaKey")
            key_label.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            )
            value_label = make_label(
                "",
                "body_small",
                parent=self.meta_widget,
                wrap=True,
            )
            value_label.setObjectName("knowledgeMetaValue")
            value_label.setMinimumWidth(0)
            value_label.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            value_label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
            self._meta_keys.append(meta_key)
            self._meta_key_labels[meta_key] = key_label
            self._meta_value_labels[meta_key] = value_label
        self._rebuild_meta_grid()
        content_layout.addWidget(self.meta_widget)

        self.divider = QFrame(self.detail_content)
        self.divider.setObjectName("knowledgeDetailDivider")
        self.divider.setFrameShape(QFrame.Shape.HLine)
        self.divider.setFixedHeight(1)
        content_layout.addWidget(self.divider)

        self.body_view = MarkdownMessageView(self.detail_content)
        self.body_view.setObjectName("knowledgeDetailBody")
        self.body_view.anchorClicked.connect(
            lambda url: self.link_activated.emit(url.toString())
        )
        content_layout.addWidget(self.body_view)
        content_layout.addStretch(1)

        self.detail_scroll.setWidget(self.detail_content)
        self.detail_stack.addWidget(self.detail_scroll)
        self.detail_stack.setCurrentWidget(self.detail_state_label)
        detail_layout.addWidget(self.detail_stack)
        self.splitter.addWidget(self.detail_panel)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([metrics.px(240), metrics.px(430)])

        theme_manager.theme_changed.connect(self._on_appearance_changed)
        font_manager.font_changed.connect(self._on_appearance_changed)
        font_manager.font_scale_changed.connect(self._on_appearance_changed)
        self.retranslate()

    # ── public API ────────────────────────────────────────────────────────
    def current_entry_id(self) -> str:
        return self._current_entry_id

    def select_entry(self, entry_id: str) -> None:
        """Select an entry by id, clearing filters if it is hidden."""
        target = str(entry_id or "").strip()
        if not target:
            return
        row = self._row_for_id(target)
        if row < 0 and self._entries:
            self._suppress_selection = True
            try:
                self.search_field.blockSignals(True)
                self.kind_combo.blockSignals(True)
                self.status_combo.blockSignals(True)
                self.search_field.clear()
                self.kind_combo.setCurrentIndex(0)
                self.status_combo.setCurrentIndex(0)
                self._populate_list(preferred_id=target)
                self._render_list_state()
            finally:
                self.search_field.blockSignals(False)
                self.kind_combo.blockSignals(False)
                self.status_combo.blockSignals(False)
                self._suppress_selection = False
            row = self._row_for_id(target)
        if row >= 0:
            self._activate_row(row, emit=True, force=True)

    def set_source_path(self, path: str) -> None:
        self._source_path = str(path or "")
        self._update_hint()

    def set_loading(self, loading: bool) -> None:
        self._list_loading = bool(loading)
        self.refresh_button.setEnabled(not bool(loading))
        if loading:
            self._list_state_kind = "loading"
            self._show_list_state(tr("settings.knowledge_loading"))
        elif self._list_state_kind == "loading":
            self._render_list_state()
        self._update_action_state()

    def set_entries(self, entries: list[dict[str, Any]]) -> None:
        normalized: list[dict[str, Any]] = []
        for item in entries or []:
            if not isinstance(item, dict):
                continue
            entry = dict(item)
            entry["tags"] = [
                str(tag) for tag in (entry.get("tags") or []) if str(tag).strip()
            ]
            entry["paths"] = [
                str(path) for path in (entry.get("paths") or []) if str(path).strip()
            ]
            normalized.append(entry)
        self._entries = normalized
        self._list_loading = False
        self.refresh_button.setEnabled(True)
        self._update_count()
        self._populate_list(preferred_id=self._current_entry_id)
        if self._filtered:
            row = self._row_for_id(self._current_entry_id)
            if row < 0:
                row = 0
            self._activate_row(row, emit=True, force=True)
        else:
            self._current_entry_id = ""
            self._show_detail_state(
                "select" if self._entries else "empty",
                tr("settings.knowledge_select_hint")
                if self._entries
                else tr(self._empty_key),
            )

    def set_entries_error(self, message: str) -> None:
        self._entries = []
        self._filtered = []
        self._current_entry_id = ""
        self._list_loading = False
        self.refresh_button.setEnabled(True)
        self._update_count()
        self._list_state_kind = "error"
        self._show_list_state(
            tr("settings.knowledge_error", error=str(message or tr("common.unknown_error")))
        )
        self._show_detail_state("select", tr("settings.knowledge_select_hint"))
        self._update_action_state()

    def set_detail_loading(self, entry_id: str) -> None:
        del entry_id
        self._detail_payload = None
        self._show_detail_state("loading", tr("settings.knowledge_detail_loading"))

    def set_entry_detail(self, payload: dict[str, Any]) -> None:
        if not isinstance(payload, dict):
            self.set_detail_error(tr("detail.invalid_data"))
            return
        entry = payload.get("entry")
        if not isinstance(entry, dict):
            entry = {}
        self._detail_payload = {
            "entry": dict(entry),
            "content": str(payload.get("content") or ""),
        }
        self._detail_error_text = ""
        self.detail_stack.setCurrentWidget(self.detail_scroll)
        self._render_detail_payload()
        self._update_action_state()

    def set_detail_error(self, message: str) -> None:
        self._detail_payload = None
        self._detail_error_text = str(message or tr("common.unknown_error"))
        self._show_detail_state(
            "error",
            tr("settings.knowledge_detail_error", error=self._detail_error_text),
        )

    def retranslate(self, *_args: object) -> None:
        self.heading_label.setText(tr(self._heading_key))
        self.new_button.setText(tr("settings.knowledge_new"))
        self.edit_button.setText(tr("settings.knowledge_edit"))
        self.refresh_button.setToolTip(tr("settings.knowledge_refresh"))
        self.refresh_button.setAccessibleName(tr("settings.knowledge_refresh"))
        self.search_field.setPlaceholderText(
            tr("settings.knowledge_search_placeholder")
        )
        self._rebuild_filter_combos()
        self._update_count()
        self._update_hint()
        self.advisory_badge.setText(tr("settings.knowledge_authority_advisory"))
        self.notice_label.setText(tr("settings.knowledge_readonly_notice"))
        for meta_key, label_key in (
            ("source", "settings.knowledge_meta_source"),
            ("paths", "settings.knowledge_meta_paths"),
            ("tags", "settings.knowledge_meta_tags"),
            ("created_at", "settings.knowledge_meta_created"),
            ("updated_at", "settings.knowledge_meta_updated"),
            ("approval", "settings.knowledge_meta_approval"),
        ):
            label = self._meta_key_labels.get(meta_key)
            if label is not None:
                label.setText(tr(label_key))
        self._suppress_selection = True
        try:
            self._populate_list(preferred_id=self._current_entry_id)
        finally:
            self._suppress_selection = False
        self._render_list_state()
        if self._detail_payload is not None:
            self._render_detail_payload()
        else:
            self._render_detail_state()
        self._update_action_state()

    # ── internals: filters/list ───────────────────────────────────────────
    def _update_hint(self) -> None:
        self.hint_label.setText(
            tr(self._hint_key, path=self._source_path or "…")
        )

    def _update_count(self) -> None:
        self.count_label.setText(
            tr("settings.knowledge_count", count=len(self._entries))
        )

    def _rebuild_filter_combos(self) -> None:
        for combo, first_key, options in (
            (
                self.kind_combo,
                "settings.knowledge_filter_all",
                (
                    ("reference", "settings.knowledge_kind.reference"),
                    ("decision", "settings.knowledge_kind.decision"),
                    ("pattern", "settings.knowledge_kind.pattern"),
                    ("gotcha", "settings.knowledge_kind.gotcha"),
                ),
            ),
            (
                self.status_combo,
                "settings.knowledge_filter_all",
                (
                    ("active", "settings.knowledge_status.active"),
                    ("draft", "settings.knowledge_status.draft"),
                    ("archived", "settings.knowledge_status.archived"),
                ),
            ),
        ):
            current = combo.currentData()
            combo.blockSignals(True)
            try:
                combo.clear()
                combo.addItem(tr(first_key), "")
                for value, key in options:
                    combo.addItem(tr(key), value)
                index = combo.findData(current)
                combo.setCurrentIndex(index if index >= 0 else 0)
            finally:
                combo.blockSignals(False)
        self.kind_combo.setToolTip(tr("settings.knowledge_filter_kind"))
        self.kind_combo.setAccessibleName(tr("settings.knowledge_filter_kind"))
        self.status_combo.setToolTip(tr("settings.knowledge_filter_status"))
        self.status_combo.setAccessibleName(tr("settings.knowledge_filter_status"))

    def _kind_label(self, value: object) -> str:
        key = str(value or "").strip().lower()
        if not key:
            return tr("settings.knowledge_meta_none")
        return tr(f"settings.knowledge_kind.{key}") if key in (
            "reference",
            "decision",
            "pattern",
            "gotcha",
        ) else key

    def _status_label(self, value: object) -> str:
        key = str(value or "").strip().lower()
        if not key:
            return tr("settings.knowledge_meta_none")
        return tr(f"settings.knowledge_status.{key}") if key in (
            "draft",
            "active",
            "archived",
        ) else key

    def _scope_label(self, value: object) -> str:
        key = str(value or self._scope or "global").strip().lower()
        if key == "project":
            return tr("settings.knowledge_scope.project")
        return tr("settings.knowledge_scope.global")

    def _filtered_entries(self) -> list[dict[str, Any]]:
        query = self.search_field.text().strip().lower()
        kind = str(self.kind_combo.currentData() or "")
        status = str(self.status_combo.currentData() or "")
        result: list[dict[str, Any]] = []
        for entry in self._entries:
            if kind and str(entry.get("kind") or "") != kind:
                continue
            if status and str(entry.get("status") or "") != status:
                continue
            if query:
                haystack = " ".join(
                    [
                        str(entry.get("title") or ""),
                        str(entry.get("id") or ""),
                        str(entry.get("source") or ""),
                        " ".join(str(tag) for tag in entry.get("tags") or []),
                        " ".join(str(path) for path in entry.get("paths") or []),
                    ]
                ).lower()
                if query not in haystack:
                    continue
            result.append(entry)
        status_rank = {"active": 0, "draft": 1, "archived": 2}
        result.sort(
            key=lambda item: (
                status_rank.get(str(item.get("status") or ""), 3),
                -self._timestamp_key(item.get("updated_at")),
                str(item.get("title") or item.get("id") or "").lower(),
            )
        )
        return result

    @staticmethod
    def _timestamp_key(value: object) -> int:
        text = str(value or "").strip()
        if not text:
            return 0
        digits = "".join(ch for ch in text if ch.isdigit())
        try:
            return int(digits[:14]) if digits else 0
        except ValueError:
            return 0

    def _populate_list(self, *, preferred_id: str = "") -> None:
        if self._list_loading:
            return
        self._filtered = self._filtered_entries()
        self.list_widget.blockSignals(True)
        try:
            self.list_widget.clear()
            for entry in self._filtered:
                entry_id = str(entry.get("id") or "")
                item = QListWidgetItem()
                item.setData(Qt.ItemDataRole.UserRole, entry_id)
                item.setToolTip(
                    str(entry.get("title") or entry.get("id") or "")
                )
                item.setSizeHint(QSize(0, metrics.px(58)))
                row = self._build_list_row(entry)
                self.list_widget.addItem(item)
                self.list_widget.setItemWidget(item, row)
            row_index = self._row_for_id(preferred_id)
            if row_index >= 0:
                self.list_widget.setCurrentRow(row_index)
            else:
                self.list_widget.setCurrentRow(-1)
        finally:
            self.list_widget.blockSignals(False)
        self._render_list_state()

    def _build_list_row(self, entry: dict[str, Any]) -> QWidget:
        row = QWidget(self.list_widget)
        row.setObjectName("knowledgeEntryRow")
        row.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout = QVBoxLayout(row)
        metrics.margins(layout, 10, 7, 10, 7)
        layout.setSpacing(2)

        title = ElidedLabel(
            str(entry.get("title") or entry.get("id") or ""), row
        )
        title.setObjectName("knowledgeEntryTitle")
        title.setFont(make_font("label_medium"))
        set_label_color(title, M3["on_surface"])
        title.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        layout.addWidget(title)

        summary_parts = [
            self._kind_label(entry.get("kind")),
            self._status_label(entry.get("status")),
        ]
        tags = [str(tag) for tag in entry.get("tags") or [] if str(tag).strip()]
        if tags:
            summary_parts.append(" ".join(f"#{tag}" for tag in tags[:3]))
        summary = make_label(
            " · ".join(part for part in summary_parts if part),
            "body_small",
            color=M3["on_surface_variant"],
            parent=row,
            object_name="knowledgeEntrySummary",
        )
        summary.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        layout.addWidget(summary)
        return row

    def _row_for_id(self, entry_id: str) -> int:
        target = str(entry_id or "")
        if not target:
            return -1
        for index in range(self.list_widget.count()):
            item = self.list_widget.item(index)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == target:
                return index
        return -1

    def _render_list_state(self) -> None:
        if self._list_loading:
            self._list_state_kind = "loading"
            self._show_list_state(tr("settings.knowledge_loading"))
            return
        if not self._entries:
            self._list_state_kind = "empty"
            self._show_list_state(tr(self._empty_key))
            return
        if not self._filtered:
            self._list_state_kind = "no_matches"
            self._show_list_state(tr("settings.knowledge_no_matches"))
            return
        self._list_state_kind = "list"
        self.list_stack.setCurrentWidget(self.list_widget)

    def _show_list_state(self, text: str) -> None:
        self.list_state_label.setText(str(text or ""))
        self.list_stack.setCurrentWidget(self.list_state_label)

    def _activate_row(self, row: int, *, emit: bool, force: bool = False) -> None:
        if row < 0 or row >= self.list_widget.count():
            return
        item = self.list_widget.item(row)
        if item is None:
            return
        entry_id = str(item.data(Qt.ItemDataRole.UserRole) or "")
        self._suppress_selection = True
        try:
            self.list_widget.setCurrentRow(row)
        finally:
            self._suppress_selection = False
        if not entry_id:
            return
        changed = entry_id != self._current_entry_id
        self._current_entry_id = entry_id
        if emit and (force or changed or self._detail_payload is None):
            if force:
                self._detail_payload = None
            self.entry_selected.emit(entry_id)

    def _on_filter_changed(self, *_args: object) -> None:
        if self._list_loading:
            return
        previous = self._current_entry_id
        self._suppress_selection = True
        try:
            self._populate_list(preferred_id=previous)
        finally:
            self._suppress_selection = False
        if not self._entries or not self._filtered:
            self._current_entry_id = ""
            self._show_detail_state(
                "select" if self._entries else "empty",
                tr("settings.knowledge_select_hint")
                if self._entries
                else tr(self._empty_key),
            )
            return
        row = self._row_for_id(previous)
        if row < 0:
            row = 0
        self._activate_row(row, emit=True)

    def _on_current_changed(
        self,
        current: QListWidgetItem | None,
        _previous: QListWidgetItem | None,
    ) -> None:
        if self._suppress_selection or current is None:
            return
        entry_id = str(current.data(Qt.ItemDataRole.UserRole) or "")
        if not entry_id:
            return
        changed = entry_id != self._current_entry_id
        self._current_entry_id = entry_id
        if changed or self._detail_payload is None:
            self.entry_selected.emit(entry_id)

    # ── internals: detail ─────────────────────────────────────────────────
    def _rebuild_meta_grid(self) -> None:
        while self.meta_layout.count():
            item = self.meta_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
        for row_index, meta_key in enumerate(self._meta_keys):
            key_label = self._meta_key_labels[meta_key]
            value_label = self._meta_value_labels[meta_key]
            key_label.setParent(self.meta_widget)
            value_label.setParent(self.meta_widget)
            self.meta_layout.addWidget(
                key_label, row_index, 0, Qt.AlignmentFlag.AlignTop
            )
            self.meta_layout.addWidget(
                value_label, row_index, 1, Qt.AlignmentFlag.AlignTop
            )

    def _set_meta_value(self, meta_key: str, value: str) -> None:
        key_label = self._meta_key_labels.get(meta_key)
        value_label = self._meta_value_labels.get(meta_key)
        if key_label is None or value_label is None:
            return
        visible = bool(value)
        key_label.setVisible(visible)
        value_label.setVisible(visible)
        value_label.setText(value)

    def _render_detail_payload(self) -> None:
        payload = self._detail_payload
        if payload is None:
            return
        entry = payload.get("entry") if isinstance(payload.get("entry"), dict) else {}
        entry_id = str(entry.get("id") or "")
        title = str(entry.get("title") or entry_id or tr("settings.knowledge_meta_none"))
        kind = str(entry.get("kind") or "")
        status = str(entry.get("status") or "")
        scope = str(entry.get("scope") or self._scope)
        self.detail_title.setText(title)
        self.detail_subtitle.setText(
            tr(
                "settings.knowledge_detail_subtitle",
                id=entry_id,
                scope=self._scope_label(scope),
            )
        )
        self.kind_badge.setText(self._kind_label(kind))
        set_chip_tone(self.kind_badge, _KIND_TONES.get(kind, "neutral"))
        self.status_badge.setText(self._status_label(status))
        set_chip_tone(self.status_badge, _STATUS_TONES.get(status, "neutral"))

        none = tr("settings.knowledge_meta_none")
        self._set_meta_value("source", str(entry.get("source") or "") or none)
        paths = [str(item) for item in entry.get("paths") or [] if str(item).strip()]
        self._set_meta_value("paths", "  ·  ".join(paths) if paths else "")
        tags = [str(item) for item in entry.get("tags") or [] if str(item).strip()]
        self._set_meta_value(
            "tags", "  ".join(f"#{tag}" for tag in tags) if tags else ""
        )
        created = _time_text(entry.get("created_at"))
        updated = _time_text(entry.get("updated_at"))
        self._set_meta_value("created_at", created or "")
        self._set_meta_value("updated_at", updated or "")
        approved_by = str(entry.get("approved_by") or "").strip()
        approved_at = _time_text(entry.get("approved_at"))
        approval = ""
        if approved_by or approved_at:
            approval = tr(
                "settings.knowledge_meta_approved_by",
                by=approved_by or none,
                at=approved_at or none,
            )
        self._set_meta_value("approval", approval)

        content = str(payload.get("content") or "").strip()
        self.body_view.set_markdown_html(
            render_chat_markdown(
                content or f"*{tr('settings.knowledge_meta_none')}*",
                palette=M3,
                theme=current_theme(),
                families=list(current_families()),
                scale=current_scale(),
            )
        )

    def _show_detail_state(self, kind: str, text: str) -> None:
        self._detail_payload = None
        self._detail_state_kind = str(kind or "select")
        self.detail_state_label.setText(str(text or ""))
        self.detail_stack.setCurrentWidget(self.detail_state_label)
        self._update_action_state()

    def _render_detail_state(self) -> None:
        if self._detail_state_kind == "loading":
            self._show_detail_state(
                "loading", tr("settings.knowledge_detail_loading")
            )
        elif self._detail_state_kind == "error":
            self._show_detail_state(
                "error",
                tr(
                    "settings.knowledge_detail_error",
                    error=self._detail_error_text or tr("common.unknown_error"),
                ),
            )
        elif self._detail_state_kind == "empty":
            self._show_detail_state("empty", tr(self._empty_key))
        else:
            self._show_detail_state(
                "select", tr("settings.knowledge_select_hint")
            )

    def _on_appearance_changed(self, *_args: object) -> None:
        if self._detail_payload is not None:
            self._render_detail_payload()

    def _update_action_state(self) -> None:
        has_detail = self._detail_payload is not None
        self.new_button.setEnabled(not self._list_loading)
        self.edit_button.setEnabled(has_detail and not self._list_loading)
        self._update_action_tooltips()

    def _update_action_tooltips(self) -> None:
        if hasattr(self, "new_button"):
            self.new_button.setToolTip(tr("settings.knowledge_new"))
            self.new_button.setAccessibleName(tr("settings.knowledge_new"))
            self.edit_button.setToolTip(tr("settings.knowledge_edit"))
            self.edit_button.setAccessibleName(tr("settings.knowledge_edit"))


__all__ = ["KnowledgeSettingsSection"]
