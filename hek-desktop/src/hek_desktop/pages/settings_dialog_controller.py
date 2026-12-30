"""Controller for the global settings dialog."""

from __future__ import annotations

from typing import Any, Callable

from PySide6.QtCore import QObject, QSettings, Signal
from PySide6.QtWidgets import QWidget

from ..components.settings_dialog import SettingsDialog
from ..constants import APPLICATION, ORGANIZATION
from ..i18n import KEY_LANGUAGE, current_language, set_language
from ..services.agent_language import (
    KEY_AGENT_LANGUAGE,
    current_agent_language,
    set_agent_language,
)
from ..services.gates_service import GatesService
from ..services.knowledge_service import KnowledgeService
from ..services.skills_service import SkillsService
from ..theme import (
    KEY_FONT,
    KEY_FONT_SCALE,
    KEY_THEME,
    current_theme,
    font_manager,
    normalize_font_mode,
    normalize_font_scale_mode,
    set_font_mode,
    set_font_scale_mode,
    set_theme,
)
from .gates_controller import GatesGlobalController
from .knowledge_controller import KnowledgeController
from .skills_controller import SkillsController


class SettingsDialogController(QObject):
    """Opens the modal SettingsDialog and persists global preferences."""

    skills_changed = Signal()
    create_skill_requested = Signal(str, str)

    def __init__(
        self,
        parent_widget: QWidget,
        settings: QSettings | None = None,
        gates_service: GatesService | None = None,
        knowledge_service: KnowledgeService | None = None,
        workspace_project_provider: Callable[[], list[dict[str, Any]]] | None = None,
        active_project_provider: Callable[[], str] | None = None,
        skills_service: SkillsService | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._settings = settings if settings is not None else QSettings(ORGANIZATION, APPLICATION)
        self._gates_service = gates_service or GatesService()
        self._knowledge_service = knowledge_service or KnowledgeService()
        self._skills_service = skills_service or SkillsService()
        self._workspace_project_provider = workspace_project_provider
        self._active_project_provider = active_project_provider
        self._dialog: SettingsDialog | None = None
        self._gates_controller: GatesGlobalController | None = None
        self._knowledge_controller: KnowledgeController | None = None
        self._workspace_knowledge_controller: KnowledgeController | None = None
        self._skills_controller: SkillsController | None = None

    @property
    def dialog(self) -> SettingsDialog | None:
        return self._dialog

    @property
    def gates_controller(self) -> GatesGlobalController | None:
        return self._gates_controller

    @property
    def knowledge_controller(self) -> KnowledgeController | None:
        return self._knowledge_controller

    @property
    def workspace_knowledge_controller(self) -> KnowledgeController | None:
        return self._workspace_knowledge_controller

    @property
    def skills_controller(self) -> SkillsController | None:
        return self._skills_controller

    def open(self, *, section: int | None = None) -> None:
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            if isinstance(section, int):
                self._dialog.select_section(section)
            return
        dialog = SettingsDialog(self._parent, self._gates_service)
        self._dialog = dialog
        dialog.nav.back_requested.connect(dialog.reject)
        dialog.global_section.language_selected.connect(self._on_language_selected)
        dialog.global_section.agent_language_selected.connect(self._on_agent_language_selected)
        dialog.global_section.theme_selected.connect(self._on_theme_selected)
        dialog.global_section.font_selected.connect(self._on_font_selected)
        dialog.global_section.font_scale_selected.connect(self._on_font_scale_selected)
        dialog.nav.section_changed.connect(self._on_section_changed)
        self._gates_controller = GatesGlobalController(
            dialog, dialog.gates_section, self._gates_service
        )
        self._knowledge_controller = KnowledgeController(
            dialog,
            dialog.knowledge_section,
            self._knowledge_service,
            scope="global",
        )
        self._workspace_knowledge_controller = KnowledgeController(
            dialog,
            dialog.workspace_section.knowledge_section,
            self._knowledge_service,
            scope="project",
            project_root="",
        )
        self._skills_controller = SkillsController(
            dialog,
            dialog.skills_section,
            self._skills_service,
            project_root=self._active_project_path(),
        )
        self._skills_controller.skills_changed.connect(self.skills_changed.emit)
        self._skills_controller.create_skill_requested.connect(
            self.create_skill_requested.emit
        )
        dialog.workspace_section.project_selected.connect(
            self._on_workspace_project_selected
        )
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_finished(d))
        self._sync_combos()
        if isinstance(section, int):
            dialog.select_section(section)
        elif dialog.current_section == 2:
            self._gates_controller.load()
        elif dialog.current_section == 3 and self._knowledge_controller is not None:
            self._knowledge_controller.load()
        elif dialog.current_section == 4 and self._skills_controller is not None:
            self._skills_controller.load()
        elif dialog.current_section == 1:
            self._load_workspace_knowledge()
        dialog.open()

    def close(self) -> None:
        dialog = self._dialog
        if dialog is None:
            return
        dialog.close()
        self._on_dialog_finished(dialog)

    def _on_dialog_finished(self, dialog: SettingsDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None
        if self._gates_controller is not None:
            self._gates_controller.cancel()
            self._gates_controller.setParent(None)
            self._gates_controller.deleteLater()
            self._gates_controller = None
        if self._knowledge_controller is not None:
            self._knowledge_controller.cancel()
            self._knowledge_controller.setParent(None)
            self._knowledge_controller.deleteLater()
            self._knowledge_controller = None
        if self._workspace_knowledge_controller is not None:
            self._workspace_knowledge_controller.cancel()
            self._workspace_knowledge_controller.setParent(None)
            self._workspace_knowledge_controller.deleteLater()
            self._workspace_knowledge_controller = None
        if self._skills_controller is not None:
            self._skills_controller.cancel()
            self._skills_controller.setParent(None)
            self._skills_controller.deleteLater()
            self._skills_controller = None
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _sync_combos(self) -> None:
        dialog = self._dialog
        if dialog is None:
            return
        dialog.global_section.sync_language(current_language())
        dialog.global_section.sync_agent_language(current_agent_language())
        dialog.global_section.sync_theme(current_theme())
        dialog.global_section.sync_font(normalize_font_mode(font_manager.mode))
        dialog.global_section.sync_font_scale(
            normalize_font_scale_mode(font_manager.scale_mode)
        )

    def _on_language_selected(self, code: str) -> None:
        if not code or code == current_language():
            return
        self._settings.setValue(KEY_LANGUAGE, code)
        self._settings.sync()
        set_language(code)
        self._sync_combos()

    def _on_agent_language_selected(self, code: str) -> None:
        if not code or code == current_agent_language():
            return
        self._settings.setValue(KEY_AGENT_LANGUAGE, code)
        self._settings.sync()
        set_agent_language(code)

    def _on_theme_selected(self, code: str) -> None:
        if not code or code == current_theme():
            return
        self._settings.setValue(KEY_THEME, code)
        self._settings.sync()
        set_theme(code)

    def _on_font_selected(self, code: str) -> None:
        mode = normalize_font_mode(code)
        if not mode or mode == font_manager.mode:
            return
        self._settings.setValue(KEY_FONT, mode)
        self._settings.sync()
        set_font_mode(mode)
        dialog = self._dialog
        if dialog is not None:
            dialog.global_section.sync_font(mode)

    def _on_font_scale_selected(self, code: str) -> None:
        mode = normalize_font_scale_mode(code)
        if not mode or mode == font_manager.scale_mode:
            return
        self._settings.setValue(KEY_FONT_SCALE, mode)
        self._settings.sync()
        set_font_scale_mode(mode)
        dialog = self._dialog
        if dialog is not None:
            dialog.global_section.sync_font_scale(mode)

    def _on_section_changed(self, row: int) -> None:
        if row == 1:
            self._load_workspace_knowledge()
        elif row == 2 and self._gates_controller is not None:
            self._gates_controller.load()
        elif row == 3 and self._knowledge_controller is not None:
            self._knowledge_controller.load()
        elif row == 4 and self._skills_controller is not None:
            self._skills_controller.set_project_root(self._active_project_path())
            self._skills_controller.load()

    def _workspace_projects(self) -> list[dict[str, Any]]:
        provider = self._workspace_project_provider
        if not callable(provider):
            return []
        try:
            options = provider()
        except Exception:  # noqa: BLE001 - project picker is best-effort
            return []
        return [dict(item) for item in options or [] if isinstance(item, dict)]

    def _active_project_path(self) -> str:
        provider = self._active_project_provider
        if not callable(provider):
            return ""
        try:
            return str(provider() or "")
        except Exception:  # noqa: BLE001
            return ""

    def _load_workspace_knowledge(self) -> None:
        dialog = self._dialog
        controller = self._workspace_knowledge_controller
        if dialog is None or controller is None:
            return
        projects = self._workspace_projects()
        active = self._active_project_path()
        if active and not any(
            _same_path(active, str(item.get("path") or "")) for item in projects
        ):
            tail = active.replace("\\", "/").rstrip("/").rsplit("/", 1)[-1]
            projects.insert(0, {"path": active, "name": tail or active})
        selected = dialog.workspace_section.set_projects(projects, active)
        if selected:
            controller.set_scope("project", selected)
        else:
            controller.cancel()

    def _on_workspace_project_selected(self, path: str) -> None:
        controller = self._workspace_knowledge_controller
        if controller is None:
            return
        value = str(path or "").strip()
        if value:
            controller.set_scope("project", value)
        else:
            controller.cancel()


def _same_path(left: str, right: str) -> bool:
    if not left or not right:
        return False
    import os

    return os.path.normcase(os.path.normpath(left)) == os.path.normcase(
        os.path.normpath(right)
    )


__all__ = ["SettingsDialogController"]
