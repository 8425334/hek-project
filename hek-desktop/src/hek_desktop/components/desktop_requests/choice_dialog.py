"""Native Desktop dialog for structured user prompts (`user.prompt`).

The dialog renders the first supported prompt kinds (`confirm`, `single`,
`multi`) and keeps prompt-body construction/validation dispatch extensible for
future kinds such as text or form prompts.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QHBoxLayout,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import apply_style, make_button, make_label, set_label_color


class ChoiceDialog(QDialog):
    answer_submitted = Signal(dict)

    # kind -> builder method name; future kinds register here without changing
    # the host or request queue lifecycle.
    _BODY_BUILDERS: dict[str, str] = {
        "confirm": "_build_confirm_body",
        "single": "_build_single_body",
        "multi": "_build_multi_body",
    }

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._request: dict[str, Any] = {}
        self._kind = ""
        self._options: list[dict[str, Any]] = []
        self._option_controls: list[QRadioButton | QCheckBox] = []
        self._single_group: QButtonGroup | None = None
        self._min_selected = 0
        self._max_selected = 0
        self._submitting = False
        self._error: str | None = None

        self.setModal(True)
        self.setMinimumWidth(480)
        apply_style(self)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 20)
        root.setSpacing(10)

        self.title_label = make_label("", "headline_small", parent=self, wrap=True)
        root.addWidget(self.title_label)
        self.message_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.message_label)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setMaximumHeight(320)
        self._body_host = QWidget(self.scroll)
        self._body_layout = QVBoxLayout(self._body_host)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        self._body_layout.setSpacing(8)
        self.scroll.setWidget(self._body_host)
        root.addWidget(self.scroll, 1)

        self.helper_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.helper_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        actions.addStretch(1)
        self.cancel_button = make_button(
            "", "ghost", self._cancel, parent=self, object_name="choiceDialogCancel"
        )
        self.confirm_button = make_button(
            "",
            "primary",
            self._submit,
            parent=self,
            object_name="choiceDialogConfirm",
        )
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.confirm_button)
        root.addLayout(actions)

        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── public accessors for tests / hosts ────────────────────────────────
    @property
    def request(self) -> dict[str, Any]:
        return dict(self._request)

    @property
    def option_controls(self) -> list[QRadioButton | QCheckBox]:
        return list(self._option_controls)

    def set_request(self, request: dict[str, Any]) -> None:
        self._request = dict(request or {})
        params = self._request.get("params") if isinstance(self._request.get("params"), dict) else {}
        self._kind = str(params.get("kind") or "")
        self._options = [
            dict(item)
            for item in (params.get("options") if isinstance(params.get("options"), list) else [])
            if isinstance(item, dict)
        ]
        self._min_selected = int(params.get("min_selected", 0) or 0)
        self._max_selected = int(
            params.get("max_selected", len(self._options)) or len(self._options)
        )
        self._error = None
        self._submitting = False
        self.title_label.setText(str(params.get("title") or ""))
        message = str(params.get("message") or "")
        self.message_label.setText(message)
        self.message_label.setVisible(bool(message))
        self._clear_body()
        self._option_controls = []
        self._single_group = None
        builder_name = self._BODY_BUILDERS.get(self._kind)
        if builder_name is None:
            self._error = tr("desktop_prompt.unsupported", kind=self._kind or "?")
        else:
            getattr(self, builder_name)()
        self._refresh_state()

    def set_error(self, message: str) -> None:
        self._submitting = False
        self._error = str(message or tr("common.unknown_error"))
        self._refresh_state()

    def selected_result(self) -> dict[str, Any] | None:
        if self._kind == "confirm":
            return {"kind": "confirm", "confirmed": True}
        if self._kind == "single":
            selected = [
                str(option.get("id"))
                for option, control in zip(self._options, self._option_controls)
                if control.isChecked()
            ]
            return {"kind": "single", "selected": selected[:1]} if len(selected) == 1 else None
        if self._kind == "multi":
            selected = [
                str(option.get("id"))
                for option, control in zip(self._options, self._option_controls)
                if control.isChecked()
            ]
            if not (self._min_selected <= len(selected) <= self._max_selected):
                return None
            return {"kind": "multi", "selected": selected}
        return None

    def dismiss(self) -> None:
        """Close programmatically without emitting user-cancel meaning."""
        self.blockSignals(True)
        self.reject()
        self.blockSignals(False)

    # ── body builders (extension registry targets) ────────────────────────
    def _clear_body(self) -> None:
        while self._body_layout.count():
            item = self._body_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _option_description(self, option: dict[str, Any]) -> str:
        return str(option.get("description") or "")

    def _build_confirm_body(self) -> None:
        self.scroll.setVisible(False)

    def _build_single_body(self) -> None:
        self.scroll.setVisible(True)
        group = QButtonGroup(self._body_host)
        group.setExclusive(True)
        self._single_group = group
        for option in self._options:
            radio = QRadioButton(str(option.get("label") or ""), self._body_host)
            radio.setChecked(bool(option.get("default")))
            radio.toggled.connect(self._on_option_changed)
            group.addButton(radio)
            self._body_layout.addWidget(radio)
            description = self._option_description(option)
            if description:
                label = make_label(
                    description,
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=self._body_host,
                    wrap=True,
                )
                label.setContentsMargins(24, 0, 0, 0)
                self._body_layout.addWidget(label)
            self._option_controls.append(radio)
        self._body_layout.addStretch(1)

    def _build_multi_body(self) -> None:
        self.scroll.setVisible(True)
        for option in self._options:
            checkbox = QCheckBox(str(option.get("label") or ""), self._body_host)
            checkbox.setChecked(bool(option.get("default")))
            checkbox.toggled.connect(self._on_option_changed)
            self._body_layout.addWidget(checkbox)
            description = self._option_description(option)
            if description:
                label = make_label(
                    description,
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=self._body_host,
                    wrap=True,
                )
                label.setContentsMargins(24, 0, 0, 0)
                self._body_layout.addWidget(label)
            self._option_controls.append(checkbox)
        self._body_layout.addStretch(1)

    # ── state / actions ───────────────────────────────────────────────────
    def _selected_count(self) -> int:
        return sum(1 for control in self._option_controls if control.isChecked())

    def _helper_text(self) -> tuple[str, bool]:
        if self._error is not None:
            return self._error, True
        if self._kind == "multi":
            return (
                tr(
                    "desktop_prompt.multi_constraints",
                    selected=self._selected_count(),
                    min=self._min_selected,
                    max=self._max_selected,
                ),
                False,
            )
        if self._kind == "single":
            return tr("desktop_prompt.single_hint"), False
        if self._kind == "confirm":
            return tr("desktop_prompt.confirm_hint"), False
        return "", False

    def _refresh_state(self) -> None:
        helper, is_error = self._helper_text()
        self.helper_label.setText(helper)
        set_label_color(self.helper_label, M3["error"] if is_error else M3["on_surface_variant"])
        supported = self._kind in self._BODY_BUILDERS
        if not supported:
            ready = False
        elif self._kind == "confirm":
            ready = True
        elif self._kind == "single":
            ready = self._selected_count() == 1
        else:
            count = self._selected_count()
            ready = self._min_selected <= count <= self._max_selected
        self.confirm_button.setEnabled(ready and not self._submitting)
        self.confirm_button.setText(
            tr("desktop_prompt.confirm")
            if self._kind == "confirm"
            else tr("desktop_prompt.submit")
        )

    def _on_option_changed(self, *_args: object) -> None:
        if self._error is not None:
            self._error = None
        self._refresh_state()

    def _submit(self) -> None:
        if self._submitting:
            return
        result = self.selected_result()
        if result is None:
            self._refresh_state()
            return
        self._error = None
        self.answer_submitted.emit(result)

    def _cancel(self) -> None:
        if self._submitting:
            return
        self.reject()

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("desktop_prompt.window_title"))
        self.cancel_button.setText(tr("desktop_prompt.cancel"))
        self._refresh_state()


__all__ = ["ChoiceDialog"]
