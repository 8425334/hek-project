"""Theme state manager (Light default, Dark) with app-wide live refresh."""

from __future__ import annotations

from PySide6.QtCore import QObject, Signal

from .tokens import set_palette

THEMES: tuple[str, ...] = ("light", "dark")
DEFAULT_THEME = "light"
KEY_THEME = "theme"


def normalize_theme(code: str | None) -> str:
    value = str(code or "").strip().lower()
    return value if value in THEMES else DEFAULT_THEME


class ThemeManager(QObject):
    theme_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._theme = DEFAULT_THEME
        self._applied = False

    @property
    def theme(self) -> str:
        return self._theme

    def apply(self, code: str | None, *, emit: bool = True) -> str:
        theme = normalize_theme(code)
        if self._applied and theme == self._theme:
            return theme
        set_palette(theme)
        try:
            from .fonts import apply_app_palette

            apply_app_palette()
        except Exception:  # noqa: BLE001 - app may not exist yet
            pass
        try:
            from ..ui.style import refresh_app_style

            refresh_app_style()
        except Exception:  # noqa: BLE001 - style module may be importing
            pass
        self._theme = theme
        self._applied = True
        if emit:
            self.theme_changed.emit(theme)
        return theme


theme_manager = ThemeManager()


def current_theme() -> str:
    return theme_manager.theme


def set_theme(code: str | None) -> str:
    return theme_manager.apply(code)


__all__ = [
    "DEFAULT_THEME",
    "KEY_THEME",
    "THEMES",
    "current_theme",
    "normalize_theme",
    "set_theme",
    "theme_manager",
]
