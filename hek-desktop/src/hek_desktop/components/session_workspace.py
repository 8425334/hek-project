"""Right-hand session workspace: all Agent-run operations in one place.

The workbench chat feed only shows the user's messages and the Agent's final
answers.  This panel renders every operation emitted while the Agent runs:
live output/streams, tool calls, activities, pending questions/permissions,
resolved choices, gates and errors, plus read-only overview/workflow/gate
summaries.  It is presentation-only and emits intent signals.
"""

from __future__ import annotations

import re
from typing import Any

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..i18n import language_manager, tr
from ..markdown_render import render_chat_markdown
from ..services.tool_call_filter import visible_tool_labels
from ..theme import (
    M3,
    current_families,
    current_scale,
    current_theme,
    font_manager,
    icon_font,
    make_font,
)
from .markdown_message import MarkdownMessageView
from ..ui import metrics
from ..ui.style import (
    make_button,
    make_icon_button,
    make_label,
    repolish,
    set_label_color,
)

_TABS = ("process", "overview", "workflow", "gates")
_FILTERS = ("all", "tools", "questions", "gates", "status")
_OPERATION_TYPES = (
    "stream",
    "thinking",
    "tool_calls",
    "question",
    "gate",
    "activity",
    "error",
)
_NOISE_LINE_RE = re.compile(r"(?m)^\s*\[(?:status|tool)\][^\n]*\n?")


def _clean_stream_text(text: str) -> str:
    raw = str(text or "")
    if "[status]" not in raw and "[tool]" not in raw:
        return raw
    cleaned = _NOISE_LINE_RE.sub("", raw)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip("\n")


def _tool_labels(event: dict[str, Any]) -> list[str]:
    raw = event.get("tools") if isinstance(event.get("tools"), list) else []
    return visible_tool_labels(
        [
            item.get("label") or item.get("name") if isinstance(item, dict) else item
            for item in raw
        ]
    )


def _one_line(text: str, limit: int = 72) -> str:
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    if not lines:
        return ""
    value = " ".join(lines[-1].split())
    return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"


def _preview_line(text: str, limit: int = 72) -> str:
    """Plain one-line preview of Markdown text for collapsed stream cards."""
    lines = [line.strip() for line in str(text or "").splitlines() if line.strip()]
    for raw in reversed(lines):
        if raw.startswith("```") or raw.startswith("~~~"):
            continue
        value = raw
        value = re.sub(r"^#{1,6}\s*", "", value)
        value = re.sub(r"^>\s*", "", value)
        value = re.sub(r"^[-*+]\s+(?:\[[ xX]\]\s*)?", "", value)
        value = re.sub(r"^\d+[.)]\s+", "", value)
        value = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", value)
        value = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", value)
        value = re.sub(r"[`*_~]", "", value)
        value = " ".join(value.split())
        if value:
            return value if len(value) <= limit else value[: limit - 1].rstrip() + "…"
    return ""


def _clear_layout(layout: Any) -> None:
    while layout.count():
        item = layout.takeAt(0)
        widget = item.widget()
        if widget is not None:
            widget.hide()
            widget.setParent(None)
            widget.deleteLater()
            continue
        child = item.layout()
        if child is not None:
            _clear_layout(child)
            child.setParent(None)


