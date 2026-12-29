"""Conversation history tree for the workspace agent workbench.

Renders persisted conversations as a real two-level tree: top-level project
nodes (with folder icon, count and expand/collapse) containing conversation
child nodes (title, last-message preview and hover/active delete affordance).
The component only emits intent signals and never touches persistence or agent
sessions.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QSizePolicy,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ...i18n import tr
from ...theme import M3, icon_font, make_font
from ...ui.style import make_button, make_icon_button, make_label, set_label_color

_GROUP_ROLE = "group"


class _ConversationTreeItem(QTreeWidgetItem):
    """Tree item accepting the QListWidgetItem single-argument ``data(role)``."""

    def data(self, column_or_role: int, role: int | None = None) -> Any:  # type: ignore[override]
        if role is None:
            return super().data(0, column_or_role)
        return super().data(column_or_role, role)


class _ConversationTreeWidget(QTreeWidget):
    """QTreeWidget with a flat-row compatibility facade for existing callers."""

    def visible_rows(self) -> list[QTreeWidgetItem]:
        rows: list[QTreeWidgetItem] = []
        for index in range(self.topLevelItemCount()):
            parent = self.topLevelItem(index)
            if parent is None:
                continue
            rows.append(parent)
            if parent.isExpanded():
                for child_index in range(parent.childCount()):
                    child = parent.child(child_index)
                    if child is not None:
                        rows.append(child)
        return rows

    def count(self) -> int:
        return len(self.visible_rows())

    def item(self, index: int) -> QTreeWidgetItem | None:
        rows = self.visible_rows()
        return rows[index] if 0 <= index < len(rows) else None

    def setCurrentRow(self, index: int) -> None:  # noqa: N802 - compat API
        target = self.item(index)
        if target is not None:
            self.setCurrentItem(target)

    def itemWidget(self, item: QTreeWidgetItem) -> QWidget | None:  # type: ignore[override]
        return super().itemWidget(item, 0)

    def setItemWidget(self, item: QTreeWidgetItem, widget: QWidget) -> None:  # type: ignore[override]
        super().setItemWidget(item, 0, widget)


class ConversationList(QFrame):
    """Left sidebar with the new-conversation action and project-grouped tree."""

    new_requested = Signal()
    conversation_selected = Signal(str)
    conversation_delete_requested = Signal(str)
    collapsed_changed = Signal(bool)

    _EXPANDED_WIDTH = 276
    _COLLAPSED_WIDTH = 52

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("conversationSidebar")
        self.setFixedWidth(self._EXPANDED_WIDTH)
        self._collapsed = False
        self._groups: list[dict[str, Any]] = []
        self._conversations: list[dict[str, Any]] = []
        self._active_conversation_id = ""
        self._suppress_history_signal = False
        self._collapsed_groups: set[str] = set()
        self._delete_buttons: dict[str, Any] = {}
        self._title_labels: dict[str, Any] = {}
        self._preview_labels: dict[str, Any] = {}
        self._row_widgets: dict[str, QWidget] = {}
        self._row_items: dict[str, QTreeWidgetItem] = {}
        self._group_items: dict[str, QTreeWidgetItem] = {}
        self._group_headers: dict[str, QWidget] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header_host = QWidget(self)
        header_host.setObjectName("conversationSidebarHeader")
        header_host.setFixedHeight(28)
        header = QHBoxLayout(header_host)
        header.setContentsMargins(2, 0, 2, 0)
        header.setSpacing(4)
        self._header_layout = header
        self.collapse_button = make_icon_button(
            "chevron_left",
            tr("workspace.chat.collapse_history"),
            self._on_collapse_clicked,
            parent=self,
            object_name="conversationHistoryCollapseButton",
            icon_size=18,
        )
        self.collapse_button.setFixedSize(26, 26)
        header.addWidget(
            self.collapse_button, 0, Qt.AlignmentFlag.AlignVCenter
        )
        self.history_title_label = make_label(
            "",
            "label_medium",
            parent=self,
            object_name="historyTitleLabel",
        )
        header.addWidget(
            self.history_title_label, 1, Qt.AlignmentFlag.AlignVCenter
        )
        self.new_conversation_button = make_button(
            "",
            "outlined",
            self.new_requested.emit,
            parent=self,
            object_name="workspaceNewConversationButton",
        )
        self.new_conversation_button.setFont(make_font("label_medium"))
        self.new_conversation_button.setFixedHeight(28)
        self.new_conversation_button.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        header.addWidget(
            self.new_conversation_button, 0, Qt.AlignmentFlag.AlignVCenter
        )
        layout.addWidget(header_host)

        self.list_widget = _ConversationTreeWidget(self)
        self.list_widget.setObjectName("conversationHistoryList")
        self.list_widget.setFrameShape(QFrame.Shape.NoFrame)
        self.list_widget.setHeaderHidden(True)
        self.list_widget.setRootIsDecorated(False)
        self.list_widget.setIndentation(0)
        self.list_widget.setAnimated(True)
        self.list_widget.setUniformRowHeights(False)
        self.list_widget.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.list_widget.setVerticalScrollMode(
            QTreeWidget.ScrollMode.ScrollPerItem
        )
        self.list_widget.setSelectionMode(
            QTreeWidget.SelectionMode.SingleSelection
        )
        self.list_widget.currentItemChanged.connect(self._on_current_item_changed)
        self.list_widget.itemExpanded.connect(self._on_group_expanded)
        self.list_widget.itemCollapsed.connect(self._on_group_collapsed)
        layout.addWidget(self.list_widget, 1)
        # Keeps the rail toggle pinned to the top when the tree is collapsed.
        layout.addStretch(0)
        self.retranslate()

    # ── public API ────────────────────────────────────────────────────────
    @property
    def conversations(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._conversations]

    @property
    def groups(self) -> list[dict[str, Any]]:
        return [
            {
                "key": str(group.get("key") or ""),
                "name": str(group.get("name") or ""),
                "conversations": [dict(item) for item in group.get("conversations", [])],
            }
            for group in self._groups
        ]

    def is_collapsed(self) -> bool:
        return self._collapsed

    def set_collapsed(self, collapsed: bool) -> None:
        """Collapse the whole history sidebar to a compact rail or expand it."""
        value = bool(collapsed)
        if value == self._collapsed:
            return
        self._collapsed = value
        self.history_title_label.setVisible(not value)
        self.new_conversation_button.setVisible(not value)
        self.list_widget.setVisible(not value)
        self.collapse_button.setText("chevron_right" if value else "chevron_left")
        self.collapse_button.setToolTip(
            tr(
                "workspace.chat.expand_history"
                if value
                else "workspace.chat.collapse_history"
            )
        )
        self.collapse_button.setAccessibleName(self.collapse_button.toolTip())
        self._header_layout.setContentsMargins(
            13 if value else 2, 0, 13 if value else 2, 0
        )
        self.setFixedWidth(
            self._COLLAPSED_WIDTH if value else self._EXPANDED_WIDTH
        )
        self.collapsed_changed.emit(value)

    def _on_collapse_clicked(self, _checked: bool = False) -> None:
        self.set_collapsed(not self._collapsed)

    def group_header(self, key: str) -> QWidget | None:
        return self._group_headers.get(str(key))

    def group_item(self, key: str) -> QTreeWidgetItem | None:
        return self._group_items.get(str(key))

    def row_item(self, conversation_id: str) -> QTreeWidgetItem | None:
        return self._row_items.get(str(conversation_id))

    def current_conversation_id(self) -> str:
        item = self.list_widget.currentItem()
        if item is not None:
            value = item.data(0, Qt.ItemDataRole.UserRole)
            if isinstance(value, str) and value:
                return value
        return self._active_conversation_id

    def set_conversations(
        self, conversations: list[dict[str, Any]], active_id: str = ""
    ) -> None:
        """Compatibility wrapper: render a flat list in a single group."""
        items = [
            {
                "id": str(item.get("id") or ""),
                "title": str(item.get("title") or ""),
                "preview": str(item.get("preview") or ""),
                "updated_at": str(item.get("updated_at") or ""),
                "project_path": str(item.get("project_path") or ""),
                "project_name": str(item.get("project_name") or ""),
            }
            for item in conversations
            if isinstance(item, dict) and item.get("id")
        ]
        self.set_grouped_conversations(
            [
                {
                    "key": "",
                    "name": tr("workspace.chat.unassigned_group"),
                    "conversations": items,
                }
            ],
            active_id,
        )

    def set_grouped_conversations(
        self, groups: list[dict[str, Any]], active_id: str = ""
    ) -> None:
        self._groups = []
        self._conversations = []
        for group in groups:
            if not isinstance(group, dict):
                continue
            items = [
                {
                    "id": str(item.get("id") or ""),
                    "title": str(item.get("title") or ""),
                    "preview": str(item.get("preview") or ""),
                    "updated_at": str(item.get("updated_at") or ""),
                    "project_path": str(item.get("project_path") or ""),
                    "project_name": str(item.get("project_name") or ""),
                }
                for item in (group.get("conversations") or [])
                if isinstance(item, dict) and item.get("id")
            ]
            if not items and not str(group.get("key") or ""):
                continue
            key = str(group.get("key") or "")
            name = str(group.get("name") or "") or tr("workspace.chat.unassigned_group")
            self._groups.append({"key": key, "name": name, "conversations": items})
            self._conversations.extend(items)
        self._active_conversation_id = str(active_id or "")
        self._render()

    def clear(self) -> None:
        self._groups = []
        self._conversations = []
        self._active_conversation_id = ""
        self._collapsed_groups = set()
        self._delete_buttons = {}
        self._title_labels = {}
        self._preview_labels = {}
        self._row_widgets = {}
        self._row_items = {}
        self._group_items = {}
        self._group_headers = {}
        self._suppress_history_signal = True
        try:
            self.list_widget.clear()
        finally:
            self._suppress_history_signal = False

    def conversation_delete_button(self, conversation_id: str) -> Any | None:
        return self._delete_buttons.get(str(conversation_id))

    def update_conversation_title(self, conversation_id: str, title: str) -> None:
        cid = str(conversation_id)
        for group in self._groups:
            for item in group["conversations"]:
                if item["id"] == cid:
                    item["title"] = str(title or "")
                    break
        for item in self._conversations:
            if item["id"] == cid:
                item["title"] = str(title or "")
                break
        display = str(title or "") or self._conversation_title({"title": ""})
        row = self._row_items.get(cid)
        if row is not None:
            row.setToolTip(0, display)
            widget = self.list_widget.itemWidget(row)
            if widget is not None:
                widget.setToolTip(display)
            label = self._title_labels.get(cid)
            if label is not None:
                label.setText(display)
                label.setToolTip(display)

    def update_conversation_preview(
        self, conversation_id: str, preview: str
    ) -> None:
        cid = str(conversation_id)
        value = str(preview or "").strip()
        for group in self._groups:
            for item in group["conversations"]:
                if item["id"] == cid:
                    item["preview"] = value
                    break
        for item in self._conversations:
            if item["id"] == cid:
                item["preview"] = value
                break
        label = self._preview_labels.get(cid)
        if label is not None:
            label.setText(value)
            label.setToolTip(value)
            label.setVisible(bool(value))
        row = self._row_items.get(cid)
        if row is not None:
            row.setSizeHint(0, QSize(0, 44 if value else 30))

    def set_enabled(self, enabled: bool) -> None:
        self.new_conversation_button.setEnabled(bool(enabled))
        self.list_widget.setEnabled(bool(enabled))

    def eventFilter(self, watched: object, event: object) -> bool:  # noqa: N802
        event_type = getattr(event, "type", lambda: None)()
        group_key = (
            getattr(watched, "property", lambda _name: None)("groupKey")
            if watched is not None
            else None
        )
        if isinstance(group_key, str) and group_key:
            if event_type == QEvent.Type.MouseButtonPress:
                group_item = self._group_items.get(group_key)
                if group_item is not None:
                    group_item.setExpanded(not group_item.isExpanded())
                    self._sync_group_chevron(group_key)
                return True
        conversation_id = (
            getattr(watched, "property", lambda _name: None)("conversationId")
            if watched is not None
            else None
        )
        if isinstance(conversation_id, str) and conversation_id:
            if event_type == QEvent.Type.Enter:
                self._set_conversation_delete_revealed(conversation_id, True)
            elif event_type == QEvent.Type.Leave:
                self._set_conversation_delete_revealed(conversation_id, False)
            elif event_type == QEvent.Type.MouseButtonPress:
                row = self._row_items.get(conversation_id)
                if row is not None:
                    self.list_widget.setCurrentItem(row)
                    return True
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def retranslate(self, *_args: object) -> None:
        self.history_title_label.setText(tr("workspace.chat.history_title"))
        collapse_key = (
            "workspace.chat.expand_history"
            if self._collapsed
            else "workspace.chat.collapse_history"
        )
        self.collapse_button.setToolTip(tr(collapse_key))
        self.collapse_button.setAccessibleName(tr(collapse_key))
        new_text = tr("workspace.chat.new")
        self.new_conversation_button.setText(new_text)
        self.new_conversation_button.setMinimumWidth(
            self.new_conversation_button.fontMetrics().horizontalAdvance(new_text) + 20
        )
        delete_tooltip = tr("workspace.chat.delete_conversation")
        for button in self._delete_buttons.values():
            button.setToolTip(delete_tooltip)
            button.setAccessibleName(delete_tooltip)
        self._render()

    # ── internals ─────────────────────────────────────────────────────────
    def _render(self) -> None:
        self._suppress_history_signal = True
        self._delete_buttons = {}
        self._title_labels = {}
        self._preview_labels = {}
        self._row_widgets = {}
        self._row_items = {}
        self._group_items = {}
        self._group_headers = {}
        active_item: QTreeWidgetItem | None = None
        try:
            self.list_widget.clear()
            for group in self._groups:
                group_key = str(group["key"] or "")
                group_name = str(group["name"] or "")
                group_row = _ConversationTreeItem()
                group_row.setData(
                    0,
                    Qt.ItemDataRole.UserRole,
                    {"kind": _GROUP_ROLE, "key": group_key},
                )
                group_row.setFlags(
                    group_row.flags() & ~Qt.ItemFlag.ItemIsSelectable
                )
                group_row.setSizeHint(0, QSize(0, 28))
                group_row.setToolTip(0, group_name)
                self.list_widget.addTopLevelItem(group_row)
                group_header = self._build_group_header(
                    group_key, group_name, len(group["conversations"])
                )
                self.list_widget.setItemWidget(group_row, group_header)
                self._group_items[group_key] = group_row
                self._group_headers[group_key] = group_header
                for item in group["conversations"]:
                    conversation_id = str(item["id"])
                    display = self._conversation_title(item)
                    preview = str(item.get("preview") or "").strip()
                    row = _ConversationTreeItem(group_row)
                    row.setData(0, Qt.ItemDataRole.UserRole, conversation_id)
                    row.setToolTip(0, str(item["title"]) or display)
                    row.setSizeHint(0, QSize(0, 44 if preview else 30))
                    row_widget = self._build_conversation_row(
                        conversation_id, display, preview
                    )
                    self.list_widget.setItemWidget(row, row_widget)
                    self._delete_buttons[conversation_id] = (
                        row_widget.findChild(QWidget, f"conversationDelete_{conversation_id}")
                    )
                    self._row_items[conversation_id] = row
                    if conversation_id == self._active_conversation_id:
                        active_item = row
                group_row.setExpanded(group_key not in self._collapsed_groups)
            if active_item is not None:
                self.list_widget.setCurrentItem(active_item)
        finally:
            self._suppress_history_signal = False

    def _build_conversation_row(
        self, conversation_id: str, display: str, preview: str
    ) -> QWidget:
        row_widget = QWidget(self.list_widget)
        row_widget.setObjectName("conversationRow")
        row_widget.setProperty("conversationId", conversation_id)
        row_widget.setToolTip(display)
        row_widget.installEventFilter(self)
        row_layout = QHBoxLayout(row_widget)
        # Child rows indent beneath their parent project row.
        row_layout.setContentsMargins(22, 0, 0, 0)
        row_layout.setSpacing(2)
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(0)
        title_label = make_label(display, "body_small", parent=row_widget)
        title_label.setObjectName("conversationTitleLabel")
        title_label.setWordWrap(False)
        title_label.setMinimumWidth(0)
        title_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        title_label.setToolTip(display)
        title_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        text_column.addWidget(title_label)
        preview_label = make_label(
            preview,
            "body_small",
            color=M3["workspace_muted"],
            parent=row_widget,
        )
        preview_label.setObjectName("conversationPreviewLabel")
        preview_label.setWordWrap(False)
        preview_label.setMinimumWidth(0)
        preview_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        preview_label.setToolTip(preview)
        preview_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        preview_label.setVisible(bool(preview))
        text_column.addWidget(preview_label)
        row_layout.addLayout(text_column, 1)
        delete_button = make_icon_button(
            "delete",
            tr("workspace.chat.delete_conversation"),
            lambda _checked=False, cid=conversation_id: self.conversation_delete_requested.emit(
                str(cid)
            ),
            parent=row_widget,
            object_name=f"conversationDelete_{conversation_id}",
            danger=True,
            icon_size=16,
        )
        delete_button.setVisible(conversation_id == self._active_conversation_id)
        delete_button.setFixedSize(22, 22)
        row_layout.addWidget(delete_button, 0)
        self._title_labels[conversation_id] = title_label
        self._preview_labels[conversation_id] = preview_label
        self._row_widgets[conversation_id] = row_widget
        self._set_conversation_title_tone(
            conversation_id, conversation_id == self._active_conversation_id
        )
        return row_widget

    def _build_group_header(self, key: str, name: str, count: int) -> QWidget:
        widget = QWidget(self.list_widget)
        widget.setObjectName("conversationGroupHeader")
        widget.setProperty("groupKey", key)
        widget.setToolTip(name)
        widget.installEventFilter(self)
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(2, 0, 4, 0)
        layout.setSpacing(4)
        chevron = make_label(
            "expand_more" if key not in self._collapsed_groups else "chevron_right",
            "label_small",
            parent=widget,
            object_name="conversationGroupChevron",
        )
        chevron.setFont(icon_font(14))
        chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(chevron, 0)
        folder = make_label(
            "folder_open",
            "label_small",
            parent=widget,
            object_name="conversationGroupIcon",
        )
        folder.setFont(icon_font(14))
        folder.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(folder, 0)
        label = make_label(
            name,
            "label_medium",
            color=M3["workspace_muted"],
            parent=widget,
            object_name="conversationGroupName",
        )
        label.setWordWrap(False)
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(label, 1)
        count_label = make_label(
            str(count),
            "label_small",
            color=M3["workspace_muted"],
            parent=widget,
            object_name="conversationGroupCount",
        )
        count_label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(count_label, 0)
        return widget

    def _on_group_expanded(self, item: QTreeWidgetItem) -> None:
        if self._suppress_history_signal:
            return
        value = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(value, dict) and value.get("kind") == _GROUP_ROLE:
            self._collapsed_groups.discard(str(value.get("key") or ""))
            self._sync_group_chevron(str(value.get("key") or ""))

    def _on_group_collapsed(self, item: QTreeWidgetItem) -> None:
        if self._suppress_history_signal:
            return
        value = item.data(0, Qt.ItemDataRole.UserRole)
        if isinstance(value, dict) and value.get("kind") == _GROUP_ROLE:
            self._collapsed_groups.add(str(value.get("key") or ""))
            self._sync_group_chevron(str(value.get("key") or ""))

    def _sync_group_chevron(self, key: str) -> None:
        header = self._group_headers.get(str(key))
        if header is None:
            return
        chevron = header.findChild(QWidget, "conversationGroupChevron")
        if chevron is not None and hasattr(chevron, "setText"):
            chevron.setText(
                "chevron_right" if str(key) in self._collapsed_groups else "expand_more"
            )

    def _conversation_title(self, item: dict[str, Any]) -> str:
        return str(item.get("title") or "") or tr("workspace.chat.untitled")

    def _set_conversation_title_tone(
        self, conversation_id: str, selected: bool
    ) -> None:
        label = self._title_labels.get(str(conversation_id))
        if label is not None:
            set_label_color(
                label,
                M3["workspace_accent_ink"] if selected else M3["workspace_ink"],
            )

    def _set_conversation_delete_revealed(
        self, conversation_id: str, revealed: bool
    ) -> None:
        button = self._delete_buttons.get(str(conversation_id))
        if button is not None:
            button.setVisible(
                bool(revealed) or conversation_id == self._active_conversation_id
            )

    def _on_current_item_changed(
        self,
        current: QTreeWidgetItem | None,
        _previous: QTreeWidgetItem | None,
    ) -> None:
        if self._suppress_history_signal or current is None:
            return
        value = current.data(0, Qt.ItemDataRole.UserRole)
        if not isinstance(value, str) or not value:
            return
        previous_id = self._active_conversation_id
        if previous_id and previous_id != value:
            self._set_conversation_title_tone(previous_id, False)
            delete_button = self._delete_buttons.get(previous_id)
            if delete_button is not None:
                delete_button.hide()
        self._active_conversation_id = value
        self._set_conversation_title_tone(value, True)
        delete_button = self._delete_buttons.get(value)
        if delete_button is not None:
            delete_button.show()
        self.conversation_selected.emit(value)


__all__ = ["ConversationList"]
