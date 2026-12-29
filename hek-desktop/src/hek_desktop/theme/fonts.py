"""Material typography font registration and helpers."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtGui import QColor, QFont, QFontDatabase, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from .font_manager import current_families, current_scale, font_manager
from .tokens import M3, TYPOGRAPHY

FONT_DIR = Path(__file__).resolve().parent.parent / "assets" / "fonts"
MISANS_FILES = ("MiSans-Regular.ttf", "MiSans-Medium.ttf", "MiSans-Bold.ttf")
ICON_FILE = "MaterialIcons-Regular.ttf"

# MiSans first (UI typeface, covers Latin + CJK), then sans-serif fallbacks.
FONT_FAMILIES = [
    "MiSans",
    "Noto Sans SC",
    "Microsoft YaHei UI",
    "PingFang SC",
    "sans-serif",
]
ICON_FAMILY = "Material Icons"

_registered_for: int | None = None


def register_fonts() -> None:
    """Load bundled fonts and install the UI type family on the app."""
    global _registered_for
    app = QApplication.instance()
    if app is None:
        return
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
    app = QApplication.instance()
    if app is None:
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


def apply_type(widget: QWidget, role: str = "body_medium") -> None:
    widget.setProperty("hekFontRole", role)
    widget.setFont(make_font(role))


def icon_font(size: int = 24) -> QFont:
    font = QFont(ICON_FAMILY)
    font.setPixelSize(size)
    font.setWeight(QFont.Weight.Normal)
    return font


def line_height(role: str) -> int:
    return TYPOGRAPHY.get(role, TYPOGRAPHY["body_medium"])[1]


def color_hex(role_or_hex: str) -> str:
    return M3.get(role_or_hex, role_or_hex)


__all__ = [
    "FONT_FAMILIES",
    "ICON_FAMILY",
    "apply_app_palette",
    "apply_type",
    "color_hex",
    "icon_font",
    "line_height",
    "make_font",
    "register_fonts",
]
