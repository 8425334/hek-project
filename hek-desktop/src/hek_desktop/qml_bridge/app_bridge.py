"""Minimal application info bridge for QML."""

from __future__ import annotations

import platform as platform_module
import sys

from PySide6.QtCore import Property, QCoreApplication, QObject, Slot

from .. import __version__
from ..constants import APPLICATION, ORGANIZATION


class AppBridge(QObject):
    """Application identity/version constants and a quit intent."""

    def __init__(self, preview: bool = False, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._preview = bool(preview)

    def _get_app_name(self) -> str:
        return APPLICATION

    appName = Property(str, _get_app_name, constant=True)

    def _get_app_version(self) -> str:
        return __version__

    appVersion = Property(str, _get_app_version, constant=True)

    def _get_organization(self) -> str:
        return ORGANIZATION

    organization = Property(str, _get_organization, constant=True)

    def _get_platform(self) -> str:
        return sys.platform or platform_module.system().lower()

    platform = Property(str, _get_platform, constant=True)

    def _get_preview(self) -> bool:
        return self._preview

    preview = Property(bool, _get_preview, constant=True)

    @Slot()
    def quit(self) -> None:
        app = QCoreApplication.instance()
        if app is not None:
            app.quit()


__all__ = ["AppBridge"]
