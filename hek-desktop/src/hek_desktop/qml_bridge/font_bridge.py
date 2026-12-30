"""QML font bridge reusing ``theme/font_manager.py`` resolution."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Property, QObject, QSettings, Signal, Slot

from ..constants import APPLICATION, ORGANIZATION
from ..theme.font_manager import (
    AUTO,
    KEY_FONT,
    KEY_FONT_SCALE,
    FontManager,
    font_manager as default_font_manager,
    normalize_font_mode,
    normalize_font_scale_mode,
)


class FontBridge(QObject):
    """Expose the active font family/scale preferences to QML."""

    fontChanged = Signal()
    scaleChanged = Signal()

    def __init__(
        self,
        settings: QSettings | None = None,
        manager: Any | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else QSettings(ORGANIZATION, APPLICATION)
        self._manager = manager if manager is not None else default_font_manager
        raw_font = self._settings.value(KEY_FONT, AUTO)
        raw_scale = self._settings.value(KEY_FONT_SCALE, AUTO)
        mode = normalize_font_mode(str(raw_font) if raw_font is not None else None)
        scale_mode = normalize_font_scale_mode(str(raw_scale) if raw_scale is not None else None)
        self._manager.apply(mode, scale_mode=scale_mode, emit=False)
        resolved = self._manager.resolve()
        self._mode = resolved.mode
        self._scale_mode = resolved.scale_mode
        self._families = tuple(resolved.families)
        self._scale = float(resolved.scale)
        self._manager.font_changed.connect(self._on_manager_changed)
        self._manager.font_scale_changed.connect(self._on_manager_changed)

    def _on_manager_changed(self, *_args: Any) -> None:
        resolved = self._manager.resolve()
        families = tuple(resolved.families)
        scale = float(resolved.scale)
        font_changed = (
            families != self._families
            or resolved.mode != self._mode
            or resolved.scale_mode != self._scale_mode
        )
        scale_changed = scale != self._scale
        self._families = families
        self._scale = scale
        self._mode = resolved.mode
        self._scale_mode = resolved.scale_mode
        if font_changed:
            self.fontChanged.emit()
        if scale_changed:
            self.scaleChanged.emit()

    # ── properties ──────────────────────────────────────────────────────────
    def _get_family(self) -> str:
        return self._families[0] if self._families else ""

    family = Property(str, _get_family, notify=fontChanged)

    def _get_families(self) -> list[str]:
        return list(self._families)

    families = Property("QVariantList", _get_families, notify=fontChanged)

    def _get_scale(self) -> float:
        return self._scale

    scale = Property(float, _get_scale, notify=scaleChanged)

    def _get_font_mode(self) -> str:
        return self._mode

    fontMode = Property(str, _get_font_mode, notify=fontChanged)

    def _get_scale_mode(self) -> str:
        return self._scale_mode

    scaleMode = Property(str, _get_scale_mode, notify=fontChanged)

    # ── slots ───────────────────────────────────────────────────────────────
    @Slot(str, result=str)
    def setFontMode(self, code: str) -> str:  # noqa: N802 - QML API name
        mode = normalize_font_mode(code)
        self._settings.setValue(KEY_FONT, mode)
        self._manager.apply(mode, scale_mode=self._scale_mode, emit=True)
        return mode

    @Slot(str, result=str)
    def setScaleMode(self, code: str) -> str:  # noqa: N802 - QML API name
        scale_mode = normalize_font_scale_mode(code)
        self._settings.setValue(KEY_FONT_SCALE, scale_mode)
        self._manager.apply(self._mode, scale_mode=scale_mode, emit=True)
        return scale_mode


__all__ = ["FontBridge", "FontManager"]
