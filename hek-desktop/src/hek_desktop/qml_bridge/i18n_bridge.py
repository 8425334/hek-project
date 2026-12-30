"""QML i18n bridge over the single ``i18n.py`` translation source."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Property, QObject, QSettings, Signal, Slot

from ..constants import APPLICATION, ORGANIZATION
from ..i18n import (
    KEY_LANGUAGE,
    language_manager,
    normalize_language,
)


class I18nBridge(QObject):
    """Expose ``language``/``revision``/``t`` to QML without a second source."""

    languageChanged = Signal(str)
    revisionChanged = Signal()

    def __init__(
        self,
        settings: QSettings | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else QSettings(ORGANIZATION, APPLICATION)
        self._revision = 0
        raw = self._settings.value(KEY_LANGUAGE, None)
        initial = normalize_language(str(raw) if raw is not None else None)
        language_manager.language_changed.connect(self._on_language_changed)
        language_manager.set_language(initial)
        self._language = language_manager.language

    def _on_language_changed(self, code: str) -> None:
        self._language = code
        self._revision += 1
        self.languageChanged.emit(code)
        self.revisionChanged.emit()

    def _get_language(self) -> str:
        return self._language

    language = Property(str, _get_language, notify=languageChanged)

    def _get_revision(self) -> int:
        return self._revision

    revision = Property(int, _get_revision, notify=revisionChanged)

    @Slot(str, "QVariant", result=str)
    def t(self, key: str, args: Any = None) -> str:
        if isinstance(args, dict):
            try:
                return language_manager.translate(str(key), **args)
            except (KeyError, IndexError, ValueError):
                # Missing placeholder values must never crash QML bindings.
                return language_manager.translate(str(key))
        return language_manager.translate(str(key))

    @Slot(str, result=str)
    def setLanguage(self, code: str) -> str:  # noqa: N802 - QML API name
        normalized = normalize_language(code)
        self._settings.setValue(KEY_LANGUAGE, normalized)
        if normalized != self._language:
            language_manager.set_language(normalized)
            # If the manager already held this value, still sync local state.
            if self._language != normalized:
                self._on_language_changed(normalized)
        return normalized


__all__ = ["I18nBridge"]
