"""Step 2 of onboarding: configure agent, tier, unit id and workspace id."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QVBoxLayout, QWidget

from ...i18n import tr
from ...theme import M3
from ...ui import metrics
from ...ui.style import add_clear_action, make_label
from ...ui.widgets import MaterialComboBox


class ConfigureStep(QWidget):
    def __init__(
        self,
        agents: list[tuple[str, str]],
        workspace_id: str,
        unit_id: str,
        parent: QWidget | None = None,
        *,
        projects: list[tuple[str, str]] | None = None,
        default_primary: str = "",
        initial_agent: str | None = None,
        initial_tier: int | None = None,
    ) -> None:
        super().__init__(parent)
        self._agents = list(agents)
        self._projects = list(projects or [])

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(layout, 12)

        # Row 1: agent + tier
        self._agent_caption = make_label(
            tr("onboarding.configure.agent"), "body_small", color=M3["on_surface_variant"], parent=self
        )
        self.agent_combo = MaterialComboBox(self)
        self.agent_combo.setObjectName("onboardingAgentCombo")
        for agent_id, label in self._agents:
            self.agent_combo.addItem(label, agent_id)
        default_agent = self.agent_combo.findData("claude")
        self.agent_combo.setCurrentIndex(default_agent if default_agent >= 0 else 0)
        if initial_agent:
            requested_agent = self.agent_combo.findData(str(initial_agent))
            if requested_agent >= 0:
                self.agent_combo.setCurrentIndex(requested_agent)

        self._tier_caption = make_label(
            tr("onboarding.configure.tier"), "body_small", color=M3["on_surface_variant"], parent=self
        )
        self.tier_combo = MaterialComboBox(self)
        self.tier_combo.setObjectName("onboardingTierCombo")
        self.tier_combo.addItem(tr("onboarding.tier.light"), 1)
        self.tier_combo.addItem(tr("onboarding.tier.complete"), 2)
        self.tier_combo.setCurrentIndex(self.tier_combo.findData(2))
        if initial_tier is not None:
            requested_tier = self.tier_combo.findData(int(initial_tier))
            if requested_tier >= 0:
                self.tier_combo.setCurrentIndex(requested_tier)

        agent_column = QVBoxLayout()
        agent_column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(agent_column, 4)
        agent_column.addWidget(self._agent_caption)
        agent_column.addWidget(self.agent_combo)
        tier_column = QVBoxLayout()
        tier_column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(tier_column, 4)
        tier_column.addWidget(self._tier_caption)
        tier_column.addWidget(self.tier_combo)
        row1 = QHBoxLayout()
        row1.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(row1, 12)
        row1.addLayout(agent_column, 1)
        row1.addLayout(tier_column, 1)
        layout.addLayout(row1)

        self.primary_caption = make_label(
            tr("onboarding.configure.primary_repo"),
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
        )
        self.primary_combo = MaterialComboBox(self)
        self.primary_combo.setObjectName("onboardingPrimaryCombo")
        for path, name in self._projects:
            self.primary_combo.addItem(name, path)
        if len(self._projects) > 1:
            default_index = self.primary_combo.findData(default_primary)
            self.primary_combo.setCurrentIndex(default_index if default_index >= 0 else 0)
            layout.addWidget(self.primary_caption)
            layout.addWidget(self.primary_combo)
        else:
            self.primary_caption.setVisible(False)
            self.primary_combo.setVisible(False)

        # Row 2: unit id + workspace id
        self._unit_caption = make_label(
            tr("onboarding.configure.unit_id"), "body_small", color=M3["on_surface_variant"], parent=self
        )
        self.unit_field = QLineEdit(unit_id, self)
        self.unit_field.setAccessibleName(tr("onboarding.configure.unit_id"))
        self.unit_clear_action = add_clear_action(self.unit_field, tr("create.clear_tooltip"))

        self._workspace_caption = make_label(
            tr("onboarding.configure.workspace_id"),
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
        )
        self.workspace_field = QLineEdit(workspace_id, self)
        self.workspace_field.setReadOnly(True)
        self.workspace_field.setAccessibleName(tr("onboarding.configure.workspace_id"))

        unit_column = QVBoxLayout()
        unit_column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(unit_column, 4)
        unit_column.addWidget(self._unit_caption)
        unit_column.addWidget(self.unit_field)
        workspace_column = QVBoxLayout()
        workspace_column.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(workspace_column, 4)
        workspace_column.addWidget(self._workspace_caption)
        workspace_column.addWidget(self.workspace_field)
        row2 = QHBoxLayout()
        row2.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(row2, 12)
        row2.addLayout(unit_column, 1)
        row2.addLayout(workspace_column, 1)
        layout.addLayout(row2)

        self.hint_label = make_label(
            tr("onboarding.configure.hint"),
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
        )
        layout.addWidget(self.hint_label)
        layout.addStretch(1)

    def primary_project(self) -> str:
        if len(self._projects) <= 1:
            return ""
        value = self.primary_combo.currentData()
        return str(value) if isinstance(value, str) and value else ""

    def values(self) -> dict[str, object]:
        tier = self.tier_combo.currentData()
        return {
            "tier": int(tier) if tier is not None else 2,
            "agent": self.agent_combo.currentData(),
            "unit_id": self.unit_field.text().strip(),
            "workspace_id": self.workspace_field.text().strip(),
            "primary": True,
        }

    def retranslate(self, *_args: object) -> None:
        self._agent_caption.setText(tr("onboarding.configure.agent"))
        self._tier_caption.setText(tr("onboarding.configure.tier"))
        self._unit_caption.setText(tr("onboarding.configure.unit_id"))
        self._workspace_caption.setText(tr("onboarding.configure.workspace_id"))
        self.hint_label.setText(tr("onboarding.configure.hint"))
        self.primary_caption.setText(tr("onboarding.configure.primary_repo"))
        self.unit_field.setAccessibleName(tr("onboarding.configure.unit_id"))
        self.workspace_field.setAccessibleName(tr("onboarding.configure.workspace_id"))
        self.tier_combo.setItemText(0, tr("onboarding.tier.light"))
        self.tier_combo.setItemText(1, tr("onboarding.tier.complete"))
        self.unit_clear_action.setToolTip(tr("create.clear_tooltip"))
