"""Bundled brand icons for runtime and agent tools shown on the home page."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import QApplication

from ..theme import M3
from ..ui.style import material_icon

_ICONS_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons"

_TOOL_ICON_FILES: dict[str, str] = {
    "python": "tools/python.svg",
    "node": "tools/nodejs.svg",
    "openspec": "tools/openspec.svg",
    "core": "hek.svg",
    "claude": "tools/claude.svg",
    "codex": "tools/codex.svg",
    "opencode": "tools/opencode.svg",
    "cursor": "tools/cursor.svg",
    "gemini": "tools/gemini.svg",
}


def tool_icon_path(key: str) -> Path | None:
    relative = _TOOL_ICON_FILES.get(key)
    if not relative:
        return None
    path = _ICONS_DIR / relative
    return path if path.is_file() else None


def tool_icon(key: str, size: int = 14) -> QIcon:
    """Return the brand icon for a tool key, falling back to a Material glyph."""
    path = tool_icon_path(key)
    if path is not None:
        icon = QIcon(str(path))
        if not icon.isNull():
            return icon
    return material_icon("extension", M3["on_surface_variant"], size)


def tool_pixmap(key: str, size: int = 14) -> QPixmap:
    """Render a crisp brand pixmap at the screen's device pixel ratio."""
    app = QApplication.instance()
    screen = app.primaryScreen() if app is not None else None
    ratio = max(1.0, float(screen.devicePixelRatio())) if screen is not None else 1.0
    physical = max(1, int(round(size * ratio)))
    path = tool_icon_path(key)
    if path is not None:
        pixmap = QIcon(str(path)).pixmap(QSize(physical, physical))
        if not pixmap.isNull():
            pixmap.setDevicePixelRatio(physical / size)
            return pixmap
    return material_icon("extension", M3["on_surface_variant"], size).pixmap(QSize(size, size))