class SessionWorkspacePanel(QFrame):
    """Collapsible session workspace panel for Agent operations."""

    option_selected = Signal(str, str)
    question_answered = Signal(str, object)
    refresh_requested = Signal()
    close_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("sessionWorkspacePanel")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self._events: list[dict[str, Any]] = []
        self._context: dict[str, Any] = {}
        self._insight: dict[str, Any] = {"requirements": [], "gates": [], "errors": []}
        self._tab = "process"
        self._process_filter = "all"
        self._pending_signature: tuple[Any, ...] | None = None
        self._process_signature: tuple[Any, ...] | None = None
        self._stream_label: QLabel | None = None
        self._stream_cards: list[dict[str, Any]] = []
        self._expanded_keys: set[str] = set()
        self._render_pending: list[dict[str, Any]] = []
        self._busy = False
        self._status = "idle"

        layout = QVBoxLayout(self)
        metrics.margins(layout, 10, 10, 10, 10)
        metrics.spacing(layout, 8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 6)
        self.icon_label = QLabel("dashboard", self)
        self.icon_label.setObjectName("sessionWorkspaceIcon")
        self.icon_label.setFont(icon_font(16))
        metrics.fixed_size(self.icon_label, 20, 20)
        self.icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        set_label_color(self.icon_label, M3["primary"])
        header.addWidget(self.icon_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title_label = make_label(
            "",
            "label_medium",
            parent=self,
            object_name="sessionWorkspaceTitle",
        )
        header.addWidget(self.title_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.refresh_button = make_icon_button(
            "refresh",
            "",
            self.refresh_requested.emit,
            parent=self,
            object_name="sessionWorkspaceRefreshButton",
            icon_size=16,
        )
        metrics.fixed_size(self.refresh_button, 26, 26)
        header.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.close_button = make_icon_button(
            "close",
            "",
            self.close_requested.emit,
            parent=self,
            object_name="sessionWorkspaceCloseButton",
            icon_size=16,
        )
        metrics.fixed_size(self.close_button, 26, 26)
        header.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)

        # Pinned pending actions (permissions, user choices) shown on every tab.
        self.pending_host = QFrame(self)
        self.pending_host.setObjectName("sessionWorkspacePending")
        self.pending_layout = QVBoxLayout(self.pending_host)
        self.pending_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(self.pending_layout, 6)
        self.pending_host.hide()
        layout.addWidget(self.pending_host, 0)

        tabs = QHBoxLayout()
        tabs.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(tabs, 4)
        self.tab_buttons: dict[str, Any] = {}
        for key in _TABS:
            button = make_button(
                "",
                "ghost",
                None,
                parent=self,
                object_name=f"sessionWorkspaceTab_{key}",
            )
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setProperty("sessionTab", "true")
            button.setFont(make_font("label_medium"))
            metrics.fixed_height(button, 28)
            button.clicked.connect(lambda _checked=False, k=key: self.set_tab(k))
            tabs.addWidget(button, 1)
            self.tab_buttons[key] = button
        layout.addLayout(tabs)

        self.scroll = QScrollArea(self)
        self.scroll.setObjectName("sessionWorkspaceScroll")
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setWidgetResizable(True)
        self.scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.scroll.viewport().installEventFilter(self)
        self.content = QWidget(self.scroll)
        self.content.setObjectName("sessionWorkspaceContent")
        self.content.setMinimumWidth(0)
        self.content.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred
        )
        self.content_layout = QVBoxLayout(self.content)
        metrics.margins(self.content_layout, 0, 0, 0, 4)
        metrics.spacing(self.content_layout, 8)
        self.scroll.setWidget(self.content)
        layout.addWidget(self.scroll, 1)

        language_manager.language_changed.connect(self.retranslate)
        font_manager.font_changed.connect(self.retranslate)
        font_manager.font_scale_changed.connect(self.retranslate)
        self.retranslate()

    # ── layout containment ────────────────────────────────────────────────
    def _sync_content_width(self) -> None:
        """Keep the scroll content exactly inside the panel viewport."""
        viewport = self.scroll.viewport()
        width = max(0, int(viewport.width()))
        if width <= 0:
            return
        if self.content.minimumWidth() != width or self.content.maximumWidth() != width:
            self.content.setFixedWidth(width)
        self.content_layout.invalidate()
        self.content_layout.activate()
        self.pending_layout.invalidate()
        self.pending_layout.activate()

    def resizeEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().resizeEvent(event)  # type: ignore[arg-type]
        self._sync_content_width()

    def showEvent(self, event: object) -> None:  # noqa: N802 - Qt API
        super().showEvent(event)  # type: ignore[arg-type]
        self._sync_content_width()

    def eventFilter(self, watched: object, event: object) -> bool:
        if watched is self.scroll.viewport():
            event_type = getattr(event, "type", lambda: None)()
            if event_type == QEvent.Type.Resize:
                self._sync_content_width()
        return super().eventFilter(watched, event)  # type: ignore[arg-type]

    @staticmethod
    def _wrap_label(
        text: str,
        role: str,
        *,
        parent: QWidget,
        color: str | None = None,
        object_name: str | None = None,
        selectable: bool = False,
        align: Qt.AlignmentFlag | None = None,
    ) -> QLabel:
        label = make_label(
            text,
            role,
            color=color,
            parent=parent,
            object_name=object_name,
            wrap=True,
            align=align,
        )
        label.setMinimumWidth(0)
        label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        if selectable:
            label.setTextInteractionFlags(
                Qt.TextInteractionFlag.TextSelectableByMouse
            )
        return label

    # ── public API ────────────────────────────────────────────────────────
    @property
    def current_tab(self) -> str:
        return self._tab

    @property
    def events(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._events]

    @property
    def pending_questions(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._render_pending]

    def set_tab(self, key: str) -> None:
        target = str(key or "")
        if target not in _TABS:
            return
        self._tab = target
        for name, button in self.tab_buttons.items():
            button.setChecked(name == target)
        self._process_signature = None
        self._rebuild_content()

    def set_events(
        self,
        events: list[dict[str, Any]],
        *,
        busy: bool = False,
        status: str = "idle",
    ) -> None:
        self._events = [
            dict(item)
            for item in (events or [])
            if isinstance(item, dict)
            and str(item.get("type") or "") in _OPERATION_TYPES
        ]
        self._busy = bool(busy)
        self._status = str(status or "idle")
        self._rebuild_pending()
        if self._tab == "process":
            self._rebuild_process()
        elif self._tab == "overview":
            self._process_signature = None
            self._rebuild_content()

    def set_context(self, context: dict[str, Any]) -> None:
        payload = dict(context or {})
        if payload == self._context:
            return
        self._context = payload
        if self._tab == "overview":
            self._process_signature = None
            self._rebuild_content()

    def set_insight(self, insight: dict[str, Any]) -> None:
        payload = dict(insight or {})
        if payload == self._insight:
            return
        self._insight = payload
        if self._tab in ("overview", "workflow", "gates"):
            self._process_signature = None
            self._rebuild_content()

    def reset_expansion(self) -> None:
        """Reset per-conversation expanded operation cards."""
        self._expanded_keys.clear()
        self._stream_cards = []
        self._process_signature = None

    def clear(self) -> None:
        self._events = []
        self._context = {}
        self._insight = {"requirements": [], "gates": [], "errors": []}
        self._pending_signature = None
        self._process_signature = None
        self._render_pending = []
        self._expanded_keys.clear()
        self._stream_cards = []
        _clear_layout(self.pending_layout)
        self.pending_host.hide()
        _clear_layout(self.content_layout)
        self._stream_label = None

    # ── pending actions ───────────────────────────────────────────────────
    def _pending_items(self) -> list[dict[str, Any]]:
        return [
            event
            for event in self._events
            if event.get("type") == "question"
            and not event.get("resolved")
            and not event.get("cancelled")
        ]

    def _pending_signature_for(self, items: list[dict[str, Any]]) -> tuple[Any, ...]:
        signature: list[Any] = []
        for event in items:
            options = event.get("options") if isinstance(event.get("options"), list) else []
            signature.append(
                (
                    str(event.get("id") or event.get("question_id") or ""),
                    str(event.get("title") or ""),
                    str(event.get("text") or ""),
                    str(event.get("kind") or ""),
                    int(event.get("min_selected", 0) or 0),
                    int(event.get("max_selected", 0) or 0),
                    event.get("allow_custom", True) is not False,
                    tuple(
                        (
                            str(option.get("id") or option.get("label") or ""),
                            str(option.get("label") or ""),
                            bool(option.get("default")),
                        )
                        for option in options
                        if isinstance(option, dict)
                    ),
                )
            )
        return tuple(signature)

    def _rebuild_pending(self) -> None:
        items = self._pending_items()
        signature = self._pending_signature_for(items)
        if signature == self._pending_signature:
            self._render_pending = items
            return
        self._pending_signature = signature
        self._render_pending = items
        _clear_layout(self.pending_layout)
        if not items:
            self.pending_host.hide()
            return
        self.pending_host.show()
        title = make_label(
            tr("session_workspace.pending_title"),
            "label_small",
            color=M3["warning"],
            parent=self.pending_host,
            object_name="sessionWorkspacePendingTitle",
        )
        self.pending_layout.addWidget(title)
        for event in items[:3]:
            self.pending_layout.addWidget(self._build_pending_card(event))
        self._relayout()

    def _build_pending_card(self, event: dict[str, Any]) -> QWidget:
        card = QFrame(self.pending_host)
        card.setObjectName("sessionWorkspacePendingCard")
        layout = QVBoxLayout(card)
        metrics.margins(layout, 10, 8, 10, 8)
        metrics.spacing(layout, 6)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 6)
        icon = QLabel("help", card)
        icon.setFont(icon_font(16))
        set_label_color(icon, M3["warning"])
        header.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        title = self._wrap_label(
            str(event.get("title") or tr("workflow.agent.question_title")),
            "label_medium",
            parent=card,
        )
        header.addWidget(title, 1)
        layout.addLayout(header)
        text = str(event.get("text") or "").strip()
        if text:
            body = self._wrap_label(
                text,
                "body_small",
                color=M3["workspace_muted"],
                parent=card,
            )
            layout.addWidget(body)
        question_id = str(event.get("id") or event.get("question_id") or "")
        kind = str(event.get("kind") or "")
        operation = str(event.get("operation") or "user.prompt")
        options_raw = event.get("options") if isinstance(event.get("options"), list) else []
        options: list[dict[str, Any]] = []
        for option in options_raw:
            if not isinstance(option, dict):
                continue
            label = str(option.get("label") or option.get("id") or "")
            option_id = str(option.get("id") or label)
            if not label or not option_id:
                continue
            options.append(
                {
                    "id": option_id,
                    "label": label,
                    "default": bool(option.get("default")),
                }
            )
        if operation != "agent.permission" and kind in ("single", "multi"):
            self._build_pending_choice(
                layout,
                card,
                question_id,
                kind,
                options,
                allow_custom=event.get("allow_custom", True) is not False,
                min_selected=int(event.get("min_selected", 0) or 0),
                max_selected=int(
                    event.get("max_selected", len(options)) or len(options)
                ),
            )
            return card
        buttons = 0
        for option in options:
            label = option["label"]
            option_id = option["id"]
            button = make_button(
                label,
                "outlined",
                None,
                parent=card,
                object_name="sessionWorkspaceOption",
            )
            button.setProperty("compact", "true")
            button.setFont(make_font("label_medium"))
            metrics.fixed_height(button, 28)
            button.setMinimumWidth(0)
            button.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
            )
            button.setToolTip(label)
            button.clicked.connect(
                lambda _checked=False, q=question_id, o=option_id: self.option_selected.emit(
                    q, o
                )
            )
            layout.addWidget(button)
            buttons += 1
        if not buttons:
            layout.addWidget(
                self._wrap_label(
                    tr("session_workspace.pending_no_options"),
                    "body_small",
                    color=M3["workspace_muted"],
                    parent=card,
                )
            )
        return card

    def _build_pending_choice(
        self,
        layout: QVBoxLayout,
        card: QFrame,
        question_id: str,
        kind: str,
        options: list[dict[str, Any]],
        *,
        allow_custom: bool,
        min_selected: int,
        max_selected: int,
    ) -> None:
        controls: list[tuple[str, QPushButton]] = []
        group: QButtonGroup | None = None
        if kind == "single":
            group = QButtonGroup(card)
            group.setExclusive(True)
        for option in options:
            label = option["label"]
            option_id = option["id"]
            button = make_button(
                label,
                "outlined",
                None,
                parent=card,
                object_name="sessionWorkspaceOption",
            )
            button.setProperty("compact", "true")
            button.setCheckable(True)
            button.setChecked(bool(option["default"]))
            button.setFont(make_font("label_medium"))
            metrics.fixed_height(button, 28)
            button.setMinimumWidth(0)
            button.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
            )
            button.setToolTip(label)
            if group is not None:
                group.addButton(button)
            layout.addWidget(button)
            controls.append((option_id, button))
        custom_input: QLineEdit | None = None
        if allow_custom:
            custom_input = QLineEdit(card)
            custom_input.setPlaceholderText(tr("session_workspace.pending_custom_placeholder"))
            custom_input.setMaxLength(4000)
            layout.addWidget(custom_input)
        helper = self._wrap_label(
            "",
            "body_small",
            color=M3["workspace_muted"],
            parent=card,
        )
        layout.addWidget(helper)
        submit = make_button(
            tr("session_workspace.pending_submit"),
            "primary",
            None,
            parent=card,
            object_name="sessionWorkspaceOptionSubmit",
        )
        submit.setProperty("compact", "true")
        submit.setFont(make_font("label_medium"))
        metrics.fixed_height(submit, 28)
        submit.setMinimumWidth(0)
        submit.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed
        )
        layout.addWidget(submit)

        def _state() -> tuple[list[str], str]:
            selected = [
                option_id
                for option_id, control in controls
                if control.isChecked()
            ]
            custom = custom_input.text().strip() if custom_input is not None else ""
            return selected, custom

        def _update_state(*_args: object) -> None:
            selected, custom = _state()
            count = len(selected)
            if kind == "single":
                ready = count <= 1 and (count == 1 or bool(custom))
                helper.setText(tr("session_workspace.pending_single_hint"))
            else:
                ready = count <= max_selected and (
                    bool(custom) or min_selected <= count <= max_selected
                )
                helper.setText(
                    tr(
                        "session_workspace.pending_multi_hint",
                        min=min_selected,
                        max=max_selected,
                        selected=count,
                    )
                )
            submit.setEnabled(ready)

        def _submit() -> None:
            selected, custom = _state()
            result: dict[str, Any] = {"kind": kind, "selected": selected}
            if custom:
                result["custom"] = custom
            self.question_answered.emit(question_id, result)

        for _option_id, control in controls:
            control.toggled.connect(_update_state)
        if custom_input is not None:
            custom_input.textChanged.connect(_update_state)
        submit.clicked.connect(_submit)
        _update_state()

    # ── process tab ───────────────────────────────────────────────────────
    def _filtered_events(self) -> list[dict[str, Any]]:
        key = self._process_filter
        if key == "all":
            events = list(self._events)
        elif key == "tools":
            events = [e for e in self._events if str(e.get("type") or "") == "tool_calls"]
        elif key == "questions":
            events = [e for e in self._events if str(e.get("type") or "") == "question"]
        elif key == "gates":
            events = [e for e in self._events if str(e.get("type") or "") == "gate"]
        else:
            events = [
                e
                for e in self._events
                if str(e.get("type") or "") in ("stream", "thinking", "activity", "error")
            ]
        result: list[dict[str, Any]] = []
        for event in events:
            kind = str(event.get("type") or "")
            if kind == "question" and not event.get("resolved") and not event.get("cancelled"):
                continue
            if kind == "tool_calls" and not _tool_labels(event):
                continue
            if kind == "thinking":
                raw = _clean_stream_text(str(event.get("text") or "")).strip()
                if not raw or raw in ("init", "thinking_tokens"):
                    continue
            if kind == "stream":
                text = _clean_stream_text(str(event.get("text") or ""))
                if not text and not event.get("live"):
                    continue
            result.append(event)
        return result

    def _process_signature_for(self, events: list[dict[str, Any]]) -> tuple[Any, ...]:
        signature: list[Any] = [self._process_filter]
        for event in events:
            kind = str(event.get("type") or "")
            if kind == "stream":
                signature.append(
                    (kind, str(event.get("agent") or ""), bool(event.get("live")))
                )
            elif kind == "tool_calls":
                signature.append(
                    (
                        kind,
                        str(event.get("id") or ""),
                        tuple(_tool_labels(event)),
                    )
                )
            elif kind == "question":
                signature.append(
                    (
                        kind,
                        str(event.get("id") or ""),
                        bool(event.get("resolved")),
                        bool(event.get("cancelled")),
                        str(event.get("title") or ""),
                        tuple(str(item) for item in event.get("selected") or []),
                    )
                )
            else:
                signature.append(
                    (
                        kind,
                        str(event.get("icon") or ""),
                        str(event.get("title") or ""),
                        str(event.get("text") or ""),
                        str(event.get("detail") or ""),
                        str(event.get("status") or ""),
                    )
                )
        return tuple(signature)

    def _event_position(self, event: dict[str, Any]) -> int:
        for index, item in enumerate(self._events):
            if item is event:
                return index
        return -1

    def _rebuild_process(self) -> None:
        events = self._filtered_events()
        signature = self._process_signature_for(events)
        if signature == self._process_signature:
            self._update_live_stream_text()
            return
        self._process_signature = signature
        _clear_layout(self.content_layout)
        self._stream_label = None
        self._stream_cards = []
        self.content_layout.addLayout(self._build_process_filters())
        if not events:
            self.content_layout.addWidget(
                self._empty_label(tr("session_workspace.empty_process"))
            )
            self.content_layout.addStretch(1)
            self._relayout()
            return
        for index, event in enumerate(events):
            position = self._event_position(event)
            if position < 0:
                position = index
            card_key = (
                f"ev:{position}:{event.get('type') or ''}:"
                f"{event.get('id') or event.get('question_id') or ''}"
            )
            self.content_layout.addWidget(
                self._build_operation_widget(event, card_key)
            )
        self.content_layout.addStretch(1)
        self._relayout()

    def _relayout(self) -> None:
        self._sync_content_width()
        self.content_layout.invalidate()
        self.content_layout.activate()
        self.pending_layout.invalidate()
        self.pending_layout.activate()

    def _apply_stream_ref(self, ref: dict[str, Any]) -> None:
        key = str(ref.get("key") or "")
        expanded = key in self._expanded_keys
        text = str(ref.get("text") or "")
        label = ref["label"]
        rich = ref.get("rich")
        if expanded and rich is not None:
            label.setWordWrap(False)
            label.setVisible(False)
            rich.setVisible(True)
            if ref.get("rendered_text") != text:
                rich.set_markdown_html(
                    render_chat_markdown(
                        text,
                        palette=M3,
                        theme=current_theme(),
                        families=list(current_families()),
                        scale=current_scale(),
                    )
                )
                ref["rendered_text"] = text
        else:
            if rich is not None:
                rich.setVisible(False)
            label.setVisible(True)
            label.setWordWrap(False)
            label.setText(_preview_line(text) or "…")
        toggle = ref["toggle"]
        toggle.setText("expand_less" if expanded else "expand_more")

    def _update_live_stream_text(self) -> None:
        stream = next(
            (
                event
                for event in reversed(self._events)
                if event.get("type") == "stream"
            ),
            None,
        )
        if stream is None or not self._stream_cards:
            return
        ref = self._stream_cards[-1]
        ref["text"] = _clean_stream_text(str(stream.get("text") or ""))
        self._apply_stream_ref(ref)
        self._stream_label = ref["label"]

    def _build_process_filters(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(row, 3)
        for key in _FILTERS:
            button = make_button(
                tr(f"session_workspace.filter_{key}"),
                "ghost",
                None,
                parent=self.content,
                object_name=f"sessionWorkspaceFilter_{key}",
            )
            button.setCheckable(True)
            button.setAutoExclusive(True)
            button.setChecked(key == self._process_filter)
            button.setProperty("sessionFilter", "true")
            button.setFont(make_font("label_small"))
            metrics.fixed_height(button, 24)
            button.clicked.connect(
                lambda _checked=False, f=key: self._set_process_filter(f)
            )
            row.addWidget(button)
        row.addStretch(1)
        return row

    def _set_process_filter(self, key: str) -> None:
        if key not in _FILTERS:
            return
        self._process_filter = key
        self._process_signature = None
        if self._tab == "process":
            self._rebuild_process()

    def _build_operation_widget(
        self, event: dict[str, Any], key: str = ""
    ) -> QWidget:
        kind = str(event.get("type") or "activity")
        if kind == "activity":
            return self._build_activity(event)
        if kind == "thinking":
            return self._build_activity(
                {
                    "icon": "lightbulb",
                    "text": str(event.get("text") or ""),
                },
                thinking=True,
            )
        if kind == "tool_calls":
            return self._build_tool_calls(event, key)
        if kind == "stream":
            return self._build_stream(event, key)
        if kind == "question":
            return self._build_question(event, key)
        if kind == "gate":
            return self._build_gate(event, key)
        return self._build_error(event)

    def _build_activity(
        self, event: dict[str, Any], *, thinking: bool = False
    ) -> QWidget:
        row = QFrame(self.content)
        row.setObjectName("sessionWorkspaceRow")
        layout = QHBoxLayout(row)
        metrics.margins(layout, 4, 4, 4, 4)
        metrics.spacing(layout, 6)
        icon = QLabel(str(event.get("icon") or "edit_note"), row)
        icon.setFont(icon_font(15))
        set_label_color(
            icon,
            M3["workspace_muted"] if thinking else M3["on_surface_variant"],
        )
        metrics.fixed_width(icon, 18)
        layout.addWidget(icon, 0, Qt.AlignmentFlag.AlignTop)
        column = QVBoxLayout()
        column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(column, 1)
        text = self._wrap_label(
            str(event.get("text") or ""),
            "body_small",
            color=M3["workspace_muted"] if thinking else M3["workspace_ink"],
            parent=row,
        )
        column.addWidget(text)
        detail = str(event.get("detail") or "").strip()
        if detail:
            column.addWidget(
                self._wrap_label(
                    detail,
                    "body_small",
                    color=M3["workspace_muted"],
                    parent=row,
                )
            )
        layout.addLayout(column, 1)
        return row

    # ── collapsible operation cards (default collapsed) ──────────────────
    def _collapsible_card(
        self,
        key: str,
        icon_name: str,
        title: str,
        detail: str = "",
        *,
        icon_color: str | None = None,
    ) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(self.content)
        card.setObjectName("sessionWorkspaceCard")
        card.setProperty("collapsible", "true")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        header = QPushButton(card)
        header.setObjectName("sessionWorkspaceCollapseHeader")
        header.setProperty("variant", "ghost")
        header.setProperty("compact", "true")
        header.setCursor(Qt.CursorShape.PointingHandCursor)
        metrics.fixed_height(header, 30)
        header.setMinimumWidth(0)
        header.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        row = QHBoxLayout(header)
        metrics.margins(row, 8, 0, 6, 0)
        metrics.spacing(row, 6)
        icon = QLabel(icon_name, header)
        icon.setFont(icon_font(15))
        set_label_color(icon, icon_color or M3["workspace_accent_ink"])
        metrics.fixed_width(icon, 18)
        icon.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        title_label = make_label(
            str(title or ""), "label_small", parent=header, wrap=False
        )
        title_label.setMinimumWidth(0)
        title_label.setSizePolicy(
            QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
        )
        title_label.setToolTip(str(title or ""))
        title_label.setAttribute(
            Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
        )
        row.addWidget(
            title_label,
            1 if not detail else 2,
            Qt.AlignmentFlag.AlignVCenter,
        )
        detail_label: QLabel | None = None
        if detail:
            detail_label = make_label(
                str(detail),
                "body_small",
                color=M3["workspace_muted"],
                parent=header,
                wrap=False,
            )
            detail_label.setMinimumWidth(0)
            detail_label.setSizePolicy(
                QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred
            )
            detail_label.setToolTip(str(detail))
            detail_label.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )
            row.addWidget(detail_label, 1, Qt.AlignmentFlag.AlignVCenter)
        arrow = QLabel("expand_more", header)
        arrow.setFont(icon_font(18))
        set_label_color(arrow, M3["workspace_muted"])
        arrow.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        row.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(header)
        body = QWidget(card)
        body.setObjectName("sessionWorkspaceCollapseBody")
        body_layout = QVBoxLayout(body)
        metrics.margins(body_layout, 10, 0, 10, 8)
        metrics.spacing(body_layout, 4)
        layout.addWidget(body)

        def apply_state() -> None:
            expanded = key in self._expanded_keys
            body.setVisible(expanded)
            arrow.setText("expand_less" if expanded else "expand_more")
            card.setProperty("expanded", "true" if expanded else "false")
            repolish(card)

        def toggle(_checked: bool = False) -> None:
            if key in self._expanded_keys:
                self._expanded_keys.discard(key)
            else:
                self._expanded_keys.add(key)
            apply_state()

        header.clicked.connect(toggle)
        apply_state()
        return card, body_layout

    def _build_tool_calls(self, event: dict[str, Any], key: str = "") -> QWidget:
        labels = _tool_labels(event)
        title = tr("workflow.agent.tool_calls_summary", count=len(labels))
        detail = " · ".join(labels[:2]) + ("…" if len(labels) > 2 else "")
        card, body_layout = self._collapsible_card(
            key,
            "build",
            title,
            detail,
            icon_color=M3["workspace_accent_ink"],
        )
        for label in labels or ["tool"]:
            row = self._wrap_label(
                f"• {label}",
                "body_small",
                parent=card,
                selectable=True,
            )
            body_layout.addWidget(row)
        return card

    def _build_stream(self, event: dict[str, Any], key: str = "") -> QWidget:
        card = QFrame(self.content)
        card.setObjectName("sessionWorkspaceCard")
        layout = QVBoxLayout(card)
        metrics.margins(layout, 10, 8, 10, 8)
        metrics.spacing(layout, 4)
        live = bool(event.get("live"))
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 6)
        header.addWidget(
            make_label(
                str(event.get("agent") or tr("workspace.chat.title")),
                "label_small",
                parent=card,
            ),
            0,
        )
        status = make_label(
            tr("workflow.agent.live_output")
            if live
            else tr("workflow.agent.output_finished"),
            "label_small",
            parent=card,
            object_name="statusTag",
        )
        status.setProperty("statusTagTone", "info" if live else "neutral")
        repolish(status)
        header.addWidget(status, 0)
        header.addStretch(1)
        toggle = QPushButton("expand_more", card)
        toggle.setObjectName("sessionWorkspaceCollapseToggle")
        toggle.setProperty("variant", "icon")
        toggle.setFont(icon_font(18))
        metrics.fixed_size(toggle, 22, 22)
        toggle.setCursor(Qt.CursorShape.PointingHandCursor)
        toggle.setCheckable(False)
        header.addWidget(toggle, 0, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(header)
        text = self._wrap_label(
            "",
            "body_small",
            parent=card,
            object_name="sessionWorkspaceStreamText",
            selectable=True,
        )
        layout.addWidget(text)
        rich = MarkdownMessageView(card)
        rich.setObjectName("sessionWorkspaceStreamRich")
        rich.setVisible(False)
        layout.addWidget(rich)
        ref: dict[str, Any] = {
            "key": key,
            "label": text,
            "rich": rich,
            "text": _clean_stream_text(str(event.get("text") or "")),
            "toggle": toggle,
            "rendered_text": "",
        }

        def apply_state() -> None:
            self._apply_stream_ref(ref)

        def toggle_expanded(_checked: bool = False) -> None:
            if key in self._expanded_keys:
                self._expanded_keys.discard(key)
            else:
                self._expanded_keys.add(key)
            apply_state()

        toggle.clicked.connect(toggle_expanded)
        self._stream_cards.append(ref)
        self._stream_label = text
        apply_state()
        return card

    def _build_question(self, event: dict[str, Any], key: str = "") -> QWidget:
        resolved = bool(event.get("resolved"))
        cancelled = bool(event.get("cancelled"))
        labels = [
            str(item) for item in (event.get("selected") or []) if str(item).strip()
        ]
        if cancelled:
            labels = [tr("workflow.agent.question_cancelled")]
        icon_name = "cancel" if cancelled else ("check_circle" if resolved else "help")
        color = (
            M3["workspace_muted"]
            if cancelled
            else (M3["success"] if resolved else M3["warning"])
        )
        title = str(event.get("title") or tr("workflow.agent.question_title"))
        detail = " · ".join(labels)
        card, body_layout = self._collapsible_card(
            key, icon_name, title, detail, icon_color=color
        )
        text = str(event.get("text") or "").strip()
        if text:
            body_layout.addWidget(
                self._wrap_label(
                    text,
                    "body_small",
                    color=M3["workspace_muted"],
                    parent=card,
                )
            )
        if labels:
            for label in labels:
                body_layout.addWidget(
                    self._wrap_label(
                        f"✓ {label}", "body_small", parent=card
                    )
                )
        elif not event.get("options"):
            body_layout.addWidget(
                self._wrap_label(
                    tr("session_workspace.pending_no_options"),
                    "body_small",
                    color=M3["workspace_muted"],
                    parent=card,
                )
            )
        return card

    def _build_gate(self, event: dict[str, Any], key: str = "") -> QWidget:
        title = str(event.get("title") or tr("session_workspace.tab_gates"))
        status = str(event.get("status") or "")
        card, body_layout = self._collapsible_card(
            key, "verified", title, status, icon_color=M3["workspace_accent_ink"]
        )
        for field in ("text", "detail"):
            value = str(event.get(field) or "").strip()
            if value:
                body_layout.addWidget(
                    self._wrap_label(
                        value,
                        "body_small",
                        color=M3["workspace_muted"],
                        parent=card,
                    )
                )
        return card

    def _build_error(self, event: dict[str, Any]) -> QWidget:
        card = QFrame(self.content)
        card.setObjectName("sessionWorkspaceCard")
        card.setProperty("tone", "error")
        layout = QVBoxLayout(card)
        metrics.margins(layout, 10, 8, 10, 8)
        metrics.spacing(layout, 4)
        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(header, 6)
        icon = QLabel("error", card)
        icon.setFont(icon_font(15))
        set_label_color(icon, M3["error"])
        header.addWidget(icon, 0, Qt.AlignmentFlag.AlignVCenter)
        header.addWidget(
            make_label(
                tr("workflow.agent.status_error"),
                "label_small",
                color=M3["error"],
                parent=card,
            ),
            1,
        )
        layout.addLayout(header)
        layout.addWidget(
            self._wrap_label(
                str(event.get("text") or tr("common.unknown_error")),
                "body_small",
                parent=card,
            )
        )
        return card

    def _empty_label(self, text: str) -> QLabel:
        label = self._wrap_label(
            text,
            "body_small",
            color=M3["workspace_muted"],
            parent=self.content,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        pad_h, pad_v = metrics.px(12), metrics.px(24)
        label.setContentsMargins(pad_h, pad_v, pad_h, pad_v)
        return label

    def _card(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame(self.content)
        card.setObjectName("sessionWorkspaceCard")
        layout = QVBoxLayout(card)
        metrics.margins(layout, 10, 8, 10, 8)
        metrics.spacing(layout, 4)
        return card, layout

    def _section_title(self, layout: QVBoxLayout, text: str) -> None:
        layout.addWidget(
            make_label(
                text,
                "label_small",
                color=M3["workspace_muted"],
                parent=self.content,
            )
        )

    def _kv_row(self, layout: QVBoxLayout, label_key: str, value: str) -> None:
        key_label = make_label(
            tr(label_key),
            "label_small",
            color=M3["workspace_muted"],
            parent=self.content,
        )
        layout.addWidget(key_label)
        value_label = self._wrap_label(
            str(value or "—"),
            "body_small",
            color=M3["workspace_ink"],
            parent=self.content,
            selectable=True,
        )
        layout.addWidget(value_label)

    def _rebuild_content(self) -> None:
        if self._tab == "process":
            self._rebuild_process()
            return
        _clear_layout(self.content_layout)
        self._stream_label = None
        if self._tab == "overview":
            self._build_overview()
        elif self._tab == "workflow":
            self._build_workflow()
        else:
            self._build_gates()
        self.content_layout.addStretch(1)
        self._relayout()

    def _build_overview(self) -> None:
        context = self._context
        requirements = [
            item
            for item in (self._insight.get("requirements") or [])
            if isinstance(item, dict)
        ]
        gates = [item for item in (self._insight.get("gates") or []) if isinstance(item, dict)]
        card, layout = self._card()
        self._kv_row(layout, "session_workspace.overview_workspace", str(context.get("workspace_name") or "—"))
        self._kv_row(layout, "session_workspace.overview_project", str(context.get("project_name") or "—"))
        self._kv_row(layout, "session_workspace.overview_path", str(context.get("project_path") or "—"))
        self._kv_row(layout, "session_workspace.overview_agent", str(context.get("agent_name") or "—"))
        permission = str(context.get("permission_mode") or "approve-all")
        self._kv_row(
            layout,
            "session_workspace.overview_permission",
            tr(f"workflow.agent.permission_mode_{permission.replace('-', '_')}"),
        )
        status = str(context.get("status") or "idle")
        self._kv_row(
            layout,
            "session_workspace.overview_status",
            tr(f"workflow.agent.status_{status}")
            if status in ("idle", "running", "waiting", "done", "error")
            else status,
        )
        pending = len(self._pending_items())
        self._kv_row(layout, "session_workspace.overview_pending", str(pending))
        self._kv_row(
            layout,
            "session_workspace.overview_conversation",
            str(context.get("conversation_title") or tr("workspace.chat.untitled")),
        )
        self.content_layout.addWidget(card)

        summary, summary_layout = self._card()
        self._section_title(summary_layout, tr("session_workspace.overview_summary"))
        if requirements:
            primary = requirements[0]
            profile = str(primary.get("profile") or "legacy")
            phase = str(primary.get("next_phase") or "")
            self._kv_row(summary_layout, "session_workspace.overview_workflow", f"{profile} · {phase or '—'}")
        else:
            self._kv_row(summary_layout, "session_workspace.overview_workflow", "—")
        if gates:
            latest = gates[0]
            stage = str(latest.get("stage") or "—")
            gate_status = str(latest.get("status") or "—")
            self._kv_row(
                summary_layout,
                "session_workspace.overview_gates",
                f"{stage} · {gate_status}",
            )
        else:
            self._kv_row(summary_layout, "session_workspace.overview_gates", "—")
        self._kv_row(
            summary_layout,
            "session_workspace.overview_requirements",
            str(len(requirements)),
        )
        self.content_layout.addWidget(summary)

    def _build_workflow(self) -> None:
        requirements = [
            item
            for item in (self._insight.get("requirements") or [])
            if isinstance(item, dict)
        ]
        if not requirements:
            self.content_layout.addWidget(
                self._empty_label(tr("session_workspace.empty_workflow"))
            )
            return
        for item in requirements:
            card, layout = self._card()
            header = QHBoxLayout()
            header.setContentsMargins(0, 0, 0, 0)
            metrics.spacing(header, 6)
            header.addWidget(
                self._wrap_label(
                    str(item.get("requirement_id") or "—"),
                    "label_medium",
                    parent=card,
                ),
                1,
            )
            profile = str(item.get("profile") or "legacy")
            tag = make_label(
                profile,
                "label_small",
                color=M3["workspace_accent_ink"],
                parent=card,
                object_name="sessionWorkspaceTag",
            )
            header.addWidget(tag, 0, Qt.AlignmentFlag.AlignTop)
            layout.addLayout(header)
            tasks = item.get("tasks") if isinstance(item.get("tasks"), dict) else {}
            completed = int(tasks.get("completed", 0) or 0)
            total = int(tasks.get("total", 0) or 0)
            phase = str(item.get("next_phase") or "")
            meta_parts = [
                tr("session_workspace.tasks_progress", completed=completed, total=total),
                tr("session_workspace.next_phase", phase=phase or tr("session_workspace.done")),
            ]
            layout.addWidget(
                self._wrap_label(
                    " · ".join(meta_parts),
                    "body_small",
                    color=M3["workspace_muted"],
                    parent=card,
                )
            )
            phases = [p for p in item.get("phases") or [] if isinstance(p, dict)]
            if phases:
                phase_text = "  ".join(
                    f"{'✓' if p.get('ok') else '○'} {p.get('phase') or ''}"
                    for p in phases
                )
                layout.addWidget(
                    self._wrap_label(
                        phase_text,
                        "body_small",
                        color=M3["workspace_muted"],
                        parent=card,
                    )
                )
            action = str(item.get("next_action") or "").strip()
            if action:
                layout.addWidget(
                    self._wrap_label(
                        action,
                        "body_small",
                        parent=card,
                    )
                )
            if not bool(item.get("governance_ok", True)):
                layout.addWidget(
                    self._wrap_label(
                        tr("session_workspace.governance_warning"),
                        "body_small",
                        color=M3["warning"],
                        parent=card,
                    )
                )
            self.content_layout.addWidget(card)

    def _build_gates(self) -> None:
        gates = [item for item in (self._insight.get("gates") or []) if isinstance(item, dict)]
        if not gates:
            self.content_layout.addWidget(
                self._empty_label(tr("session_workspace.empty_gates"))
            )
            return
        for item in gates:
            card, layout = self._card()
            header = QHBoxLayout()
            header.setContentsMargins(0, 0, 0, 0)
            metrics.spacing(header, 6)
            stage = str(item.get("stage") or "—")
            tier = str(item.get("tier") or "")
            header.addWidget(
                self._wrap_label(
                    f"{stage} · {tier}" if tier else stage,
                    "label_medium",
                    parent=card,
                ),
                1,
            )
            status = str(item.get("status") or "—")
            status_label = make_label(
                status,
                "label_small",
                parent=card,
                object_name="statusTag",
            )
            tone = (
                "success"
                if status in ("passed", "passed_with_warnings")
                else ("danger" if status in ("blocked", "error", "failed") else "warning")
            )
            status_label.setProperty("statusTagTone", tone)
            repolish(status_label)
            header.addWidget(status_label, 0)
            layout.addLayout(header)
            summary = item.get("summary") if isinstance(item.get("summary"), dict) else {}
            parts: list[str] = []
            for key in ("hard_failures", "soft_failures", "skipped"):
                if key in summary:
                    parts.append(f"{key}={summary.get(key)}")
            if item.get("change_id"):
                parts.append(str(item.get("change_id")))
            if item.get("completed_at"):
                parts.append(str(item.get("completed_at")))
            if parts:
                layout.addWidget(
                    self._wrap_label(
                        " · ".join(parts),
                        "body_small",
                        color=M3["workspace_muted"],
                        parent=card,
                    )
                )
            if item.get("path"):
                path_label = self._wrap_label(
                    str(item.get("path")),
                    "body_small",
                    color=M3["workspace_muted"],
                    parent=card,
                    selectable=True,
                )
                layout.addWidget(path_label)
            self.content_layout.addWidget(card)

    # ── translation ───────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.title_label.setText(tr("session_workspace.title"))
        self.refresh_button.setToolTip(tr("session_workspace.refresh"))
        self.refresh_button.setAccessibleName(tr("session_workspace.refresh"))
        self.close_button.setToolTip(tr("session_workspace.close"))
        self.close_button.setAccessibleName(tr("session_workspace.close"))
        for key, button in self.tab_buttons.items():
            button.setText(tr(f"session_workspace.tab_{key}"))
            button.setToolTip(tr(f"session_workspace.tab_{key}"))
            button.setAccessibleName(tr(f"session_workspace.tab_{key}"))
        self._pending_signature = None
        self._process_signature = None
        if self._events or self._context or self._insight:
            self._rebuild_pending()
            self._rebuild_content()


__all__ = ["SessionWorkspacePanel"]
