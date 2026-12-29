"""Global settings section: application preferences, font and language selector."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import LANGUAGES, tr
from ...services.agent_language import AGENT_LANGUAGES
from ...theme import (
    FONT_OPTIONS,
    FONT_SCALE_ORDER,
    M3,
    THEMES,
    TIER_LABEL_KEYS,
    available_font_codes,
    font_manager,
)
from ...ui import metrics
from ...ui.style import make_label
from ...ui.widgets import MaterialComboBox


def font_option_label(code: str) -> str:
    """Localized label for a font option code (including ``auto``)."""
    option = FONT_OPTIONS.get(code)
    return tr(option.label_key) if option is not None else tr("settings.font_auto")


def font_scale_label(code: str) -> str:
    """Localized label for a font size scale mode."""
    return tr(f"settings.font_scale.{code}")


class GlobalSettingsSection(QWidget):
    language_selected = Signal(str)
    agent_language_selected = Signal(str)
    theme_selected = Signal(str)
    font_selected = Signal(str)
    font_scale_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._syncing_language = False
        self._syncing_agent_language = False
        self._syncing_theme = False
        self._syncing_font = False
        self._syncing_font_scale = False

        layout = QVBoxLayout(self)
        metrics.margins(layout, 24, 16, 24, 24)
        metrics.spacing(layout, 12)

        self.heading_label = make_label(tr("settings.global_heading"), "title_medium", parent=self)
        layout.addWidget(self.heading_label)

        card = QFrame(self)
        card.setObjectName("card")
        metrics.max_width(card, 680)
        card_layout = QVBoxLayout(card)
        metrics.margins(card_layout, 20, 16, 20, 16)
        metrics.spacing(card_layout, 10)

        self.preferences_title = make_label(
            tr("settings.card_preferences"), "title_small", parent=card
        )
        card_layout.addWidget(self.preferences_title)

        language_row = QHBoxLayout()
        language_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(language_row, 12)
        self.language_label = make_label(tr("settings.language"), "body_small", parent=card)
        language_row.addWidget(self.language_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.language_combo = MaterialComboBox(card, size="medium")
        self.language_combo.setObjectName("settingsLanguageCombo")
        metrics.fixed_width(self.language_combo, 260)
        for code, label in LANGUAGES:
            self.language_combo.addItem(label, code)
        self.language_combo.currentIndexChanged.connect(self._on_language_changed)
        language_row.addWidget(self.language_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        card_layout.addLayout(language_row)

        agent_language_row = QHBoxLayout()
        agent_language_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(agent_language_row, 12)
        self.agent_language_label = make_label(
            tr("settings.agent_language"), "body_small", parent=card
        )
        agent_language_row.addWidget(
            self.agent_language_label, 1, Qt.AlignmentFlag.AlignVCenter
        )
        self.agent_language_combo = MaterialComboBox(card, size="medium")
        self.agent_language_combo.setObjectName("settingsAgentLanguageCombo")
        metrics.fixed_width(self.agent_language_combo, 260)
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
        metrics.spacing(theme_row, 12)
        self.theme_label = make_label(tr("settings.theme"), "body_small", parent=card)
        theme_row.addWidget(self.theme_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.theme_combo = MaterialComboBox(card, size="medium")
        self.theme_combo.setObjectName("settingsThemeCombo")
        metrics.fixed_width(self.theme_combo, 260)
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

        font_card = QFrame(self)
        font_card.setObjectName("card")
        metrics.max_width(font_card, 680)
        font_layout = QVBoxLayout(font_card)
        metrics.margins(font_layout, 20, 16, 20, 16)
        metrics.spacing(font_layout, 10)

        self.font_title = make_label(tr("settings.card_font"), "title_small", parent=font_card)
        font_layout.addWidget(self.font_title)

        font_row = QHBoxLayout()
        font_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(font_row, 12)
        self.font_label = make_label(tr("settings.font"), "body_small", parent=font_card)
        font_row.addWidget(self.font_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.font_combo = MaterialComboBox(font_card, size="medium")
        self.font_combo.setObjectName("settingsFontCombo")
        metrics.fixed_width(self.font_combo, 260)
        for code in available_font_codes():
            self.font_combo.addItem(font_option_label(code), code)
        self.font_combo.currentIndexChanged.connect(self._on_font_changed)
        font_row.addWidget(self.font_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        font_layout.addLayout(font_row)

        font_size_row = QHBoxLayout()
        font_size_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(font_size_row, 12)
        self.font_size_label = make_label(tr("settings.font_size"), "body_small", parent=font_card)
        font_size_row.addWidget(self.font_size_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.font_scale_combo = MaterialComboBox(font_card, size="medium")
        self.font_scale_combo.setObjectName("settingsFontScaleCombo")
        metrics.fixed_width(self.font_scale_combo, 260)
        for code in FONT_SCALE_ORDER:
            self.font_scale_combo.addItem(font_scale_label(code), code)
        self.font_scale_combo.currentIndexChanged.connect(self._on_font_scale_changed)
        font_size_row.addWidget(self.font_scale_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        font_layout.addLayout(font_size_row)

        self.font_info_label = make_label(
            "",
            "body_small",
            color=M3["on_surface_variant"],
            parent=font_card,
            wrap=True,
        )
        font_layout.addWidget(self.font_info_label)
        self.sync_font_info()

        layout.addWidget(card)
        layout.addWidget(font_card)
        layout.addStretch(1)

    # ── font ──────────────────────────────────────────────────────────────
    def sync_font(self, code: str) -> None:
        available = available_font_codes()
        for existing in list(range(self.font_combo.count())):
            current_code = str(self.font_combo.itemData(existing) or "")
            if current_code not in available:
                self.font_combo.removeItem(existing)
        for available_code in available:
            if self.font_combo.findData(available_code) < 0:
                self.font_combo.addItem(font_option_label(available_code), available_code)
        index = self.font_combo.findData(code)
        if index < 0:
            index = 0
        self._syncing_font = True
        self.font_combo.setCurrentIndex(index)
        self._syncing_font = False
        self.sync_font_info()

    def sync_font_scale(self, code: str) -> None:
        index = self.font_scale_combo.findData(code)
        if index < 0:
            index = 0
        self._syncing_font_scale = True
        self.font_scale_combo.setCurrentIndex(index)
        self._syncing_font_scale = False
        self.sync_font_info()

    def sync_font_info(self) -> None:
        resolved = font_manager.resolve()
        profile = resolved.profile
        mode = str(self.font_combo.currentData() or "auto")
        font_code = profile.recommended_font if mode == "auto" else mode
        self.font_info_label.setText(
            tr(
                "settings.font_info",
                width=profile.width,
                height=profile.height,
                tier=tr(TIER_LABEL_KEYS.get(profile.tier, "settings.font_tier.standard")),
                font=font_option_label(font_code),
                percent=int(round(resolved.scale * 100)),
            )
        )

    def _on_font_changed(self, index: int) -> None:
        if self._syncing_font:
            return
        code = self.font_combo.itemData(index)
        if code:
            self.font_selected.emit(str(code))

    def _on_font_scale_changed(self, index: int) -> None:
        if self._syncing_font_scale:
            return
        code = self.font_scale_combo.itemData(index)
        if code:
            self.font_scale_selected.emit(str(code))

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
        self.font_title.setText(tr("settings.card_font"))
        self.font_label.setText(tr("settings.font"))
        for index in range(self.font_combo.count()):
            code = str(self.font_combo.itemData(index) or "")
            self.font_combo.setItemText(index, font_option_label(code))
        self.more_label.setText(tr("settings.more_preferences"))
        self.font_size_label.setText(tr("settings.font_size"))
        for index in range(self.font_scale_combo.count()):
            code = str(self.font_scale_combo.itemData(index) or "")
            self.font_scale_combo.setItemText(index, font_scale_label(code))
        self.sync_font_info()
