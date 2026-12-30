"""Contextual agent chat dock for a workspace conversation.

The dock renders structured agent feedback events (messages, questions,
activity entries and gate results) and a composer that
emits intent signals. Raw structured-agent output opens in the read-only output
dialog toggled from the dock header; this widget never spawns processes or calls
services.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import (
    Property,
    QEasingCurve,
    QEvent,
    QParallelAnimationGroup,
    QPropertyAnimation,
    QRect,
    QSequentialAnimationGroup,
    Qt,
    QTimer,
    Signal,
)
from PySide6.QtGui import QColor, QFontMetrics, QPainter, QPalette
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...markdown_render import render_chat_markdown
from ...services.tool_call_filter import should_hide_tool_call, visible_tool_labels
from ...theme import (
    M3,
    current_families,
    current_scale,
    current_theme,
    font_manager,
    icon_font,
    make_font,
    theme_manager,
)
from ..markdown_message import MarkdownMessageView
from ..skills.skill_draft_card import SkillDraftCard
from ...ui import metrics
from ...ui.spinner import RingSpinner
from ...ui.style import (
    make_button,
    make_label,
    material_icon,
    repolish,
    set_label_color,
)

_STATUS_TONES = {
    "idle": "neutral",
    "running": "info",
    "waiting": "warning",
    "done": "success",
    "error": "danger",
}
_QUICK_PROMPTS = (
    "workflow.agent.quick_explain",
    "workflow.agent.quick_next",
    "workflow.agent.quick_check",
)
_AUX_ICON_FALLBACK = "add_task"
_KNOWN_AUX_ICONS = frozenset(
    {
        "add_task",
        "explore",
        "code",
        "bug_report",
        "search",
        "build",
        "checklist",
        "extension",
        "help",
        "settings",
        "terminal",
        "database",
        "article",
        "description",
        "edit",
        "analytics",
        "insights",
        "auto_fix",
        "auto_fix_high",
        "rule",
        "fact_check",
        "manage_search",
        "travel_explore",
        "science",
        "upgrade",
        "restore",
        "delete",
    }
)
_HEK_ACTIONS = (
    {
        "id": "hek_upgrade",
        "title_key": "workspace.chat.hek_upgrade",
        "description_key": "workspace.chat.hek_upgrade_desc",
        "prompt_key": "workspace.chat.prompt_hek_upgrade",
        "icon": "upgrade",
    },
    {
        "id": "hek_reinstall",
        "title_key": "workspace.chat.hek_reinstall",
        "description_key": "workspace.chat.hek_reinstall_desc",
        "prompt_key": "workspace.chat.prompt_hek_reinstall",
        "icon": "restore",
    },
    {
        "id": "hek_uninstall",
        "title_key": "workspace.chat.hek_uninstall",
        "description_key": "workspace.chat.hek_uninstall_desc",
        "prompt_key": "workspace.chat.prompt_hek_uninstall",
        "icon": "delete",
    },
)
_HEK_ACTION_IDS = frozenset(item["id"] for item in _HEK_ACTIONS)
_PERMISSION_MODES = (
    (
        "approve-all",
        "workflow.agent.permission_mode_approve_all",
        "workflow.agent.permission_mode_approve_all_desc",
    ),
    (
        "approve-reads",
        "workflow.agent.permission_mode_approve_reads",
        "workflow.agent.permission_mode_approve_reads_desc",
    ),
    (
        "deny-all",
        "workflow.agent.permission_mode_deny_all",
        "workflow.agent.permission_mode_deny_all_desc",
    ),
)


class _ChatInputEdit(QPlainTextEdit):
    """Four-line scrollable chat input; Enter sends, Shift+Enter adds a newline."""

    returnPressed = Signal()
    focusChanged = Signal(bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setLineWrapMode(QPlainTextEdit.LineWrapMode.WidgetWidth)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAsNeeded)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTabChangesFocus(True)

    def text(self) -> str:
        return self.toPlainText()

    def setText(self, text: str) -> None:
        self.setPlainText(str(text or ""))

    def focusInEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().focusInEvent(event)  # type: ignore[arg-type]
        self.focusChanged.emit(True)

    def focusOutEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().focusOutEvent(event)  # type: ignore[arg-type]
        self.focusChanged.emit(False)

    def keyPressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        key = getattr(event, "key", lambda: None)()
        modifiers = getattr(event, "modifiers", lambda: Qt.KeyboardModifier.NoModifier)()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            modifiers & Qt.KeyboardModifier.ShiftModifier
        ):
            event.accept()  # type: ignore[attr-defined]
            self.returnPressed.emit()
            return
        super().keyPressEvent(event)  # type: ignore[arg-type]


class _PlusToggleButton(QPushButton):
    """+ 操作按钮：旋转字形让 + 平滑变形为 ×，并随主题色更新。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__("", parent)
        self._rotation = 0.0
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self.setFont(icon_font(18))

    def _get_rotation(self) -> float:
        return self._rotation

    def _set_rotation(self, value: float) -> None:
        self._rotation = max(0.0, min(45.0, float(value)))
        self.update()

    rotation = Property(float, _get_rotation, _set_rotation)

    def paintEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        """先由 QSS 绘制按钮底板，再旋转绘制 Material 加号字形。"""
        super().paintEvent(event)  # type: ignore[arg-type]
        expanded = str(self.property("expanded") or "").lower() == "true"
        color = M3["workspace_accent_ink"] if expanded else M3["on_surface_variant"]
        if not self.isEnabled():
            color = M3["workspace_muted"]
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setPen(QColor(color))
        painter.setFont(self.font())
        painter.translate(self.width() / 2.0, self.height() / 2.0)
        painter.rotate(self._rotation)
        rect = QRect(-self.width() // 2, -self.height() // 2, self.width(), self.height())
        painter.drawText(rect, Qt.AlignmentFlag.AlignCenter, "add")
        painter.end()


class _ActionBarHost(QWidget):
    """操作栏展开容器：通过 progress 属性控制高度，收起时完全隐藏。"""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("agentActionBarHost")
        self._progress = 0.0
        self._target_height = 0
        self.setFixedHeight(0)
        self.hide()

    def _get_progress(self) -> float:
        return self._progress

    def _set_progress(self, value: float) -> None:
        self._progress = max(0.0, min(1.0, float(value)))
        height = int(round(self._target_height * self._progress))
        self.setVisible(self._progress > 0.0 and self._target_height > 0)
        self.setFixedHeight(height)

    progress = Property(float, _get_progress, _set_progress)

    def set_target_height(self, height: int) -> None:
        """记录展开目标高度并在动画进行中同步当前高度。"""
        self._target_height = max(0, int(height))
        if self._progress > 0.0:
            self.setFixedHeight(int(round(self._target_height * self._progress)))


class _ActionItemRow(QFrame):
    """分类操作栏中的对齐条目行：图标、标题、说明与选中标记。"""

    activated = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        icon_name: str = "",
        title: str = "",
        description: str = "",
        selected: bool = False,
        enabled: bool = True,
        indent: int = 12,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("agentActionItemRow")
        self.setProperty("selected", "true" if selected else "false")
        self.setProperty("enabled", "true" if enabled else "false")
        self.setAttribute(Qt.WidgetAttribute.WA_Hover, True)
        self._enabled = bool(enabled)
        self.setCursor(
            Qt.CursorShape.PointingHandCursor
            if self._enabled
            else Qt.CursorShape.ArrowCursor
        )
        row = QHBoxLayout(self)
        metrics.margins(row, indent, 5, 10, 5)
        metrics.spacing(row, 8)
        if icon_name:
            icon = QLabel(icon_name, self)
            icon.setObjectName("agentActionItemIcon")
            icon.setFont(icon_font(15))
            row.addWidget(icon, 0)
        self.title_label = make_label(
            title, "body_medium", parent=self, object_name="agentActionItemTitle"
        )
        self.title_label.setSizePolicy(
            QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Preferred
        )
        row.addWidget(self.title_label, 0)
        self.desc_label = make_label(
            description,
            "body_small",
            color=M3["workspace_muted"],
            parent=self,
            object_name="agentActionItemDesc",
        )
        self.desc_label.setMinimumWidth(0)
        self.desc_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        row.addWidget(self.desc_label, 1)
        check = QLabel("check" if selected else "", self)
        check.setObjectName("agentActionItemCheck")
        check.setFont(icon_font(14))
        row.addWidget(check, 0)
        metrics.fixed_height(self, 30)

    def mouseReleaseEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        """仅在启用且点击位于行内时发出选择信号。"""
        button = getattr(event, "button", lambda: None)()
        position = getattr(event, "position", None)
        inside = True
        if callable(position):
            inside = self.rect().contains(position().toPoint())
        if self._enabled and button == Qt.MouseButton.LeftButton and inside:
            self.activated.emit()
        super().mouseReleaseEvent(event)  # type: ignore[arg-type]


def _compact_button(
    text: str,
    variant: str,
    on_click: object,
    parent: QWidget,
    *,
    object_name: str = "",
) -> QPushButton:
    button = make_button(text, variant, on_click, parent=parent)  # type: ignore[arg-type]
    button.setProperty("compact", "true")
    button.setFont(make_font("label_medium"))
    if object_name:
        button.setObjectName(object_name)
    return button


def _clear_layout(layout: QVBoxLayout) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
        child = item.layout()
        if child is not None:
            while child.count():
                sub = child.takeAt(0)
                sub_widget = sub.widget()
                if sub_widget is not None:
                    sub_widget.hide()
                    sub_widget.setParent(None)
                    sub_widget.deleteLater()


class AgentDock(QFrame):
    """Agent conversation panel bound to the active workspace conversation."""

    send_requested = Signal(str)
    action_send_requested = Signal(str, str, str, str, str)
    quick_prompt_requested = Signal(str)
    auxiliary_action_requested = Signal(str)
    permission_mode_changed = Signal(str)
    stop_requested = Signal()
    action_requested = Signal(str, object)
    option_selected = Signal(str, str)
    link_activated = Signal(str)
    skill_draft_install_requested = Signal(str, str)
    skill_draft_edit_requested = Signal(str, str)
    skill_draft_cancel_requested = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        metrics.min_width(self, 340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._agent_name = "Claude Code"
        self._context_id = ""
        self._status = "idle"
        self._events: list[dict[str, Any]] = []
        self._busy = False
        self._send_blocked = False
        self._stream_event: dict[str, Any] | None = None
        self._stream_label: QLabel | None = None
        self._stream_status_label: QLabel | None = None
        self._stream_toggle_button: QPushButton | None = None
        self._progress_event: dict[str, Any] | None = None
        self._progress_label: QLabel | None = None
        self._progress_spinner: RingSpinner | None = None
        self._progress_status_label: QLabel | None = None
        self._progress_target_text = ""
        self._progress_shown_text = ""
        self._progress_timer = QTimer(self)
        self._progress_timer.setInterval(18)
        self._progress_timer.timeout.connect(self._progress_tick)
        self._feed_stick_bottom = True
        self._suppress_feed_scroll = False
        self._title_key = "workflow.agent.title"
        self._empty_key = "workflow.agent.empty"
        self._placeholder_key = "workflow.agent.placeholder"
        self._input_label_key = "workflow.agent.input_label"
        self._footer_key = "workflow.agent.footer"
        self._quick_prompt_keys: tuple[str, ...] = _QUICK_PROMPTS
        self._auxiliary_action = ""
        self._auxiliary_actions: list[dict[str, Any]] = []
        self._auxiliary_by_id: dict[str, dict[str, Any]] = {
            item["id"]: item for item in self._hek_action_descriptors()
        }
        self._permission_mode = "approve-all"
        self._permission_prompt_id = ""
        self._action_bar_open = False
        self._action_bar_animation: QSequentialAnimationGroup | None = None
        self._action_bar_height_animation: QParallelAnimationGroup | None = None
        self._active_category = ""
        self._category_buttons: dict[str, QPushButton] = {}
        self._draft_cards: dict[str, SkillDraftCard] = {}
        self.permission_prompt_buttons: dict[str, QPushButton] = {}
        self._build_ui()
        language_manager.language_changed.connect(self.retranslate)
        theme_manager.theme_changed.connect(self.retranslate)
        font_manager.font_changed.connect(self.retranslate)
        font_manager.font_scale_changed.connect(self.retranslate)
        self.retranslate()

    # ── layout ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        metrics.margins(layout, 16, 12, 16, 12)
        metrics.spacing(layout, 8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 8)
        self.agent_icon = QLabel("smart_toy", self)
        self.agent_icon.setObjectName("agentDockIcon")
        self.agent_icon.setFont(icon_font(17))
        metrics.fixed_size(self.agent_icon, 24, 24)
        self.agent_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.agent_icon)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(0)
        self.title_label = make_label(
            "", "title_small", parent=self, object_name="agentDockTitle"
        )
        self.context_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        titles.addWidget(self.title_label)
        titles.addWidget(self.context_label)
        header.addLayout(titles, 1)
        self.status_chip = make_label("", "label_medium", parent=self)
        self.status_chip.setObjectName("statusTag")
        header.addWidget(self.status_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("agentFeedScroll")
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.feed = QWidget(self.scroll)
        self.feed.setObjectName("agentFeed")
        self.feed_layout = QVBoxLayout(self.feed)
        metrics.margins(self.feed_layout, 0, 4, 2, 4)
        metrics.spacing(self.feed_layout, 10)
        self.feed_layout.addStretch(1)
        self.scroll.setWidget(self.feed)
        scrollbar = self.scroll.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.valueChanged.connect(self._on_feed_scroll_value)
            scrollbar.rangeChanged.connect(self._on_feed_scroll_range)
        layout.addWidget(self.scroll, 1)

        self.quick_row_host = QWidget(self)
        self.quick_row_host.setVisible(False)
        self.quick_row = QHBoxLayout(self.quick_row_host)
        self.quick_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(self.quick_row, 6)
        self.quick_buttons: list[QPushButton] = []
        for index, key in enumerate(_QUICK_PROMPTS):
            button = _compact_button("", "outlined", None, self.quick_row_host)
            button.setProperty("quickPromptKey", key)
            button.clicked.connect(
                lambda _checked=False, i=index: self._emit_quick_index(i)
            )
            self.quick_row.addWidget(button)
            self.quick_buttons.append(button)
        self.quick_row.addStretch(1)
        layout.addWidget(self.quick_row_host)

        composer_field = QVBoxLayout()
        composer_field.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(composer_field, 6)
        self.auxiliary_tag = QFrame(self)
        self.auxiliary_tag.setObjectName("agentAuxTag")
        self.auxiliary_tag.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        tag_layout = QHBoxLayout(self.auxiliary_tag)
        metrics.margins(tag_layout, 8, 2, 4, 2)
        metrics.spacing(tag_layout, 4)
        self.auxiliary_tag_icon = QLabel("", self.auxiliary_tag)
        self.auxiliary_tag_icon.setFont(icon_font(14))
        set_label_color(self.auxiliary_tag_icon, M3["primary"])
        tag_layout.addWidget(self.auxiliary_tag_icon)
        self.auxiliary_tag_label = make_label(
            "", "label_medium", parent=self.auxiliary_tag
        )
        self.auxiliary_tag_label.setObjectName("agentAuxTagText")
        tag_layout.addWidget(self.auxiliary_tag_label)
        self.auxiliary_tag_remove = QPushButton("close", self.auxiliary_tag)
        self.auxiliary_tag_remove.setProperty("variant", "icon")
        self.auxiliary_tag_remove.setFont(icon_font(14))
        metrics.fixed_size(self.auxiliary_tag_remove, 18, 18)
        self.auxiliary_tag_remove.setCursor(Qt.CursorShape.PointingHandCursor)
        self.auxiliary_tag_remove.clicked.connect(self.clear_auxiliary_action)
        tag_layout.addWidget(self.auxiliary_tag_remove)
        self.auxiliary_tag.hide()
        tag_row = QHBoxLayout()
        tag_row.setContentsMargins(0, 0, 0, 0)
        tag_row.setSpacing(0)
        tag_row.addWidget(self.auxiliary_tag)
        tag_row.addStretch(1)
        composer_field.addLayout(tag_row)

        self.composer_frame = QFrame(self)
        self.composer_frame.setObjectName("agentComposer")
        self.composer_frame.setProperty("focused", "false")
        input_layout = QVBoxLayout(self.composer_frame)
        input_layout.setContentsMargins(0, 0, 0, 0)
        input_layout.setSpacing(0)
        self.permission_prompt = QFrame(self.composer_frame)
        self.permission_prompt.setObjectName("agentPermissionPrompt")
        self.permission_prompt.setAttribute(
            Qt.WidgetAttribute.WA_StyledBackground, True
        )
        prompt_layout = QVBoxLayout(self.permission_prompt)
        metrics.margins(prompt_layout, 10, 8, 10, 8)
        metrics.spacing(prompt_layout, 6)
        prompt_header = QHBoxLayout()
        prompt_header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(prompt_header, 6)
        self.permission_prompt_icon = QLabel("help", self.permission_prompt)
        self.permission_prompt_icon.setFont(icon_font(16))
        set_label_color(self.permission_prompt_icon, M3["warning"])
        prompt_header.addWidget(
            self.permission_prompt_icon, 0, Qt.AlignmentFlag.AlignVCenter
        )
        self.permission_prompt_title = make_label(
            "",
            "label_medium",
            parent=self.permission_prompt,
            object_name="agentPermissionPromptTitle",
        )
        prompt_header.addWidget(self.permission_prompt_title, 1)
        prompt_layout.addLayout(prompt_header)
        self.permission_prompt_message = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=self.permission_prompt,
            wrap=True,
        )
        self.permission_prompt_message.setObjectName("agentPermissionPromptMessage")
        prompt_layout.addWidget(self.permission_prompt_message)
        self.permission_prompt_options = QHBoxLayout()
        self.permission_prompt_options.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(self.permission_prompt_options, 6)
        prompt_layout.addLayout(self.permission_prompt_options)
        self.permission_prompt.hide()
        input_layout.addWidget(self.permission_prompt)
        self.input_field = _ChatInputEdit(self.composer_frame)
        self.input_field.setObjectName("agentInputField")
        input_font = make_font("body_medium")
        self.input_field.setFont(input_font)

        def _apply_input_height() -> None:
            line_height = QFontMetrics(self.input_field.font()).lineSpacing()
            self.input_field.setFixedHeight(
                max(metrics.px(72), line_height * 3 + metrics.px(16))
            )

        _apply_input_height()
        metrics.bind(self.input_field, _apply_input_height)
        self.input_field.returnPressed.connect(self._try_send)
        self.input_field.textChanged.connect(self._on_input_text_changed)
        self.input_field.focusChanged.connect(self._on_input_focus_changed)
        input_layout.addWidget(self.input_field)
        self.action_bar_host = _ActionBarHost(self.composer_frame)
        input_layout.addWidget(self.action_bar_host)
        self._build_action_bar()
        toolbar = QHBoxLayout()
        metrics.margins(toolbar, 10, 2, 8, 8)
        metrics.spacing(toolbar, 6)
        self.add_button = _PlusToggleButton(self.composer_frame)
        self.add_button.setObjectName("agentAddButton")
        self.add_button.setProperty("variant", "icon")
        self.add_button.setProperty("expanded", "false")
        metrics.fixed_size(self.add_button, 28, 28)
        self.add_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.add_button.clicked.connect(self._toggle_action_bar)
        toolbar.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignVCenter)
        toolbar.addStretch(1)
        self.send_button = QPushButton("send", self.composer_frame)
        self.send_button.setObjectName("agentSendButton")
        self.send_button.setProperty("variant", "primary")
        self.send_button.setProperty("action", "send")
        self.send_button.setFont(icon_font(15))
        metrics.fixed_size(self.send_button, 26, 26)
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.clicked.connect(self._on_send_button_clicked)
        toolbar.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self._composer_toolbar = toolbar
        input_layout.addLayout(toolbar)
        composer_field.addWidget(self.composer_frame)
        layout.addLayout(composer_field)
        self.footer_label = make_label(
            "",
            "body_small",
            color=M3["workspace_muted"],
            parent=self,
            object_name="workspaceFooterLabel",
            wrap=True,
        )
        layout.addWidget(self.footer_label)

    @staticmethod
    def _auxiliary_icon_name(value: object) -> str:
        name = str(value or "").strip()
        if name and name in _KNOWN_AUX_ICONS:
            return name
        return _AUX_ICON_FALLBACK

    @staticmethod
    def _hek_action_descriptors() -> list[dict[str, Any]]:
        return [
            {
                "id": str(item["id"]),
                "title": tr(str(item["title_key"])),
                "description": tr(str(item["description_key"])),
                "icon": str(item["icon"]),
                "prompt": tr(str(item["prompt_key"])),
                "kind": "prompt",
            }
            for item in _HEK_ACTIONS
        ]

    def _resolve_auxiliary_descriptor(
        self, action: str
    ) -> dict[str, Any] | None:
        key = str(action or "")
        if key in _HEK_ACTION_IDS:
            return next(
                (
                    item
                    for item in self._hek_action_descriptors()
                    if item["id"] == key
                ),
                None,
            )
        return self._auxiliary_by_id.get(key)

    def _build_action_bar(self) -> None:
        """构建输入区下方的竖向操作栏：类别纵向排列，条目嵌套在类别下方。"""
        self.action_bar_host.setLayout(QVBoxLayout())
        self.action_bar_host.layout().setContentsMargins(0, 0, 0, 0)
        self._action_scroll = QScrollArea(self.action_bar_host)
        self._action_scroll.setObjectName("agentActionScroll")
        self._action_scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._action_scroll.setWidgetResizable(True)
        self._action_scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self._action_scroll.setVerticalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAsNeeded
        )
        self._action_list_host = QWidget(self._action_scroll)
        self._action_list_host.setObjectName("agentActionListHost")
        self._action_list_layout = QVBoxLayout(self._action_list_host)
        metrics.margins(self._action_list_layout, 4, 4, 4, 4)
        metrics.spacing(self._action_list_layout, 2)
        self._action_list_layout.addStretch(1)
        self._action_scroll.setWidget(self._action_list_host)
        self.action_bar_host.layout().addWidget(self._action_scroll)
        self._refresh_action_bar()

    def _clear_action_list(self) -> None:
        """清空竖向操作列表，保留末尾弹性占位并重建类别按钮缓存。"""
        while self._action_list_layout.count() > 1:
            item = self._action_list_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._category_buttons.clear()

    def _append_category_button(
        self, key: str, *, label: str, count: int, active: bool
    ) -> None:
        """追加一个整行宽度的竖向类别按钮。"""
        button = QPushButton(self._action_list_host)
        button.setObjectName("agentActionCategoryButton")
        button.setProperty("categoryKey", key)
        button.setProperty("expanded", "true" if active else "false")
        text = f"{label}  {count}  {'▴' if active else '▾'}"
        button.setText(text)
        button.setToolTip(label)
        button.setAccessibleName(text)
        button.setFont(make_font("label_medium"))
        button.setCursor(Qt.CursorShape.PointingHandCursor)
        metrics.fixed_height(button, 32)
        button.clicked.connect(
            lambda _checked=False, category=key: self._on_action_category_clicked(category)
        )
        self._action_list_layout.insertWidget(
            self._action_list_layout.count() - 1, button
        )
        self._category_buttons[key] = button

    def _append_action_item(
        self,
        *,
        icon_name: str,
        title: str,
        description: str,
        selected: bool,
        enabled: bool,
        on_activate: object,
    ) -> None:
        """在当前类别下方追加一行缩进的主题化条目。"""
        row = _ActionItemRow(
            self._action_list_host,
            icon_name=icon_name,
            title=title,
            description=description,
            selected=selected,
            enabled=enabled,
            indent=24,
        )
        row.activated.connect(on_activate)  # type: ignore[arg-type]
        self._action_list_layout.insertWidget(
            self._action_list_layout.count() - 1, row
        )

    def _category_rows(self, category: str, *, prompt_enabled: bool) -> int:
        """渲染当前类别的条目行并返回行数，供操作栏计算展开高度。"""
        if category == "skill":
            if not self._auxiliary_actions:
                empty = make_label(
                    tr("workspace.chat.skills_empty"),
                    "body_small",
                    color=M3["workspace_muted"],
                    parent=self._action_list_host,
                )
                metrics.margins(empty, 24, 6, 10, 6)
                self._action_list_layout.insertWidget(0, empty)
                return 1
            count = 0
            for descriptor in self._auxiliary_actions:
                action_id = str(descriptor.get("id") or "")
                if not action_id:
                    continue
                self._append_action_item(
                    icon_name=self._auxiliary_icon_name(descriptor.get("icon")),
                    title=str(descriptor.get("title") or action_id),
                    description=str(descriptor.get("description") or ""),
                    selected=self._auxiliary_action == action_id,
                    enabled=prompt_enabled,
                    on_activate=lambda aid=action_id: self._on_action_chip_clicked(aid),
                )
                count += 1
            return count
        if category == "hek":
            for descriptor in self._hek_action_descriptors():
                action_id = str(descriptor["id"])
                self._append_action_item(
                    icon_name=str(descriptor["icon"]),
                    title=str(descriptor["title"]),
                    description=str(descriptor["description"]),
                    selected=self._auxiliary_action == action_id,
                    enabled=prompt_enabled,
                    on_activate=lambda aid=action_id: self._on_action_chip_clicked(aid),
                )
            return len(_HEK_ACTIONS)
        if category == "permission":
            for mode, label_key, desc_key in _PERMISSION_MODES:
                self._append_action_item(
                    icon_name="",
                    title=tr(label_key),
                    description=tr(desc_key),
                    selected=mode == self.permission_mode,
                    enabled=True,
                    on_activate=lambda value=mode: self._on_permission_chip_clicked(value),
                )
            return len(_PERMISSION_MODES)
        return 0

    def _refresh_action_bar(self) -> None:
        """按竖向手风琴重建类别行与当前展开类别的条目，并同步高度。"""
        self._clear_action_list()
        categories = (
            ("skill", tr("workspace.chat.skills_menu"), len(self._auxiliary_actions)),
            ("hek", tr("workspace.chat.hek_menu"), len(_HEK_ACTIONS)),
            ("permission", tr("workflow.agent.permission_mode"), len(_PERMISSION_MODES)),
        )
        item_count = 0
        for key, label, count in categories:
            active = self._active_category == key
            self._append_category_button(
                key, label=label, count=count, active=active
            )
            if active:
                item_count = self._category_rows(
                    key,
                    prompt_enabled=not self._busy and not self._send_blocked,
                )
        gap = metrics.px(2)
        target = metrics.px(8) + len(categories) * metrics.px(32) + (len(categories) - 1) * gap
        if item_count:
            target += item_count * metrics.px(30) + item_count * gap + metrics.px(2)
        target = min(target, metrics.px(220))
        self._action_scroll.setFixedHeight(target)
        self._sync_action_bar_height(target)

    def _sync_action_bar_height(self, target: int) -> None:
        """更新操作栏目标高度，展开态下以轻动画过渡类别切换。"""
        host = self.action_bar_host
        previous = host.height()
        host.set_target_height(target)
        if (
            not self._action_bar_open
            or host.progress < 0.99
            or previous == target
        ):
            return
        self._stop_action_bar_height_animation()
        min_anim = QPropertyAnimation(host, b"minimumHeight", self)
        max_anim = QPropertyAnimation(host, b"maximumHeight", self)
        for anim in (min_anim, max_anim):
            anim.setDuration(160)
            anim.setStartValue(previous)
            anim.setEndValue(target)
            anim.setEasingCurve(QEasingCurve.Type.OutCubic)
        group = QParallelAnimationGroup(self)
        group.addAnimation(min_anim)
        group.addAnimation(max_anim)
        self._action_bar_height_animation = group
        group.finished.connect(self._on_action_bar_height_animation_finished)
        group.start()

    def _on_action_bar_height_animation_finished(self) -> None:
        """类别切换高度动画结束后释放引用。"""
        self._stop_action_bar_height_animation()

    def _stop_action_bar_height_animation(self) -> None:
        """停止类别切换高度动画。"""
        if self._action_bar_height_animation is not None:
            self._action_bar_height_animation.stop()
            self._action_bar_height_animation.deleteLater()
            self._action_bar_height_animation = None

    def _on_action_category_clicked(self, category: str) -> None:
        """点击类别时只展开该类别条目，再次点击则收起。"""
        self._active_category = "" if self._active_category == category else category
        self._refresh_action_bar()

    def _stop_action_bar_animation(self) -> None:
        """停止正在进行的操作栏与图标动画。"""
        self._stop_action_bar_height_animation()
        if self._action_bar_animation is not None:
            self._action_bar_animation.stop()
            self._action_bar_animation.deleteLater()
            self._action_bar_animation = None

    def _set_add_button_expanded(self, expanded: bool) -> None:
        """同步 + / × 按钮的语义属性与提示文案。"""
        self.add_button.setProperty("expanded", "true" if expanded else "false")
        repolish(self.add_button)
        tooltip = (
            tr("workspace.chat.action_bar_close")
            if expanded
            else tr("workspace.chat.skills_picker_tooltip")
        )
        self.add_button.setToolTip(tooltip)
        self.add_button.setAccessibleName(tooltip)

    def _toggle_action_bar(self) -> None:
        """点击 + 后先把加号旋转为 ×，再展开操作栏；再次点击反向收起。"""
        if self._action_bar_open:
            self._close_action_bar()
        else:
            self._open_action_bar()

    def _open_action_bar(self) -> None:
        """播放 + → × 旋转，再展开类别操作栏（默认仅显示类别行）。"""
        if self._action_bar_open or self._send_blocked or not self._auxiliary_by_id:
            return
        self._action_bar_open = True
        self._stop_action_bar_animation()
        self._active_category = ""
        self._refresh_action_bar()
        host = self.action_bar_host
        self._set_add_button_expanded(True)

        rotate = QPropertyAnimation(self.add_button, b"rotation", self)
        rotate.setDuration(150)
        rotate.setStartValue(self.add_button.rotation)
        rotate.setEndValue(45.0)
        rotate.setEasingCurve(QEasingCurve.Type.OutCubic)

        expand = QPropertyAnimation(host, b"progress", self)
        expand.setDuration(180)
        expand.setStartValue(host.progress)
        expand.setEndValue(1.0)
        expand.setEasingCurve(QEasingCurve.Type.OutCubic)

        sequence = QSequentialAnimationGroup(self)
        sequence.addAnimation(rotate)
        sequence.addAnimation(expand)
        self._action_bar_animation = sequence
        sequence.finished.connect(self._on_action_bar_animation_finished)
        sequence.start()

    def _close_action_bar(self, *, immediate: bool = False) -> None:
        """先收起操作栏，再把 × 旋回 +。"""
        if not self._action_bar_open:
            return
        self._action_bar_open = False
        self._stop_action_bar_animation()
        self._set_add_button_expanded(False)
        host = self.action_bar_host
        if immediate:
            host.progress = 0.0
            self.add_button.rotation = 0.0
            return

        collapse = QPropertyAnimation(host, b"progress", self)
        collapse.setDuration(160)
        collapse.setStartValue(host.progress)
        collapse.setEndValue(0.0)
        collapse.setEasingCurve(QEasingCurve.Type.OutCubic)

        rotate = QPropertyAnimation(self.add_button, b"rotation", self)
        rotate.setDuration(140)
        rotate.setStartValue(self.add_button.rotation)
        rotate.setEndValue(0.0)
        rotate.setEasingCurve(QEasingCurve.Type.OutCubic)

        sequence = QSequentialAnimationGroup(self)
        sequence.addAnimation(collapse)
        sequence.addAnimation(rotate)
        self._action_bar_animation = sequence
        sequence.finished.connect(self._on_action_bar_animation_finished)
        sequence.start()

    def _on_action_bar_animation_finished(self) -> None:
        """动画结束后释放动画组引用。"""
        self._stop_action_bar_animation()

    def _on_action_chip_clicked(self, action_id: str) -> None:
        """选择技能或 HEK 操作并收起操作栏。"""
        self._choose_auxiliary_action(action_id)
        self._close_action_bar()

    def _on_permission_chip_clicked(self, mode: str) -> None:
        """切换权限模式并收起操作栏。"""
        self._choose_permission_mode(mode)
        self._close_action_bar()

    def _choose_permission_mode(self, mode: str) -> None:
        self.set_permission_mode(mode)

    def set_auxiliary_actions(self, actions: list[dict[str, Any]] | None) -> None:
        """Replace the skill entries offered by the composer + selector."""
        normalized: list[dict[str, Any]] = []
        seen: set[str] = set()
        for item in actions or []:
            if not isinstance(item, dict):
                continue
            action_id = str(item.get("id") or "").strip()
            if not action_id or action_id in seen:
                continue
            seen.add(action_id)
            kind = str(item.get("kind") or "prompt")
            if kind != "prompt":
                continue
            normalized.append(
                {
                    "id": action_id,
                    "title": str(item.get("title") or action_id),
                    "description": str(item.get("description") or ""),
                    "icon": self._auxiliary_icon_name(item.get("icon")),
                    "prompt": str(item.get("prompt") or ""),
                    "kind": "prompt",
                }
            )
        self._auxiliary_actions = normalized
        self._auxiliary_by_id = {item["id"]: item for item in normalized}
        for item in self._hek_action_descriptors():
            self._auxiliary_by_id[item["id"]] = item
        if self._auxiliary_action and self._auxiliary_action not in self._auxiliary_by_id:
            self.clear_auxiliary_action()
        self._refresh_action_bar()
        self._sync_composer()

    # ── public API ────────────────────────────────────────────────────────
    @property
    def events(self) -> list[dict[str, Any]]:
        return list(self._events)

    @property
    def agent_name(self) -> str:
        return self._agent_name

    @property
    def status(self) -> str:
        return self._status

    @property
    def auxiliary_action(self) -> str:
        return self._auxiliary_action

    @property
    def permission_mode(self) -> str:
        return self._permission_mode or "approve-all"

    def set_permission_mode(self, mode: str) -> None:
        value = str(mode or "").strip().lower().replace("_", "-")
        if value.startswith("--"):
            value = value[2:]
        if value not in {item[0] for item in _PERMISSION_MODES}:
            return
        changed = value != self._permission_mode
        self._permission_mode = value
        if changed:
            self.permission_mode_changed.emit(value)
            self._refresh_action_bar()

    def set_auxiliary_action(self, action: str) -> None:
        value = str(action or "")
        self._auxiliary_action = value if value in self._auxiliary_by_id else ""
        self._render_auxiliary_tag()
        self._refresh_action_bar()
        self._sync_composer()

    def clear_auxiliary_action(self) -> None:
        if not self._auxiliary_action:
            return
        self._auxiliary_action = ""
        self._render_auxiliary_tag()
        self._refresh_action_bar()
        self._sync_composer()

    def set_context(
        self,
        context_id: str,
        *,
        agent_name: str | None = None,
    ) -> None:
        self._context_id = str(context_id or "")
        if agent_name:
            self._agent_name = str(agent_name)
        self._render_header()

    def configure_presentation(
        self,
        *,
        title_key: str | None = None,
        empty_key: str | None = None,
        placeholder_key: str | None = None,
        input_label_key: str | None = None,
        footer_key: str | None = None,
        quick_prompt_keys: tuple[str, ...] | list[str] | None = None,
    ) -> None:
        if title_key:
            self._title_key = str(title_key)
        if empty_key:
            self._empty_key = str(empty_key)
        if placeholder_key:
            self._placeholder_key = str(placeholder_key)
        if input_label_key:
            self._input_label_key = str(input_label_key)
        if footer_key:
            self._footer_key = str(footer_key)
        if quick_prompt_keys is not None:
            self._quick_prompt_keys = tuple(str(key) for key in quick_prompt_keys)
        for index, button in enumerate(self.quick_buttons):
            button.setVisible(index < len(self._quick_prompt_keys))
        self.quick_row_host.setVisible(bool(self._quick_prompt_keys))
        self.retranslate()

    def add_composer_tool(self, widget: QWidget) -> None:
        """把外部持有的控件嵌入输入区工具栏，紧贴发送按钮左侧。

        控件仍由调用方持有并填充数据，这里只负责挂载到 ``composer_frame``
        的底部工具栏，保证与其他输入区控件同一行对齐。
        """
        toolbar = getattr(self, "_composer_toolbar", None)
        if toolbar is None:
            return
        widget.setParent(self.composer_frame)
        index = toolbar.indexOf(self.send_button)
        if index < 0:
            toolbar.addWidget(widget, 0, Qt.AlignmentFlag.AlignVCenter)
        else:
            toolbar.insertWidget(index, widget, 0, Qt.AlignmentFlag.AlignVCenter)
        widget.show()

    def set_agent(self, agent_name: str) -> None:
        self._agent_name = str(agent_name or "")
        self._render_header()

    def set_status(self, status: str, *, text: str | None = None) -> None:
        value = str(status or "idle")
        self._status = value if value in _STATUS_TONES else "idle"
        if text is not None:
            self._status_text_override = text
        else:
            self._status_text_override = ""
        self._render_header()

    def set_messages(self, events: list[Any]) -> None:
        self._events = [dict(item) for item in (events or []) if isinstance(item, dict)]
        self._stream_event = None
        self._feed_stick_bottom = True
        self.clear_auxiliary_action()
        self._rebuild_feed()

    def append_event(self, event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        if str(event.get("type") or "") == "progress":
            self._events = [
                item
                for item in self._events
                if str(item.get("type") or "") != "progress"
            ]
        self._events.append(dict(event))
        self._rebuild_feed()

    def clear_events(self) -> None:
        self._events = []
        self._stream_event = None
        self._feed_stick_bottom = True
        self._rebuild_feed()

    def record_tool_call(self, group_id: str, tool: str) -> None:
        """Append a tool call to the current turn's collapsible tool group."""
        gid = str(group_id or "")
        label = str(tool or "tool").strip() or "tool"
        if not gid or should_hide_tool_call(label):
            return
        event = next(
            (
                item
                for item in self._events
                if isinstance(item, dict)
                and item.get("type") == "tool_calls"
                and str(item.get("id") or "") == gid
            ),
            None,
        )
        if event is None:
            event = {
                "type": "tool_calls",
                "id": gid,
                "tools": [],
                "expanded": False,
            }
            self._events.append(event)
        tools = event.get("tools")
        if not isinstance(tools, list):
            tools = []
            event["tools"] = tools
        tools.append({"label": label})
        self._rebuild_feed()

    def resolve_question(
        self,
        question_id: str,
        selected: list[str],
        *,
        cancelled: bool = False,
    ) -> bool:
        """Close an inline question card and keep only the user's selected option(s)."""
        qid = str(question_id or "")
        if not qid:
            return False
        labels = [str(item) for item in (selected or []) if str(item).strip()]
        updated = False
        for event in self._events:
            if (
                isinstance(event, dict)
                and event.get("type") == "question"
                and str(event.get("id") or event.get("question_id") or "") == qid
                and not event.get("resolved")
            ):
                event["resolved"] = True
                event["cancelled"] = bool(cancelled)
                event["selected"] = labels
                event.pop("options", None)
                updated = True
        if updated:
            self._rebuild_feed()
        return updated

    def set_permission_prompt(self, event: dict[str, Any] | None) -> None:
        """Show the pending permission request in the composer input area."""
        if not isinstance(event, dict):
            self.clear_permission_prompt()
            return
        question_id = str(event.get("id") or event.get("question_id") or "")
        if not question_id:
            self.clear_permission_prompt()
            return
        self._permission_prompt_id = question_id
        self.permission_prompt_title.setText(
            str(event.get("title") or tr("workflow.agent.permission_title"))
        )
        message = str(event.get("text") or "")
        self.permission_prompt_message.setText(message)
        self.permission_prompt_message.setVisible(bool(message))
        self._clear_permission_prompt_options()
        options = event.get("options")
        if isinstance(options, list):
            for option in options:
                if not isinstance(option, dict):
                    continue
                label = str(option.get("label") or option.get("id") or "")
                option_id = str(option.get("id") or label)
                if not label or not option_id:
                    continue
                button = make_button(
                    label,
                    "outlined",
                    None,
                    parent=self.permission_prompt,
                    object_name=f"agentPermissionOption_{option_id}",
                )
                button.setProperty("compact", "true")
                button.clicked.connect(
                    lambda _checked=False, q=question_id, o=option_id: self.option_selected.emit(
                        q, o
                    )
                )
                self.permission_prompt_options.addWidget(button)
                self.permission_prompt_buttons[option_id] = button
        self.permission_prompt_options.addStretch(1)
        self.permission_prompt.show()

    def clear_permission_prompt(self, question_id: str = "") -> None:
        target = str(question_id or "")
        if target and target != self._permission_prompt_id:
            return
        self._permission_prompt_id = ""
        self._clear_permission_prompt_options()
        self.permission_prompt.hide()

    def _clear_permission_prompt_options(self) -> None:
        self.permission_prompt_buttons = {}
        _clear_layout(self.permission_prompt_options)

    def _sync_permission_prompt(self) -> None:
        event = next(
            (
                item
                for item in self._events
                if isinstance(item, dict)
                and item.get("type") == "question"
                and (
                    str(item.get("operation") or "") == "agent.permission"
                    or str(item.get("kind") or "") == "permission"
                )
                and not item.get("resolved")
            ),
            None,
        )
        if event is None:
            self.clear_permission_prompt()
            return
        question_id = str(event.get("id") or event.get("question_id") or "")
        if (
            question_id
            and question_id == self._permission_prompt_id
            and self.permission_prompt.isVisible()
        ):
            return
        self.set_permission_prompt(event)

    def start_agent_output(self, agent_name: str = "") -> None:
        """Append a live agent output block and stream subsequent output into it."""
        self._feed_stick_bottom = True
        if self._stream_event is not None:
            self._stream_event["live"] = False
        event = {
            "type": "stream",
            "agent": str(agent_name or self._agent_name),
            "text": "",
            "live": True,
            "collapsed": True,
        }
        self._events.append(event)
        self._stream_event = event
        self._rebuild_feed()

    def set_agent_output(self, text: str) -> None:
        """Update the active live output block without rebuilding the whole feed."""
        event = self._stream_event
        if event is None:
            return
        payload = str(text or "")
        event["text"] = payload
        if self._stream_label is not None:
            try:
                self._suppress_feed_scroll = True
                try:
                    self._apply_stream_text(self._stream_label, event)
                finally:
                    self._suppress_feed_scroll = False
                QTimer.singleShot(0, self._scroll_feed_to_bottom)
            except RuntimeError:
                self._stream_label = None

    @staticmethod
    def _collapsed_stream_preview(text: str) -> str:
        lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
        if not lines:
            return ""
        return " ".join(lines[-1].split())

    def _stream_display_text(
        self, event: dict[str, Any], label: QLabel | None = None
    ) -> str:
        text = str(event.get("text") or "")
        if not bool(event.get("collapsed", True)):
            return text
        preview = self._collapsed_stream_preview(text)
        if not preview:
            return ""
        if label is not None and label.width() > metrics.px(40):
            font_metrics = QFontMetrics(label.font())
            # Account for the QLabel stylesheet padding/border so the elided
            # line is never clipped by the card edge.
            available = max(metrics.px(24), label.width() - metrics.px(20))
            return font_metrics.elidedText(
                preview, Qt.TextElideMode.ElideRight, available
            )
        if len(preview) > 100:
            return preview[:99].rstrip() + "…"
        return preview

    def _style_stream_label(self, label: QLabel, event: dict[str, Any]) -> None:
        collapsed = bool(event.get("collapsed", True))
        label.setWordWrap(not collapsed)
        # Never clamp the height manually: the stylesheet contributes vertical
        # padding and border, so a fixed height would clip the glyphs. A
        # non-wrapping QLabel with its natural size hint is exactly one line.
        label.setMaximumHeight(16777215)
        label.setMinimumHeight(0)
        label.setAlignment(
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter
        )
        policy = label.sizePolicy()
        policy.setHorizontalPolicy(
            QSizePolicy.Policy.Ignored
            if collapsed
            else QSizePolicy.Policy.Expanding
        )
        policy.setVerticalPolicy(QSizePolicy.Policy.Preferred)
        label.setSizePolicy(policy)

    def _apply_stream_text(self, label: QLabel, event: dict[str, Any]) -> None:
        text = self._stream_display_text(event, label)
        if label.text() != text:
            label.setText(text)
        self._style_stream_label(label, event)

    def eventFilter(self, watched: object, event: object) -> bool:  # noqa: N802
        event_type = getattr(event, "type", lambda: None)()
        if event_type == QEvent.Type.Resize and watched is not None:
            stream_event = getattr(watched, "_agent_stream_event", None)
            if isinstance(stream_event, dict):
                self._apply_stream_text(watched, stream_event)  # type: ignore[arg-type]
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    def keyPressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        """按 Escape 收起已展开的操作栏。"""
        key = getattr(event, "key", lambda: None)()
        if key == Qt.Key.Key_Escape and self._action_bar_open:
            self._close_action_bar()
            event.accept()  # type: ignore[attr-defined]
            return
        super().keyPressEvent(event)  # type: ignore[arg-type]

    def _toggle_stream_event(self, event: dict[str, Any]) -> None:
        event["collapsed"] = not bool(event.get("collapsed", True))
        if event is self._stream_event and self._stream_label is not None:
            try:
                label = self._stream_label
                self._suppress_feed_scroll = True
                try:
                    self._apply_stream_text(label, event)
                finally:
                    self._suppress_feed_scroll = False
                button = self._stream_toggle_button
                if button is not None:
                    collapsed = bool(event.get("collapsed", True))
                    button.setText("expand_more" if collapsed else "expand_less")
                    tooltip = tr(
                        "workflow.agent.expand_output"
                        if collapsed
                        else "workflow.agent.collapse_output"
                    )
                    button.setToolTip(tooltip)
                    button.setAccessibleName(tooltip)
                QTimer.singleShot(0, self._scroll_feed_to_bottom)
                return
            except RuntimeError:
                self._stream_label = None
        self._rebuild_feed()

    def finish_agent_output(self) -> None:
        event = self._stream_event
        if event is None:
            return
        event["live"] = False
        label = self._stream_status_label
        if label is not None:
            try:
                label.setText(tr("workflow.agent.output_finished"))
                repolish(label)
            except RuntimeError:
                self._stream_status_label = None

    # ── assistant progress: spinner + typewriter thinking ──────────────────
    def start_agent_progress(self, agent_name: str = "") -> None:
        event = {
            "type": "progress",
            "id": f"progress-{len(self._events) + 1}",
            "agent": str(agent_name or self._agent_name),
            "text": "",
            "live": True,
        }
        self.append_event(event)

    def set_agent_progress(self, text: str) -> None:
        payload = str(text or "")
        event = self._progress_event
        if event is None:
            event = next(
                (
                    item
                    for item in reversed(self._events)
                    if isinstance(item, dict) and item.get("type") == "progress"
                ),
                None,
            )
            if event is None:
                return
            self._progress_event = event
        if str(event.get("text") or "") == payload and self._progress_target_text == payload:
            return
        event["text"] = payload
        self._progress_target_text = payload
        if not payload.startswith(self._progress_shown_text):
            self._progress_shown_text = ""
        if payload and not self._progress_timer.isActive():
            self._progress_timer.start()

    def remove_agent_progress(self) -> None:
        self._progress_timer.stop()
        if self._progress_spinner is not None:
            try:
                self._progress_spinner.stop()
            except RuntimeError:
                pass
        self._progress_event = None
        self._progress_label = None
        self._progress_spinner = None
        self._progress_status_label = None
        self._progress_target_text = ""
        self._progress_shown_text = ""
        self._events = [
            item
            for item in self._events
            if str(item.get("type") or "") != "progress"
        ]
        self._rebuild_feed()

    def _progress_tick(self) -> None:
        label = self._progress_label
        if label is None:
            self._progress_timer.stop()
            return
        target = self._progress_target_text
        shown = self._progress_shown_text
        if not target.startswith(shown):
            shown = ""
            self._progress_shown_text = ""
        remaining = target[len(shown) :]
        if not remaining:
            self._progress_timer.stop()
            return
        step = min(len(remaining), max(2, len(remaining) // 10))
        shown = shown + remaining[:step]
        self._progress_shown_text = shown
        try:
            label.setText(shown)
            label.setVisible(bool(shown))
        except RuntimeError:
            self._progress_label = None
            self._progress_timer.stop()
            return
        if self._feed_stick_bottom:
            self._scroll_feed_to_bottom()
        if shown == target:
            self._progress_timer.stop()

    def resume_live_output(self) -> None:
        """Re-adopt a live stream event after loading stored messages."""
        event = next(
            (
                item
                for item in reversed(self._events)
                if isinstance(item, dict)
                and item.get("type") == "stream"
                and item.get("live")
            ),
            None,
        )
        self._stream_event = event
        if event is not None:
            self._feed_stick_bottom = True
            self._rebuild_feed()

    def set_draft(self, text: str) -> None:
        self.input_field.setText(str(text or ""))

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._sync_composer()

    # ── header / composer ─────────────────────────────────────────────────
    def _render_header(self) -> None:
        self.title_label.setText(tr(self._title_key))
        context_parts = [self._agent_name]
        if self._context_id:
            context_parts.append(self._context_id)
        self.context_label.setText(" · ".join(part for part in context_parts if part))
        status_key = f"workflow.agent.status_{self._status}"
        text = getattr(self, "_status_text_override", "") or tr(status_key)
        self.status_chip.setText(text)
        self.status_chip.setProperty(
            "statusTagTone", _STATUS_TONES.get(self._status, "neutral")
        )
        repolish(self.status_chip)

    def _on_input_text_changed(self) -> None:
        self._sync_composer()

    def _on_input_focus_changed(self, focused: bool) -> None:
        if getattr(self, "composer_frame", None) is None:
            return
        self.composer_frame.setProperty("focused", "true" if focused else "false")
        repolish(self.composer_frame)

    def _render_auxiliary_tag(self) -> None:
        action = self._auxiliary_action
        descriptor = self._resolve_auxiliary_descriptor(action)
        if not action or descriptor is None:
            self.auxiliary_tag.hide()
            return
        title = str(descriptor.get("title") or action)
        description = str(descriptor.get("description") or "")
        self.auxiliary_tag_icon.setText(self._auxiliary_icon_name(descriptor.get("icon")))
        self.auxiliary_tag_label.setText(title)
        self.auxiliary_tag.setToolTip(description)
        self.auxiliary_tag.setAccessibleName(title)
        self.auxiliary_tag.show()

    def set_send_blocked(self, blocked: bool) -> None:
        """Block sending while the conversation has no working project."""
        self._send_blocked = bool(blocked)
        self._sync_composer()

    def _sync_composer(self) -> None:
        has_content = bool(self.input_field.text().strip()) or bool(
            self._auxiliary_action
        )
        if self._send_blocked:
            has_content = False
        self.input_field.setEnabled(not self._busy)
        # Keep + available while running so the permission mode can
        # still change the active turn's scope.
        self.add_button.setEnabled(
            not self._send_blocked and bool(self._auxiliary_by_id)
        )
        if self._send_blocked and self._action_bar_open:
            self._close_action_bar(immediate=True)
        self.auxiliary_tag_remove.setEnabled(not self._busy)
        if self._busy:
            # Running: the send action becomes a stop action in place.
            self.send_button.setText("stop")
            self.send_button.setProperty("action", "stop")
            self.send_button.setEnabled(True)
            tooltip = tr("workflow.agent.stop")
        else:
            self.send_button.setText("send")
            self.send_button.setProperty("action", "send")
            self.send_button.setEnabled(has_content)
            tooltip = tr("workflow.agent.send")
        repolish(self.send_button)
        self.send_button.setToolTip(tooltip)
        self.send_button.setAccessibleName(tooltip)

    def _on_send_button_clicked(self) -> None:
        if self._busy:
            self.stop_requested.emit()
            return
        self._try_send()

    def _choose_auxiliary_action(self, action: str) -> None:
        self.auxiliary_action_requested.emit(action)

    def _emit_quick_index(self, index: int) -> None:
        if 0 <= index < len(self._quick_prompt_keys):
            self.quick_prompt_requested.emit(tr(self._quick_prompt_keys[index]))

    def _emit_quick(self, key: str) -> None:
        self.quick_prompt_requested.emit(tr(key))

    def _try_send(self) -> None:
        typed = self.input_field.text().strip()
        action = self._auxiliary_action
        if self._busy or self._send_blocked:
            return
        descriptor = self._resolve_auxiliary_descriptor(action) if action else None
        if descriptor is not None:
            prompt = str(descriptor.get("prompt") or "")
            if prompt:
                if "{input}" in prompt:
                    agent_message = prompt.replace("{input}", typed).strip()
                else:
                    agent_message = f"{prompt}\n{typed}" if typed else prompt
            else:
                agent_message = typed
            if not agent_message and not typed:
                return
            action_id = str(descriptor.get("id") or action)
            title = str(descriptor.get("title") or action_id)
            icon = str(descriptor.get("icon") or "")
            self._auxiliary_action = ""
            self._render_auxiliary_tag()
            self._refresh_action_bar()
            self.input_field.clear()
            self.action_send_requested.emit(
                action_id, title, icon, typed, agent_message
            )
            return
        if not typed:
            return
        self.input_field.clear()
        self.send_requested.emit(typed)

    # ── feed rendering ────────────────────────────────────────────────────
    def _on_feed_scroll_value(self, value: int) -> None:
        if self._suppress_feed_scroll:
            return
        bar = self.scroll.verticalScrollBar()
        if bar is None:
            return
        # Treat the bottom (within a small threshold) as "follow streaming".
        # Scrolling up releases the pin so streaming output does not yank the
        # viewport back down while the user is reading earlier messages.
        self._feed_stick_bottom = value >= bar.maximum() - 16

    def _on_feed_scroll_range(self, _minimum: int, _maximum: int) -> None:
        if self._feed_stick_bottom:
            QTimer.singleShot(0, self._scroll_feed_to_bottom)

    def _scroll_feed_to_bottom(self) -> None:
        if not self._feed_stick_bottom:
            return
        try:
            bar = self.scroll.verticalScrollBar()
        except RuntimeError:
            return  # 控件已销毁，忽略延迟回调
        if bar is None:
            return
        self._suppress_feed_scroll = True
        try:
            bar.setValue(bar.maximum())
        finally:
            self._suppress_feed_scroll = False

    def _restore_feed_scroll(self, value: int) -> None:
        if self._feed_stick_bottom:
            return
        bar = self.scroll.verticalScrollBar()
        if bar is None:
            return
        self._suppress_feed_scroll = True
        try:
            bar.setValue(max(0, min(int(value), bar.maximum())))
        finally:
            self._suppress_feed_scroll = False

    def _rebuild_feed(self) -> None:
        bar = self.scroll.verticalScrollBar()
        sticky = self._feed_stick_bottom
        previous_value = bar.value() if bar is not None else 0
        self._suppress_feed_scroll = True
        self._progress_timer.stop()
        if self._progress_spinner is not None:
            try:
                self._progress_spinner.stop()
            except RuntimeError:
                pass
        self._progress_label = None
        self._progress_spinner = None
        self._progress_status_label = None
        self._progress_event = None
        self._progress_target_text = ""
        self._progress_shown_text = ""
        self._draft_cards.clear()
        try:
            _clear_layout(self.feed_layout)
            self._stream_label = None
            self._stream_status_label = None
            self._stream_toggle_button = None
            if not self._events:
                self.empty_label = make_label(
                    "",
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=self.feed,
                    wrap=True,
                    align=Qt.AlignmentFlag.AlignCenter,
                )
                self.empty_label.setText(tr(self._empty_key))
                self.feed_layout.addSpacing(metrics.px(28))
                self.feed_layout.addWidget(self.empty_label)
                self.feed_layout.addStretch(1)
            else:
                for event in self._events:
                    widget = self._build_event_widget(event)
                    if widget is not None:
                        self.feed_layout.addWidget(widget)
                self.feed_layout.addStretch(1)
        finally:
            self._suppress_feed_scroll = False
        self._sync_permission_prompt()
        self._feed_stick_bottom = sticky
        if sticky:
            QTimer.singleShot(0, self._scroll_feed_to_bottom)
        else:
            QTimer.singleShot(0, lambda v=previous_value: self._restore_feed_scroll(v))

    def _build_event_widget(self, event: dict[str, Any]) -> QWidget | None:
        kind = str(event.get("type") or "activity")
        if kind == "user":
            return self._build_user_bubble(event)
        if kind == "agent":
            return self._build_agent_card(event)
        if kind == "question":
            return self._build_question_card(event)
        if kind == "tool_calls":
            return self._build_tool_calls_card(event)
        if kind == "gate":
            return self._build_gate_card(event)
        if kind == "stream":
            return self._build_stream_card(event)
        if kind == "progress":
            return self._build_progress_card(event)
        if kind == "skill_draft":
            return self._build_skill_draft_card(event)
        if kind == "thinking":
            return self._build_thinking_row(str(event.get("text") or ""))
        if kind == "error":
            return self._build_error_card(str(event.get("text") or ""))
        return self._build_activity_row(event)

    def _build_user_bubble(self, event: dict[str, Any] | str) -> QWidget:
        payload = event if isinstance(event, dict) else {"text": str(event or "")}
        text = str(payload.get("text") or "")
        action_id = str(payload.get("action_id") or "")
        action_label = str(payload.get("action_label") or "")
        action_icon = str(payload.get("action_icon") or "")
        descriptor = (
            self._resolve_auxiliary_descriptor(action_id) if action_id else None
        )
        if descriptor is not None:
            action_label = action_label or str(descriptor.get("title") or action_id)
            action_icon = action_icon or str(descriptor.get("icon") or "")
        row = QWidget(self.feed)
        layout = QHBoxLayout(row)
        metrics.margins(layout, 64, 0, 0, 0)
        layout.setSpacing(0)
        layout.addStretch(1)
        bubble = QFrame(row)
        bubble.setObjectName("agentUserBubble")
        metrics.max_width(bubble, 620)
        bubble_layout = QVBoxLayout(bubble)
        metrics.margins(bubble_layout, 10, 7, 10, 7)
        metrics.spacing(bubble_layout, 4)
        if action_label:
            tag = QFrame(bubble)
            tag.setObjectName("agentUserTag")
            tag.setSizePolicy(
                QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed
            )
            tag_layout = QHBoxLayout(tag)
            metrics.margins(tag_layout, 6, 2, 6, 2)
            metrics.spacing(tag_layout, 4)
            icon_name = self._auxiliary_icon_name(action_icon)
            tag_icon = QLabel(icon_name, tag)
            tag_icon.setObjectName("agentUserTagIcon")
            tag_icon.setFont(icon_font(13))
            tag_layout.addWidget(tag_icon, 0, Qt.AlignmentFlag.AlignVCenter)
            tag_text = make_label(
                action_label, "body_small", parent=tag
            )
            tag_text.setObjectName("agentUserTagText")
            tag_layout.addWidget(tag_text, 0, Qt.AlignmentFlag.AlignVCenter)
            if action_id:
                tag.setToolTip(action_id)
            bubble_layout.addWidget(tag, 0, Qt.AlignmentFlag.AlignLeft)
        if text:
            label = make_label(text, "body_medium", parent=bubble, wrap=True)
            bubble_layout.addWidget(label)
        layout.addWidget(bubble, 0)
        return row

    def _build_agent_card(self, event: dict[str, Any]) -> QWidget:
        card = QFrame(self.feed)
        card.setObjectName("agentMessageCard")
        outer = QHBoxLayout(card)
        metrics.margins(outer, 0, 2, 0, 2)
        metrics.spacing(outer, 8)
        avatar = QLabel("smart_toy", card)
        avatar.setObjectName("agentMessageAvatar")
        avatar.setFont(icon_font(16))
        metrics.fixed_size(avatar, 22, 22)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(column, 4)
        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(meta, 6)
        name = make_label(
            str(event.get("agent") or self._agent_name), "label_medium", parent=card
        )
        meta.addWidget(name)
        time_label = make_label(
            str(event.get("time") or ""),
            "body_small",
            color=M3["on_surface_variant"],
            parent=card,
        )
        meta.addWidget(time_label)
        meta.addStretch(1)
        column.addLayout(meta)
        body = MarkdownMessageView(card)
        body.set_markdown_html(
            render_chat_markdown(
                str(event.get("text") or ""),
                palette=M3,
                theme=current_theme(),
                families=list(current_families()),
                scale=current_scale(),
            )
        )
        body.anchorClicked.connect(lambda url: self.link_activated.emit(url.toString()))
        column.addWidget(body)
        actions = event.get("actions")
        if isinstance(actions, list) and actions:
            column.addLayout(self._build_actions_row(card, actions))
        outer.addLayout(column, 1)
        return card

    def _build_question_card(self, event: dict[str, Any]) -> QWidget:
        if (
            str(event.get("operation") or "") == "agent.permission"
            or str(event.get("kind") or "") == "permission"
        ):
            return self._build_permission_card(event)
        resolved = bool(event.get("resolved"))
        cancelled = bool(event.get("cancelled"))
        card = QFrame(self.feed)
        card.setObjectName("agentQuestionCard")
        card.setProperty("resolved", "true" if resolved else "false")
        layout = QVBoxLayout(card)
        metrics.margins(layout, 12, 10, 12, 10)
        metrics.spacing(layout, 6)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 6)
        icon = QLabel(
            "cancel" if cancelled else ("check_circle" if resolved else "help"), card
        )
        icon.setFont(icon_font(18))
        if cancelled:
            set_label_color(icon, M3["on_surface_variant"])
        elif resolved:
            set_label_color(icon, M3["success"])
        else:
            set_label_color(icon, M3["warning"])
        header.addWidget(icon)
        title = make_label(
            str(event.get("title") or tr("workflow.agent.question_title")),
            "label_large",
            parent=card,
        )
        header.addWidget(title)
        header.addStretch(1)
        layout.addLayout(header)
        if resolved:
            selected = event.get("selected")
            labels = (
                [str(item) for item in selected if str(item).strip()]
                if isinstance(selected, list)
                else []
            )
            if cancelled:
                layout.addWidget(
                    make_label(
                        tr("workflow.agent.question_cancelled"),
                        "body_small",
                        color=M3["on_surface_variant"],
                        parent=card,
                        wrap=True,
                    )
                )
            for label in labels:
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                metrics.spacing(row, 6)
                check = QLabel("check", card)
                check.setFont(icon_font(16))
                set_label_color(check, M3["success"])
                row.addWidget(check, 0, Qt.AlignmentFlag.AlignVCenter)
                row.addWidget(
                    make_label(label, "body_medium", parent=card, wrap=True), 1
                )
                layout.addLayout(row)
            return card
        if event.get("text"):
            layout.addWidget(
                make_label(str(event.get("text")), "body_small", parent=card, wrap=True)
            )
        question_id = str(event.get("id") or event.get("question_id") or "")
        options = event.get("options")
        if isinstance(options, list):
            for option in options:
                if not isinstance(option, dict):
                    continue
                label = str(option.get("label") or option.get("id") or "")
                option_id = str(option.get("id") or label)
                button = make_button(
                    label,
                    "outlined",
                    None,
                    parent=card,
                    object_name=f"agentQuestionOption_{option_id}",
                )
                button.setProperty("compact", "true")
                button.clicked.connect(
                    lambda _checked=False, q=question_id, o=option_id: self.option_selected.emit(
                        q, o
                    )
                )
                layout.addWidget(button)
        return card

    def _build_permission_card(self, event: dict[str, Any]) -> QWidget:
        resolved = bool(event.get("resolved"))
        cancelled = bool(event.get("cancelled"))
        expanded = bool(event.get("expanded"))
        selected = event.get("selected")
        labels = (
            [str(item) for item in selected if str(item).strip()]
            if isinstance(selected, list)
            else []
        )
        title = str(event.get("title") or tr("workflow.agent.permission_title"))
        if cancelled:
            summary_text = f"{title} · {tr('workflow.agent.question_cancelled')}"
        elif resolved:
            summary_text = (
                f"{title} · {', '.join(labels)}" if labels else title
            )
        else:
            summary_text = f"{title} · {tr('workflow.agent.permission_waiting')}"
        card = QFrame(self.feed)
        card.setObjectName("agentPermissionCard")
        card.setProperty("resolved", "true" if resolved else "false")
        card.setProperty("expanded", "true" if expanded else "false")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(layout, 2)
        toggle = QPushButton(card)
        toggle.setObjectName("agentPermissionToggle")
        toggle.setProperty("variant", "ghost")
        toggle.setProperty("compact", "true")
        toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        metrics.fixed_height(toggle, 28)
        header = QHBoxLayout(toggle)
        metrics.margins(header, 4, 0, 4, 0)
        metrics.spacing(header, 6)
        icon = QLabel(
            "cancel" if cancelled else ("check_circle" if resolved else "help"),
            toggle,
        )
        icon.setFont(icon_font(16))
        if cancelled:
            set_label_color(icon, M3["on_surface_variant"])
        elif resolved:
            set_label_color(icon, M3["success"])
        else:
            set_label_color(icon, M3["warning"])
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(icon)
        summary = make_label(
            summary_text,
            "body_small",
            color=M3["on_surface_variant"],
            parent=toggle,
        )
        summary.setWordWrap(False)
        summary.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        summary.setToolTip(summary_text)
        summary.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(summary, 1)
        chevron = QLabel("expand_less" if expanded else "expand_more", toggle)
        chevron.setFont(icon_font(18))
        set_label_color(chevron, M3["on_surface_variant"])
        chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(chevron)
        layout.addWidget(toggle)
        detail_host = QWidget(card)
        detail_host.setObjectName("agentPermissionDetails")
        details = QVBoxLayout(detail_host)
        metrics.margins(details, 26, 0, 4, 4)
        metrics.spacing(details, 2)
        if event.get("text"):
            details.addWidget(
                make_label(
                    str(event.get("text")),
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=detail_host,
                    wrap=True,
                )
            )
        if resolved:
            if cancelled:
                details.addWidget(
                    make_label(
                        tr("workflow.agent.question_cancelled"),
                        "body_small",
                        color=M3["on_surface_variant"],
                        parent=detail_host,
                        wrap=True,
                    )
                )
            for label in labels:
                row = QHBoxLayout()
                row.setContentsMargins(0, 0, 0, 0)
                metrics.spacing(row, 6)
                check = QLabel("check", detail_host)
                check.setFont(icon_font(16))
                set_label_color(check, M3["success"])
                row.addWidget(check, 0, Qt.AlignmentFlag.AlignVCenter)
                row.addWidget(
                    make_label(label, "body_medium", parent=detail_host, wrap=True),
                    1,
                )
                details.addLayout(row)
        else:
            details.addWidget(
                make_label(
                    tr("workflow.agent.permission_choose_hint"),
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=detail_host,
                    wrap=True,
                )
            )
        detail_host.setVisible(expanded)
        layout.addWidget(detail_host)

        def apply_state(value: bool) -> None:
            event["expanded"] = bool(value)
            detail_host.setVisible(bool(value))
            chevron.setText("expand_less" if value else "expand_more")
            card.setProperty("expanded", "true" if value else "false")
            repolish(card)
            tooltip = tr(
                "workflow.agent.permission_collapse"
                if value
                else "workflow.agent.permission_expand"
            )
            toggle.setToolTip(tooltip)
            toggle.setAccessibleName(tooltip)

        def toggle_clicked(_checked: bool = False) -> None:
            apply_state(not bool(event.get("expanded")))

        apply_state(expanded)
        toggle.clicked.connect(toggle_clicked)
        return card

    def _build_tool_calls_card(self, event: dict[str, Any]) -> QWidget:
        raw_tools = event.get("tools") if isinstance(event.get("tools"), list) else []
        labels = visible_tool_labels(
            [
                item.get("label") or item.get("name")
                if isinstance(item, dict)
                else item
                for item in raw_tools
            ]
        )
        if not labels:
            return self._build_activity_row(
                {"icon": "build", "text": tr("workflow.agent.tool_calls_summary", count=0)}
            )
        if len(labels) < 2:
            return self._build_activity_row(
                {
                    "icon": "build",
                    "text": tr(
                        "workflow.agent.tool_call",
                        tool=labels[0] if labels else "tool",
                    ),
                }
            )
        expanded = bool(event.get("expanded"))
        card = QFrame(self.feed)
        card.setObjectName("agentToolGroupCard")
        card.setProperty("expanded", "true" if expanded else "false")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(layout, 2)
        toggle = QPushButton(card)
        toggle.setObjectName("agentToolGroupToggle")
        toggle.setProperty("variant", "ghost")
        toggle.setProperty("compact", "true")
        toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        metrics.fixed_height(toggle, 28)
        header = QHBoxLayout(toggle)
        metrics.margins(header, 4, 0, 4, 0)
        metrics.spacing(header, 6)
        icon = QLabel("build", toggle)
        icon.setFont(icon_font(16))
        set_label_color(icon, M3["on_surface_variant"])
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(icon)
        summary = make_label(
            tr("workflow.agent.tool_calls_summary", count=len(labels)),
            "body_small",
            color=M3["on_surface_variant"],
            parent=toggle,
        )
        summary.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(summary)
        header.addStretch(1)
        chevron = QLabel("expand_less" if expanded else "expand_more", toggle)
        chevron.setFont(icon_font(18))
        set_label_color(chevron, M3["on_surface_variant"])
        chevron.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        header.addWidget(chevron)
        layout.addWidget(toggle)
        detail_host = QWidget(card)
        detail_host.setObjectName("agentToolGroupDetails")
        details = QVBoxLayout(detail_host)
        metrics.margins(details, 26, 0, 4, 4)
        metrics.spacing(details, 2)
        for label in labels:
            item = QWidget(detail_host)
            item.setObjectName("agentToolCallRow")
            item_layout = QHBoxLayout(item)
            item_layout.setContentsMargins(0, 0, 0, 0)
            metrics.spacing(item_layout, 6)
            dot = QLabel("build", item)
            dot.setFont(icon_font(14))
            set_label_color(dot, M3["on_surface_variant"])
            item_layout.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
            item_layout.addWidget(
                make_label(
                    tr("workflow.agent.tool_call", tool=label),
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=item,
                    wrap=True,
                ),
                1,
            )
            details.addWidget(item)
        detail_host.setVisible(expanded)
        layout.addWidget(detail_host)

        def apply_state(value: bool) -> None:
            event["expanded"] = bool(value)
            detail_host.setVisible(bool(value))
            chevron.setText("expand_less" if value else "expand_more")
            card.setProperty("expanded", "true" if value else "false")
            repolish(card)
            tooltip = tr(
                "workflow.agent.tool_calls_collapse"
                if value
                else "workflow.agent.tool_calls_expand"
            )
            toggle.setToolTip(tooltip)
            toggle.setAccessibleName(tooltip)

        def toggle_clicked(_checked: bool = False) -> None:
            apply_state(not bool(event.get("expanded")))

        apply_state(expanded)
        toggle.clicked.connect(toggle_clicked)
        return card

    def _build_gate_card(self, event: dict[str, Any]) -> QWidget:
        ok = bool(event.get("ok"))
        card = QFrame(self.feed)
        card.setObjectName("agentGateCard")
        card.setProperty("tone", "success" if ok else "error")
        layout = QVBoxLayout(card)
        metrics.margins(layout, 10, 6, 10, 6)
        metrics.spacing(layout, 3)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 6)
        icon = QLabel("check_circle" if ok else "error", card)
        icon.setFont(icon_font(18))
        set_label_color(icon, M3["success"] if ok else M3["error"])
        header.addWidget(icon)
        header.addWidget(
            make_label(
                str(event.get("title") or tr("workflow.agent.gate_title")),
                "label_medium",
                parent=card,
            )
        )
        header.addStretch(1)
        layout.addLayout(header)
        if event.get("text"):
            layout.addWidget(
                make_label(str(event.get("text")), "body_small", parent=card, wrap=True)
            )
        actions = event.get("actions")
        if isinstance(actions, list) and actions:
            layout.addLayout(self._build_actions_row(card, actions))
        return card

    def _build_progress_card(self, event: dict[str, Any]) -> QWidget:
        card = QFrame(self.feed)
        card.setObjectName("agentProgressCard")
        outer = QHBoxLayout(card)
        metrics.margins(outer, 0, 2, 0, 2)
        metrics.spacing(outer, 8)
        avatar = QLabel("smart_toy", card)
        avatar.setObjectName("agentMessageAvatar")
        avatar.setFont(icon_font(16))
        metrics.fixed_size(avatar, 22, 22)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(column, 4)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 6)
        header.addWidget(
            make_label(
                str(event.get("agent") or self._agent_name),
                "label_medium",
                parent=card,
            )
        )
        live = bool(event.get("live", True))
        spinner = RingSpinner(14, 2.0, card)
        spinner.setVisible(live)
        if live:
            spinner.start()
        header.addWidget(spinner, 0, Qt.AlignmentFlag.AlignVCenter)
        status_label = make_label(
            tr("workflow.agent.processing") if live else tr("workflow.agent.output_finished"),
            "body_small",
            color=M3["on_surface_variant"],
            parent=card,
        )
        status_label.setObjectName("agentProgressStatus")
        header.addWidget(status_label, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addStretch(1)
        column.addLayout(header)
        content = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=card,
            wrap=True,
        )
        content.setObjectName("agentProgressText")
        content.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content.setVisible(False)
        column.addWidget(content, 1)
        outer.addLayout(column, 1)
        self._progress_event = event
        self._progress_label = content
        self._progress_spinner = spinner
        self._progress_status_label = status_label
        self._progress_target_text = str(event.get("text") or "")
        self._progress_shown_text = ""
        if self._progress_target_text and live:
            self._progress_timer.start()
        return card

    def _build_stream_card(self, event: dict[str, Any]) -> QWidget:
        card = QFrame(self.feed)
        card.setObjectName("agentMessageCard")
        outer = QHBoxLayout(card)
        metrics.margins(outer, 0, 2, 0, 2)
        metrics.spacing(outer, 8)
        avatar = QLabel("smart_toy", card)
        avatar.setObjectName("agentMessageAvatar")
        avatar.setFont(icon_font(16))
        metrics.fixed_size(avatar, 22, 22)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(column, 4)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 6)
        header.addWidget(
            make_label(
                str(event.get("agent") or self._agent_name), "label_medium", parent=card
            )
        )
        live = bool(event.get("live"))
        status = make_label(
            tr("workflow.agent.live_output") if live else tr("workflow.agent.output_finished"),
            "label_small",
            parent=card,
        )
        status.setObjectName("statusTag")
        status.setProperty("statusTagTone", "info" if live else "neutral")
        repolish(status)
        header.addWidget(status)
        header.addStretch(1)
        collapsed = bool(event.get("collapsed", True))
        toggle = QPushButton("expand_more" if collapsed else "expand_less", card)
        toggle.setObjectName("agentStreamToggle")
        toggle.setProperty("variant", "icon")
        toggle.setFont(icon_font(18))
        metrics.fixed_size(toggle, 24, 24)
        toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        toggle_tip = tr(
            "workflow.agent.expand_output"
            if collapsed
            else "workflow.agent.collapse_output"
        )
        toggle.setToolTip(toggle_tip)
        toggle.setAccessibleName(toggle_tip)
        toggle.clicked.connect(
            lambda _checked=False, e=event: self._toggle_stream_event(e)
        )
        header.addWidget(toggle)
        column.addLayout(header)

        content = make_label(
            "",
            "body_small",
            parent=card,
            wrap=True,
        )
        content.setObjectName("agentStreamText")
        content.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        content._agent_stream_event = event  # type: ignore[attr-defined]
        content.installEventFilter(self)
        self._apply_stream_text(content, event)
        column.addWidget(content, 1)
        outer.addLayout(column, 1)
        if event is self._stream_event:
            self._stream_label = content
            self._stream_status_label = status
            self._stream_toggle_button = toggle
            QTimer.singleShot(0, self._scroll_feed_to_bottom)
        return card

    def _build_activity_row(self, event: dict[str, Any]) -> QWidget:
        row = QFrame(self.feed)
        row.setObjectName("agentActivityRow")
        layout = QHBoxLayout(row)
        metrics.margins(layout, 4, 2, 4, 2)
        metrics.spacing(layout, 6)
        icon = QLabel(str(event.get("icon") or "edit_note"), row)
        icon.setFont(icon_font(16))
        set_label_color(icon, M3["on_surface_variant"])
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        text_column = QVBoxLayout()
        text_column.setContentsMargins(0, 0, 0, 0)
        text_column.setSpacing(0)
        text_column.addWidget(
            make_label(
                str(event.get("text") or ""),
                "body_small",
                color=M3["on_surface_variant"],
                parent=row,
                wrap=True,
            )
        )
        if event.get("detail"):
            detail = make_label(
                str(event.get("detail")),
                "body_small",
                color=M3["on_surface_variant"],
                parent=row,
                wrap=True,
            )
            text_column.addWidget(detail)
        layout.addLayout(text_column, 1)
        action_id = event.get("action_id")
        if action_id:
            button = _compact_button(
                str(event.get("action_label") or tr("workflow.agent.view")),
                "ghost",
                None,
                row,
                object_name=f"agentActivityAction_{action_id}",
            )
            button.clicked.connect(
                lambda _checked=False, a=str(action_id), e=event: self.action_requested.emit(
                    a, dict(e)
                )
            )
            layout.addWidget(button, 0, Qt.AlignmentFlag.AlignVCenter)
        return row

    def _build_thinking_row(self, text: str) -> QWidget:
        row = QWidget(self.feed)
        layout = QHBoxLayout(row)
        metrics.margins(layout, 4, 4, 4, 4)
        metrics.spacing(layout, 8)
        spinner = RingSpinner(14, 2.0, row)
        spinner.start()
        layout.addWidget(spinner)
        layout.addWidget(
            make_label(
                text or tr("workflow.agent.thinking"),
                "body_small",
                color=M3["on_surface_variant"],
                parent=row,
            ),
            1,
        )
        return row

    def _build_skill_draft_card(self, event: dict[str, Any]) -> QWidget:
        card = SkillDraftCard(self.feed, event)
        draft_id = str(event.get("draft_id") or "")
        if draft_id:
            self._draft_cards[draft_id] = card
        card.install_requested.connect(
            lambda draft, request: self.skill_draft_install_requested.emit(draft, request)
        )
        card.edit_requested.connect(
            lambda draft, request: self.skill_draft_edit_requested.emit(draft, request)
        )
        card.cancel_requested.connect(
            lambda draft, request: self.skill_draft_cancel_requested.emit(draft, request)
        )
        return card

    def update_skill_draft_state(self, draft_id: str, changes: dict[str, Any]) -> None:
        key = str(draft_id or "")
        if not key or not isinstance(changes, dict):
            return
        for event in self._events:
            if (
                str(event.get("type") or "") == "skill_draft"
                and str(event.get("draft_id") or "") == key
            ):
                event.update(changes)
        card = self._draft_cards.get(key)
        if card is not None:
            try:
                card.update_state(changes)
            except RuntimeError:
                self._draft_cards.pop(key, None)

    def _build_error_card(self, text: str) -> QWidget:
        card = QFrame(self.feed)
        card.setObjectName("agentErrorCard")
        layout = QHBoxLayout(card)
        metrics.margins(layout, 10, 8, 10, 8)
        metrics.spacing(layout, 6)
        icon = QLabel("error", card)
        icon.setFont(icon_font(18))
        set_label_color(icon, M3["error"])
        layout.addWidget(icon)
        layout.addWidget(
            make_label(
                text or tr("workflow.agent.error"), "body_small", parent=card, wrap=True
            ),
            1,
        )
        return card

    def _build_actions_row(self, parent: QWidget, actions: list[Any]) -> QHBoxLayout:
        row = QHBoxLayout()
        metrics.margins(row, 0, 2, 0, 0)
        metrics.spacing(row, 6)
        for action in actions:
            if not isinstance(action, dict):
                continue
            action_id = str(action.get("id") or "")
            label = str(action.get("label") or action_id)
            button = _compact_button(
                label, "outlined", None, parent, object_name=f"agentAction_{action_id}"
            )
            button.clicked.connect(
                lambda _checked=False, a=action_id: self.action_requested.emit(a, {})
            )
            row.addWidget(button)
        row.addStretch(1)
        return row

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self._render_header()
        for index, button in enumerate(self.quick_buttons):
            key = (
                self._quick_prompt_keys[index]
                if index < len(self._quick_prompt_keys)
                else ""
            )
            button.setText(tr(key) if key else "")
        self.input_field.setPlaceholderText(tr(self._placeholder_key))
        self.input_field.setAccessibleName(tr(self._input_label_key))
        self.auxiliary_tag_remove.setToolTip(tr("common.close"))
        self.auxiliary_tag_remove.setAccessibleName(tr("common.close"))
        self._render_auxiliary_tag()
        self._refresh_action_bar()
        self._set_add_button_expanded(self._action_bar_open)
        self.footer_label.setText(tr(self._footer_key))
        self._sync_composer()
        self._rebuild_feed()
