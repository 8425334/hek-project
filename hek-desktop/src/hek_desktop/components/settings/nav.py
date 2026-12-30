"""Left navigation panel for the Settings window."""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QListWidget, QListWidgetItem, QVBoxLayout, QWidget

from ...i18n import tr
from ...ui import metrics
from ...ui.style import make_icon_button, make_label

SECTION_KEYS = (
    "settings.section_global",
    "settings.section_workspace",
    "settings.section_gates",
    "settings.section_knowledge",
    "settings.section_skills",
)


class SettingsNav(QWidget):
    section_changed = Signal(int)
    back_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsNavPanel")
        metrics.fixed_width(self, 176)
        layout = QVBoxLayout(self)
        metrics.margins(layout, 12, 10, 12, 12)
        metrics.spacing(layout, 8)

        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        metrics.spacing(title_row, 4)
        self.back_button = make_icon_button(
            "arrow_back",
            tr("settings.back"),
            self.back_requested.emit,
            parent=self,
            object_name="settingsBackButton",
            icon_size=18,
        )
        metrics.fixed_size(self.back_button, 28, 28)
        title_row.addWidget(self.back_button, 0, Qt.AlignmentFlag.AlignVCenter)
        self.title_label = make_label(tr("settings.title"), "title_medium", parent=self)
        self.title_label.setObjectName("settingsNavTitle")
        title_row.addWidget(self.title_label, 1, Qt.AlignmentFlag.AlignVCenter)
        layout.addLayout(title_row)

        self.section_list = QListWidget(self)
        self.section_list.setObjectName("settingsSectionList")
        self.section_list.setFrameShape(QFrame.Shape.NoFrame)
        for key in SECTION_KEYS:
            self.section_list.addItem(QListWidgetItem(tr(key)))
        self.section_list.currentRowChanged.connect(self.section_changed.emit)
        layout.addWidget(self.section_list, 1)

    def select_section(self, index: int) -> None:
        if 0 <= index < self.section_list.count():
            self.section_list.setCurrentRow(index)

    def retranslate(self, *_args: object) -> None:
        self.title_label.setText(tr("settings.title"))
        self.back_button.setToolTip(tr("settings.back"))
        self.back_button.setAccessibleName(tr("settings.back"))
        for row, key in enumerate(SECTION_KEYS):
            item = self.section_list.item(row)
            if item is not None:
                item.setText(tr(key))
