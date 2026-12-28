"""Settings page (separate stack page with back navigation, not a dialog)."""

from __future__ import annotations

from PySide6.QtCore import QSettings
from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from ..components.settings.gates_section import GatesSettingsSection
from ..components.settings.global_section import GlobalSettingsSection
from ..components.settings.nav import SettingsNav
from ..components.settings.workspace_section import WorkspaceSettingsSection
from ..constants import APPLICATION, ORGANIZATION
from ..i18n import KEY_LANGUAGE, current_language, language_manager, set_language, tr
from ..navigation import Navigator, PageKey
from ..services.agent_language import (
    KEY_AGENT_LANGUAGE,
    current_agent_language,
    set_agent_language,
)
from ..services.gates_service import GatesService
from ..theme import KEY_THEME, current_theme, set_theme, theme_manager
from ..ui.style import apply_style
from .base_page import Page
from .gates_controller import GatesGlobalController


class SettingsPage(Page):
    def __init__(
        self,
        navigator: Navigator,
        settings: QSettings | None = None,
        gates_service: GatesService | None = None,
    ) -> None:
        super().__init__(navigator)
        self.setObjectName("page")
        self._settings = settings if settings is not None else QSettings(ORGANIZATION, APPLICATION)
        self._return_key = PageKey.WORKSPACE_LIST
        self._return_params: dict[str, object] = {}

        self.nav = SettingsNav(self)
        self.back_button = self.nav.back_button
        self.title_label = self.nav.title_label
        self.subtitle_label = None
        self.nav.back_requested.connect(self._go_back)
        self.global_section = GlobalSettingsSection(self)
        self.workspace_section = WorkspaceSettingsSection(self)
        self.gates_section = GatesSettingsSection(self)
        self.gates_service = gates_service or GatesService()
        self.gates_controller = GatesGlobalController(self, self.gates_section, self.gates_service)
        self.global_page = self.global_section
        self.workspace_page = self.workspace_section
        self.gates_page = self.gates_section

        self.content_stack = QStackedWidget(self)
        self.content_stack.addWidget(self.global_section)
        self.content_stack.addWidget(self.workspace_section)
        self.content_stack.addWidget(self.gates_section)
        self.nav.section_changed.connect(self._on_section_changed)
        self.global_section.language_selected.connect(self._on_language_selected)
        self.global_section.agent_language_selected.connect(self._on_agent_language_selected)
        self.global_section.theme_selected.connect(self._on_theme_selected)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.nav)
        body.addWidget(self.content_stack, 1)
        root = QVBoxLayout(self)
        root.setContentsMargins(24, 14, 24, 24)
        root.setSpacing(0)
        root.addLayout(body, 1)

        self.section_list = self.nav.section_list
        self.language_combo = self.global_section.language_combo
        self.agent_language_combo = self.global_section.agent_language_combo
        self.theme_combo = self.global_section.theme_combo
        self.gates_panel = self.gates_section.panel

        self.nav.select_section(0)
        self._sync_language_combo()
        self._sync_agent_language_combo()
        self._sync_theme_combo()
        apply_style(self)
        language_manager.language_changed.connect(self.retranslate)
        theme_manager.theme_changed.connect(self.retranslate)

    # ── lifecycle ─────────────────────────────────────────────────────────
    def on_enter(
        self,
        return_to: object = None,
        return_params: object = None,
        section: object = None,
        **_kwargs: object,
    ) -> None:
        try:
            self._return_key = PageKey(return_to) if return_to is not None else PageKey.WORKSPACE_LIST
        except (TypeError, ValueError):
            self._return_key = PageKey.WORKSPACE_LIST
        self._return_params = dict(return_params) if isinstance(return_params, dict) else {}
        if isinstance(section, int) and 0 <= section < self.content_stack.count():
            self.nav.select_section(section)
        self._sync_language_combo()
        self._sync_agent_language_combo()
        self._sync_theme_combo()
        if self.current_section == 2:
            self.gates_controller.load()
        self.retranslate()

    def _go_back(self) -> None:
        self.navigator.go(self._return_key, **self._return_params)

    # ── language ──────────────────────────────────────────────────────────
    def _sync_language_combo(self) -> None:
        self.global_section.sync_language(current_language())

    def _on_language_selected(self, code: str) -> None:
        if not code or code == current_language():
            return
        self._settings.setValue(KEY_LANGUAGE, code)
        self._settings.sync()
        set_language(code)
        self.retranslate()

    # ── agent working language ────────────────────────────────────────────
    def _sync_agent_language_combo(self) -> None:
        self.global_section.sync_agent_language(current_agent_language())

    def _on_agent_language_selected(self, code: str) -> None:
        if not code or code == current_agent_language():
            return
        self._settings.setValue(KEY_AGENT_LANGUAGE, code)
        self._settings.sync()
        set_agent_language(code)

    # ── theme ─────────────────────────────────────────────────────────────
    def _sync_theme_combo(self) -> None:
        self.global_section.sync_theme(current_theme())

    def _on_theme_selected(self, code: str) -> None:
        if not code or code == current_theme():
            return
        self._settings.setValue(KEY_THEME, code)
        self._settings.sync()
        set_theme(code)

    # ── behaviour ─────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.nav.retranslate()
        self.global_section.retranslate()
        self.workspace_section.retranslate()
        self.gates_section.retranslate()
        self.gates_panel.retranslate()
        self._sync_language_combo()
        self._sync_agent_language_combo()
        self._sync_theme_combo()

    def _on_section_changed(self, row: int) -> None:
        if 0 <= row < self.content_stack.count():
            self.content_stack.setCurrentIndex(row)
        if row == 2:
            self.gates_controller.load()

    @property
    def current_section(self) -> int:
        return self.nav.section_list.currentRow()

    def select_section(self, index: int) -> None:
        self.nav.select_section(index)
