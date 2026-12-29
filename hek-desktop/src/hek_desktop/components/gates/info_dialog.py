"""Gate description/purpose popup opened from a gate row's circular "?" button."""

from __future__ import annotations

from typing import Any

from PySide6.QtWidgets import QDialog, QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import tr
from ...ui import metrics
from ...ui.style import apply_style, make_button, make_label
from .catalog_text import gate_text


class GateInfoDialog(QDialog):
    def __init__(self, parent: QWidget | None, gate: dict[str, Any]) -> None:
        super().__init__(parent)
        self.gate = dict(gate)
        self.setObjectName("gateInfoDialog")
        self.setModal(True)
        metrics.min_width(self, 520)
        apply_style(self)
        text = gate_text(gate)
        gate_id = str(gate.get("id") or "")
        self.setWindowTitle(tr("gates.info.title"))
        layout = QVBoxLayout(self)
        metrics.margins(layout, 24, 20, 24, 18)
        metrics.spacing(layout, 10)
        self.title_label = make_label(text["title"], "headline_small", parent=self, wrap=True)
        self.id_label = make_label(gate_id, "body_small", parent=self)
        layout.addWidget(self.title_label)
        layout.addWidget(self.id_label)

        meta_parts = [
            tr("gates.info.group_label", value=tr(f"gates.group.{str(gate.get('group') or 'common')}")),
            tr("gates.info.category_label", value=str(gate.get("category") or "-")),
            tr("gates.info.tier_label", value=str(gate.get("tier_default") or gate.get("tier") or "normal")),
            tr(
                "gates.info.hard_label",
                value=tr("gates.value.yes")
                if bool(gate.get("hard_gate_default", gate.get("hard_gate", False)))
                else tr("gates.value.no"),
            ),
        ]
        self.meta_label = make_label(" · ".join(meta_parts), "body_small", parent=self, wrap=True)
        layout.addWidget(self.meta_label)

        self.description_caption = make_label(tr("gates.info.description"), "title_small", parent=self)
        self.description_label = make_label(text["description"], "body_medium", parent=self, wrap=True)
        self.purpose_caption = make_label(tr("gates.info.purpose"), "title_small", parent=self)
        self.purpose_label = make_label(text["purpose"], "body_medium", parent=self, wrap=True)
        layout.addWidget(self.description_caption)
        layout.addWidget(self.description_label)
        layout.addWidget(self.purpose_caption)
        layout.addWidget(self.purpose_label)

        params = gate.get("parameters") or []
        self.parameters_caption = make_label(tr("gates.info.parameters"), "title_small", parent=self)
        self.parameters_label = make_label(
            ", ".join(str(item.get("name")) for item in params if isinstance(item, dict) and item.get("name"))
            or tr("gates.value.none"),
            "body_small",
            parent=self,
            wrap=True,
        )
        layout.addWidget(self.parameters_caption)
        layout.addWidget(self.parameters_label)
        deps = gate.get("depends_on") or []
        tools = gate.get("tool_requirements") or []
        self.dependencies_label = make_label(
            tr("gates.info.dependencies") + ": " + (", ".join(str(d) for d in deps) or tr("gates.value.none")),
            "body_small",
            parent=self,
            wrap=True,
        )
        self.tools_label = make_label(
            tr("gates.info.tools") + ": " + (", ".join(str(t) for t in tools) or tr("gates.value.none")),
            "body_small",
            parent=self,
            wrap=True,
        )
        layout.addWidget(self.dependencies_label)
        layout.addWidget(self.tools_label)

        actions = QHBoxLayout()
        actions.addStretch(1)
        self.close_button = make_button(tr("common.close"), "primary", self.accept, parent=self, object_name="gateInfoClose")
        actions.addWidget(self.close_button)
        layout.addLayout(actions)
