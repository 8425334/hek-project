"""Workspace settings dialog: composition of basic/members/preferences sections."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ...i18n import language_manager, tr
from ...ui.style import apply_style, make_label
from .basic_section import BasicInfoSection
from .members_section import MembersSection
from .preferences_section import PreferencesSection

SECTION_KEYS: tuple[str, ...] = (
    "workspace_settings.section_basic",
    "workspace_settings.section_members",
    "workspace_settings.section_preferences",
)


class WorkspaceSettingsDialog(QDialog):
    """Modal workspace settings host; components only emit intent signals."""

    section_changed = Signal(int)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("workspaceSettingsDialog")
        self.setModal(True)
        self.setMinimumSize(900, 660)
        apply_style(self)
        self._workspace_name = ""

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(12)

        self.heading_label = make_label("", "headline_small", parent=self)
        root.addWidget(self.heading_label)

        body = QHBoxLayout()
        body.setContentsMargins(0, 0, 0, 0)
        body.setSpacing(12)

        self.nav = QFrame(self)
        self.nav.setObjectName("settingsNavPanel")
        self.nav.setFixedWidth(190)
        nav_layout = QVBoxLayout(self.nav)
        nav_layout.setContentsMargins(0, 0, 0, 0)
        nav_layout.setSpacing(8)
        self.nav_list = QListWidget(self.nav)
        self.nav_list.setObjectName("settingsSectionList")
        self.nav_list.setFrameShape(QFrame.Shape.NoFrame)
        for key in SECTION_KEYS:
            self.nav_list.addItem(QListWidgetItem(tr(key)))
        self.nav_list.currentRowChanged.connect(self._on_section_changed)
        nav_layout.addWidget(self.nav_list)
        body.addWidget(self.nav)

        self.content_stack = QStackedWidget(self)
        self.basic_section = BasicInfoSection(self)
        self.members_section = MembersSection(self)
        self.preferences_section = PreferencesSection(self)
        self.content_stack.addWidget(self.basic_section)
        self.content_stack.addWidget(self.members_section)
        self.content_stack.addWidget(self.preferences_section)
        body.addWidget(self.content_stack, 1)
        root.addLayout(body, 1)

        self.status_label: QLabel = make_label("", "body_small", parent=self, wrap=True)
        self.status_label.setVisible(False)
        root.addWidget(self.status_label)

        self.nav_list.setCurrentRow(0)
        language_manager.language_changed.connect(self.retranslate)
        self.retranslate()

    # ── state ─────────────────────────────────────────────────────────────
    @property
    def current_section(self) -> int:
        return self.nav_list.currentRow()

    def select_section(self, index: int) -> None:
        if 0 <= index < self.nav_list.count():
            self.nav_list.setCurrentRow(index)

    def set_workspace_name(self, name: str) -> None:
        self._workspace_name = str(name or "")
        self.retranslate()

    def set_status(self, message: str) -> None:
        self.status_label.setText(message)
        self.status_label.setVisible(bool(message))

    def _on_section_changed(self, row: int) -> None:
        if 0 <= row < self.content_stack.count():
            self.content_stack.setCurrentIndex(row)
        self.section_changed.emit(row)

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.setWindowTitle(tr("workspace_settings.title"))
        if self._workspace_name:
            self.heading_label.setText(
                tr("workspace_settings.title_named", name=self._workspace_name)
            )
        else:
            self.heading_label.setText(tr("workspace_settings.title"))
        for row, key in enumerate(SECTION_KEYS):
            item = self.nav_list.item(row)
            if item is not None:
                item.setText(tr(key))
        self.basic_section.retranslate()
        self.members_section.retranslate()
        self.preferences_section.retranslate()
