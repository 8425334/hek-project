"""Conversation history sidebar for the workspace agent workbench.

Renders the persisted conversation list grouped by working project, with
project group headers, conversation title, last-message preview and
hover/active delete affordance.  The component only emits intent signals and
never touches persistence or agent sessions.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QListWidgetItem,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...i18n import tr
from ...theme import M3, icon_font, make_font
from ...ui.style import make_button, make_icon_button, make_label, set_label_color
from ...ui.widgets import FitListWidget

_GROUP_ROLE = "group"


class ConversationList(QFrame):
    """Left sidebar with the new-conversation action and grouped history."""

    new_requested = Signal()
    conversation_selected = Signal(str)
    conversation_delete_requested = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("conversationSidebar")
        self.setFixedWidth(276)
        self._groups: list[dict[str, Any]] = []
        self._conversations: list[dict[str, Any]] = []
        self._active_conversation_id = ""
        self._suppress_history_signal = False
        self._collapsed_groups: set[str] = set()
        self._delete_buttons: dict[str, Any] = {}
        self._title_labels: dict[str, Any] = {}
        self._preview_labels: dict[str, Any] = {}
        self._row_widgets: dict[str, QWidget] = {}
        self._group_headers: dict[str, QWidget] = {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(2, 0, 2, 0)
        header.setSpacing(6)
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
        layout.addLayout(header)

        self.list_widget = FitListWidget(self)
        self.list_widget.setObjectName("conversationHistoryList")
        self.list_widget.setFrameShape(QFrame.Shape.NoFrame)
        self.list_widget.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.list_widget.setHorizontalScrollMode(
            FitListWidget.ScrollMode.ScrollPerItem
        )
        self.list_widget.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.list_widget.setWordWrap(False)
        self.list_widget.setResizeMode(FitListWidget.ResizeMode.Adjust)
        self.list_widget.currentItemChanged.connect(self._on_current_item_changed)
        layout.addWidget(self.list_widget, 1)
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

    def group_header(self, key: str) -> QWidget | None:
        return self._group_headers.get(str(key))

    def current_conversation_id(self) -> str:
        item = self.list_widget.currentItem()
        if item is not None:
            value = item.data(Qt.ItemDataRole.UserRole)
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
        for index in range(self.list_widget.count()):
            row = self.list_widget.item(index)
            if row is not None and row.data(Qt.ItemDataRole.UserRole) == cid:
                row.setToolTip(display)
                widget = self.list_widget.itemWidget(row)
                if widget is not None:
                    widget.setToolTip(display)
                label = self._title_labels.get(cid)
                if label is not None:
                    label.setText(display)
                    label.setToolTip(display)
                break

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
        for index in range(self.list_widget.count()):
            row = self.list_widget.item(index)
            if row is not None and row.data(Qt.ItemDataRole.UserRole) == cid:
                row.setSizeHint(QSize(0, 44 if value else 30))
                break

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
                self._toggle_group(group_key)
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
                for index in range(self.list_widget.count()):
                    item = self.list_widget.item(index)
                    if (
                        item is not None
                        and item.data(Qt.ItemDataRole.UserRole) == conversation_id
                    ):
                        self.list_widget.setCurrentRow(index)
                        break
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def retranslate(self, *_args: object) -> None:
        self.history_title_label.setText(tr("workspace.chat.history_title"))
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
        self._group_headers = {}
        selected_row = -1
        try:
            self.list_widget.clear()
            for group in self._groups:
                group_key = str(group["key"] or "")
                group_name = str(group["name"] or "")
                header_row = QListWidgetItem()
                header_row.setData(
                    Qt.ItemDataRole.UserRole,
                    {"kind": _GROUP_ROLE, "key": group_key},
                )
                header_row.setFlags(
                    header_row.flags() & ~Qt.ItemFlag.ItemIsSelectable
                )
                header_row.setSizeHint(QSize(0, 28))
                self.list_widget.addItem(header_row)
                header_widget = self._build_group_header(
                    group_key, group_name, len(group["conversations"])
                )
                self.list_widget.setItemWidget(header_row, header_widget)
                self._group_headers[group_key] = header_widget
                if group_key and group_key in self._collapsed_groups:
                    continue
                for item in group["conversations"]:
                    conversation_id = str(item["id"])
                    display = self._conversation_title(item)
                    preview = str(item.get("preview") or "").strip()
                    row = QListWidgetItem()
                    row.setData(Qt.ItemDataRole.UserRole, conversation_id)
                    row.setToolTip(str(item["title"]) or display)
                    row.setSizeHint(QSize(0, 44 if preview else 30))
                    self.list_widget.addItem(row)
                    row_widget = QWidget(self.list_widget)
                    row_widget.setObjectName("conversationRow")
                    row_widget.setProperty("conversationId", conversation_id)
                    row_widget.setToolTip(str(item["title"]) or display)
                    row_widget.installEventFilter(self)
                    row_layout = QHBoxLayout(row_widget)
                    row_layout.setContentsMargins(0, 0, 0, 0)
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
                    title_label.setToolTip(str(item["title"]) or display)
                    title_label.setAttribute(
                        Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
                    )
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
                    preview_label.setAttribute(
                        Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
                    )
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
                    delete_button.setVisible(
                        conversation_id == self._active_conversation_id
                    )
                    delete_button.setFixedSize(22, 22)
                    row_layout.addWidget(delete_button, 0)
                    self.list_widget.setItemWidget(row, row_widget)
                    self._delete_buttons[conversation_id] = delete_button
                    self._title_labels[conversation_id] = title_label
                    self._preview_labels[conversation_id] = preview_label
                    self._row_widgets[conversation_id] = row_widget
                    self._set_conversation_title_tone(
                        conversation_id,
                        conversation_id == self._active_conversation_id,
                    )
                    if conversation_id == self._active_conversation_id:
                        selected_row = self.list_widget.count() - 1
            if selected_row >= 0:
                self.list_widget.setCurrentRow(selected_row)
        finally:
            self._suppress_history_signal = False

    def _build_group_header(
        self, key: str, name: str, count: int
    ) -> QWidget:
        widget = QWidget(self.list_widget)
        widget.setObjectName("conversationGroupHeader")
        widget.setProperty("groupKey", key)
        widget.setProperty("collapsed", "true" if key in self._collapsed_groups else "false")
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

    def _toggle_group(self, key: str) -> None:
        if key in self._collapsed_groups:
            self._collapsed_groups.discard(key)
        else:
            self._collapsed_groups.add(key)
        self._render()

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
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        if self._suppress_history_signal or current is None:
            return
        value = current.data(Qt.ItemDataRole.UserRole)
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
