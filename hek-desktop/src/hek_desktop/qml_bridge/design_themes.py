"""Design theme registry for the QML UI (Material 3 only for now).

A design theme declares an ``id``, an i18n ``label_key``, the token set it
uses (``tokens="m3"`` maps to ``theme/tokens.py``) and the QML module that
implements its ``Hek.Controls`` facade.  Future themes only register a new
entry; pages stay unchanged.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]*$")
DEFAULT_DESIGN_THEME = "m3"


@dataclass(frozen=True)
class DesignTheme:
    """A selectable design theme registered for ``Hek.Controls``."""

    id: str
    label_key: str
    tokens: str
    qml_module: str

    def as_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "labelKey": self.label_key,
            "label_key": self.label_key,
            "tokens": self.tokens,
            "qmlModule": self.qml_module,
            "qml_module": self.qml_module,
        }


class DesignThemeRegistry:
    """Registry of design themes; rejects duplicates and invalid ids."""

    def __init__(self, themes: list[DesignTheme] | None = None) -> None:
        self._themes: dict[str, DesignTheme] = {}
        for theme in themes or []:
            self.register(theme)

    def register(self, theme: DesignTheme) -> DesignTheme:
        if not isinstance(theme, DesignTheme):
            raise TypeError("theme must be a DesignTheme")
        theme_id = str(theme.id or "").strip()
        if not _ID_RE.match(theme_id):
            raise ValueError(f"invalid design theme id: {theme.id!r}")
        if theme_id in self._themes:
            raise ValueError(f"design theme already registered: {theme_id}")
        for field_name in ("label_key", "tokens", "qml_module"):
            if not str(getattr(theme, field_name) or "").strip():
                raise ValueError(f"design theme {theme_id} is missing {field_name}")
        theme = DesignTheme(
            id=theme_id,
            label_key=theme.label_key,
            tokens=theme.tokens,
            qml_module=theme.qml_module,
        )
        self._themes[theme_id] = theme
        return theme

    def get(self, theme_id: str | None) -> DesignTheme | None:
        return self._themes.get(str(theme_id or "").strip())

    def has(self, theme_id: str | None) -> bool:
        return self.get(theme_id) is not None

    def ids(self) -> list[str]:
        return list(self._themes.keys())

    def normalize(self, theme_id: str | None) -> str:
        value = str(theme_id or "").strip()
        return value if value in self._themes else DEFAULT_DESIGN_THEME

    def available(self) -> list[dict[str, str]]:
        return [theme.as_dict() for theme in self._themes.values()]


def default_registry() -> DesignThemeRegistry:
    """Return a fresh registry containing the default ``m3`` theme only."""
    return DesignThemeRegistry(
        [
            DesignTheme(
                id="m3",
                label_key="settings.design_theme_m3",
                tokens="m3",
                qml_module="Hek.Controls.m3",
            )
        ]
    )


DEFAULT_REGISTRY: DesignThemeRegistry = default_registry()

__all__ = [
    "DEFAULT_DESIGN_THEME",
    "DEFAULT_REGISTRY",
    "DesignTheme",
    "DesignThemeRegistry",
    "default_registry",
]
