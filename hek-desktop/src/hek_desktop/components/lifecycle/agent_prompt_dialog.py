"""Native dialog for interactive prompts emitted by agent CLIs in the PTY.

OpenCode, Claude Code, Codex and Gemini CLI render their own permission or
choice menus inside the terminal. This dialog mirrors a parsed menu as native
buttons; choosing an option emits the option id and the controller writes the
corresponding key sequence back to the agent terminal. The dialog never calls
services or touches the PTY itself.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import apply_style, make_button, make_label


class AgentPromptDialog(QDialog):
    """Modal dialog rendering one parsed terminal prompt for user selection."""

    option_selected = Signal(str)
    terminal_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._prompt: dict[str, Any] = {}
        self._option_buttons: list[QWidget] = []
        self.setModal(True)
        self.setMinimumWidth(520)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(10)

        self.agent_label = make_label(
            "", "label_small", color=M3["primary"], parent=self, wrap=True
        )
        root.addWidget(self.agent_label)
        self.title_label = make_label("", "headline_small", parent=self, wrap=True)
        root.addWidget(self.title_label)
        self.field_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        root.addWidget(self.field_label)
        self.message_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.message_label)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setMaximumHeight(360)
        self._body_host = QWidget(self.scroll)
        self._body_layout = QVBoxLayout(self._body_host)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(8)
        self.scroll.setWidget(self._body_host)
        root.addWidget(self.scroll, 1)

        self.hint_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.hint_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.terminal_button = make_button(
            "",
            "outlined",
            self.terminal_requested.emit,
            parent=self,
            object_name="agentPromptTerminal",
        )
        self.close_button = make_button(
            "",
            "ghost",
            self.reject,
            parent=self,
            object_name="agentPromptClose",
        )
        actions.addWidget(self.terminal_button)
        actions.addStretch(1)
        actions.addWidget(self.close_button)
        root.addLayout(actions)

        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── public API ────────────────────────────────────────────────────────
    @property
    def prompt(self) -> dict[str, Any]:
        return dict(self._prompt)

    @property
    def option_buttons(self) -> list[QWidget]:
        return list(self._option_buttons)

    def set_prompt(
        self,
        prompt: dict[str, Any],
        *,
        agent_name: str = "",
        agent_id: str = "",
    ) -> None:
        self._prompt = dict(prompt or {})
        self._prompt["agent_name"] = str(agent_name or "")
        self._prompt["agent_id"] = str(agent_id or "")
        self._rebuild()

    # ── rendering ─────────────────────────────────────────────────────────
    def _clear_options(self) -> None:
        self._option_buttons = []
        while self._body_layout.count():
            item = self._body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.setParent(None)
                widget.deleteLater()

    def _option_label(self, option: dict[str, Any]) -> str:
        key = str(option.get("label_key") or "")
        if key:
            return tr(key)
        return str(option.get("label") or option.get("id") or "")

    def _select(self, option_id: str) -> None:
        self.option_selected.emit(str(option_id))

    def _rebuild(self) -> None:
        self._clear_options()
        prompt = self._prompt
        question = str(prompt.get("question") or "")
        field_hint = str(prompt.get("field_hint") or "")
        self.title_label.setText(question or tr("agent_prompt.window_title"))
        self.field_label.setText(field_hint)
        self.field_label.setVisible(bool(field_hint))
        agent_name = str(prompt.get("agent_name") or "")
        subtitle = (
            tr("agent_prompt.subtitle", agent=agent_name)
            if agent_name
            else tr("agent_prompt.window_title")
        )
        self.message_label.setText(subtitle)
        self.message_label.setVisible(bool(agent_name))
        self.agent_label.setText(agent_name)
        self.agent_label.setVisible(bool(agent_name))
        options = prompt.get("options")
        if not isinstance(options, list):
            options = []
        for option in options:
            if not isinstance(option, dict):
                continue
            option_id = str(option.get("id") or "")
            selected = bool(option.get("selected"))
            label = self._option_label(option)
            description = str(option.get("description") or "")
            button = make_button(
                label,
                "primary" if selected else "outlined",
                None,
                parent=self._body_host,
                object_name=f"agentPromptOption_{option_id}",
            )
            button.setProperty("agentPromptOption", "true")
            button.clicked.connect(
                lambda _checked=False, oid=option_id: self._select(oid)
            )
            self._body_layout.addWidget(button)
            if description:
                desc_label = make_label(
                    description,
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=self._body_host,
                    wrap=True,
                )
                desc_label.setContentsMargins(12, 0, 0, 0)
                self._body_layout.addWidget(desc_label)
            self._option_buttons.append(button)
        self._body_layout.addStretch(1)
        self._apply_static_translations()

    def _apply_static_translations(self) -> None:
        self.setWindowTitle(tr("agent_prompt.window_title"))
        self.terminal_button.setText(tr("agent_prompt.terminal"))
        self.close_button.setText(tr("agent_prompt.close"))
        self.hint_label.setText(tr("agent_prompt.hint"))

    def retranslate(self, *_args: object) -> None:
        self._apply_static_translations()
        if self._prompt:
            self._rebuild()


__all__ = ["AgentPromptDialog"]
