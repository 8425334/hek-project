"""Material typography font registration and helpers."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette

from .font_manager import current_families, current_scale, font_manager
from .tokens import M3, TYPOGRAPHY

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
MISANS_FILES = ("MiSans-Regular.ttf", "MiSans-Medium.ttf", "MiSans-Bold.ttf")
ICON_FILE = "MaterialIcons-Regular.ttf"

ICON_FAMILY = "Material Icons"

_registered_for: int | None = None


def register_fonts() -> None:
    """Load bundled fonts and install the UI type family on the app."""
    global _registered_for
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication.instance()
    if app is None or app.metaObject().className() != "QApplication":
        return
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance()
    if _registered_for == id(app):
        return
    for filename in (*MISANS_FILES, ICON_FILE):
        path = FONT_DIR / filename
        if path.exists():
            QFontDatabase.addApplicationFont(str(path))
    # Re-resolve auto mode now that bundled families are registered.
    font_manager.apply(emit=False)
    app.setFont(make_font("body_medium"))
    apply_app_palette()
    _registered_for = id(app)


def apply_app_palette() -> None:
    """Apply the current M3 palette roles to the QApplication palette."""
    from PySide6.QtCore import QCoreApplication

    app = QCoreApplication.instance()
    if app is None or app.metaObject().className() != "QApplication":
        return
    palette = app.palette()
    palette.setColor(QPalette.ColorRole.Window, QColor(M3["surface"]))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(M3["on_surface"]))
    palette.setColor(QPalette.ColorRole.Base, QColor(M3["surface_container_lowest"]))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(M3["surface_container_low"]))
    palette.setColor(QPalette.ColorRole.Text, QColor(M3["on_surface"]))
    palette.setColor(QPalette.ColorRole.Button, QColor(M3["surface"]))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(M3["on_surface"]))
    palette.setColor(QPalette.ColorRole.PlaceholderText, QColor(M3["on_surface_variant"]))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(M3["primary"]))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(M3["on_primary"]))
    app.setPalette(palette)


def make_font(role: str = "body_medium") -> QFont:
    size, _line, weight = TYPOGRAPHY.get(role, TYPOGRAPHY["body_medium"])
    font = QFont()
    font.setFamilies(list(current_families()))
    font.setPixelSize(max(1, int(round(size * current_scale()))))
    font.setWeight(QFont.Weight(weight))
    if role.startswith("label"):
        font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 100.5)
    return font


def icon_font(size: int = 24, *, scaled: bool = True) -> QFont:
    """Material Icons glyph font.

    Glyph sizes follow the active global UI scale together with typography so
    icons never drift out of proportion with labels at high/ultra tiers.
    ``scaled=False`` is used by ``material_icon`` when the size is already
    expressed in physical pixels.
    """
    pixel_size = max(1, int(round(size * current_scale()))) if scaled else max(1, int(size))
    font = QFont(ICON_FAMILY)
    font.setPixelSize(pixel_size)
    font.setWeight(QFont.Weight.Normal)
    return font


__all__ = [
    "ICON_FAMILY",
    "apply_app_palette",
    "icon_font",
    "make_font",
    "register_fonts",
]
