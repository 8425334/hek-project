"""Compact project lifecycle action buttons placed next to HEK status."""

from __future__ import annotations

from PySide6.QtCore import QSize, Signal
from PySide6.QtWidgets import QHBoxLayout, QMenu, QPushButton, QWidget

from ..i18n import tr
from ..theme import M3, TYPOGRAPHY, make_font, theme_manager
from ..ui.style import make_button, material_icon


class ProjectActionBar(QWidget):
    """Compact row: Connect (or a Manage HEK menu for initialized projects)."""

    onboarding_requested = Signal()
    upgrade_requested = Signal()
    reinstall_requested = Signal()
    uninstall_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._installed = ""
        self._latest = ""
        self._icon_roles: dict[QPushButton, tuple[str, str]] = {}
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        self.onboarding_button = self._make_action(
            "onboardingStartButton",
            tr("project.action_connect"),
            "primary",
            "link",
            "on_primary",
            self.onboarding_requested.emit,
        )
        self.manage_button = self._make_action(
            "projectManageButton",
            tr("project.action_manage"),
            "outlined",
            "system_update_alt",
            "primary",
            None,
        )
        self.manage_menu = QMenu(self)
        self.upgrade_action = self.manage_menu.addAction("")
        self.upgrade_action.triggered.connect(self.upgrade_requested.emit)
        self.reinstall_action = self.manage_menu.addAction("")
        self.reinstall_action.triggered.connect(self.reinstall_requested.emit)
        self.manage_menu.addSeparator()
        self.uninstall_action = self.manage_menu.addAction("")
        self.uninstall_action.triggered.connect(self.uninstall_requested.emit)
        self.manage_button.setMenu(self.manage_menu)
        for button in (self.onboarding_button, self.manage_button):
            layout.addWidget(button)
        theme_manager.theme_changed.connect(self._refresh_icons)
        self.reset()

    def _make_action(
        self,
        object_name: str,
        text: str,
        variant: str,
        icon_name: str,
        icon_role: str,
        callback: object | None,
    ) -> QPushButton:
        button = make_button(
            text,
            variant,
            callback,  # type: ignore[arg-type]
            parent=self,
            object_name=object_name,
        )
        button.setProperty("compact", True)
        small_font = make_font("label_large")
        small_font.setPixelSize(TYPOGRAPHY["label_large"][0] - 1)
        button.setFont(small_font)
        self._icon_roles = getattr(self, "_icon_roles", {})
        self._icon_roles[button] = (icon_name, icon_role)
        button.setIcon(material_icon(icon_name, M3[icon_role], 16))
        button.setIconSize(QSize(16, 16))
        return button

    def _refresh_icons(self, *_args: object) -> None:
        for button, (icon_name, icon_role) in self._icon_roles.items():
            try:
                button.setIcon(material_icon(icon_name, M3[icon_role], 16))
            except RuntimeError:
                continue

    # ── state ────────────────────────────────────────────────────────────
    def reset(self) -> None:
        self._installed = ""
        self._latest = ""
        self.onboarding_button.setVisible(False)
        self.manage_button.setVisible(False)
        for action in (
            self.upgrade_action,
            self.reinstall_action,
            self.uninstall_action,
        ):
            action.setVisible(False)
            action.setEnabled(False)

    def update_state(
        self,
        *,
        onboarding: bool = False,
        initialized: bool = False,
        upgrade_available: bool = False,
        installed: str = "",
        latest: str = "",
    ) -> None:
        self._installed = str(installed or "")
        self._latest = str(latest or "")
        self.onboarding_button.setVisible(bool(onboarding))
        self.manage_button.setVisible(bool(initialized))
        self.upgrade_action.setVisible(bool(initialized and upgrade_available))
        self.upgrade_action.setEnabled(bool(initialized and upgrade_available))
        self.reinstall_action.setVisible(bool(initialized))
        self.reinstall_action.setEnabled(bool(initialized))
        self.uninstall_action.setVisible(bool(initialized))
        self.uninstall_action.setEnabled(bool(initialized))
        self.retranslate()

    def retranslate(self, *_args: object) -> None:
        self.onboarding_button.setText(tr("project.action_connect"))
        self.onboarding_button.setToolTip(tr("onboarding.entry_desc"))
        self.onboarding_button.setAccessibleName(tr("project.action_connect"))

        self.manage_button.setText(tr("project.action_manage"))
        self.manage_button.setToolTip(tr("project.action_manage_desc"))
        self.manage_button.setAccessibleName(tr("project.action_manage"))
        if self._latest:
            self.upgrade_action.setText(tr("project.action_upgrade", version=self._latest))
        else:
            self.upgrade_action.setText(tr("project.action_upgrade_generic"))
        if self._installed and self._latest:
            upgrade_tip = tr(
                "upgrade.entry_desc",
                installed=self._installed,
                latest=self._latest,
            )
        else:
            upgrade_tip = tr("upgrade.entry_desc_generic")
        self.upgrade_action.setToolTip(upgrade_tip)

        self.reinstall_action.setText(tr("project.action_reinstall"))
        self.reinstall_action.setToolTip(tr("upgrade.reinstall_desc"))
        self.uninstall_action.setText(tr("project.action_uninstall"))
        self.uninstall_action.setToolTip(tr("uninstall.entry_desc"))
