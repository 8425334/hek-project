"""Workspace agent chat page: conversation history, config toolbar and agent chat.

Layout:
- left sidebar: conversation history (new conversation + list)
- top-left: heading, project selector and UI-only agent selector
- top-right: refresh, settings and back actions
- center: agent conversation feed
- bottom center: chat composer (owned by :class:`AgentDock`)
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..navigation import Navigator
from ..theme import M3
from ..ui.spinner import RingSpinner
from ..ui.style import (
    apply_style,
    make_button,
    make_icon_button,
    make_label,
    set_label_color,
)
from ..ui.widgets import MaterialComboBox
from ..components.lifecycle import AgentDock
from .base_page import Page


class WorkspaceChatPage(Page):
    """Stack page with conversation history and workspace agent chat."""

    new_conversation_requested = Signal()
    conversation_selected = Signal(str)
    settings_requested = Signal()
    refresh_requested = Signal()
    project_changed = Signal(str)
    agent_changed = Signal(str)
    back_requested = Signal()

    def __init__(
        self, navigator: Navigator, parent: QWidget | None = None
    ) -> None:
        super().__init__(navigator, parent)
        self.setObjectName("workspaceChatPage")

        self._projects: list[dict[str, Any]] = []
        self._conversations: list[dict[str, Any]] = []
        self._active_conversation_id = ""
        self._selected_path = ""
        self._selected_agent_id = ""
        self._workspace_name = ""
        self._workspace_path = ""
        self._hek_version = ""
        self._upgrade_available = False
        self._migration_required = False
        self._has_project = False
        self._busy = False
        self._suppress_history_signal = False
        self._loading = False
        self._error = ""

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── left: conversation history ────────────────────────────────────
        self.sidebar = QFrame(self)
        self.sidebar.setObjectName("conversationSidebar")
        self.sidebar.setFixedWidth(236)
        sidebar_layout = QVBoxLayout(self.sidebar)
        sidebar_layout.setContentsMargins(14, 16, 14, 16)
        sidebar_layout.setSpacing(10)
        self.history_title_label = make_label("", "title_medium", parent=self.sidebar)
        sidebar_layout.addWidget(self.history_title_label)
        self.new_conversation_button = make_button(
            "",
            "tonal",
            self.new_conversation_requested.emit,
            parent=self.sidebar,
            object_name="workspaceNewConversationButton",
        )
        sidebar_layout.addWidget(self.new_conversation_button)
        self.conversation_list = QListWidget(self.sidebar)
        self.conversation_list.setObjectName("conversationHistoryList")
        self.conversation_list.setFrameShape(QFrame.Shape.NoFrame)
        self.conversation_list.currentItemChanged.connect(self._on_current_item_changed)
        sidebar_layout.addWidget(self.conversation_list, 1)
        root.addWidget(self.sidebar)

        # ── right: top config bar + agent chat ────────────────────────────
        main_host = QWidget(self)
        main_layout = QVBoxLayout(main_host)
        main_layout.setContentsMargins(18, 14, 18, 14)
        main_layout.setSpacing(10)

        top_bar = QHBoxLayout()
        top_bar.setContentsMargins(0, 0, 0, 0)
        top_bar.setSpacing(8)
        left_column = QVBoxLayout()
        left_column.setContentsMargins(0, 0, 0, 0)
        left_column.setSpacing(2)
        self.heading_label = make_label("", "title_large", parent=main_host)
        left_column.addWidget(self.heading_label)
        project_row = QHBoxLayout()
        project_row.setContentsMargins(0, 0, 0, 0)
        project_row.setSpacing(8)
        self.project_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=main_host
        )
        project_row.addWidget(self.project_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.project_combo = MaterialComboBox(main_host, size="small")
        self.project_combo.setObjectName("workspaceProjectCombo")
        self.project_combo.setMinimumWidth(240)
        self.project_combo.currentIndexChanged.connect(self._on_project_index_changed)
        project_row.addWidget(self.project_combo, 1, Qt.AlignmentFlag.AlignVCenter)
        self.agent_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=main_host
        )
        project_row.addWidget(self.agent_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.agent_combo = MaterialComboBox(main_host, size="small")
        self.agent_combo.setObjectName("workspaceAgentCombo")
        self.agent_combo.setMinimumWidth(160)
        self.agent_combo.currentIndexChanged.connect(self._on_agent_index_changed)
        project_row.addWidget(self.agent_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_spinner = RingSpinner(16, 2.0, main_host)
        project_row.addWidget(self.status_spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=main_host, wrap=True
        )
        project_row.addWidget(self.status_label, 2, Qt.AlignmentFlag.AlignVCenter)
        left_column.addLayout(project_row)
        top_bar.addLayout(left_column, 1)

        # Top-right: refresh, app settings and back.
        self.config_bar = QFrame(main_host)
        self.config_bar.setObjectName("workspaceConfigBar")
        config_layout = QHBoxLayout(self.config_bar)
        config_layout.setContentsMargins(6, 4, 6, 4)
        config_layout.setSpacing(6)
        self.refresh_button = make_icon_button(
            "refresh",
            tr("hub.refresh"),
            self.refresh_requested.emit,
            parent=self.config_bar,
            object_name="workspaceRefreshButton",
        )
        config_layout.addWidget(self.refresh_button)
        self.settings_button = make_button(
            "",
            "outlined",
            self.settings_requested.emit,
            parent=self.config_bar,
            object_name="workspaceSettingsButton",
        )
        config_layout.addWidget(self.settings_button)
        self.back_button = make_icon_button(
            "arrow_back",
            tr("workspace.chat.back"),
            self.back_requested.emit,
            parent=self.config_bar,
            object_name="workspaceBackButton",
        )
        config_layout.addWidget(self.back_button)
        top_bar.addWidget(self.config_bar, 0, Qt.AlignmentFlag.AlignTop)
        main_layout.addLayout(top_bar)

        self.chat_dock = AgentDock(main_host)
        self.chat_dock.setObjectName("workspaceChatDock")
        self.chat_dock.configure_presentation(
            title_key="workspace.chat.title",
            empty_key="workspace.chat.empty",
            placeholder_key="workspace.chat.placeholder",
            input_label_key="workspace.chat.input_label",
            footer_key="workspace.chat.footer",
            quick_prompt_keys=(),
        )
        self.dock = self.chat_dock
        main_layout.addWidget(self.chat_dock, 1)
        root.addWidget(main_host, 1)

        apply_style(self)
        self.retranslate()

    # ── public state ──────────────────────────────────────────────────────
    @property
    def action_buttons(self) -> dict[str, Any]:
        return {
            "settings": self.settings_button,
            "refresh": self.refresh_button,
            "back": self.back_button,
        }

    def current_project_path(self) -> str:
        data = self.project_combo.currentData()
        if isinstance(data, str) and data:
            return data
        return self._selected_path

    def current_agent_id(self) -> str:
        data = self.agent_combo.currentData()
        if isinstance(data, str) and data:
            return data
        return self._selected_agent_id

    def set_agent_options(
        self, agents: list[tuple[str, str]], selected_id: str = ""
    ) -> None:
        """Populate the Agent selector without touching backend selection."""
        wanted = str(selected_id or self.current_agent_id() or "")
        self.agent_combo.blockSignals(True)
        self.agent_combo.clear()
        for agent_id, label in agents:
            value = str(agent_id or "")
            if not value:
                continue
            self.agent_combo.addItem(str(label or value), value)
        index = self.agent_combo.findData(wanted) if wanted else -1
        if index >= 0:
            self.agent_combo.setCurrentIndex(index)
        elif self.agent_combo.count():
            self.agent_combo.setCurrentIndex(0)
        self.agent_combo.blockSignals(False)
        self._selected_agent_id = self.current_agent_id()
        self._sync_agent_display()
        self._sync_actions()

    def select_agent(self, agent_id: str) -> None:
        index = self.agent_combo.findData(str(agent_id or ""))
        if index >= 0:
            self.agent_combo.setCurrentIndex(index)

    def current_conversation_id(self) -> str:
        item = self.conversation_list.currentItem()
        if item is not None:
            value = item.data(Qt.ItemDataRole.UserRole)
            if isinstance(value, str) and value:
                return value
        return self._active_conversation_id

    def reset_state(self) -> None:
        """Clear workspace-specific state while keeping the page registered."""
        self._projects = []
        self._conversations = []
        self._active_conversation_id = ""
        self._selected_path = ""
        self._selected_agent_id = ""
        self._workspace_name = ""
        self._workspace_path = ""
        self._hek_version = ""
        self._upgrade_available = False
        self._migration_required = False
        self._has_project = False
        self._busy = False
        self._loading = False
        self._error = ""
        self._suppress_history_signal = True
        self.project_combo.blockSignals(True)
        self.agent_combo.blockSignals(True)
        try:
            self.project_combo.clear()
            self.agent_combo.clear()
            self.conversation_list.clear()
        finally:
            self.project_combo.blockSignals(False)
            self.agent_combo.blockSignals(False)
            self._suppress_history_signal = False
        self.status_spinner.stop()
        self.chat_dock.clear_events()
        self.chat_dock.set_busy(False)
        self.chat_dock.set_status("idle")
        self.retranslate()

    def set_loading(self, message: str = "") -> None:
        self._loading = True
        self._error = ""
        self._busy = True
        self.status_label.setText(message or tr("hub.loading"))
        set_label_color(self.status_label, M3["on_surface_variant"])
        self.status_spinner.start()
        self._sync_actions()

    def set_error(self, message: str) -> None:
        self._loading = False
        self._busy = False
        self._error = str(message or tr("common.unknown_error"))
        self.status_spinner.stop()
        self.status_label.setText(self._error)
        set_label_color(self.status_label, M3["error"])
        self._sync_actions()

    def set_scope(
        self,
        *,
        workspace_name: str,
        workspace_path: str,
        projects: list[dict[str, Any]],
        selected_path: str = "",
    ) -> None:
        self._workspace_name = str(workspace_name or "")
        self._workspace_path = str(workspace_path or "")
        self._projects = [dict(item) for item in projects if isinstance(item, dict)]
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        for item in self._projects:
            path = str(item.get("path") or "")
            if not path:
                continue
            self.project_combo.addItem(str(item.get("name") or path), path)
        wanted = str(selected_path or "")
        if not wanted and self._projects:
            wanted = str(self._projects[0].get("path") or "")
        index = self.project_combo.findData(wanted) if wanted else -1
        if index >= 0:
            self.project_combo.setCurrentIndex(index)
        elif self.project_combo.count():
            self.project_combo.setCurrentIndex(0)
        self.project_combo.blockSignals(False)
        self._selected_path = self.current_project_path()
        self._has_project = bool(self.project_combo.count())
        self._loading = False
        self._error = ""
        self._busy = False
        self.status_spinner.stop()
        self.project_combo.setVisible(self.project_combo.count() > 1)
        self.retranslate()

    def select_project_path(self, path: str) -> None:
        index = self.project_combo.findData(str(path or ""))
        if index >= 0:
            self.project_combo.blockSignals(True)
            self.project_combo.setCurrentIndex(index)
            self.project_combo.blockSignals(False)
            self._selected_path = self.current_project_path()

    def set_project_status(
        self,
        *,
        hek_version: str | None,
        upgrade_available: bool = False,
        migration_required: bool = False,
        has_project: bool | None = None,
    ) -> None:
        self._hek_version = str(hek_version or "")
        self._upgrade_available = bool(upgrade_available)
        self._migration_required = bool(migration_required)
        if has_project is not None:
            self._has_project = bool(has_project)
        self._selected_path = self.current_project_path()
        self._render_status()
        self._sync_actions()

    def set_conversations(
        self, conversations: list[dict[str, Any]], active_id: str = ""
    ) -> None:
        self._conversations = [
            {"id": str(item.get("id") or ""), "title": str(item.get("title") or "")}
            for item in conversations
            if isinstance(item, dict) and item.get("id")
        ]
        self._active_conversation_id = str(active_id or "")
        self._suppress_history_signal = True
        try:
            self.conversation_list.clear()
            selected_row = -1
            for index, item in enumerate(self._conversations):
                row = QListWidgetItem(self._conversation_title(item))
                row.setData(Qt.ItemDataRole.UserRole, item["id"])
                row.setToolTip(item["title"] or self._conversation_title(item))
                self.conversation_list.addItem(row)
                if item["id"] == self._active_conversation_id:
                    selected_row = index
            if selected_row >= 0:
                self.conversation_list.setCurrentRow(selected_row)
        finally:
            self._suppress_history_signal = False

    def update_conversation_title(self, conversation_id: str, title: str) -> None:
        for item in self._conversations:
            if item["id"] == conversation_id:
                item["title"] = str(title or "")
                break
        for index in range(self.conversation_list.count()):
            row = self.conversation_list.item(index)
            if row is not None and row.data(Qt.ItemDataRole.UserRole) == conversation_id:
                display = str(title or "") or self._conversation_title({"title": ""})
                row.setText(display)
                row.setToolTip(display)
                break

    def set_conversation_events(self, events: list[dict[str, Any]]) -> None:
        normalized: list[dict[str, Any]] = []
        for item in events:
            if not isinstance(item, dict):
                continue
            event = dict(item)
            if event.get("type") == "stream":
                event["live"] = False
                event["collapsed"] = True
            normalized.append(event)
        self.chat_dock.set_messages(normalized)
        self.chat_dock.set_busy(False)
        self.chat_dock.set_status("idle")

    def set_conversation_status(self, status: str) -> None:
        self.chat_dock.set_status(status)

    # ── internals ─────────────────────────────────────────────────────────
    def _conversation_title(self, item: dict[str, Any]) -> str:
        return str(item.get("title") or "") or tr("workspace.chat.untitled")

    def _on_current_item_changed(
        self, current: QListWidgetItem | None, _previous: QListWidgetItem | None
    ) -> None:
        if self._suppress_history_signal or current is None:
            return
        value = current.data(Qt.ItemDataRole.UserRole)
        if isinstance(value, str) and value:
            self._active_conversation_id = value
            self.conversation_selected.emit(value)

    def _on_project_index_changed(self, _index: int) -> None:
        self._selected_path = self.current_project_path()
        self.project_changed.emit(self._selected_path)

    def _on_agent_index_changed(self, _index: int) -> None:
        agent_id = self.current_agent_id()
        self._selected_agent_id = agent_id
        self._sync_agent_display()
        self.agent_changed.emit(agent_id)

    def _sync_agent_display(self) -> None:
        label = self.agent_combo.currentText().strip()
        if label:
            self.chat_dock.set_agent(label)
        self.agent_combo.setAccessibleName(tr("workspace.chat.agent_label"))

    def _render_status(self) -> None:
        if self._error:
            self.status_label.setText(self._error)
            set_label_color(self.status_label, M3["error"])
            return
        if self._loading:
            return
        if not self._has_project:
            self.status_label.setText(tr("hub.no_projects"))
            set_label_color(self.status_label, M3["on_surface_variant"])
            return
        if self._hek_version:
            if self._upgrade_available:
                text = tr("hub.status_upgrade_available", version=self._hek_version)
            else:
                text = tr("hub.status_initialized", version=self._hek_version)
            set_label_color(self.status_label, M3["primary"])
        else:
            text = tr("hub.status_not_initialized")
            set_label_color(self.status_label, M3["on_surface_variant"])
        self.status_label.setText(text)

    def _sync_actions(self) -> None:
        ready = not self._busy
        has_error = bool(self._error)
        can_chat = not self._loading and not has_error
        self.refresh_button.setEnabled(ready)
        self.settings_button.setEnabled(ready and not has_error)
        self.back_button.setEnabled(True)
        self.new_conversation_button.setEnabled(can_chat)
        self.conversation_list.setEnabled(can_chat)
        self.project_combo.setEnabled(
            not self._busy and not has_error and self.project_combo.count() > 1
        )
        self.agent_combo.setEnabled(
            not self._busy and not has_error and self.agent_combo.count() > 0
        )
        self.chat_dock.setEnabled(can_chat)

    def retranslate(self, *_args: object) -> None:
        self.history_title_label.setText(tr("workspace.chat.history_title"))
        self.new_conversation_button.setText(tr("workspace.chat.new"))
        self.heading_label.setText(
            self._workspace_name or tr("workspace.chat.untitled_workspace")
        )
        self.project_label.setText(tr("hub.project_label"))
        self.agent_label.setText(tr("workspace.chat.agent_label"))
        self.agent_combo.setAccessibleName(tr("workspace.chat.agent_label"))
        self.refresh_button.setToolTip(tr("hub.refresh"))
        self.refresh_button.setAccessibleName(tr("hub.refresh"))
        self.settings_button.setText(tr("workspace.chat.settings"))
        self.back_button.setToolTip(tr("workspace.chat.back"))
        self.back_button.setAccessibleName(tr("workspace.chat.back"))
        self.set_conversations(self._conversations, self._active_conversation_id)
        self._render_status()
        self._sync_actions()


__all__ = ["WorkspaceChatPage"]
