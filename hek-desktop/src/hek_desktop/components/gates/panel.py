"""Shared gate configuration panel for Settings (global) and Project Detail."""

from __future__ import annotations

import copy
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...ui.style import make_button, make_icon_button, make_label, make_progress, repolish
from ..tag import make_tag_label
from ...theme import M3, make_font
from ...ui.widgets import ElidedLabel, MaterialComboBox, MaterialSearchField
from .catalog_text import gate_text, gate_tooltip
from .info_dialog import GateInfoDialog
from .params_dialog import GatesParamsDialog

TIERS = ("fast", "normal", "deep")
PRESETS = ("light", "standard", "regulated", "experimental")
GROUP_ORDER = ("common", "frontend", "backend")
STACK_ORDER = ("java", "python", "react", "vue", "go", "rust", "angular", "svelte")


def flatten_catalog(catalog: dict[str, Any]) -> list[dict[str, Any]]:
    gates: list[dict[str, Any]] = []
    for group in catalog.get("groups", []) or []:
        if not isinstance(group, dict):
            continue
        for gate in group.get("gates", []) or []:
            if isinstance(gate, dict) and gate.get("id"):
                item = dict(gate)
                item.setdefault("group", group.get("id"))
                gates.append(item)
    return gates


def default_gate_state(gate: dict[str, Any], preset: str = "standard") -> dict[str, Any]:
    presets_list = gate.get("presets") or ["standard"]
    enabled = "standard" in presets_list or preset in presets_list or gate.get("domain") == "custom"
    tier = str(gate.get("tier_default") or gate.get("tier") or "normal")
    if preset == "light" and tier == "deep":
        enabled = False
    params: dict[str, Any] = {}
    for definition in gate.get("parameters", []) or []:
        if isinstance(definition, dict) and definition.get("name") and definition.get("default") is not None:
            params[str(definition["name"])] = copy.deepcopy(definition["default"])
    return {
        "enabled": bool(enabled),
        "tier": tier,
        "hard_gate": bool(gate.get("hard_gate_default", gate.get("hard_gate", False))),
        "params": params,
    }


