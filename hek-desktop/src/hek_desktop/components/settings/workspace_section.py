"""Workspace settings section: workspace knowledge base management."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QHBoxLayout, QSizePolicy, QVBoxLayout, QWidget

from ...i18n import tr
from ...theme import M3
from ...ui import metrics
from ...ui.style import make_label, make_notice
from ...ui.widgets import MaterialComboBox
from .knowledge_section import KnowledgeSettingsSection


class WorkspaceSettingsSection(QWidget):
    project_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._projects: list[dict[str, str]] = []
        self._syncing = False

        layout = QVBoxLayout(self)
        metrics.margins(layout, 24, 16, 24, 20)
        metrics.spacing(layout, 10)

        self.heading_label = make_label(
            tr("settings.workspace_heading"), "title_medium", parent=self
        )
        layout.addWidget(self.heading_label)
        self.notice_label = make_notice(
            tr("settings.workspace_notice"), "info", self
        )
        layout.addWidget(self.notice_label)

        project_row = QHBoxLayout()
        project_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(project_row, 10)
        self.project_label = make_label(
            tr("settings.workspace_knowledge_project"),
            "label_medium",
            parent=self,
        )
        project_row.addWidget(self.project_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.project_combo = MaterialComboBox(self, size="medium")
        self.project_combo.setObjectName("workspaceKnowledgeProjectCombo")
        self.project_combo.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            self.project_combo.sizePolicy().verticalPolicy(),
        )
        self.project_combo.setMaximumWidth(metrics.px(560))
        self.project_combo.currentIndexChanged.connect(self._on_project_changed)
        project_row.addWidget(self.project_combo, 1, Qt.AlignmentFlag.AlignVCenter)
        project_row.addStretch(1)
        layout.addLayout(project_row)

        self.knowledge_section = KnowledgeSettingsSection(
            self,
            scope="project",
            heading_key="settings.workspace_knowledge_heading",
            hint_key="settings.workspace_knowledge_hint",
            empty_key="settings.workspace_knowledge_empty",
            embedded=True,
        )
        layout.addWidget(self.knowledge_section, 1)

        self.no_project_label = make_label(
            tr("settings.workspace_knowledge_no_project"),
            "body_small",
            color=M3["on_surface_variant"],
            parent=self,
            wrap=True,
            align=Qt.AlignmentFlag.AlignCenter,
        )
        self.no_project_label.setContentsMargins(12, 24, 12, 24)
        self.no_project_label.setVisible(False)
        layout.addWidget(self.no_project_label)
        layout.addStretch(0)

    # ── public API ────────────────────────────────────────────────────────
    def set_projects(
        self,
        projects: list[dict[str, Any]],
        active_path: str = "",
    ) -> str:
        normalized: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in projects or []:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            key = os.path.normcase(os.path.normpath(path))
            if key in seen:
                continue
            seen.add(key)
            normalized.append(
                {
                    "path": path,
                    "name": str(item.get("name") or Path(path).name or path),
                    "workspace": str(item.get("workspace") or ""),
                }
            )
        self._projects = normalized
        self._syncing = True
        try:
            self.project_combo.clear()
            if not normalized:
                self.project_combo.addItem(
                    tr("settings.workspace_knowledge_no_project"), ""
                )
                self.project_combo.setEnabled(False)
                self.knowledge_section.setVisible(False)
                self.no_project_label.setVisible(True)
                return ""
            self.project_combo.setEnabled(True)
            self.knowledge_section.setVisible(True)
            self.no_project_label.setVisible(False)
            selected = 0
            active_norm = (
                os.path.normcase(os.path.normpath(str(active_path)))
                if str(active_path or "").strip()
                else ""
            )
            for index, item in enumerate(normalized):
                workspace = item["workspace"]
                name = item["name"]
                label = f"{workspace} / {name}" if workspace and workspace != name else name
                self.project_combo.addItem(label, item["path"])
                self.project_combo.setItemData(
                    index,
                    f"{name}\n{item['path']}",
                    Qt.ItemDataRole.ToolTipRole,
                )
                if active_norm and os.path.normcase(
                    os.path.normpath(item["path"])
                ) == active_norm:
                    selected = index
            self.project_combo.setCurrentIndex(selected)
        finally:
            self._syncing = False
        return self.selected_project()

    def selected_project(self) -> str:
        return str(self.project_combo.currentData() or "")

    def select_project(self, path: str) -> str:
        target = os.path.normcase(os.path.normpath(str(path or "")))
        if not str(path or "").strip():
            return self.selected_project()
        for index in range(self.project_combo.count()):
            value = str(self.project_combo.itemData(index) or "")
            if value and os.path.normcase(os.path.normpath(value)) == target:
                self._syncing = True
                try:
                    self.project_combo.setCurrentIndex(index)
                finally:
                    self._syncing = False
                return value
        return self.selected_project()

    def set_enabled(self, enabled: bool) -> None:
        if self._projects:
            self.project_combo.setEnabled(bool(enabled))
        self.knowledge_section.setEnabled(bool(enabled))

    # ── internals ─────────────────────────────────────────────────────────
    def _on_project_changed(self, index: int) -> None:
        if self._syncing:
            return
        value = str(self.project_combo.itemData(index) or "")
        self.project_selected.emit(value)

    def retranslate(self, *_args: object) -> None:
        self.heading_label.setText(tr("settings.workspace_heading"))
        self.notice_label.setText(tr("settings.workspace_notice"))
        self.project_label.setText(tr("settings.workspace_knowledge_project"))
        self.no_project_label.setText(
            tr("settings.workspace_knowledge_no_project")
        )
        self.knowledge_section.retranslate()
        if not self._projects:
            self._syncing = True
            try:
                self.project_combo.setItemText(
                    0, tr("settings.workspace_knowledge_no_project")
                )
            finally:
                self._syncing = False


__all__ = ["WorkspaceSettingsSection"]
