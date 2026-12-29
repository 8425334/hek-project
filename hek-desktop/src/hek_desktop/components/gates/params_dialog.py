"""Typed gate parameter editor driven by manifest parameter definitions."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QCheckBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ...i18n import tr
from ...ui import metrics
from ...ui.style import apply_style, make_button, make_label


class GatesParamsDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        definitions: list[dict[str, Any]],
        values: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(parent)
        self.setModal(True)
        self.setWindowTitle(tr("gates.params.title"))
        apply_style(self)
        self._definitions = [dict(item) for item in definitions if isinstance(item, dict) and item.get("name")]
        self._widgets: dict[str, QWidget] = {}
        self._error = ""
        layout = QVBoxLayout(self)
        metrics.margins(layout, 20, 16, 20, 16)
        metrics.spacing(layout, 10)
        self.title_label = make_label(tr("gates.params.title"), "title_medium", parent=self)
        layout.addWidget(self.title_label)
        form = QFormLayout()
        metrics.spacing(form, 8)
        current = dict(values or {})
        for definition in self._definitions:
            name = str(definition.get("name"))
            kind = str(definition.get("type") or "string")
            value = current.get(name, definition.get("default"))
            if kind == "boolean":
                widget = QCheckBox(self)
                widget.setChecked(bool(value))
            else:
                widget = QLineEdit(self)
                if kind in ("list[string]", "list[integer]"):
                    widget.setText(",".join(str(item) for item in value) if isinstance(value, list) else str(value or ""))
                    widget.setPlaceholderText(tr("gates.params.list_hint"))
                elif value is not None:
                    widget.setText(str(value))
                if definition.get("minimum") is not None or definition.get("maximum") is not None:
                    widget.setPlaceholderText(
                        tr("gates.params.range_hint", minimum=definition.get("minimum", ""), maximum=definition.get("maximum", ""))
                    )
            self._widgets[name] = widget
            form.addRow(make_label(name, "body_medium", parent=self), widget)
        layout.addLayout(form)
        self.error_label = make_label("", "body_small", parent=self)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.cancel_button = make_button(tr("common.cancel"), "ghost", self.reject, parent=self)
        self.ok_button = make_button(tr("gates.params.ok"), "primary", self._accept, parent=self)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.ok_button)
        layout.addLayout(actions)

    def _set_error(self, message: str) -> None:
        self._error = message
        self.error_label.setText(message)
        self.error_label.setVisible(bool(message))

    def _parse(self, definition: dict[str, Any], widget: QWidget) -> tuple[Any, str]:
        name = str(definition.get("name"))
        kind = str(definition.get("type") or "string")
        if kind == "boolean":
            return bool(widget.isChecked()), ""  # type: ignore[attr-defined]
        raw = str(widget.text()).strip()  # type: ignore[attr-defined]
        try:
            if kind == "integer":
                if raw == "":
                    raise ValueError("empty")
                value: Any = int(raw)
            elif kind == "number":
                if raw == "":
                    raise ValueError("empty")
                value = float(raw)
            elif kind == "list[string]":
                value = [part.strip() for part in raw.split(",") if part.strip()] if raw else []
            elif kind == "list[integer]":
                value = [int(part.strip()) for part in raw.split(",") if part.strip()] if raw else []
            else:
                value = raw
        except ValueError:
            return None, tr("gates.params.invalid", name=name, expected=kind)
        if kind in ("integer", "number"):
            if "minimum" in definition and value < definition["minimum"]:
                return None, tr("gates.params.min", name=name, minimum=definition["minimum"])
            if "maximum" in definition and value > definition["maximum"]:
                return None, tr("gates.params.max", name=name, maximum=definition["maximum"])
        return value, ""

    def _accept(self) -> None:
        result: dict[str, Any] = {}
        for definition in self._definitions:
            name = str(definition.get("name"))
            value, error = self._parse(definition, self._widgets[name])
            if error:
                self._set_error(error)
                return
            result[name] = value
        self._result = result
        self.accept()

    def values(self) -> dict[str, Any]:
        return dict(getattr(self, "_result", {}))
