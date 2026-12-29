"""Create/edit dialog for a project custom gate."""

from __future__ import annotations

import json
import re
from typing import Any

from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QFormLayout, QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ...i18n import tr
from ...ui import metrics
from ...ui.style import apply_style, make_button, make_label

CUSTOM_ID_RE = re.compile(r"^custom\.[a-z0-9][a-z0-9._-]*$")
TIERS = ("fast", "normal", "deep")


class CustomGateDialog(QDialog):
    def __init__(
        self,
        parent: QWidget | None,
        gate: dict[str, Any] | None = None,
        *,
        existing_ids: list[str] | None = None,
        editing: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setModal(True)
        self.setWindowTitle(tr("gates.custom.edit_title" if editing else "gates.custom.add_title"))
        apply_style(self)
        self._existing = {str(item) for item in existing_ids or []}
        self._editing = editing
        self._original_id = str((gate or {}).get("id") or "")
        data = dict(gate or {})
        layout = QVBoxLayout(self)
        metrics.margins(layout, 20, 16, 20, 16)
        metrics.spacing(layout, 10)
        self.title_label = make_label(self.windowTitle(), "title_medium", parent=self)
        layout.addWidget(self.title_label)
        form = QFormLayout()
        metrics.spacing(form, 8)
        self.id_edit = QLineEdit(str(data.get("id") or "custom."), self)
        self.id_edit.setPlaceholderText("custom.my-check")
        form.addRow(tr("gates.custom.id"), self.id_edit)
        self.title_edit = QLineEdit(str(data.get("title") or ""), self)
        form.addRow(tr("gates.custom.title"), self.title_edit)
        self.command_edit = QLineEdit(str(data.get("command") or ""), self)
        form.addRow(tr("gates.custom.command"), self.command_edit)
        self.pattern_edit = QLineEdit(str(data.get("pattern") or ""), self)
        form.addRow(tr("gates.custom.pattern"), self.pattern_edit)
        stages = data.get("stages") or ([data["stage"]] if data.get("stage") else ["review"])
        self.review_check = QCheckBox("review", self)
        self.review_check.setChecked("review" in stages)
        self.sync_check = QCheckBox("sync", self)
        self.sync_check.setChecked("sync" in stages)
        stage_row = QHBoxLayout()
        stage_row.addWidget(self.review_check)
        stage_row.addWidget(self.sync_check)
        stage_row.addStretch(1)
        form.addRow(tr("gates.custom.stages"), stage_row)
        self.tier_combo = QComboBox(self)
        for tier in TIERS:
            self.tier_combo.addItem(tier, tier)
        tier = str(data.get("tier") or "normal")
        index = self.tier_combo.findData(tier)
        self.tier_combo.setCurrentIndex(max(index, 0))
        form.addRow(tr("gates.field.tier"), self.tier_combo)
        self.hard_check = QCheckBox(tr("gates.field.hard_gate"), self)
        self.hard_check.setChecked(bool(data.get("hard_gate", False)))
        form.addRow("", self.hard_check)
        self.enabled_check = QCheckBox(tr("gates.field.enabled"), self)
        self.enabled_check.setChecked(bool(data.get("enabled", True)))
        form.addRow("", self.enabled_check)
        self.path_scope_edit = QLineEdit(",".join(str(x) for x in (data.get("path_scope") or [])) if isinstance(data.get("path_scope"), list) else str(data.get("path_scope") or ""), self)
        form.addRow(tr("gates.custom.path_scope"), self.path_scope_edit)
        self.params_edit = QLineEdit(json.dumps(data.get("params") or {}, ensure_ascii=False), self)
        form.addRow(tr("gates.custom.params"), self.params_edit)
        layout.addLayout(form)
        self.error_label = make_label("", "body_small", parent=self)
        self.error_label.setVisible(False)
        layout.addWidget(self.error_label)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.cancel_button = make_button(tr("common.cancel"), "ghost", self.reject, parent=self)
        self.ok_button = make_button(tr("gates.custom.save"), "primary", self._accept, parent=self)
        actions.addWidget(self.cancel_button)
        actions.addWidget(self.ok_button)
        layout.addLayout(actions)

    def _set_error(self, message: str) -> None:
        self.error_label.setText(message)
        self.error_label.setVisible(bool(message))

    def _accept(self) -> None:
        gate_id = self.id_edit.text().strip()
        if not CUSTOM_ID_RE.match(gate_id):
            self._set_error(tr("gates.custom.id_invalid"))
            return
        if gate_id in self._existing and (not self._editing or gate_id != self._original_id):
            self._set_error(tr("gates.custom.id_duplicate", id=gate_id))
            return
        command = self.command_edit.text().strip()
        pattern = self.pattern_edit.text().strip()
        if not command and not pattern:
            self._set_error(tr("gates.custom.command_required"))
            return
        if pattern:
            try:
                re.compile(pattern)
            except re.error as exc:
                self._set_error(tr("gates.custom.pattern_invalid", error=exc))
                return
        stages = [s for s, w in (("review", self.review_check), ("sync", self.sync_check)) if w.isChecked()]
        if not stages:
            self._set_error(tr("gates.custom.stages_required"))
            return
        try:
            params = json.loads(self.params_edit.text().strip() or "{}")
            if not isinstance(params, dict):
                raise ValueError("params must be an object")
        except Exception as exc:  # noqa: BLE001
            self._set_error(tr("gates.custom.params_invalid", error=exc))
            return
        path_scope = [part.strip() for part in self.path_scope_edit.text().split(",") if part.strip()]
        self._result = {
            "id": gate_id,
            "title": self.title_edit.text().strip() or gate_id,
            "command": command,
            "pattern": pattern or None,
            "stages": stages,
            "tier": str(self.tier_combo.currentData() or "normal"),
            "hard_gate": self.hard_check.isChecked(),
            "enabled": self.enabled_check.isChecked(),
            "path_scope": path_scope,
            "params": params,
        }
        self.accept()

    def value(self) -> dict[str, Any] | None:
        return dict(getattr(self, "_result", {})) or None
