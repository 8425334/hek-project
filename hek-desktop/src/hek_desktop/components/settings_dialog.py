"""Settings dialog: global preferences, workspace guidance and general gates."""

from __future__ import annotations

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QDialog, QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from ..i18n import language_manager, tr
from ..services.gates_service import GatesService
from ..ui import metrics
from ..ui.style import apply_style
from .settings.gates_section import GatesSettingsSection
from .settings.global_section import GlobalSettingsSection
from .settings.knowledge_section import KnowledgeSettingsSection
from .settings.nav import SettingsNav
from .settings.skills_section import SkillsSettingsSection
from .settings.workspace_section import WorkspaceSettingsSection


class SettingsDialog(QDialog):
    """Modal settings host; components only emit intent signals."""

    def __init__(
        self,
        parent: QWidget | None = None,
        gates_service: GatesService | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("settingsDialog")
        self.setModal(True)
        min_w, min_h = metrics.px(900), metrics.px(640)
        screen = QGuiApplication.primaryScreen()
        if screen is not None:
            available = screen.availableGeometry()
            min_w = min(min_w, max(metrics.px(480), available.width() - metrics.px(48)))
            min_h = min(min_h, max(metrics.px(360), available.height() - metrics.px(48)))
        self.setMinimumSize(min_w, min_h)
        self.resize(min_w, min_h)
        apply_style(self)
        self._gates_service = gates_service or GatesService()

        self.nav = SettingsNav(self)
        self.back_button = self.nav.back_button
        self.title_label = self.nav.title_label
        self.subtitle_label = None
        self.global_section = GlobalSettingsSection(self)
        self.workspace_section = WorkspaceSettingsSection(self)
        self.gates_section = GatesSettingsSection(self)
        self.knowledge_section = KnowledgeSettingsSection(self, scope="global")
        self.skills_section = SkillsSettingsSection(self)
        self.gates_service = self._gates_service
        self.global_page = self.global_section
        self.workspace_page = self.workspace_section
        self.gates_page = self.gates_section
        self.knowledge_page = self.knowledge_section
        self.skills_page = self.skills_section

        self.content_stack = QStackedWidget(self)
        self.content_stack.addWidget(self.global_section)
        self.content_stack.addWidget(self.workspace_section)
        self.content_stack.addWidget(self.gates_section)
        self.content_stack.addWidget(self.knowledge_section)
        self.content_stack.addWidget(self.skills_section)
        self.nav.section_changed.connect(self._on_section_changed)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(0)
        body.addWidget(self.nav)
        body.addWidget(self.content_stack, 1)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)
        root.addLayout(body, 1)

        self.section_list = self.nav.section_list
        self.language_combo = self.global_section.language_combo
        self.agent_language_combo = self.global_section.agent_language_combo
        self.theme_combo = self.global_section.theme_combo
        self.font_combo = self.global_section.font_combo
        self.font_scale_combo = self.global_section.font_scale_combo
        self.gates_panel = self.gates_section.panel

        self.nav.select_section(0)
        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    def _on_section_changed(self, row: int) -> None:
        if 0 <= row < self.content_stack.count():
            self.content_stack.setCurrentIndex(row)

    @property
    def current_section(self) -> int:
        return self.nav.section_list.currentRow()

    def select_section(self, index: int) -> None:
        self.nav.select_section(index)

    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("settings.title"))
        self.nav.retranslate()
        self.global_section.retranslate()
        self.workspace_section.retranslate()
        self.gates_section.retranslate()
        self.knowledge_section.retranslate()
        self.skills_section.retranslate()
        self.gates_panel.retranslate()


__all__ = ["SettingsDialog"]
