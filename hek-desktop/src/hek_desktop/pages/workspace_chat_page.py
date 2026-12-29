"""Workbench page: project-grouped conversation history and agent chat.

Layout:
- left sidebar: conversation history grouped by working project
- top bar: workbench heading, HEK status, Markdown docs and settings
- center: agent conversation feed with an in-composer project selector
- right (toggleable): Markdown document reader
- bottom center: chat composer (owned by :class:`AgentDock`), with the project
  selector, browse action and agent selector embedded next to the send button

There is no home page: the workbench is the single page of the application.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QRectF, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ..i18n import tr
from ..navigation import Navigator
from ..theme import M3, current_scale, icon_font, make_font
from ..ui import metrics
from ..ui.spinner import RingSpinner
from ..ui.style import (
    apply_style,
    make_button,
    make_icon_button,
    make_label,
    repolish,
    set_label_color,
)
from ..ui.widgets import MaterialComboBox
from ..components.lifecycle import AgentDock, ConversationList
from ..components.markdown_reader import MarkdownReaderPanel
from ..components.session_workspace import SessionWorkspacePanel
from .base_page import Page

BROWSE_PROJECT_VALUE = "__browse__"

KEY_WORKSPACE_PANEL_WIDTH = "window/workspace_panel_width"
WORKSPACE_PANEL_DEFAULT_WIDTH = 348.0
WORKSPACE_PANEL_MIN_WIDTH = 280
WORKSPACE_PANEL_MAX_WIDTH = 640
WORKSPACE_PANEL_CHAT_MIN_WIDTH = 360


class _WorkspaceResizeHandle(QWidget):
    """Left-edge drag handle that resizes the session workspace panel."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        on_drag_start: Any = None,
        on_drag_delta: Any = None,
        on_drag_end: Any = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("sessionWorkspaceResizeHandle")
        self.setCursor(Qt.CursorShape.SizeHorCursor)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Expanding)
        metrics.fixed_width(self, 10)
        self._on_drag_start = on_drag_start
        self._on_drag_delta = on_drag_delta
        self._on_drag_end = on_drag_end
        self._hover = False
        self._dragging = False
        self._press_x = 0.0

    @staticmethod
    def _event_global_x(event: object) -> float:
        getter = getattr(event, "globalPosition", None)
        if callable(getter):
            try:
                return float(getter().x())
            except Exception:  # noqa: BLE001 - best effort across bindings
                pass
        legacy = getattr(event, "globalPos", None)
        if callable(legacy):
            try:
                return float(legacy().x())
            except Exception:  # noqa: BLE001
                pass
        return 0.0

    def enterEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().enterEvent(event)  # type: ignore[arg-type]
        self._hover = True
        self.update()

    def leaveEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().leaveEvent(event)  # type: ignore[arg-type]
        self._hover = False
        self.update()

    def mousePressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if getattr(event, "button", lambda: None)() == Qt.MouseButton.LeftButton:
            self._dragging = True
            self._press_x = self._event_global_x(event)
            if callable(self._on_drag_start):
                self._on_drag_start()
            self.update()
            event.accept()  # type: ignore[attr-defined]
            return
        super().mousePressEvent(event)  # type: ignore[arg-type]

    def mouseMoveEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if self._dragging:
            delta = self._event_global_x(event) - self._press_x
            if callable(self._on_drag_delta):
                self._on_drag_delta(delta)
            event.accept()  # type: ignore[attr-defined]
            return
        super().mouseMoveEvent(event)  # type: ignore[arg-type]

    def mouseReleaseEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        if (
            self._dragging
            and getattr(event, "button", lambda: None)()
            == Qt.MouseButton.LeftButton
        ):
            self._dragging = False
            if callable(self._on_drag_end):
                self._on_drag_end()
            self.update()
            event.accept()  # type: ignore[attr-defined]
            return
        super().mouseReleaseEvent(event)  # type: ignore[arg-type]

    def paintEvent(self, _event: object) -> None:  # noqa: N802 - Qt API
        if not (self._hover or self._dragging):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        if self._dragging:
            color = M3.get("primary", "#0061A4")
        else:
            color = M3.get("workspace_border_strong", M3.get("outline", "#C4C4C4"))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        pill_width = metrics.px(4)
        x = (self.width() - pill_width) / 2.0
        radius = pill_width / 2.0
        painter.drawRoundedRect(
            QRectF(x, 0.0, float(pill_width), float(self.height())),
            radius,
            radius,
        )
        painter.end()