class GateRowWidget(QFrame):
    def __init__(
        self,
        gate: dict[str, Any],
        values: dict[str, Any],
        source: str,
        parent: QWidget | None,
        on_change: Any,
        on_params: Any,
        on_explain: Any,
        combo_size: str = "medium",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("gateRow")
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.gate = dict(gate)
        self.gate_id = str(gate.get("id"))
        self._on_change = on_change
        self._defaults = default_gate_state(gate)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        # Keep the gate name and secondary row text visually consistent with
        # the combo/input size used by the hosting page (small in Settings).
        primary_role = "label_medium" if combo_size == "small" else "label_large"
        secondary_role = "body_small" if combo_size == "small" else "body_medium"
        layout = QHBoxLayout(self)
        layout.setContentsMargins(6, 3, 6, 3)
        layout.setSpacing(6)

        self.enabled_check = QCheckBox(self)
        self.enabled_check.setChecked(bool(values.get("enabled", True)))
        self.enabled_check.setEnabled(bool(gate.get("configurable", True)))
        self.enabled_check.stateChanged.connect(self._changed)
        layout.addWidget(self.enabled_check, 0, Qt.AlignmentFlag.AlignVCenter)

        self.title_label = ElidedLabel(gate_text(gate)["title"], self)
        self.title_label.setFont(make_font(primary_role))
        self.title_label.setToolTip(gate_tooltip(gate))
        layout.addWidget(self.title_label, 2, Qt.AlignmentFlag.AlignVCenter)

        self.id_label = ElidedLabel(self.gate_id, self)
        self.id_label.setFont(make_font(secondary_role))
        self.id_label.setToolTip(self.gate_id)
        layout.addWidget(self.id_label, 1, Qt.AlignmentFlag.AlignVCenter)

        self.source_tag = make_label("", secondary_role, parent=self)
        self.source_tag.setFont(make_font(secondary_role))
        self.source_tag.setObjectName("gateSource")
        self.source_tag.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.source_tag.setFixedWidth(56)
        layout.addWidget(self.source_tag, 0, Qt.AlignmentFlag.AlignVCenter)

        self.explain_button = make_button(
            "?",
            "ghost",
            lambda: on_explain(self.gate_id) if on_explain is not None else None,
            parent=self,
            object_name="gateHelpButton",
        )
        self.explain_button.setFixedSize(22, 22)
        self.explain_button.setFont(make_font("label_medium"))
        self.explain_button.setToolTip(tr("gates.action.describe"))
        self.explain_button.setAccessibleName(tr("gates.action.describe"))
        layout.addWidget(self.explain_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self.tier_combo = MaterialComboBox(self, size=combo_size)
        for tier in TIERS:
            self.tier_combo.addItem(tier, tier)
        self.tier_combo.setCurrentIndex(max(self.tier_combo.findData(str(values.get("tier") or "normal")), 0))
        self.tier_combo.setFixedWidth(109 if combo_size == "small" else 118)
        self.tier_combo.setEnabled(bool(gate.get("configurable", True)))
        self.tier_combo.currentIndexChanged.connect(self._changed)
        layout.addWidget(self.tier_combo, 0, Qt.AlignmentFlag.AlignVCenter)

        self.hard_check = QCheckBox(tr("gates.field.hard_gate"), self)
        self.hard_check.setFont(make_font(secondary_role))
        self.hard_check.setChecked(bool(values.get("hard_gate", False)))
        self.hard_check.setEnabled(bool(gate.get("configurable", True)))
        self.hard_check.stateChanged.connect(self._changed)
        layout.addWidget(self.hard_check, 0, Qt.AlignmentFlag.AlignVCenter)

        self.params_button = make_icon_button(
            "tune",
            tr("gates.action.params"),
            lambda: on_params(self.gate_id),
            parent=self,
            object_name="gateParamsButton",
            icon_size=17,
        )
        self.params_button.setFixedSize(28, 28)
        self.params_button.setProperty("gateRowIcon", True)
        self.params_button.setEnabled(bool(gate.get("parameters")) and bool(gate.get("configurable", True)))
        layout.addWidget(self.params_button, 0, Qt.AlignmentFlag.AlignVCenter)

        self._params = copy.deepcopy(values.get("params") or {})
        self.set_source(source)

    def _changed(self, *_args: object) -> None:
        self._on_change(self.gate_id, self.state())

    def state(self) -> dict[str, Any]:
        return {
            "enabled": self.enabled_check.isChecked(),
            "tier": str(self.tier_combo.currentData() or "normal"),
            "hard_gate": self.hard_check.isChecked(),
            "params": copy.deepcopy(self._params),
        }

    def set_state(self, values: dict[str, Any]) -> None:
        self.blockSignals(True)
        self.enabled_check.setChecked(bool(values.get("enabled", True)))
        self.tier_combo.setCurrentIndex(max(self.tier_combo.findData(str(values.get("tier") or "normal")), 0))
        self.hard_check.setChecked(bool(values.get("hard_gate", False)))
        self.blockSignals(False)
        self._params = copy.deepcopy(values.get("params") or {})

    def set_source(self, source: str) -> None:
        normalized = source if source in ("default", "global", "workspace", "project", "custom") else "default"
        self.source_tag.setText(tr(f"gates.source.{normalized}"))
        self.source_tag.setProperty("gateSourceTone", normalized)
        repolish(self.source_tag)

    def retranslate(self) -> None:
        localized = gate_text(self.gate)
        self.title_label.setText(localized["title"])
        self.title_label.setToolTip(gate_tooltip(self.gate))
        self.hard_check.setText(tr("gates.field.hard_gate"))
        self.source_tag.setText(tr(f"gates.source.{self.source_tag.property('gateSourceTone') or 'default'}"))
        self.params_button.setToolTip(tr("gates.action.params"))
        self.params_button.setAccessibleName(tr("gates.action.params"))
        self.explain_button.setToolTip(tr("gates.action.describe"))
        self.explain_button.setAccessibleName(tr("gates.action.describe"))

    def matches(self, text: str, group: str) -> bool:
        if group and group != "all" and str(self.gate.get("group") or "") != group:
            return False
        localized = gate_text(self.gate)
        haystack = f"{self.gate_id} {self.gate.get('title', '')} {localized['title']} {localized['description']} {self.gate.get('category', '')}".lower()
        if text and text.lower() not in haystack:
            return False
        return True


class GatesConfigPanel(QWidget):
    preview_requested = Signal(object)
    apply_requested = Signal()
    approve_requested = Signal()
    explain_requested = Signal(str)
    custom_add_requested = Signal()
    custom_edit_requested = Signal(str)
    custom_delete_requested = Signal(str)

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        project_mode: bool = True,
        combo_size: str = "medium",
        scope: str = "",
    ) -> None:
        super().__init__(parent)
        self.project_mode = bool(project_mode)
        requested_scope = str(scope or "").strip().lower()
        if self.project_mode:
            self.scope = "project"
        elif requested_scope == "workspace":
            self.scope = "workspace"
        else:
            self.scope = "global"
        self._scope_source = self.scope
        self._combo_size = combo_size if project_mode else (combo_size or "small")
        self._gates: list[dict[str, Any]] = []
        self._by_id: dict[str, dict[str, Any]] = {}
        self._rows: dict[str, GateRowWidget] = {}
        self._gate_sections: dict[str, tuple[str, str]] = {}
        self._group_widgets: dict[str, list[QWidget]] = {}
        self._stack_widgets: dict[tuple[str, str], list[QWidget]] = {}
        self._header_labels: list[tuple[Any, str]] = []
        self._values: dict[str, dict[str, Any]] = {}
        self._edited: set[str] = set()
        self._base_config: dict[str, Any] = {}
        self._custom_gates: list[dict[str, Any]] = []
        self._plan_id = ""
        self._busy = False

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(10)
        self.summary_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.summary_label)
        top = QVBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(6)
        top_row = QHBoxLayout()
        top_row.setSpacing(8)
        self.preset_label = make_label(tr("gates.field.preset"), "body_medium", parent=self)
        top_row.addWidget(self.preset_label)
        self.preset_combo = MaterialComboBox(self, size=self._combo_size)
        for preset in PRESETS:
            self.preset_combo.addItem(preset, preset)
        self.preset_combo.currentIndexChanged.connect(self._config_changed)
        top_row.addWidget(self.preset_combo)
        self.auto_detect_check = QCheckBox(tr("gates.field.auto_detect"), self)
        self.auto_detect_check.stateChanged.connect(self._config_changed)
        top_row.addWidget(self.auto_detect_check)
        top_row.addStretch(1)
        top.addLayout(top_row)
        filter_row = QHBoxLayout()
        filter_row.setSpacing(8)
        self.search_field = MaterialSearchField(
            self,
            size=self._combo_size,
            placeholder=tr("gates.filter.search_placeholder"),
        )
        self.search_field.setFixedWidth(200 if self._combo_size == "small" else 240)
        self.search_field.textChanged.connect(self._apply_filter)
        filter_row.addWidget(self.search_field)
        self.group_combo = MaterialComboBox(self, size=self._combo_size)
        for value in ("all", "common", "backend", "frontend"):
            self.group_combo.addItem(tr(f"gates.group.{value}"), value)
        self.group_combo.currentIndexChanged.connect(self._apply_filter)
        filter_row.addWidget(self.group_combo)
        filter_row.addStretch(1)
        top.addLayout(filter_row)
        root.addLayout(top)

        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._rows_host = QWidget(self.scroll)
        self._rows_host.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self._rows_layout = QVBoxLayout(self._rows_host)
        self._rows_layout.setContentsMargins(0, 0, 4, 0)
        self._rows_layout.setSpacing(4)
        self._rows_layout.addStretch(1)
        self.scroll.setWidget(self._rows_host)
        root.addWidget(self.scroll, 1)

        self.custom_section = QWidget(self)
        custom_layout = QVBoxLayout(self.custom_section)
        custom_layout.setContentsMargins(0, 0, 0, 0)
        custom_layout.setSpacing(6)
        custom_header = QHBoxLayout()
        self.custom_title = make_label(tr("gates.custom.section"), "title_small", parent=self.custom_section)
        custom_header.addWidget(self.custom_title, 1)
        self.custom_add_button = make_button(tr("gates.custom.add"), "tonal", self.custom_add_requested.emit, parent=self.custom_section)
        self.custom_edit_button = make_button(tr("gates.custom.edit"), "ghost", self._edit_selected_custom, parent=self.custom_section)
        self.custom_delete_button = make_button(tr("gates.custom.delete"), "ghost", self._delete_selected_custom, parent=self.custom_section)
        custom_header.addWidget(self.custom_add_button)
        custom_header.addWidget(self.custom_edit_button)
        custom_header.addWidget(self.custom_delete_button)
        custom_layout.addLayout(custom_header)
        self.custom_list = QListWidget(self.custom_section)
        self.custom_list.setFixedHeight(120)
        custom_layout.addWidget(self.custom_list)
        self.custom_section.setVisible(self.project_mode)
        root.addWidget(self.custom_section)

        self.preview_label = make_label("", "body_small", parent=self, wrap=True)
        self.preview_label.setVisible(False)
        root.addWidget(self.preview_label)
        self.status_label = make_label("", "body_small", parent=self)
        self.status_label.setVisible(False)
        root.addWidget(self.status_label)
        self.progress_bar = make_progress(self)
        self.progress_bar.setRange(0, 0)
        self.progress_bar.setTextVisible(False)
        self.progress_bar.setVisible(False)
        root.addWidget(self.progress_bar)
        actions = QHBoxLayout()
        actions.addStretch(1)
        self.preview_button = make_button(tr("gates.action.preview"), "tonal", self._emit_preview, parent=self, object_name="gatesPreviewButton")
        self.apply_button = make_button(tr("gates.action.apply"), "primary", self.apply_requested.emit, parent=self, object_name="gatesApplyButton")
        self.approve_button = make_button(tr("gates.action.approve"), "primary", self.approve_requested.emit, parent=self, object_name="gatesApproveButton")
        self.approve_button.setVisible(False)
        self.apply_button.setEnabled(False)
        actions.addWidget(self.approve_button)
        actions.addWidget(self.preview_button)
        actions.addWidget(self.apply_button)
        root.addLayout(actions)
        language_manager.language_changed.connect(self.retranslate)

    # ── data ──────────────────────────────────────────────────────────────
    def set_loading(self, message: str = "") -> None:
        self._set_busy(True)
        self._set_status(message or tr("gates.loading"), error=False)

    def set_busy(self, busy: bool) -> None:
        self._set_busy(busy)

    def _set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self.progress_bar.setVisible(self._busy)
        self.preview_button.setEnabled(not self._busy)
        self.apply_button.setEnabled(not self._busy and bool(self._plan_id))
        self.approve_button.setEnabled(not self._busy)

    def _config_key(self) -> str:
        if self.project_mode:
            return "project_config"
        if self.scope == "workspace":
            return "workspace_config"
        return "global_config"

    def _source_for(self, gate_id: str) -> str:
        if gate_id in {str(c.get("id")) for c in self._custom_gates}:
            return "custom"
        overrides = self._base_config.get("gates")
        if isinstance(overrides, dict) and gate_id in overrides:
            return self._scope_source
        return "default"

    def _set_status(self, text: str, *, error: bool) -> None:
        self.status_label.setText(text)
        self.status_label.setVisible(bool(text))
        if error:
            self.status_label.setStyleSheet("color: #BA1A1A;")
        else:
            self.status_label.setStyleSheet("")

    def set_error(self, message: str) -> None:
        self._set_busy(False)
        self._set_status(message, error=True)

    def set_overview(
        self, overview: dict[str, Any], catalog: dict[str, Any], *, preserve_status: bool = False
    ) -> None:
        self._set_busy(False)
        self._gates = flatten_catalog(catalog)
        self._by_id = {str(g["id"]): g for g in self._gates}
        if self.project_mode:
            base = copy.deepcopy(overview.get("project_config") or {})
            self._custom_gates = [dict(item) for item in (base.get("custom_gates") or []) if isinstance(item, dict)]
        else:
            config_key = self._config_key()
            raw = overview.get(config_key)
            if raw is None and self.scope == "workspace":
                raw = overview.get("global_config")
            base = copy.deepcopy(raw or {})
            base.setdefault("schema_version", 1)
            base.setdefault("preset", "standard")
            base.setdefault("auto_detect", True)
            base.setdefault("gates", {})
        self._base_config = base
        self._edited = {str(k) for k in (base.get("gates") or {}) if isinstance(base.get("gates"), dict)}
        preset = str(base.get("preset") or "standard")
        self.preset_combo.blockSignals(True)
        self.preset_combo.setCurrentIndex(max(self.preset_combo.findData(preset), 0))
        self.preset_combo.blockSignals(False)
        self.auto_detect_check.blockSignals(True)
        self.auto_detect_check.setChecked(bool(base.get("auto_detect", True)))
        self.auto_detect_check.blockSignals(False)
        effective_map: dict[str, dict[str, Any]] = {}
        if self.project_mode:
            for gate in (overview.get("effective") or {}).get("gates") or []:
                if isinstance(gate, dict) and gate.get("id"):
                    effective_map[str(gate["id"])] = gate
        self._values = {}
        overrides = base.get("gates") or {}
        for gate in self._gates:
            gate_id = str(gate["id"])
            defaults = default_gate_state(gate, preset)
            effective = effective_map.get(gate_id)
            if effective:
                values = {
                    "enabled": bool(effective.get("enabled")),
                    "tier": str(effective.get("tier") or defaults["tier"]),
                    "hard_gate": bool(effective.get("hard_gate")),
                    "params": copy.deepcopy(effective.get("params") or defaults["params"]),
                }
                source = str(effective.get("source") or ("project" if gate_id in overrides else "default"))
            else:
                values = copy.deepcopy(defaults)
                override = overrides.get(gate_id) if isinstance(overrides.get(gate_id), dict) else None
                if override:
                    if "enabled" in override:
                        values["enabled"] = bool(override["enabled"])
                    if "tier" in override:
                        values["tier"] = str(override["tier"])
                    if "hard_gate" in override:
                        values["hard_gate"] = bool(override["hard_gate"])
                    if isinstance(override.get("params"), dict):
                        values["params"].update(override["params"])
                    source = self._scope_source
                else:
                    source = "default"
            self._values[gate_id] = values
        self.custom_section.setVisible(self.project_mode)
        self._rebuild_rows()
        self._refresh_custom_list()
        self._plan_id = ""
        self.preview_label.setVisible(False)
        self.preview_label.setText("")
        self.approve_button.setVisible(False)
        self.apply_button.setEnabled(False)
        preset_text = str((overview.get("effective") or {}).get("preset") or preset)
        extra = ""
        if self.project_mode:
            count = len((overview.get("effective") or {}).get("gates") or [])
            extra = tr("gates.summary.project", count=count)
        elif self.scope == "workspace":
            extra = tr("gates.summary.workspace", count=len(self._gates))
        else:
            extra = tr("gates.summary.global", count=len(self._gates))
        self.summary_label.setText(tr("gates.summary", preset=preset_text, detail=extra))
        if not preserve_status:
            self._set_status("", error=False)

    def _make_divider(self) -> QFrame:
        line = QFrame(self._rows_host)
        line.setObjectName("gatesDivider")
        line.setFrameShape(QFrame.Shape.HLine)
        line.setFixedHeight(1)
        return line

    def _add_header_widget(self, widget: QWidget, group: str, stack: str) -> None:
        self._rows_layout.insertWidget(self._rows_layout.count() - 1, widget)
        if stack:
            self._stack_widgets.setdefault((group, stack), []).append(widget)
        else:
            self._group_widgets.setdefault(group, []).append(widget)

    def _ordered_sections(self) -> list[tuple[str, dict[str, list[dict[str, Any]]]]]:
        buckets: dict[str, dict[str, list[dict[str, Any]]]] = {}
        for gate in self._gates:
            group = str(gate.get("group") or gate.get("domain") or "common")
            stacks = [str(s) for s in (gate.get("stacks") or []) if str(s)]
            if group == "common" or not stacks:
                stack = ""
            else:
                stack = sorted(stacks, key=lambda s: (STACK_ORDER.index(s) if s in STACK_ORDER else 99, s))[0]
            buckets.setdefault(group, {}).setdefault(stack, []).append(gate)
        group_order = sorted(
            buckets,
            key=lambda g: (GROUP_ORDER.index(g) if g in GROUP_ORDER else 99, g),
        )
        sections: list[tuple[str, dict[str, list[dict[str, Any]]]]] = []
        for group in group_order:
            stacks = buckets[group]
            ordered_stacks = sorted(
                stacks,
                key=lambda s: (0, s) if not s else (1, STACK_ORDER.index(s) if s in STACK_ORDER else 99, s),
            )
            sections.append((group, {stack: stacks[stack] for stack in ordered_stacks}))
        return sections

    def _add_section_header(self, group: str, stack: str, count: int = 0) -> None:
        header = QWidget(self._rows_host)
        row_layout = QHBoxLayout(header)
        row_layout.setContentsMargins(4, 8 if not stack else 4, 4, 2)
        row_layout.setSpacing(6)
        if stack:
            key = f"gates.stack.{stack}"
            label = make_label(
                tr(key),
                "label_medium",
                color=M3["on_surface_variant"],
                parent=header,
            )
            label.setObjectName("gatesStackHeader")
            label.setProperty("stack", stack)
            row_layout.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
            row_layout.addWidget(
                make_label(str(count), "body_small", color=M3["on_surface_variant"], parent=header),
                0,
                Qt.AlignmentFlag.AlignVCenter,
            )
            row_layout.addStretch(1)
            self._header_labels.append((label, key))
            self._add_header_widget(header, group, stack)
            divider = self._make_divider()
            divider.setProperty("dividerScope", "stack")
            self._add_header_widget(divider, group, stack)
            return
        key = f"gates.group.{group}"
        label = make_label(tr(key), "title_small", parent=header)
        label.setObjectName("gatesGroupHeader")
        label.setProperty("group", group)
        row_layout.addWidget(label, 0, Qt.AlignmentFlag.AlignVCenter)
        row_layout.addWidget(
            make_label(tr("gates.count", count=count), "body_small", color=M3["on_surface_variant"], parent=header),
            0,
            Qt.AlignmentFlag.AlignVCenter,
        )
        row_layout.addStretch(1)
        self._header_labels.append((label, key))
        self._add_header_widget(header, group, stack)
        divider = self._make_divider()
        divider.setProperty("dividerScope", "group")
        self._add_header_widget(divider, group, stack)

    def _rebuild_rows(self) -> None:
        while self._rows_layout.count() > 1:
            item = self._rows_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._rows = {}
        self._gate_sections = {}
        self._group_widgets = {}
        self._stack_widgets = {}
        self._header_labels = []
        custom_ids = {str(c.get("id")) for c in self._custom_gates}
        for group, stacks in self._ordered_sections():
            group_count = sum(len(gates) for gates in stacks.values())
            self._add_section_header(group, "", group_count)
            for stack, gates in stacks.items():
                if stack:
                    self._add_section_header(group, stack, len(gates))
                for gate in gates:
                    gate_id = str(gate["id"])
                    self._gate_sections[gate_id] = (group, stack)
                    source = "custom" if gate_id in custom_ids else self._source_for(gate_id)
                    row = GateRowWidget(gate, self._values.get(gate_id, default_gate_state(gate)), source, self._rows_host, self._gate_changed, self._edit_params, self._show_gate_info, combo_size=self._combo_size)
                    self._rows_layout.insertWidget(self._rows_layout.count() - 1, row)
                    self._rows[gate_id] = row
        self._apply_filter()

    def _refresh_custom_list(self) -> None:
        self.custom_list.clear()
        for gate in self._custom_gates:
            label = f"{gate.get('id')} · {gate.get('title') or ''} · {'enabled' if gate.get('enabled', True) else 'disabled'}"
            item = QListWidgetItem(label)
            item.setToolTip(label)
            item.setData(Qt.ItemDataRole.UserRole, str(gate.get("id") or ""))
            self.custom_list.addItem(item)

    def _gate_changed(self, gate_id: str, values: dict[str, Any]) -> None:
        self._values[gate_id] = copy.deepcopy(values)
        self._edited.add(gate_id)
        row = self._rows.get(gate_id)
        if row is not None:
            row.set_source(self._scope_source)
        self._invalidate_preview()

    def _config_changed(self, *_args: object) -> None:
        self._invalidate_preview()

    def _invalidate_preview(self) -> None:
        self._plan_id = ""
        self.apply_button.setEnabled(False)
        self.approve_button.setVisible(False)
        self.preview_label.setVisible(False)

    def _apply_filter(self) -> None:
        text = self.search_field.text().strip()
        group = str(self.group_combo.currentData() or "all")
        visible_groups: set[str] = set()
        visible_stacks: set[tuple[str, str]] = set()
        for gate_id, row in self._rows.items():
            visible = row.matches(text, group)
            row.setVisible(visible)
            if visible:
                section = self._gate_sections.get(gate_id, ("", ""))
                visible_groups.add(section[0])
                if section[1]:
                    visible_stacks.add(section)
        for key, widgets in self._group_widgets.items():
            show = key in visible_groups
            for widget in widgets:
                widget.setVisible(show)
        for key, widgets in self._stack_widgets.items():
            show = key in visible_stacks
            for widget in widgets:
                widget.setVisible(show)

    def _edit_params(self, gate_id: str) -> None:
        gate = self._by_id.get(gate_id)
        row = self._rows.get(gate_id)
        if gate is None or row is None:
            return
        dialog = GatesParamsDialog(self, gate.get("parameters") or [], self._values.get(gate_id, {}).get("params"))
        if dialog.exec() == GatesParamsDialog.DialogCode.Accepted:
            values = row.state()
            values["params"] = dialog.values()
            row.set_state(values)
            self._gate_changed(gate_id, values)

    def _show_gate_info(self, gate_id: str) -> None:
        gate = self._by_id.get(gate_id)
        if gate is None:
            return
        dialog = GateInfoDialog(self, gate)
        dialog.open()

    def _emit_preview(self) -> None:
        self._invalidate_preview()
        self.preview_requested.emit(self.to_config())

    def to_config(self) -> dict[str, Any]:
        preset = str(self.preset_combo.currentData() or "standard")
        auto_detect = self.auto_detect_check.isChecked()
        config: dict[str, Any] = {"schema_version": 1, "preset": preset, "auto_detect": auto_detect, "gates": {}}
        if self.project_mode:
            config = copy.deepcopy(self._base_config) if isinstance(self._base_config, dict) else config
            config.setdefault("schema_version", 1)
            config["preset"] = preset
            config["auto_detect"] = auto_detect
            config["custom_gates"] = copy.deepcopy(self._custom_gates)
        custom_ids = {str(c.get("id")) for c in self._custom_gates}
        gates: dict[str, Any] = {}
        for gate_id in sorted(self._edited):
            if gate_id in custom_ids:
                continue
            gate = self._by_id.get(gate_id)
            if gate is None:
                continue
            values = self._values.get(gate_id) or default_gate_state(gate)
            gates[gate_id] = {
                "enabled": bool(values.get("enabled")),
                "tier": str(values.get("tier") or "normal"),
                "hard_gate": bool(values.get("hard_gate")),
                "params": copy.deepcopy(values.get("params") or {}),
            }
        config["gates"] = gates
        return config

    def set_preview(self, payload: dict[str, Any]) -> None:
        self._set_busy(False)
        self._plan_id = str(payload.get("plan_id") or "") if str(payload.get("status")) == "preview" else ""
        self.progress_bar.setVisible(False)
        lines: list[str] = []
        status = str(payload.get("status") or "")
        diagnostics = payload.get("diagnostics") or []
        errors = payload.get("errors") or []
        for item in errors:
            lines.append(str(item))
        for item in diagnostics:
            if isinstance(item, dict):
                message = str(item.get("message") or item.get("code") or "")
                if message:
                    lines.append(message)
        high_risk = payload.get("high_risk") or []
        for entry in high_risk:
            if isinstance(entry, dict):
                lines.append(tr("gates.preview.high_risk", gate=entry.get("gate_id"), reasons="; ".join(str(x) for x in entry.get("reasons", []))))
        if status == "preview":
            actions = (payload.get("plan") or {}).get("actions") or []
            if actions:
                for action in actions:
                    if isinstance(action, dict):
                        lines.insert(0, tr("gates.preview.action", kind=action.get("kind"), target=action.get("target"), reason=action.get("reason", "")))
            else:
                lines.insert(0, tr("gates.preview.noop"))
        blocked_approval = any(isinstance(d, dict) and d.get("code") == "gates.approval-required" for d in diagnostics) or any(
            "gates.approval-required" in str(item) for item in errors
        )
        self.approve_button.setVisible(bool(high_risk and blocked_approval))
        self.preview_label.setText("\n".join(lines) if lines else tr("gates.preview.noop"))
        self.preview_label.setVisible(True)
        if status == "preview":
            self._set_status(tr("gates.preview.ready"), error=False)
        elif blocked_approval:
            self._set_status(tr("gates.preview.approval_required"), error=True)
        else:
            self._set_status(tr("gates.preview.blocked"), error=True)
        self.apply_button.setEnabled(bool(self._plan_id) and not self._busy)
        self.apply_button.setVisible(True)

    def plan_id(self) -> str:
        return self._plan_id

    def set_applied(self, payload: dict[str, Any]) -> None:
        self._set_busy(False)
        self._plan_id = ""
        self.apply_button.setEnabled(False)
        self.approve_button.setVisible(False)
        ok = str(payload.get("status") or "") == "ok"
        self._set_status(
            tr("gates.applied") if ok else tr("gates.apply_failed", error="; ".join(str(e) for e in (payload.get("errors") or []))),
            error=not ok,
        )
        self.preview_label.setVisible(False)

    # ── custom gates ──────────────────────────────────────────────────────
    def custom_gates(self) -> list[dict[str, Any]]:
        return [copy.deepcopy(item) for item in self._custom_gates]

    def set_custom_gates(self, gates: list[dict[str, Any]]) -> None:
        self._custom_gates = [copy.deepcopy(item) for item in gates if isinstance(item, dict)]
        self._refresh_custom_list()
        self._invalidate_preview()

    def _selected_custom_id(self) -> str:
        item = self.custom_list.currentItem()
        return str(item.data(Qt.ItemDataRole.UserRole) or "") if item is not None else ""

    def _edit_selected_custom(self) -> None:
        gate_id = self._selected_custom_id()
        if gate_id:
            self.custom_edit_requested.emit(gate_id)

    def _delete_selected_custom(self) -> None:
        gate_id = self._selected_custom_id()
        if gate_id:
            self.custom_delete_requested.emit(gate_id)

    def retranslate(self) -> None:
        self.preset_label.setText(tr("gates.field.preset"))
        self.auto_detect_check.setText(tr("gates.field.auto_detect"))
        self.search_field.setPlaceholderText(tr("gates.filter.search_placeholder"))
        for index in range(self.group_combo.count()):
            code = str(self.group_combo.itemData(index) or "all")
            self.group_combo.setItemText(index, tr(f"gates.group.{code}"))
        for row in self._rows.values():
            row.retranslate()
        for label, key in self._header_labels:
            label.setText(tr(key))
        self._refresh_custom_list()
