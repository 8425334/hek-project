"""QML theme bridge: mode/design theme state plus M3 token maps.

Tokens are read directly from ``theme/tokens.py`` (single source of truth);
nothing here copies or re-defines palette values.
"""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import Property, QObject, QSettings, Signal, Slot

from ..constants import APPLICATION, ORGANIZATION
from ..theme.manager import (
    DEFAULT_THEME,
    KEY_THEME,
    THEMES,
    normalize_theme,
)
from ..theme.tokens import (
    DARK_M3,
    ELEVATION,
    LIGHT_M3,
    MOTION,
    PALETTES,
    SHAPE,
    SPACE,
    TYPOGRAPHY,
)
from .design_themes import (
    DEFAULT_DESIGN_THEME,
    DesignThemeRegistry,
    default_registry,
)

KEY_DESIGN_THEME = "design_theme"


class ThemeBridge(QObject):
    """Expose light/dark mode and M3 design tokens to QML."""

    modeChanged = Signal(str)
    designThemeChanged = Signal(str)
    designThemesChanged = Signal()
    paletteChanged = Signal()
    typographyChanged = Signal()
    shapeChanged = Signal()
    elevationChanged = Signal()
    motionChanged = Signal()
    scaleChanged = Signal()

    def __init__(
        self,
        settings: QSettings | None = None,
        registry: DesignThemeRegistry | None = None,
        fonts: Any | None = None,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._settings = settings if settings is not None else QSettings(ORGANIZATION, APPLICATION)
        self._registry = registry if registry is not None else default_registry()
        self._fonts = fonts
        self._scale = float(getattr(fonts, "scale", 1.0) or 1.0) if fonts is not None else 1.0

        raw_mode = self._settings.value(KEY_THEME, DEFAULT_THEME)
        self._mode = normalize_theme(str(raw_mode) if raw_mode is not None else None)

        raw_design = self._settings.value(KEY_DESIGN_THEME, None)
        design_value = str(raw_design).strip() if raw_design is not None else ""
        if raw_design is None:
            self._design_theme = DEFAULT_DESIGN_THEME
        elif self._registry.has(design_value):
            self._design_theme = design_value
        else:
            self._design_theme = DEFAULT_DESIGN_THEME
            # Persist the normalized value back for illegal stored strings.
            self._settings.setValue(KEY_DESIGN_THEME, self._design_theme)

        if fonts is not None:
            self._connect_fonts(fonts)

    def _connect_fonts(self, fonts: Any) -> None:
        signal = getattr(fonts, "scaleChanged", None)
        if signal is not None:
            signal.connect(self._on_font_scale_changed)

    def _on_font_scale_changed(self, *_args: Any) -> None:
        scale = float(getattr(self._fonts, "scale", 1.0) or 1.0)
        if scale != self._scale:
            self._scale = scale
            self.scaleChanged.emit()
            self.typographyChanged.emit()

    # ── properties ──────────────────────────────────────────────────────────
    def _get_mode(self) -> str:
        return self._mode

    mode = Property(str, _get_mode, notify=modeChanged)

    def _get_design_theme(self) -> str:
        return self._design_theme

    designTheme = Property(str, _get_design_theme, notify=designThemeChanged)

    def _get_available_design_themes(self) -> list[dict[str, str]]:
        return self._registry.available()

    availableDesignThemes = Property(
        "QVariantList", _get_available_design_themes, notify=designThemesChanged
    )

    def _get_palette(self) -> dict[str, str]:
        return dict(PALETTES.get(self._mode, LIGHT_M3))

    palette = Property("QVariantMap", _get_palette, notify=paletteChanged)

    def _get_scale(self) -> float:
        return self._scale

    scale = Property(float, _get_scale, notify=scaleChanged)

    def _get_typography(self) -> dict[str, dict[str, int]]:
        scale = self._scale
        return {
            role: {
                "size": int(round(size * scale)),
                "lineHeight": int(round(line * scale)),
                "weight": int(weight),
            }
            for role, (size, line, weight) in TYPOGRAPHY.items()
        }

    typography = Property("QVariantMap", _get_typography, notify=typographyChanged)

    def _get_shape(self) -> dict[str, int]:
        return dict(SHAPE)

    shape = Property("QVariantMap", _get_shape, notify=shapeChanged)

    def _get_space(self) -> dict[str, int]:
        return dict(SPACE)

    space = Property("QVariantMap", _get_space, constant=True)

    def _get_elevation(self) -> dict[str, list[int]]:
        return {str(level): [int(v) for v in values] for level, values in ELEVATION.items()}

    elevation = Property("QVariantMap", _get_elevation, notify=elevationChanged)

    def _get_motion(self) -> dict[str, int]:
        return dict(MOTION)

    motion = Property("QVariantMap", _get_motion, notify=motionChanged)

    # ── slots ───────────────────────────────────────────────────────────────
    @Slot(str, result=str)
    def applyMode(self, code: str) -> str:  # noqa: N802 - QML API name
        mode = normalize_theme(code)
        self._mode = mode
        self._settings.setValue(KEY_THEME, mode)
        self.modeChanged.emit(mode)
        self.paletteChanged.emit()
        return mode

    @Slot(str, result=bool)
    def setDesignTheme(self, theme_id: str) -> bool:  # noqa: N802 - QML API name
        value = str(theme_id or "").strip()
        if not self._registry.has(value):
            return False
        changed = value != self._design_theme
        self._design_theme = value
        self._settings.setValue(KEY_DESIGN_THEME, value)
        if changed:
            self.designThemeChanged.emit(value)
        return True

    # helpers for Python tests/consumers
    def available_themes(self) -> list[dict[str, str]]:
        return self._registry.available()

    def registry(self) -> DesignThemeRegistry:
        return self._registry


__all__ = ["KEY_DESIGN_THEME", "THEMES", "ThemeBridge"]