class WorkspaceChatPage(Page):
    """Single workbench page with grouped history and workspace agent chat."""

    new_conversation_requested = Signal()
    conversation_selected = Signal(str)
    conversation_delete_requested = Signal(str)
    settings_requested = Signal()
    refresh_requested = Signal()
    project_selected = Signal(str)
    project_browse_requested = Signal()
    project_changed = Signal(str)
    agent_changed = Signal(str)
    markdown_refresh_requested = Signal()
    markdown_file_requested = Signal(str)
    markdown_link_requested = Signal(str)
    workspace_option_selected = Signal(str, str)
    workspace_refresh_requested = Signal()

    def __init__(
        self,
        navigator: Navigator,
        parent: QWidget | None = None,
        *,
        settings: QSettings | None = None,
    ) -> None:
        super().__init__(navigator, parent)
        self.setObjectName("workspaceChatPage")
        self._settings = settings
        self._workspace_width_base = self._load_workspace_width_base()
        self._workspace_panel_width = 0
        self._workspace_drag_start_width = 0

        self._projects: list[dict[str, str]] = []
        self._conversations: list[dict[str, Any]] = []
        self._active_conversation_id = ""
        self._selected_path = ""
        self._selected_agent_id = ""
        self._workspace_name = ""
        self._workspace_path = ""
        self._hek_version = ""
        self._status_hint = ""
        self._upgrade_available = False
        self._migration_required = False
        self._has_project = False
        self._busy = False
        self._loading = False
        self._error = ""
        self._selecting_agent = False
        self._markdown_open = False
        self._workspace_open = True
        self._selecting_project = False

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # ── left: conversation history grouped by project ─────────────────
        self.conversation_history = ConversationList(self)
        self.sidebar = self.conversation_history
        self.history_title_label = self.conversation_history.history_title_label
        self.new_conversation_button = (
            self.conversation_history.new_conversation_button
        )
        self.conversation_list = self.conversation_history.list_widget
        self.conversation_history.new_requested.connect(
            self.new_conversation_requested.emit
        )
        self.conversation_history.conversation_selected.connect(
            self.conversation_selected.emit
        )
        self.conversation_history.conversation_delete_requested.connect(
            self.conversation_delete_requested.emit
        )
        root.addWidget(self.sidebar)

        # ── right: top status bar + agent chat ─────────────────────────────
        main_host = QWidget(self)
        main_host.setObjectName("workspaceMain")
        main_layout = QVBoxLayout(main_host)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        top_bar = QFrame(main_host)
        top_bar.setObjectName("workspaceTopBar")
        metrics.fixed_height(top_bar, 50)
        bar_layout = QHBoxLayout(top_bar)
        metrics.margins(bar_layout, 16, 0, 12, 0)
        metrics.spacing(bar_layout, 10)

        self.heading_label = make_label(
            "",
            "title_medium",
            parent=top_bar,
            object_name="workspaceTitleLabel",
        )
        bar_layout.addWidget(self.heading_label, 0, Qt.AlignmentFlag.AlignVCenter)

        # Retained as hidden compatibility attribute: project selection now
        # lives inside the chat composer, not in the top bar.
        self.project_label = make_label(
            "",
            "body_small",
            color=M3["workspace_muted"],
            parent=top_bar,
            object_name="workspaceFieldLabel",
        )
        self.project_label.hide()

        self.agent_label = make_label(
            "",
            "body_small",
            color=M3["workspace_muted"],
            parent=top_bar,
            object_name="workspaceFieldLabel",
        )
        self.agent_label.hide()

        self.status_dot = QFrame(top_bar)
        self.status_dot.setObjectName("workspaceStatusDot")
        metrics.fixed_size(self.status_dot, 6, 6)
        self.status_dot.setProperty("statusTone", "neutral")
        bar_layout.addWidget(self.status_dot, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_label = make_label(
            "",
            "body_small",
            color=M3["workspace_muted"],
            parent=top_bar,
            object_name="workspaceStatusLabel",
        )
        bar_layout.addWidget(self.status_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.refresh_button = make_icon_button(
            "refresh",
            tr("hub.refresh"),
            self.refresh_requested.emit,
            parent=top_bar,
            object_name="workspaceRefreshButton",
            icon_size=18,
        )
        self.refresh_button.setFont(icon_font(18))
        metrics.fixed_size(self.refresh_button, 28, 28)
        bar_layout.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.status_spinner = RingSpinner(16, 2.0, top_bar)
        self.status_spinner.setVisible(False)
        bar_layout.addWidget(self.status_spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        bar_layout.addStretch(1)

        self.config_bar = QFrame(top_bar)
        self.config_bar.setObjectName("workspaceConfigBar")
        config_layout = QHBoxLayout(self.config_bar)
        config_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(config_layout, 4)
        self.workspace_panel_button = make_icon_button(
            "dashboard",
            tr("session_workspace.title"),
            self._on_workspace_toggle_clicked,
            parent=self.config_bar,
            object_name="workspacePanelToggle",
            icon_size=18,
        )
        metrics.fixed_size(self.workspace_panel_button, 28, 28)
        config_layout.addWidget(self.workspace_panel_button)
        self.docs_button = make_icon_button(
            "description",
            tr("workspace.chat.docs"),
            self._on_docs_clicked,
            parent=self.config_bar,
            object_name="workspaceDocsButton",
            icon_size=18,
        )
        metrics.fixed_size(self.docs_button, 28, 28)
        config_layout.addWidget(self.docs_button)
        self.settings_button = make_button(
            "",
            "outlined",
            self.settings_requested.emit,
            parent=self.config_bar,
            object_name="workspaceSettingsButton",
        )
        self.settings_button.setFont(make_font("label_medium"))
        metrics.fixed_height(self.settings_button, 28)
        config_layout.addWidget(self.settings_button)
        bar_layout.addWidget(self.config_bar, 0, Qt.AlignmentFlag.AlignVCenter)
        main_layout.addWidget(top_bar)

        self.content_host = QWidget(main_host)
        content_host = self.content_host
        content_layout = QHBoxLayout(content_host)
        metrics.margins(content_layout, 16, 12, 16, 12)
        content_layout.setSpacing(0)
        self.chat_dock = AgentDock(content_host)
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
        self.chat_dock.link_activated.connect(self.markdown_link_requested.emit)

        self.workspace_panel = SessionWorkspacePanel(content_host)
        self.workspace_panel.option_selected.connect(
            self.workspace_option_selected.emit
        )
        self.workspace_panel.refresh_requested.connect(
            self.workspace_refresh_requested.emit
        )
        self.workspace_panel.close_requested.connect(self.hide_workspace_panel)

        self.markdown_panel = MarkdownReaderPanel(content_host)
        self.markdown_panel.hide()
        self.markdown_panel.close_requested.connect(self.hide_markdown_panel)
        self.markdown_panel.refresh_requested.connect(
            self.markdown_refresh_requested.emit
        )
        self.markdown_panel.file_requested.connect(
            self.markdown_file_requested.emit
        )
        self.markdown_panel.link_requested.connect(
            self.markdown_link_requested.emit
        )
        self.content_splitter = QSplitter(Qt.Orientation.Horizontal, content_host)
        self.content_splitter.setObjectName("workspaceContentSplitter")
        self.content_splitter.setChildrenCollapsible(False)
        self.content_splitter.setHandleWidth(metrics.px(6))
        self.content_splitter.addWidget(self.chat_dock)
        self.content_splitter.addWidget(self.markdown_panel)
        self.content_splitter.setStretchFactor(0, 1)
        self.content_splitter.setStretchFactor(1, 0)
        self._workspace_handle = _WorkspaceResizeHandle(
            content_host,
            on_drag_start=self._on_workspace_drag_start,
            on_drag_delta=self._on_workspace_drag_delta,
            on_drag_end=self._on_workspace_drag_end,
        )
        content_layout.addWidget(self.content_splitter, 1)
        content_layout.addWidget(self._workspace_handle, 0)
        content_layout.addWidget(self.workspace_panel, 0)
        self.workspace_panel.installEventFilter(self)
        self.content_host.installEventFilter(self)
        metrics.bind(self, self._sync_workspace_width)
        self._sync_workspace_width()

        # ── composer tools: project selector, browse folder, agent selector
        self.project_combo = MaterialComboBox(self.chat_dock, size="small")
        self.project_combo.setObjectName("workspaceComposerProjectCombo")
        metrics.min_width(self.project_combo, 140)
        metrics.max_width(self.project_combo, 220)
        metrics.fixed_height(self.project_combo, 32)
        self.project_combo.currentIndexChanged.connect(
            self._on_project_index_changed
        )
        self.chat_dock.add_composer_tool(self.project_combo)

        self.project_browse_button = make_icon_button(
            "folder_open",
            tr("workspace.chat.browse_project"),
            self._on_project_browse_clicked,
            parent=self.chat_dock,
            object_name="workspaceComposerBrowseButton",
            icon_size=16,
        )
        metrics.fixed_size(self.project_browse_button, 32, 32)
        self.chat_dock.add_composer_tool(self.project_browse_button)

        self.agent_combo = MaterialComboBox(self.chat_dock, size="small")
        self.agent_combo.setObjectName("workspaceAgentCombo")
        metrics.min_width(self.agent_combo, 112)
        metrics.max_width(self.agent_combo, 168)
        metrics.fixed_height(self.agent_combo, 32)
        self.agent_combo.currentIndexChanged.connect(self._on_agent_index_changed)
        self.chat_dock.add_composer_tool(self.agent_combo)

        main_layout.addWidget(content_host, 1)
        root.addWidget(main_host, 1)

        apply_style(self)
        self._set_workspace_active(True)
        self.retranslate()

    # ── workspace panel resizing ──────────────────────────────────────────
    def _load_workspace_width_base(self) -> float:
        default = WORKSPACE_PANEL_DEFAULT_WIDTH
        if self._settings is None:
            return default
        raw = self._settings.value(KEY_WORKSPACE_PANEL_WIDTH)
        if raw is None:
            return default
        try:
            value = float(raw)
        except (TypeError, ValueError):
            return default
        if value <= 0:
            return default
        return min(
            max(value, float(WORKSPACE_PANEL_MIN_WIDTH)),
            float(WORKSPACE_PANEL_MAX_WIDTH),
        )

    def _save_workspace_width_base(self) -> None:
        if self._settings is None:
            return
        self._settings.setValue(
            KEY_WORKSPACE_PANEL_WIDTH, round(float(self._workspace_width_base), 2)
        )
        self._settings.sync()

    def _workspace_panel_bounds(self) -> tuple[int, int]:
        low = metrics.px(WORKSPACE_PANEL_MIN_WIDTH)
        high = metrics.px(WORKSPACE_PANEL_MAX_WIDTH)
        host = getattr(self, "content_host", None)
        if host is not None and host.width() > 0:
            inner = host.width() - metrics.px(16) * 2
            available = (
                inner
                - metrics.px(10)
                - metrics.px(WORKSPACE_PANEL_CHAT_MIN_WIDTH)
            )
            high = max(low, min(high, available))
        return low, max(low, high)

    def _sync_workspace_width(self) -> None:
        if not hasattr(self, "workspace_panel"):
            return
        if getattr(self, "_syncing_workspace_width", False):
            return
        self._syncing_workspace_width = True
        try:
            low, high = self._workspace_panel_bounds()
            requested = int(round(metrics.px(self._workspace_width_base)))
            actual = max(low, min(requested, high))
            if actual != self._workspace_panel_width or (
                self.workspace_panel.width() != actual
            ):
                self._workspace_panel_width = actual
                self.workspace_panel.setFixedWidth(actual)
            else:
                self._workspace_panel_width = actual
        finally:
            self._syncing_workspace_width = False

    def _on_workspace_drag_start(self) -> None:
        self._workspace_drag_start_width = (
            self.workspace_panel.width()
            if self.workspace_panel.width() > 0
            else self._workspace_panel_width
        )

    def _on_workspace_drag_delta(self, delta_x: float) -> None:
        low, high = self._workspace_panel_bounds()
        target = self._workspace_drag_start_width - float(delta_x)
        actual = max(low, min(int(round(target)), high))
        scale = max(current_scale(), 0.01)
        self._workspace_width_base = float(actual) / scale
        self._sync_workspace_width()

    def _on_workspace_drag_end(self) -> None:
        self._save_workspace_width_base()

    def eventFilter(self, watched: object, event: object) -> bool:  # noqa: N802
        event_type = getattr(event, "type", lambda: None)()
        if watched is getattr(self, "workspace_panel", None):
            if event_type == QEvent.Type.Show:
                self._workspace_handle.show()
            elif event_type == QEvent.Type.Hide:
                self._workspace_handle.hide()
        elif watched is getattr(self, "content_host", None):
            if event_type == QEvent.Type.Resize:
                self._sync_workspace_width()
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def resizeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._sync_workspace_width()

    # ── public state ──────────────────────────────────────────────────────
    @property
    def action_buttons(self) -> dict[str, Any]:
        return {
            "workspace": self.workspace_panel_button,
            "docs": self.docs_button,
            "settings": self.settings_button,
            "refresh": self.refresh_button,
        }

    def current_project_path(self) -> str:
        data = self.project_combo.currentData()
        if isinstance(data, str) and data and data != BROWSE_PROJECT_VALUE:
            return data
        return self._selected_path

    def current_agent_id(self) -> str:
        data = self.agent_combo.currentData()
        if isinstance(data, str) and data:
            return data
        return self._selected_agent_id

    def set_project_options(
        self, projects: list[dict[str, str]], selected_path: str | None = None
    ) -> None:
        """Populate the in-composer project selector with known projects."""
        self._projects = [dict(item) for item in projects if isinstance(item, dict)]
        selected = str(
            selected_path if selected_path is not None else (self._selected_path or "")
        )
        self._selecting_project = True
        self.project_combo.blockSignals(True)
        try:
            self.project_combo.clear()
            self.project_combo.addItem(
                tr("workspace.chat.select_project"), ""
            )
            seen: set[str] = set()
            for item in self._projects:
                path = str(item.get("path") or "")
                if not path or path in seen:
                    continue
                seen.add(path)
                name = str(item.get("name") or path.rsplit("/", 1)[-1] or path)
                self.project_combo.addItem(name, path)
            self.project_combo.addItem(
                tr("workspace.chat.browse_project"), BROWSE_PROJECT_VALUE
            )
            index = self.project_combo.findData(selected) if selected else -1
            self.project_combo.setCurrentIndex(index if index >= 0 else 0)
            self._selected_path = str(self.project_combo.currentData() or "")
        finally:
            self.project_combo.blockSignals(False)
            self._selecting_project = False
        self._sync_project_prompt()
        self._sync_actions()

    def select_project_path(self, path: str) -> None:
        target = str(path or "")
        self._selecting_project = True
        self.project_combo.blockSignals(True)
        try:
            index = self.project_combo.findData(target)
            self.project_combo.setCurrentIndex(index if index >= 0 else 0)
            self._selected_path = str(self.project_combo.currentData() or "")
        finally:
            self.project_combo.blockSignals(False)
            self._selecting_project = False
        self._sync_project_prompt()
        self._sync_actions()

    def set_agent_options(
        self, agents: list[tuple[str, str]], selected_id: str = ""
    ) -> None:
        """Populate the Agent selector; changes are dispatched via agent_changed."""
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
        return self.conversation_history.current_conversation_id()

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
        self._status_hint = ""
        self._upgrade_available = False
        self._migration_required = False
        self._has_project = False
        self._busy = False
        self._loading = False
        self._error = ""
        self._selecting_agent = False
        self._markdown_open = False
        self.project_combo.blockSignals(True)
        self.agent_combo.blockSignals(True)
        try:
            self.project_combo.clear()
            self.agent_combo.clear()
            self.conversation_history.clear()
        finally:
            self.project_combo.blockSignals(False)
            self.agent_combo.blockSignals(False)
        self.markdown_panel.hide()
        self.markdown_panel.clear()
        self._set_docs_active(False)
        self._workspace_open = True
        self.workspace_panel.clear()
        self.workspace_panel.show()
        self._set_workspace_active(True)
        self._set_loading_indicator(False)
        self.chat_dock.clear_events()
        self.chat_dock.set_busy(False)
        self.chat_dock.set_status("idle")
        self.retranslate()

    def _set_status_tone(self, tone: str) -> None:
        """用语义色点表达工作区预检与运行状态。"""
        self.status_dot.setProperty("statusTone", tone)
        repolish(self.status_dot)

    def _set_loading_indicator(self, loading: bool) -> None:
        if loading:
            self.refresh_button.hide()
            self.status_spinner.start()
        else:
            self.status_spinner.stop()
            self.refresh_button.show()

    def set_loading(self, message: str = "") -> None:
        self._loading = True
        self._error = ""
        self._busy = True
        if message:
            self.status_label.setText(message)
        elif not self._hek_version:
            self.status_label.setText("")
        set_label_color(self.status_label, M3["workspace_muted"])
        self._set_status_tone("info")
        self._set_loading_indicator(True)
        self._sync_actions()

    def set_refreshing(self, refreshing: bool) -> None:
        """Show the refresh spinner without entering the page loading state."""
        self._set_loading_indicator(bool(refreshing))

    def set_agent_selection_busy(self, busy: bool) -> None:
        """Disable the agent selector while a selection transaction runs."""
        self._selecting_agent = bool(busy)
        self._sync_actions()

    def set_error(self, message: str) -> None:
        self._loading = False
        self._busy = False
        self._error = str(message or tr("common.unknown_error"))
        self._set_loading_indicator(False)
        self.status_label.setText(self._error)
        set_label_color(self.status_label, M3["error"])
        self._set_status_tone("error")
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
        self._loading = False
        self._error = ""
        self._busy = False
        self._set_loading_indicator(False)
        self.retranslate()
        self._sync_actions()

    def select_project_path_for_conversation(self, path: str) -> None:
        """Select the project without emitting a user-driven selection signal."""
        self.select_project_path(path)

    def set_project_status(
        self,
        *,
        hek_version: str | None,
        upgrade_available: bool = False,
        migration_required: bool = False,
        has_project: bool | None = None,
        hint: str = "",
    ) -> None:
        self._hek_version = str(hek_version or "")
        self._status_hint = str(hint or "")
        self._upgrade_available = bool(upgrade_available)
        self._migration_required = bool(migration_required)
        if has_project is not None:
            self._has_project = bool(has_project)
        self._render_status()
        self._sync_actions()

    def set_conversations(
        self, conversations: list[dict[str, Any]], active_id: str = ""
    ) -> None:
        self._conversations = [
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
        self._active_conversation_id = str(active_id or "")
        self.conversation_history.set_conversations(
            self._conversations, self._active_conversation_id
        )

    def set_grouped_conversations(
        self, groups: list[dict[str, Any]], active_id: str = ""
    ) -> None:
        self._conversations = [
            dict(item)
            for group in groups
            if isinstance(group, dict)
            for item in (group.get("conversations") or [])
            if isinstance(item, dict) and item.get("id")
        ]
        self._active_conversation_id = str(active_id or "")
        self.conversation_history.set_grouped_conversations(
            groups, self._active_conversation_id
        )

    def conversation_delete_button(self, conversation_id: str) -> Any | None:
        return self.conversation_history.conversation_delete_button(conversation_id)

    def update_conversation_title(self, conversation_id: str, title: str) -> None:
        for item in self._conversations:
            if item["id"] == conversation_id:
                item["title"] = str(title or "")
                break
        self.conversation_history.update_conversation_title(conversation_id, title)

    def update_conversation_preview(
        self, conversation_id: str, preview: str
    ) -> None:
        for item in self._conversations:
            if item["id"] == conversation_id:
                item["preview"] = str(preview or "")
                break
        self.conversation_history.update_conversation_preview(
            conversation_id, preview
        )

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

    # ── session workspace panel ───────────────────────────────────────────
    def is_workspace_panel_open(self) -> bool:
        return bool(self._workspace_open)

    def set_workspace_events(
        self,
        events: list[dict[str, Any]],
        *,
        busy: bool = False,
        status: str = "idle",
    ) -> None:
        self.workspace_panel.set_events(events, busy=busy, status=status)

    def set_workspace_context(self, context: dict[str, Any]) -> None:
        self.workspace_panel.set_context(context)

    def set_workspace_insight(self, insight: dict[str, Any]) -> None:
        self.workspace_panel.set_insight(insight)

    def show_workspace_panel(self) -> None:
        self._workspace_open = True
        if self._markdown_open:
            self._markdown_open = False
            self.markdown_panel.hide()
            self._set_docs_active(False)
        self.workspace_panel.show()
        self._set_workspace_active(True)

    def hide_workspace_panel(self) -> None:
        self._workspace_open = False
        self.workspace_panel.hide()
        self._set_workspace_active(False)

    def _set_workspace_active(self, active: bool) -> None:
        self.workspace_panel_button.setProperty(
            "active", "true" if active else "false"
        )
        repolish(self.workspace_panel_button)

    def _on_workspace_toggle_clicked(self) -> None:
        if self._workspace_open and self.workspace_panel.isVisible():
            self.hide_workspace_panel()
        else:
            self.show_workspace_panel()

    # ── Markdown document reader ──────────────────────────────────────────
    def is_markdown_panel_open(self) -> bool:
        return bool(self._markdown_open)

    def show_markdown_panel(self) -> None:
        was_open = self._markdown_open
        self._markdown_open = True
        if self.workspace_panel.isVisible():
            self.workspace_panel.hide()
            self._set_workspace_active(False)
        self.markdown_panel.show()
        self._set_docs_active(True)
        if not was_open:
            self._fit_markdown_splitter()
            QTimer.singleShot(0, self._fit_markdown_splitter)

    def _fit_markdown_splitter(self) -> None:
        total = self.content_splitter.width()
        if total <= 0:
            return
        target = min(metrics.px(700), max(metrics.px(480), int(total * 0.6)))
        target = min(target, max(metrics.px(430), total - metrics.px(340)))
        self.content_splitter.setSizes([max(0, total - target), target])

    def hide_markdown_panel(self) -> None:
        self._markdown_open = False
        self.markdown_panel.hide()
        self._set_docs_active(False)
        if self._workspace_open:
            self.workspace_panel.show()
            self._set_workspace_active(True)

    def set_markdown_files(self, files: list[dict[str, Any]]) -> None:
        self.markdown_panel.set_files(files)

    def set_markdown_document(self, document: dict[str, Any]) -> None:
        self.markdown_panel.set_document(document)

    def set_markdown_error(self, message: str) -> None:
        self.markdown_panel.set_error(message)

    def set_markdown_loading(self, loading: bool) -> None:
        self.markdown_panel.set_loading(loading)

    def select_markdown_file(self, path: str) -> None:
        self.markdown_panel.select_path(path)

    def current_markdown_path(self) -> str:
        return self.markdown_panel.current_path()

    def _set_docs_active(self, active: bool) -> None:
        self.docs_button.setProperty("active", "true" if active else "false")
        repolish(self.docs_button)

    def _on_docs_clicked(self) -> None:
        if self._markdown_open:
            self.hide_markdown_panel()
            return
        self.show_markdown_panel()
        self.markdown_refresh_requested.emit()

    # ── internals ─────────────────────────────────────────────────────────
    def _on_project_index_changed(self, _index: int) -> None:
        if self._selecting_project:
            return
        data = self.project_combo.currentData()
        if not isinstance(data, str) or not data:
            self.project_changed.emit("")
            return
        if data == BROWSE_PROJECT_VALUE:
            previous = self._selected_path
            self.select_project_path(previous)
            self.project_browse_requested.emit()
            return
        self._selected_path = data
        self._sync_project_prompt()
        self.project_selected.emit(data)
        self.project_changed.emit(data)

    def _on_project_browse_clicked(self) -> None:
        self.project_browse_requested.emit()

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

    def _sync_project_prompt(self) -> None:
        """Block sending until an active conversation has a working project."""
        has_project = bool(self.current_project_path())
        self.chat_dock.set_send_blocked(not has_project)
        self.project_combo.setProperty("needsProject", "false" if has_project else "true")
        repolish(self.project_combo)
        self.project_combo.setToolTip(tr("workspace.chat.select_project"))
        self.project_combo.setAccessibleName(tr("workspace.chat.select_project"))
        self.project_browse_button.setToolTip(tr("workspace.chat.browse_project"))
        self.project_browse_button.setAccessibleName(
            tr("workspace.chat.browse_project")
        )

    def _render_status(self) -> None:
        if self._error:
            self.status_label.setText(self._error)
            set_label_color(self.status_label, M3["error"])
            self._set_status_tone("error")
            return
        if self._loading:
            return
        if self._hek_version:
            if self._upgrade_available:
                text = tr("hub.status_upgrade_available", version=self._hek_version)
                tone = "warning"
            else:
                text = tr("hub.status_initialized", version=self._hek_version)
                tone = "ready"
            set_label_color(self.status_label, M3["workspace_muted"])
        elif self._status_hint and not self._workspace_name:
            text = self._status_hint
            tone = "neutral"
            set_label_color(self.status_label, M3["workspace_muted"])
        else:
            text = tr("hub.status_not_initialized")
            tone = "neutral"
            set_label_color(self.status_label, M3["workspace_muted"])
        self.status_label.setText(text)
        self._set_status_tone(tone)

    def _sync_actions(self) -> None:
        ready = not self._busy
        has_error = bool(self._error)
        can_chat = not self._loading and not has_error
        self.refresh_button.setEnabled(ready)
        self.settings_button.setEnabled(ready and not has_error)
        self.docs_button.setEnabled(can_chat)
        self.conversation_history.set_enabled(can_chat)
        self.markdown_panel.set_enabled(can_chat)
        self.project_combo.setEnabled(not self._busy and not has_error)
        self.project_browse_button.setEnabled(not self._busy and not has_error)
        self.agent_combo.setEnabled(
            not self._busy
            and not self._selecting_agent
            and not has_error
            and self.agent_combo.count() > 0
        )
        self.chat_dock.setEnabled(can_chat)

    def retranslate(self, *_args: object) -> None:
        self.conversation_history.retranslate()
        self.markdown_panel.retranslate()
        self.markdown_panel.refresh_style()
        self.heading_label.setText(
            self._workspace_name or tr("workspace.chat.workbench")
        )
        self.project_label.setText(tr("hub.project_label"))
        self.agent_label.setText(tr("workspace.chat.agent_label"))
        self.agent_combo.setAccessibleName(tr("workspace.chat.agent_label"))
        self.agent_combo.setToolTip(tr("workspace.chat.agent_label"))
        self.refresh_button.setToolTip(tr("hub.refresh"))
        self.refresh_button.setAccessibleName(tr("hub.refresh"))
        self.workspace_panel.retranslate()
        self.workspace_panel_button.setToolTip(tr("session_workspace.open"))
        self.workspace_panel_button.setAccessibleName(tr("session_workspace.title"))
        self.docs_button.setToolTip(tr("workspace.chat.docs"))
        self.docs_button.setAccessibleName(tr("workspace.chat.docs"))
        self.settings_button.setText(tr("workspace.chat.settings"))
        self._sync_project_prompt()
        self._render_status()
        self._sync_actions()


__all__ = ["WorkspaceChatPage", "BROWSE_PROJECT_VALUE"]
