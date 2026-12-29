"""Contextual agent chat dock for a workspace conversation.

The dock renders structured agent feedback events (messages, questions,
activity entries and gate results) and a composer that
emits intent signals. Raw PTY output stays in the existing terminal panel toggled
from the dock header; this widget never spawns processes or calls services.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QEvent, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFontMetrics
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QGraphicsDropShadowEffect,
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
from ...theme import M3, icon_font, make_font
from ...ui.spinner import RingSpinner
from ...ui.style import (
    make_button,
    make_label,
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
_AUXILIARY_ITEMS = (
    (
        "requirement_create",
        "workspace.chat.aux_requirement_create",
        "workspace.chat.aux_requirement_create_desc",
        "add_task",
    ),
    (
        "requirement_explore",
        "workspace.chat.aux_requirement_explore",
        "workspace.chat.aux_requirement_explore_desc",
        "explore",
    ),
    (
        "code_analysis",
        "workspace.chat.aux_code_analysis",
        "workspace.chat.aux_code_analysis_desc",
        "code",
    ),
)
_AUXILIARY_BY_ACTION = {item[0]: item for item in _AUXILIARY_ITEMS}
_AUXILIARY_PROMPT_KEYS = {
    "requirement_create": "workspace.chat.prompt_requirement_create",
    "requirement_explore": "workspace.chat.prompt_requirement_explore",
    "code_analysis": "workspace.chat.prompt_code_analysis",
}


class _ChatInputEdit(QPlainTextEdit):
    """Four-line scrollable chat input; Enter sends, Shift+Enter adds a newline."""

    returnPressed = Signal()
    activated = Signal()
    dismissed = Signal()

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

    def mousePressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().mousePressEvent(event)  # type: ignore[arg-type]
        self.activated.emit()

    def keyPressEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        key = getattr(event, "key", lambda: None)()
        modifiers = getattr(event, "modifiers", lambda: Qt.KeyboardModifier.NoModifier)()
        if key == Qt.Key.Key_Escape:
            self.dismissed.emit()
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not (
            modifiers & Qt.KeyboardModifier.ShiftModifier
        ):
            event.accept()  # type: ignore[attr-defined]
            self.returnPressed.emit()
            return
        super().keyPressEvent(event)  # type: ignore[arg-type]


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
    quick_prompt_requested = Signal(str)
    auxiliary_action_requested = Signal(str)
    stop_requested = Signal()
    terminal_toggle_requested = Signal()
    action_requested = Signal(str, object)
    option_selected = Signal(str, str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.setMinimumWidth(340)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._agent_name = "Claude Code"
        self._context_id = ""
        self._status = "idle"
        self._events: list[dict[str, Any]] = []
        self._busy = False
        self._stream_event: dict[str, Any] | None = None
        self._stream_label: QLabel | None = None
        self._stream_status_label: QLabel | None = None
        self._stream_toggle_button: QPushButton | None = None
        self._feed_stick_bottom = True
        self._suppress_feed_scroll = False
        self._title_key = "workflow.agent.title"
        self._empty_key = "workflow.agent.empty"
        self._placeholder_key = "workflow.agent.placeholder"
        self._input_label_key = "workflow.agent.input_label"
        self._footer_key = "workflow.agent.footer"
        self._quick_prompt_keys: tuple[str, ...] = _QUICK_PROMPTS
        self._auxiliary_action = ""
        self._aux_popup: QFrame | None = None
        self._aux_filter_installed = False
        self._build_ui()
        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── layout ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(10)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        self.agent_icon = QLabel("smart_toy", self)
        self.agent_icon.setObjectName("agentDockIcon")
        self.agent_icon.setFont(icon_font(18))
        self.agent_icon.setFixedSize(30, 30)
        self.agent_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        header.addWidget(self.agent_icon)
        titles = QVBoxLayout()
        titles.setContentsMargins(0, 0, 0, 0)
        titles.setSpacing(0)
        self.title_label = make_label("", "title_small", parent=self)
        self.context_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        titles.addWidget(self.title_label)
        titles.addWidget(self.context_label)
        header.addLayout(titles, 1)
        self.status_chip = make_label("", "label_medium", parent=self)
        self.status_chip.setObjectName("statusTag")
        header.addWidget(self.status_chip, 0, Qt.AlignmentFlag.AlignVCenter)
        self.terminal_button = QPushButton("terminal", self)
        self.terminal_button.setProperty("variant", "icon")
        self.terminal_button.setFont(icon_font(18))
        self.terminal_button.setFixedSize(30, 30)
        self.terminal_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.terminal_button.clicked.connect(self.terminal_toggle_requested.emit)
        header.addWidget(self.terminal_button)
        self.stop_button = QPushButton("stop_circle", self)
        self.stop_button.setProperty("variant", "icon")
        self.stop_button.setFont(icon_font(18))
        self.stop_button.setFixedSize(30, 30)
        self.stop_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.stop_button.clicked.connect(self.stop_requested.emit)
        header.addWidget(self.stop_button)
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
        self.feed_layout.setContentsMargins(0, 2, 2, 2)
        self.feed_layout.setSpacing(8)
        self.feed_layout.addStretch(1)
        self.scroll.setWidget(self.feed)
        scrollbar = self.scroll.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.valueChanged.connect(self._on_feed_scroll_value)
            scrollbar.rangeChanged.connect(self._on_feed_scroll_range)
        layout.addWidget(self.scroll, 1)

        self.quick_row = QHBoxLayout()
        self.quick_row.setContentsMargins(0, 0, 0, 0)
        self.quick_row.setSpacing(6)
        self.quick_buttons: list[QPushButton] = []
        for index, key in enumerate(_QUICK_PROMPTS):
            button = _compact_button("", "outlined", None, self)
            button.setProperty("quickPromptKey", key)
            button.clicked.connect(
                lambda _checked=False, i=index: self._emit_quick_index(i)
            )
            self.quick_row.addWidget(button)
            self.quick_buttons.append(button)
        self.quick_row.addStretch(1)
        layout.addLayout(self.quick_row)

        composer = QHBoxLayout()
        composer.setContentsMargins(0, 0, 0, 0)
        composer.setSpacing(6)
        composer_field = QVBoxLayout()
        composer_field.setContentsMargins(0, 0, 0, 0)
        composer_field.setSpacing(6)
        self.auxiliary_tag = QFrame(self)
        self.auxiliary_tag.setObjectName("agentAuxTag")
        self.auxiliary_tag.setSizePolicy(
            QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed
        )
        tag_layout = QHBoxLayout(self.auxiliary_tag)
        tag_layout.setContentsMargins(8, 2, 4, 2)
        tag_layout.setSpacing(4)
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
        self.auxiliary_tag_remove.setFixedSize(18, 18)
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
        self.input_field = _ChatInputEdit(self)
        self.input_field.setObjectName("agentInputField")
        input_font = make_font("body_medium")
        self.input_field.setFont(input_font)
        line_height = QFontMetrics(input_font).lineSpacing()
        self.input_field.setFixedHeight(max(96, line_height * 4 + 22))
        self.input_field.returnPressed.connect(self._try_send)
        self.input_field.activated.connect(self._show_auxiliary_popup)
        self.input_field.dismissed.connect(self._hide_auxiliary_popup)
        self.input_field.textChanged.connect(self._on_input_text_changed)
        composer_field.addWidget(self.input_field)
        composer.addLayout(composer_field, 1)
        self.send_button = QPushButton("send", self)
        self.send_button.setObjectName("agentSendButton")
        self.send_button.setProperty("variant", "primary")
        self.send_button.setFont(icon_font(18))
        self.send_button.setFixedSize(38, 36)
        self.send_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.send_button.clicked.connect(self._try_send)
        composer.addWidget(self.send_button, 0, Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(composer)
        self.footer_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        layout.addWidget(self.footer_label)
        self._build_auxiliary_popup()

    def _build_auxiliary_popup(self) -> None:
        popup = QFrame(self)
        popup.setObjectName("agentAuxPopup")
        popup.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        popup.hide()
        shadow = QGraphicsDropShadowEffect(popup)
        shadow.setBlurRadius(30)
        shadow.setOffset(0, 8)
        shadow.setColor(QColor(0, 0, 0, 60))
        popup.setGraphicsEffect(shadow)
        outer = QVBoxLayout(popup)
        outer.setContentsMargins(12, 10, 12, 12)
        outer.setSpacing(8)
        self.auxiliary_title_label = make_label(
            "", "label_medium", color=M3["on_surface_variant"], parent=popup
        )
        self.auxiliary_title_label.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        outer.addWidget(self.auxiliary_title_label)
        cards = QHBoxLayout()
        cards.setContentsMargins(0, 0, 0, 0)
        cards.setSpacing(8)
        self.auxiliary_action_buttons: dict[str, QPushButton] = {}
        self._auxiliary_action_labels: dict[str, tuple[QLabel, QLabel]] = {}
        for action, key, desc_key, icon_name in _AUXILIARY_ITEMS:
            button = QPushButton(popup)
            button.setObjectName("agentAuxActionCard")
            button.setCursor(Qt.CursorShape.PointingHandCursor)
            button.setSizePolicy(
                QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
            )
            button.setMinimumHeight(76)
            inner = QVBoxLayout(button)
            inner.setContentsMargins(10, 9, 10, 9)
            inner.setSpacing(4)
            head = QHBoxLayout()
            head.setContentsMargins(0, 0, 0, 0)
            head.setSpacing(6)
            icon = QLabel(icon_name, button)
            icon.setFont(icon_font(18))
            set_label_color(icon, M3["primary"])
            icon.setFixedSize(22, 22)
            icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
            title_label = make_label("", "label_medium", parent=button)
            head.addWidget(icon)
            head.addWidget(title_label, 1)
            inner.addLayout(head)
            desc_label = make_label(
                "",
                "body_small",
                color=M3["on_surface_variant"],
                parent=button,
                wrap=True,
            )
            desc_label.setAlignment(
                Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop
            )
            inner.addWidget(desc_label, 1)
            for child in (icon, title_label, desc_label):
                child.setAttribute(
                    Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
                )
            button.clicked.connect(
                lambda _checked=False, a=action: self._choose_auxiliary_action(a)
            )
            cards.addWidget(button, 1)
            self.auxiliary_action_buttons[action] = button
            self._auxiliary_action_labels[action] = (title_label, desc_label)
        outer.addLayout(cards)
        self._aux_popup = popup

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
    def auxiliary_popup(self) -> QFrame | None:
        return self._aux_popup

    @property
    def auxiliary_action(self) -> str:
        return self._auxiliary_action

    def set_auxiliary_action(self, action: str) -> None:
        value = str(action or "")
        self._auxiliary_action = value if value in _AUXILIARY_BY_ACTION else ""
        self._render_auxiliary_tag()
        self._sync_composer()

    def clear_auxiliary_action(self) -> None:
        if not self._auxiliary_action:
            return
        self._auxiliary_action = ""
        self._render_auxiliary_tag()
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
        self.retranslate()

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
        self._events.append(dict(event))
        self._rebuild_feed()

    def clear_events(self) -> None:
        self._events = []
        self._stream_event = None
        self._feed_stick_bottom = True
        self._rebuild_feed()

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
        if label is not None and label.width() > 40:
            metrics = QFontMetrics(label.font())
            # Account for the QLabel stylesheet padding/border so the elided
            # line is never clipped by the card edge.
            available = max(24, label.width() - 20)
            return metrics.elidedText(preview, Qt.TextElideMode.ElideRight, available)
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

    def resizeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)  # type: ignore[arg-type]
        popup = self._aux_popup
        if popup is not None and popup.isVisible():
            self._position_auxiliary_popup()

    def eventFilter(self, watched: object, event: object) -> bool:  # noqa: N802
        event_type = getattr(event, "type", lambda: None)()
        popup = self._aux_popup
        if (
            event_type == QEvent.Type.MouseButtonPress
            and popup is not None
            and popup.isVisible()
        ):
            position = self._event_global_position(event)
            if position is not None:
                in_popup = popup.rect().contains(popup.mapFromGlobal(position))
                in_input = self.input_field.rect().contains(
                    self.input_field.mapFromGlobal(position)
                )
                if not in_popup and not in_input:
                    self._hide_auxiliary_popup()
        if event_type == QEvent.Type.Resize and watched is not None:
            stream_event = getattr(watched, "_agent_stream_event", None)
            if isinstance(stream_event, dict):
                self._apply_stream_text(watched, stream_event)  # type: ignore[arg-type]
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    @staticmethod
    def _event_global_position(event: object) -> QPoint | None:
        getter = getattr(event, "globalPosition", None)
        if callable(getter):
            try:
                return getter().toPoint()
            except Exception:  # noqa: BLE001 - best effort across Qt bindings
                pass
        legacy = getattr(event, "globalPos", None)
        if callable(legacy):
            try:
                return legacy()
            except Exception:  # noqa: BLE001
                pass
        return None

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

    def set_draft(self, text: str) -> None:
        self.input_field.setText(str(text or ""))

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if self._busy:
            self._hide_auxiliary_popup()
        self._sync_composer()
        self.stop_button.setEnabled(self._busy)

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
        self.terminal_button.setToolTip(tr("workflow.agent.toggle_terminal"))
        self.terminal_button.setAccessibleName(tr("workflow.agent.toggle_terminal"))
        self.stop_button.setToolTip(tr("workflow.agent.stop"))
        self.stop_button.setAccessibleName(tr("workflow.agent.stop"))
        self.stop_button.setEnabled(self._busy)
        if self._status == "running":
            self.stop_button.setVisible(True)
        else:
            self.stop_button.setVisible(self._busy)

    def _on_input_text_changed(self) -> None:
        self._sync_composer()
        self._hide_auxiliary_popup()

    def _render_auxiliary_tag(self) -> None:
        action = self._auxiliary_action
        if not action or action not in _AUXILIARY_BY_ACTION:
            self.auxiliary_tag.hide()
            return
        _action, title_key, desc_key, icon_name = _AUXILIARY_BY_ACTION[action]
        self.auxiliary_tag_icon.setText(icon_name)
        self.auxiliary_tag_label.setText(tr(title_key))
        self.auxiliary_tag.setToolTip(tr(desc_key))
        self.auxiliary_tag.setAccessibleName(tr(title_key))
        self.auxiliary_tag.show()

    def _sync_composer(self) -> None:
        has_content = bool(self.input_field.text().strip()) or bool(
            self._auxiliary_action
        )
        self.send_button.setEnabled(has_content and not self._busy)
        self.input_field.setEnabled(not self._busy)
        self.auxiliary_tag_remove.setEnabled(not self._busy)
        self.send_button.setToolTip(tr("workflow.agent.send"))
        self.send_button.setAccessibleName(tr("workflow.agent.send"))

    def _show_auxiliary_popup(self) -> None:
        popup = self._aux_popup
        if popup is None or self._busy or not self.input_field.isEnabled():
            return
        self._position_auxiliary_popup()
        popup.show()
        popup.raise_()
        app = QApplication.instance()
        if app is not None and not self._aux_filter_installed:
            app.installEventFilter(self)
            self._aux_filter_installed = True

    def _hide_auxiliary_popup(self) -> None:
        if self._aux_filter_installed:
            app = QApplication.instance()
            if app is not None:
                app.removeEventFilter(self)
            self._aux_filter_installed = False
        popup = self._aux_popup
        if popup is not None and popup.isVisible():
            popup.hide()

    def _position_auxiliary_popup(self) -> None:
        popup = self._aux_popup
        if popup is None:
            return
        width = min(
            max(320, self.input_field.width()),
            max(280, self.width() - 16),
        )
        popup.setFixedWidth(width)
        layout = popup.layout()
        if layout is not None:
            layout.activate()
        height = max(
            1,
            layout.sizeHint().height() if layout is not None else popup.sizeHint().height(),
        )
        x = self.input_field.x()
        if x + width > self.width() - 8:
            x = max(8, self.width() - width - 8)
        y = self.input_field.y() - height - 10
        if y < 8:
            y = min(
                self.height() - height - 8,
                self.input_field.y() + self.input_field.height() + 10,
            )
        popup.setGeometry(x, max(8, y), width, height)

    def _choose_auxiliary_action(self, action: str) -> None:
        self._hide_auxiliary_popup()
        self.auxiliary_action_requested.emit(action)

    def _emit_quick_index(self, index: int) -> None:
        if 0 <= index < len(self._quick_prompt_keys):
            self.quick_prompt_requested.emit(tr(self._quick_prompt_keys[index]))

    def _emit_quick(self, key: str) -> None:
        self.quick_prompt_requested.emit(tr(key))

    def _try_send(self) -> None:
        typed = self.input_field.text().strip()
        action = self._auxiliary_action
        if self._busy:
            return
        message = typed
        prompt_key = _AUXILIARY_PROMPT_KEYS.get(action)
        if prompt_key:
            prompt = tr(prompt_key)
            message = f"{prompt}\n{typed}" if typed else prompt
        if not message:
            return
        self._auxiliary_action = ""
        self._render_auxiliary_tag()
        self.input_field.clear()
        self.send_requested.emit(message)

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
        bar = self.scroll.verticalScrollBar()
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
                self.feed_layout.addSpacing(40)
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
        self._feed_stick_bottom = sticky
        if sticky:
            QTimer.singleShot(0, self._scroll_feed_to_bottom)
        else:
            QTimer.singleShot(0, lambda v=previous_value: self._restore_feed_scroll(v))

    def _build_event_widget(self, event: dict[str, Any]) -> QWidget | None:
        kind = str(event.get("type") or "activity")
        if kind == "user":
            return self._build_user_bubble(str(event.get("text") or ""))
        if kind == "agent":
            return self._build_agent_card(event)
        if kind == "question":
            return self._build_question_card(event)
        if kind == "gate":
            return self._build_gate_card(event)
        if kind == "stream":
            return self._build_stream_card(event)
        if kind == "thinking":
            return self._build_thinking_row(str(event.get("text") or ""))
        if kind == "error":
            return self._build_error_card(str(event.get("text") or ""))
        return self._build_activity_row(event)

    def _build_user_bubble(self, text: str) -> QWidget:
        row = QWidget(self.feed)
        layout = QHBoxLayout(row)
        layout.setContentsMargins(44, 0, 0, 0)
        bubble = QFrame(row)
        bubble.setObjectName("agentUserBubble")
        bubble_layout = QVBoxLayout(bubble)
        bubble_layout.setContentsMargins(12, 8, 12, 8)
        label = make_label(text, "body_medium", parent=bubble, wrap=True)
        bubble_layout.addWidget(label)
        layout.addWidget(bubble, 1)
        return row

    def _build_agent_card(self, event: dict[str, Any]) -> QWidget:
        card = QFrame(self.feed)
        card.setObjectName("agentMessageCard")
        outer = QHBoxLayout(card)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(8)
        avatar = QLabel("smart_toy", card)
        avatar.setObjectName("agentMessageAvatar")
        avatar.setFont(icon_font(16))
        avatar.setFixedSize(26, 26)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        meta = QHBoxLayout()
        meta.setContentsMargins(0, 0, 0, 0)
        meta.setSpacing(6)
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
        body = make_label(
            str(event.get("text") or ""), "body_small", parent=card, wrap=True
        )
        body.setObjectName("agentReplyText")
        body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        column.addWidget(body)
        actions = event.get("actions")
        if isinstance(actions, list) and actions:
            column.addLayout(self._build_actions_row(card, actions))
        outer.addLayout(column, 1)
        return card

    def _build_question_card(self, event: dict[str, Any]) -> QWidget:
        card = QFrame(self.feed)
        card.setObjectName("agentQuestionCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
        icon = QLabel("help", card)
        icon.setFont(icon_font(18))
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

    def _build_gate_card(self, event: dict[str, Any]) -> QWidget:
        ok = bool(event.get("ok"))
        card = QFrame(self.feed)
        card.setObjectName("agentGateCard")
        card.setProperty("tone", "success" if ok else "error")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(4)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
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

    def _build_stream_card(self, event: dict[str, Any]) -> QWidget:
        card = QFrame(self.feed)
        card.setObjectName("agentMessageCard")
        outer = QHBoxLayout(card)
        outer.setContentsMargins(10, 8, 10, 8)
        outer.setSpacing(8)
        avatar = QLabel("smart_toy", card)
        avatar.setObjectName("agentMessageAvatar")
        avatar.setFont(icon_font(16))
        avatar.setFixedSize(26, 26)
        avatar.setAlignment(Qt.AlignmentFlag.AlignCenter)
        outer.addWidget(avatar, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(6)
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
        toggle.setFixedSize(24, 24)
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
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(6)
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
        layout.setContentsMargins(4, 4, 4, 4)
        layout.setSpacing(8)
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

    def _build_error_card(self, text: str) -> QWidget:
        card = QFrame(self.feed)
        card.setObjectName("agentErrorCard")
        layout = QHBoxLayout(card)
        layout.setContentsMargins(10, 8, 10, 8)
        layout.setSpacing(6)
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
        row.setContentsMargins(0, 2, 0, 0)
        row.setSpacing(6)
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
        self.auxiliary_title_label.setText(tr("workspace.chat.auxiliary"))
        for action, key, desc_key, _icon in _AUXILIARY_ITEMS:
            button = self.auxiliary_action_buttons.get(action)
            if button is None:
                continue
            title_label, desc_label = self._auxiliary_action_labels[action]
            title_label.setText(tr(key))
            desc_label.setText(tr(desc_key))
            button.setAccessibleName(tr(key))
            button.setToolTip(tr(desc_key))
        self.footer_label.setText(tr(self._footer_key))
        self._sync_composer()
        self._rebuild_feed()
