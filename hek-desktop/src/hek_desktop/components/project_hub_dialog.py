"""Project operations hub dialog.

The home page selects a project directory and opens this dialog.  Every
project and workspace operation is exposed as a dialog entry instead of
navigating to standalone pages.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from ..i18n import language_manager, tr
from ..theme import M3
from ..ui.style import apply_style, make_button, make_label, set_label_color
from ..ui.widgets import MaterialComboBox


_PROJECT_ACTIONS: tuple[str, ...] = (
    "init",
    "upgrade",
    "reinstall",
    "uninstall",
    "migrate",
    "gates",
    "git",
    "maintenance",
    "details",
)
_WORKSPACE_ACTIONS: tuple[str, ...] = (
    "board",
    "workspace_settings",
    "global_settings",
)


class ProjectHubDialog(QDialog):
    """Modal project operations hub; emits intent signals only."""

    refresh_requested = Signal()
    action_requested = Signal(str)
    project_changed = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("projectHubDialog")
        self.setModal(False)
        self.setMinimumSize(760, 620)
        apply_style(self)

        self._projects: list[dict[str, Any]] = []
        self._selected_path = ""
        self._busy = False
        self._has_project = False
        self._hek_version = ""
        self._upgrade_available = False
        self._migration_required = False
        self._workspace_name = ""
        self._workspace_path = ""
        self._action_buttons: dict[str, Any] = {}
        self._action_specs = {
            "init": ("hub.action.init", "primary"),
            "upgrade": ("hub.action.upgrade", "tonal"),
            "reinstall": ("hub.action.reinstall", "outlined"),
            "uninstall": ("hub.action.uninstall", "outlined"),
            "migrate": ("hub.action.migrate", "tonal"),
            "gates": ("hub.action.gates", "outlined"),
            "git": ("hub.action.git", "outlined"),
            "maintenance": ("hub.action.maintenance", "outlined"),
            "details": ("hub.action.details", "ghost"),
            "board": ("hub.action.board", "outlined"),
            "workspace_settings": ("hub.action.workspace_settings", "outlined"),
            "global_settings": ("hub.action.global_settings", "ghost"),
        }

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 22, 24, 20)
        root.setSpacing(12)

        self.heading_label = make_label("", "headline_small", parent=self)
        root.addWidget(self.heading_label)
        self.subtitle_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        root.addWidget(self.subtitle_label)

        selector_row = QHBoxLayout()
        selector_row.setContentsMargins(0, 0, 0, 0)
        selector_row.setSpacing(8)
        self.project_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=self
        )
        selector_row.addWidget(self.project_label, 0, Qt.AlignmentFlag.AlignVCenter)
        self.project_combo = MaterialComboBox(self)
        self.project_combo.setObjectName("hubProjectCombo")
        self.project_combo.setMinimumWidth(360)
        self.project_combo.currentIndexChanged.connect(self._on_project_index_changed)
        selector_row.addWidget(self.project_combo, 1, Qt.AlignmentFlag.AlignVCenter)
        self.refresh_button = make_button(
            "",
            "ghost",
            self.refresh_requested.emit,
            parent=self,
            object_name="hubRefreshButton",
        )
        selector_row.addWidget(self.refresh_button, 0, Qt.AlignmentFlag.AlignVCenter)
        root.addLayout(selector_row)

        self.status_label = make_label("", "body_small", parent=self, wrap=True)
        root.addWidget(self.status_label)

        self.loading_label = make_label(
            "", "body_medium", color=M3["on_surface_variant"], parent=self, wrap=True
        )
        self.loading_label.setVisible(False)
        root.addWidget(self.loading_label)

        self.error_label = make_label("", "body_medium", color=M3["error"], parent=self, wrap=True)
        self.error_label.setVisible(False)
        root.addWidget(self.error_label)

        self.body = QWidget(self)
        body_layout = QVBoxLayout(self.body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.setSpacing(12)

        self.project_card = QFrame(self.body)
        self.project_card.setObjectName("card")
        project_layout = QVBoxLayout(self.project_card)
        project_layout.setContentsMargins(18, 14, 18, 16)
        project_layout.setSpacing(10)
        self.project_section_label = make_label("", "title_medium", parent=self.project_card)
        project_layout.addWidget(self.project_section_label)
        project_grid = QGridLayout()
        project_grid.setContentsMargins(0, 0, 0, 0)
        project_grid.setHorizontalSpacing(8)
        project_grid.setVerticalSpacing(8)
        for index, action in enumerate(_PROJECT_ACTIONS):
            key, variant = self._action_specs[action]
            button = make_button(
                tr(key),
                variant,
                lambda _checked=False, a=action: self.action_requested.emit(a),
                parent=self.project_card,
                object_name=f"hubAction_{action}",
            )
            project_grid.addWidget(button, index // 3, index % 3)
            self._action_buttons[action] = button
        project_layout.addLayout(project_grid)
        body_layout.addWidget(self.project_card)

        self.workspace_card = QFrame(self.body)
        self.workspace_card.setObjectName("card")
        workspace_layout = QVBoxLayout(self.workspace_card)
        workspace_layout.setContentsMargins(18, 14, 18, 16)
        workspace_layout.setSpacing(10)
        self.workspace_section_label = make_label("", "title_medium", parent=self.workspace_card)
        workspace_layout.addWidget(self.workspace_section_label)
        workspace_grid = QGridLayout()
        workspace_grid.setContentsMargins(0, 0, 0, 0)
        workspace_grid.setHorizontalSpacing(8)
        workspace_grid.setVerticalSpacing(8)
        for index, action in enumerate(_WORKSPACE_ACTIONS):
            key, variant = self._action_specs[action]
            button = make_button(
                tr(key),
                variant,
                lambda _checked=False, a=action: self.action_requested.emit(a),
                parent=self.workspace_card,
                object_name=f"hubAction_{action}",
            )
            workspace_grid.addWidget(button, index // 2, index % 2)
            self._action_buttons[action] = button
        workspace_layout.addLayout(workspace_grid)
        body_layout.addWidget(self.workspace_card)
        body_layout.addStretch(1)
        root.addWidget(self.body, 1)

        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.addStretch(1)
        self.close_button = make_button(
            "", "ghost", self.reject, parent=self, object_name="hubCloseButton"
        )
        actions.addWidget(self.close_button)
        root.addLayout(actions)

        self.retranslate()
        language_manager.language_changed.connect(self.retranslate)

    # ── public state ──────────────────────────────────────────────────────
    @property
    def action_buttons(self) -> dict[str, Any]:
        return dict(self._action_buttons)

    def action_button(self, action: str) -> Any:
        return self._action_buttons[action]

    def current_project_path(self) -> str:
        data = self.project_combo.currentData()
        if isinstance(data, str) and data:
            return data
        return self._selected_path

    def set_loading(self, message: str = "") -> None:
        self._busy = True
        self.status_label.setText("")
        self.loading_label.setText(message or tr("hub.loading"))
        self.loading_label.setVisible(True)
        self.error_label.setVisible(False)
        self.body.setVisible(False)
        self._sync_actions()

    def set_error(self, message: str) -> None:
        self._busy = False
        self.status_label.setText("")
        self.loading_label.setVisible(False)
        self.error_label.setText(str(message or tr("common.unknown_error")))
        self.error_label.setVisible(True)
        self.body.setVisible(False)
        self._sync_actions()

    def set_scope(
        self,
        *,
        workspace_name: str,
        workspace_path: str,
        projects: list[dict[str, Any]],
        selected_path: str = "",
    ) -> None:
        self._projects = [dict(item) for item in projects if isinstance(item, dict)]
        self.project_combo.blockSignals(True)
        self.project_combo.clear()
        for item in self._projects:
            path = str(item.get("path") or "")
            if not path:
                continue
            name = str(item.get("name") or path)
            self.project_combo.addItem(name, path)
        wanted = str(selected_path or "")
        if not wanted and self._projects:
            wanted = str(self._projects[0].get("path") or "")
        index = self.project_combo.findData(wanted) if wanted else -1
        if index >= 0:
            self.project_combo.setCurrentIndex(index)
        elif self.project_combo.count():
            self.project_combo.setCurrentIndex(0)
        self.project_combo.blockSignals(False)
        self._selected_path = self.current_project_path()
        self._workspace_name = str(workspace_name or "")
        self._workspace_path = str(workspace_path or "")
        self._has_project = bool(self.project_combo.count())
        self._busy = False
        self.loading_label.setVisible(False)
        self.error_label.setVisible(False)
        self.body.setVisible(True)
        self.project_combo.setVisible(self.project_combo.count() > 1)
        self.retranslate()

    def set_project_status(
        self,
        *,
        hek_version: str | None,
        upgrade_available: bool = False,
        migration_required: bool = False,
        has_project: bool | None = None,
    ) -> None:
        self._hek_version = str(hek_version or "")
        self._upgrade_available = bool(upgrade_available)
        self._migration_required = bool(migration_required)
        if has_project is not None:
            self._has_project = bool(has_project)
        self._selected_path = self.current_project_path()
        self._render_status()
        self._sync_actions()

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        self._sync_actions()

    # ── internals ─────────────────────────────────────────────────────────
    def _on_project_index_changed(self, _index: int) -> None:
        self._selected_path = self.current_project_path()
        self.project_changed.emit(self._selected_path)

    def _render_status(self) -> None:
        if not self._has_project:
            self.status_label.setText(tr("hub.no_projects"))
            set_label_color(self.status_label, M3["on_surface_variant"])
            return
        if self._hek_version:
            if self._upgrade_available:
                text = tr("hub.status_upgrade_available", version=self._hek_version)
            else:
                text = tr("hub.status_initialized", version=self._hek_version)
            set_label_color(self.status_label, M3["primary"])
        else:
            text = tr("hub.status_not_initialized")
            set_label_color(self.status_label, M3["on_surface_variant"])
        path = self._selected_path or "-"
        self.status_label.setText(f"{text} · {path}")

    def _sync_actions(self) -> None:
        initialized = bool(getattr(self, "_hek_version", "")) and self._has_project
        enabled_base = self._has_project and not self._busy
        visibility = {
            "init": not initialized,
            "upgrade": initialized,
            "reinstall": initialized,
            "uninstall": initialized,
            "migrate": bool(getattr(self, "_migration_required", False)) and self._has_project,
            "gates": True,
            "git": True,
            "maintenance": True,
            "details": True,
            "board": True,
            "workspace_settings": True,
            "global_settings": True,
        }
        for action, button in self._action_buttons.items():
            button.setVisible(visibility.get(action, True))
            if action in ("global_settings", "workspace_settings", "board"):
                enabled = not self._busy
            elif action == "details":
                enabled = not self._busy
            elif action == "upgrade":
                enabled = enabled_base and bool(getattr(self, "_upgrade_available", False))
            elif action == "migrate":
                enabled = enabled_base and bool(getattr(self, "_migration_required", False))
            elif action in ("gates",):
                enabled = enabled_base and initialized
            else:
                enabled = enabled_base
            button.setEnabled(enabled)
        self.refresh_button.setEnabled(not self._busy)
        self.project_combo.setEnabled(self._has_project and not self._busy and self.project_combo.count() > 1)

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("hub.title"))
        self.heading_label.setText(
            tr("hub.title_named", name=getattr(self, "_workspace_name", "") or "-")
        )
        self.subtitle_label.setText(tr("hub.subtitle"))
        self.project_label.setText(tr("hub.project_label"))
        self.refresh_button.setText(tr("hub.refresh"))
        self.project_section_label.setText(tr("hub.section_project"))
        self.workspace_section_label.setText(tr("hub.section_workspace"))
        self.close_button.setText(tr("common.close"))
        for action, (key, _variant) in self._action_specs.items():
            button = self._action_buttons.get(action)
            if button is not None:
                button.setText(tr(key))
        self._render_status()
        self._sync_actions()


__all__ = ["ProjectHubDialog"]
