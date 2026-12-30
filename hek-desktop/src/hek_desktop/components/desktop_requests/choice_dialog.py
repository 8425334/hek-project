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
    QComboBox,
    QDialog,
    QHBoxLayout,
    QLineEdit,
    QRadioButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui import metrics
from ...ui.style import apply_style, make_button, make_label, set_label_color


class ChoiceDialog(QDialog):
    answer_submitted = Signal(dict)

    # kind -> builder method name; future kinds register here without changing
    # the host or request queue lifecycle.
    _BODY_BUILDERS: dict[str, str] = {
        "confirm": "_build_confirm_body",
        "single": "_build_single_body",
        "multi": "_build_multi_body",
        "text": "_build_text_body",
        "form": "_build_form_body",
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
        self._allow_custom = True
        self._custom_input: QLineEdit | None = None
        self._text_input: QLineEdit | None = None
        self._fields: list[dict[str, Any]] = []
        self._field_controls: dict[str, Any] = {}
        self._submitting = False
        self._error: str | None = None

        self.setModal(True)
        metrics.min_width(self, 480)
        apply_style(self)

        root = QVBoxLayout(self)
        metrics.margins(root, 24, 24, 24, 20)
        metrics.spacing(root, 10)

        self.title_label = make_label("", "headline_small", parent=self, wrap=True)
        root.addWidget(self.title_label)
        self.message_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.message_label)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        metrics.max_height(self.scroll, 320)
        self._body_host = QWidget(self.scroll)
        self._body_layout = QVBoxLayout(self._body_host)
        self._body_layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(self._body_layout, 8)
        self.scroll.setWidget(self._body_host)
        root.addWidget(self.scroll, 1)

        self.helper_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.helper_label)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(actions, 8)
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

    @property
    def text_input(self) -> QLineEdit | None:
        return self._text_input

    @property
    def field_controls(self) -> dict[str, Any]:
        return dict(self._field_controls)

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
        self._allow_custom = params.get("allow_custom", True) is not False
        self._fields = [
            dict(item)
            for item in (params.get("fields") if isinstance(params.get("fields"), list) else [])
            if isinstance(item, dict)
        ]
        self._error = None
        self._submitting = False
        self.title_label.setText(str(params.get("title") or ""))
        message = str(params.get("message") or "")
        self.message_label.setText(message)
        self.message_label.setVisible(bool(message))
        self._clear_body()
        self._option_controls = []
        self._single_group = None
        self._custom_input = None
        self._text_input = None
        self._field_controls = {}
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
            custom = self._custom_text()
            if len(selected) > 1 or (len(selected) != 1 and not custom):
                return None
            result: dict[str, Any] = {"kind": "single", "selected": selected[:1]}
            if custom:
                result["custom"] = custom
            return result
        if self._kind == "multi":
            selected = [
                str(option.get("id"))
                for option, control in zip(self._options, self._option_controls)
                if control.isChecked()
            ]
            custom = self._custom_text()
            if len(selected) > self._max_selected:
                return None
            if not custom and not (self._min_selected <= len(selected) <= self._max_selected):
                return None
            result = {"kind": "multi", "selected": selected}
            if custom:
                result["custom"] = custom
            return result
        if self._kind == "text":
            return self._text_result()
        if self._kind == "form":
            return self._form_result()
        return None

    def _custom_text(self) -> str:
        control = self._custom_input
        if control is None or not self._allow_custom:
            return ""
        return control.text().strip()

    def _append_custom_input(self) -> None:
        if not self._allow_custom:
            return
        control = QLineEdit(self._body_host)
        control.setPlaceholderText(tr("desktop_prompt.custom_placeholder"))
        control.setMaxLength(4000)
        control.textChanged.connect(self._on_option_changed)
        self._custom_input = control
        self._body_layout.addWidget(control)

    def _text_result(self) -> dict[str, Any] | None:
        control = self._text_input
        if control is None:
            return None
        text = control.text()
        if not text.strip():
            return None
        return {"kind": "text", "text": text}

    def _form_result(self) -> dict[str, Any] | None:
        if not self._fields:
            return None
        values: dict[str, Any] = {}
        for field in self._fields:
            field_id = str(field.get("id") or "")
            field_type = str(field.get("type") or "text")
            required = bool(field.get("required"))
            control = self._field_controls.get(field_id)
            if not field_id or control is None:
                return None
            if field_type == "boolean":
                values[field_id] = bool(control.isChecked())
            elif field_type == "single":
                value = control.currentData()
                if not isinstance(value, str) or not value:
                    if required:
                        return None
                    continue
                values[field_id] = value
            elif field_type == "multi":
                selected = [
                    str(option_id)
                    for option_id, checkbox in control
                    if checkbox.isChecked()
                ]
                if required and not selected:
                    return None
                min_selected = int(field.get("min_selected", 0) or 0)
                max_selected = int(
                    field.get("max_selected", len(control)) or len(control)
                )
                if not (min_selected <= len(selected) <= max_selected):
                    return None
                values[field_id] = selected
            else:
                raw = control.text()
                if not raw.strip():
                    if required:
                        return None
                    continue
                if field_type in ("integer", "number"):
                    try:
                        number: int | float
                        if field_type == "integer":
                            if "." in raw:
                                return None
                            number = int(raw.strip())
                        else:
                            number = float(raw.strip())
                    except ValueError:
                        return None
                    min_value = field.get("min_value")
                    max_value = field.get("max_value")
                    if min_value is not None and number < float(min_value):
                        return None
                    if max_value is not None and number > float(max_value):
                        return None
                    values[field_id] = number
                else:
                    text = raw
                    min_length = int(field.get("min_length") or 0)
                    max_length = int(field.get("max_length") or 4000)
                    if not (min_length <= len(text) <= max_length):
                        return None
                    values[field_id] = text
        return {"kind": "form", "values": values}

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
                pad = metrics.px(24)
                label.setContentsMargins(pad, 0, 0, 0)
                self._body_layout.addWidget(label)
            self._option_controls.append(radio)
        self._append_custom_input()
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
                pad = metrics.px(24)
                label.setContentsMargins(pad, 0, 0, 0)
                self._body_layout.addWidget(label)
            self._option_controls.append(checkbox)
        self._append_custom_input()
        self._body_layout.addStretch(1)

    def _build_text_body(self) -> None:
        self.scroll.setVisible(True)
        params = (
            self._request.get("params")
            if isinstance(self._request.get("params"), dict)
            else {}
        )
        control = QLineEdit(self._body_host)
        control.setPlaceholderText(str(params.get("placeholder") or ""))
        control.setText(str(params.get("default") or ""))
        max_length = int(params.get("max_length") or 4000)
        if max_length > 0:
            control.setMaxLength(max_length)
        control.textChanged.connect(self._on_option_changed)
        self._text_input = control
        self._body_layout.addWidget(control)
        self._body_layout.addStretch(1)

    def _build_form_body(self) -> None:
        self.scroll.setVisible(True)
        for field in self._fields:
            field_id = str(field.get("id") or "")
            field_type = str(field.get("type") or "text")
            label_text = str(field.get("label") or field_id)
            if bool(field.get("required")):
                label_text = f"{label_text} *"
            if field_type == "boolean":
                control = QCheckBox(label_text, self._body_host)
                control.setChecked(bool(field.get("default")))
                control.toggled.connect(self._on_option_changed)
            else:
                self._body_layout.addWidget(
                    make_label(label_text, "label_medium", parent=self._body_host)
                )
                if field_type == "single":
                    control = QComboBox(self._body_host)
                    options = field.get("options") if isinstance(field.get("options"), list) else []
                    default = field.get("default")
                    for option in options:
                        if not isinstance(option, dict):
                            continue
                        option_id = str(option.get("id") or "")
                        control.addItem(str(option.get("label") or option_id), option_id)
                    if isinstance(default, str):
                        index = control.findData(default)
                        if index >= 0:
                            control.setCurrentIndex(index)
                    control.currentIndexChanged.connect(self._on_option_changed)
                elif field_type == "multi":
                    host = QWidget(self._body_host)
                    layout = QVBoxLayout(host)
                    layout.setContentsMargins(0, 0, 0, 0)
                    metrics.spacing(layout, 4)
                    pairs: list[tuple[str, QCheckBox]] = []
                    options = field.get("options") if isinstance(field.get("options"), list) else []
                    for option in options:
                        if not isinstance(option, dict):
                            continue
                        option_id = str(option.get("id") or "")
                        checkbox = QCheckBox(str(option.get("label") or option_id), host)
                        checkbox.setChecked(bool(option.get("default")))
                        checkbox.toggled.connect(self._on_option_changed)
                        layout.addWidget(checkbox)
                        pairs.append((option_id, checkbox))
                    control = (host, pairs, layout)
                else:
                    control = QLineEdit(self._body_host)
                    control.setPlaceholderText(str(field.get("placeholder") or ""))
                    default = field.get("default")
                    if default is not None:
                        control.setText(str(default))
                    max_length = field.get("max_length")
                    if isinstance(max_length, int) and max_length > 0 and field_type in ("text", "textarea"):
                        control.setMaxLength(min(4000, max_length))
                    control.textChanged.connect(self._on_option_changed)
            if field_type == "multi":
                host, pairs, _layout = control
                self._body_layout.addWidget(host)
                self._field_controls[field_id] = pairs
            else:
                self._body_layout.addWidget(control)
                self._field_controls[field_id] = control
            description = str(field.get("description") or "")
            if description:
                desc = make_label(
                    description,
                    "body_small",
                    color=M3["on_surface_variant"],
                    parent=self._body_host,
                    wrap=True,
                )
                pad = metrics.px(24)
                desc.setContentsMargins(pad, 0, 0, 0)
                self._body_layout.addWidget(desc)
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
        if self._kind == "text":
            return tr("desktop_prompt.text_hint"), False
        if self._kind == "form":
            return tr("desktop_prompt.form_hint"), False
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
            count = self._selected_count()
            ready = count <= 1 and (count == 1 or bool(self._custom_text()))
        elif self._kind == "text":
            ready = self._text_result() is not None
        elif self._kind == "form":
            ready = self._form_result() is not None
        else:
            count = self._selected_count()
            custom = bool(self._custom_text())
            ready = count <= self._max_selected and (
                custom or self._min_selected <= count <= self._max_selected
            )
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
        if self._custom_input is not None:
            self._custom_input.setPlaceholderText(tr("desktop_prompt.custom_placeholder"))
        self._refresh_state()


__all__ = ["ChoiceDialog"]
