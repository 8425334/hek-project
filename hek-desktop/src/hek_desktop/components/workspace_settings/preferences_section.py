"""Workspace-level preferences section: Agent working language and default gates."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout, QWidget

from ...i18n import language_manager, tr
from ...theme import M3
from ...ui.style import make_label
from ...ui.widgets import MaterialComboBox
from ..gates.panel import GatesConfigPanel

AGENT_LANGUAGE_OPTIONS: tuple[str, ...] = ("", "auto", "en", "zh-CN")


class PreferencesSection(QWidget):
    """Agent language override selector + embedded workspace gates panel."""

    agent_language_selected = Signal(str)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._syncing = False
        self._global_language = "auto"
        self._workspace_language = ""

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(14)

        # ── agent language card ───────────────────────────────────────────
        language_card = QFrame(self)
        language_card.setObjectName("card")
        language_layout = QVBoxLayout(language_card)
        language_layout.setContentsMargins(20, 18, 20, 18)
        language_layout.setSpacing(8)
        self.language_title = make_label("", "title_medium", parent=language_card)
        language_layout.addWidget(self.language_title)
        row = QHBoxLayout()
        row.setSpacing(12)
        self.language_label = make_label("", "body_medium", parent=language_card)
        row.addWidget(self.language_label, 1, Qt.AlignmentFlag.AlignVCenter)
        self.agent_language_combo = MaterialComboBox(language_card, size="small")
        self.agent_language_combo.setObjectName("workspaceAgentLanguageCombo")
        self.agent_language_combo.setFixedWidth(280)
        self.agent_language_combo.currentIndexChanged.connect(self._on_changed)
        row.addWidget(self.agent_language_combo, 0, Qt.AlignmentFlag.AlignVCenter)
        language_layout.addLayout(row)
        self.language_hint = make_label("", "body_small", color=M3["on_surface_variant"], parent=language_card, wrap=True)
        language_layout.addWidget(self.language_hint)
        layout.addWidget(language_card)

        # ── workspace default gates card ──────────────────────────────────
        gates_card = QFrame(self)
        gates_card.setObjectName("card")
        gates_layout = QVBoxLayout(gates_card)
        gates_layout.setContentsMargins(20, 18, 20, 18)
        gates_layout.setSpacing(8)
        self.gates_title = make_label("", "title_medium", parent=gates_card)
        gates_layout.addWidget(self.gates_title)
        self.gates_hint = make_label("", "body_small", color=M3["on_surface_variant"], parent=gates_card, wrap=True)
        gates_layout.addWidget(self.gates_hint)
        self.gates_panel = GatesConfigPanel(
            gates_card, project_mode=False, combo_size="small", scope="workspace"
        )
        self.gates_panel.setMinimumHeight(320)
        gates_layout.addWidget(self.gates_panel, 1)
        layout.addWidget(gates_card)

        language_manager.language_changed.connect(self.retranslate)
        self._rebuild_combo()
        self.retranslate()

    # ── state ─────────────────────────────────────────────────────────────
    @property
    def workspace_language(self) -> str:
        return self._workspace_language

    def set_agent_language(self, workspace_language: str, global_language: str = "auto") -> None:
        self._workspace_language = str(workspace_language or "")
        self._global_language = str(global_language or "auto")
        self._rebuild_combo()

    def set_busy(self, busy: bool) -> None:
        self.agent_language_combo.setEnabled(not busy)

    def _rebuild_combo(self) -> None:
        self._syncing = True
        self.agent_language_combo.clear()
        for code in AGENT_LANGUAGE_OPTIONS:
            self.agent_language_combo.addItem(self._option_text(code), code)
        index = self.agent_language_combo.findData(self._workspace_language)
        self.agent_language_combo.setCurrentIndex(max(index, 0))
        self._syncing = False

    def _option_text(self, code: str) -> str:
        if not code:
            global_text = tr(f"agent_language.{self._global_language}")
            return tr("workspace_settings.agent_language_inherit", value=global_text)
        return tr(f"agent_language.{code}")

    def _on_changed(self, index: int) -> None:
        if self._syncing:
            return
        code = str(self.agent_language_combo.itemData(index) or "")
        self._workspace_language = code
        self.agent_language_selected.emit(code)

    # ── i18n ──────────────────────────────────────────────────────────────
    def retranslate(self, *_args: object) -> None:
        self.language_title.setText(tr("workspace_settings.agent_language_title"))
        self.language_label.setText(tr("workspace_settings.pref_agent_language"))
        self.language_hint.setText(tr("workspace_settings.agent_language_hint"))
        self._rebuild_combo()
        self.gates_title.setText(tr("workspace_settings.gates_title"))
        self.gates_hint.setText(tr("workspace_settings.gates_hint"))
        self.gates_panel.retranslate()
