"""Global settings section: application preferences and language selector."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import LANGUAGES, tr
from ...services.agent_language import AGENT_LANGUAGES
from ...theme import M3, THEMES
from ...ui.style import make_label
from ...ui.widgets import MaterialComboBox


class GlobalSettingsSection(QWidget):
    language_selected = Signal(str)
    agent_language_selected = Signal(str)
    theme_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._syncing_language = False
        self._syncing_agent_language = False
        self._syncing_theme = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 16, 24, 24)
        layout.setSpacing(12)

        self.heading_label = make_label(tr("settings.global_heading"), "title_medium", parent=self)
        layout.addWidget(self.heading_label)

        card = QFrame(self)
        card.setObjectName("card")
        card.setMaximumWidth(680)
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(20, 16, 20, 16)
        card_layout.setSpacing(10)

        self.preferences_title = make_label(
            tr("settings.card_preferences"), "title_small", parent=card
        )
        card_layout.addWidget(self.preferences_title)

        language_row = QHBoxLayout()
        language_row.setContentsMargins(0, 0, 0, 0)
        language_row.setSpacing(12)
        self.language_label = make_label(tr("settings.language"), "body_small", parent=card)
        language_row.addWidget(self.language_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.language_combo = MaterialComboBox(card, size="medium")
        self.language_combo.setObjectName("settingsLanguageCombo")
        self.language_combo.setFixedWidth(260)
        for code, label in LANGUAGES:
            self.language_combo.addItem(label, code)
        self.language_combo.currentIndexChanged.connect(self._on_language_changed)
        language_row.addWidget(self.language_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        card_layout.addLayout(language_row)

        agent_language_row = QHBoxLayout()
        agent_language_row.setContentsMargins(0, 0, 0, 0)
        agent_language_row.setSpacing(12)
        self.agent_language_label = make_label(
            tr("settings.agent_language"), "body_small", parent=card
        )
        agent_language_row.addWidget(
            self.agent_language_label, 1, Qt.AlignmentFlag.AlignVCenter
        )
        self.agent_language_combo = MaterialComboBox(card, size="medium")
        self.agent_language_combo.setObjectName("settingsAgentLanguageCombo")
        self.agent_language_combo.setFixedWidth(260)
        for code in AGENT_LANGUAGES:
            self.agent_language_combo.addItem(tr(f"agent_language.{code}"), code)
        self.agent_language_combo.currentIndexChanged.connect(
            self._on_agent_language_changed
        )
        agent_language_row.addWidget(
            self.agent_language_combo, 0, Qt.AlignmentFlag.AlignVCenter
        )
        card_layout.addLayout(agent_language_row)

        theme_row = QHBoxLayout()
        theme_row.setContentsMargins(0, 0, 0, 0)
        theme_row.setSpacing(12)
        self.theme_label = make_label(tr("settings.theme"), "body_small", parent=card)
        theme_row.addWidget(self.theme_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.theme_combo = MaterialComboBox(card, size="medium")
        self.theme_combo.setObjectName("settingsThemeCombo")
        self.theme_combo.setFixedWidth(260)
        for code in THEMES:
            self.theme_combo.addItem(tr(f"theme.{code}"), code)
        self.theme_combo.currentIndexChanged.connect(self._on_theme_changed)
        theme_row.addWidget(self.theme_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        card_layout.addLayout(theme_row)
        self.more_label = make_label(
            tr("settings.more_preferences"),
            "body_small",
            color=M3["on_surface_variant"],
            parent=card,
            wrap=True,
        )
        card_layout.addWidget(self.more_label)

        layout.addWidget(card)
        layout.addStretch(1)

    # ── theme ─────────────────────────────────────────────────────────────
    def sync_theme(self, code: str) -> None:
        index = self.theme_combo.findData(code)
        if index < 0:
            index = 0
        self._syncing_theme = True
        self.theme_combo.setCurrentIndex(index)
        self._syncing_theme = False

    def _on_theme_changed(self, index: int) -> None:
        if self._syncing_theme:
            return
        code = self.theme_combo.itemData(index)
        if code:
            self.theme_selected.emit(str(code))

    # ── agent working language ────────────────────────────────────────────
    def sync_agent_language(self, code: str) -> None:
        index = self.agent_language_combo.findData(code)
        if index < 0:
            index = 0
        self._syncing_agent_language = True
        self.agent_language_combo.setCurrentIndex(index)
        self._syncing_agent_language = False

    def _on_agent_language_changed(self, index: int) -> None:
        if self._syncing_agent_language:
            return
        code = self.agent_language_combo.itemData(index)
        if code:
            self.agent_language_selected.emit(str(code))

    # ── language ──────────────────────────────────────────────────────────
    def sync_language(self, code: str) -> None:
        index = self.language_combo.findData(code)
        if index < 0:
            index = 0
        self._syncing_language = True
        self.language_combo.setCurrentIndex(index)
        self._syncing_language = False
        self._syncing_theme = False

    def _on_language_changed(self, index: int) -> None:
        if self._syncing_language:
            return
        code = self.language_combo.itemData(index)
        if code:
            self.language_selected.emit(str(code))

    def retranslate(self, *_args: object) -> None:
        self.heading_label.setText(tr("settings.global_heading"))
        self.preferences_title.setText(tr("settings.card_preferences"))
        self.language_label.setText(tr("settings.language"))
        self.agent_language_label.setText(tr("settings.agent_language"))
        for index in range(self.agent_language_combo.count()):
            code = str(self.agent_language_combo.itemData(index) or "")
            self.agent_language_combo.setItemText(
                index, tr(f"agent_language.{code}")
            )
        self.theme_label.setText(tr("settings.theme"))
        for index in range(self.theme_combo.count()):
            code = str(self.theme_combo.itemData(index) or "")
            self.theme_combo.setItemText(index, tr(f"theme.{code}"))
        self.more_label.setText(tr("settings.more_preferences"))
