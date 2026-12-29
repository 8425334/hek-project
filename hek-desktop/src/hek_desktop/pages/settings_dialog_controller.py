"""Controller for the global settings dialog."""

from __future__ import annotations

from PySide6.QtCore import QObject, QSettings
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


class SettingsDialogController(QObject):
    """Opens the modal SettingsDialog and persists global preferences."""

    def __init__(
        self,
        parent_widget: QWidget,
        settings: QSettings | None = None,
        gates_service: GatesService | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._settings = settings if settings is not None else QSettings(ORGANIZATION, APPLICATION)
        self._gates_service = gates_service or GatesService()
        self._dialog: SettingsDialog | None = None
        self._gates_controller: GatesGlobalController | None = None

    @property
    def dialog(self) -> SettingsDialog | None:
        return self._dialog

    @property
    def gates_controller(self) -> GatesGlobalController | None:
        return self._gates_controller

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
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_finished(d))
        self._sync_combos()
        if isinstance(section, int):
            dialog.select_section(section)
        elif dialog.current_section == 2:
            self._gates_controller.load()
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
        if row == 2 and self._gates_controller is not None:
            self._gates_controller.load()


__all__ = ["SettingsDialogController"]
