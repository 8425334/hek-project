"""Application icon assets for HEK Desktop.

The master artwork is ``assets/icons/hek.svg``; ``scripts/build_app_icon.py``
rasterizes committed PNG sizes (16..1024), a multi-size ``hek.ico`` for Windows
and ``hek.icns`` for macOS under ``assets/icons/app/``.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from PySide6.QtCore import QSize
from PySide6.QtGui import QIcon

ICON_DIR = Path(__file__).resolve().parent.parent / "assets" / "icons" / "app"
ICON_SIZES = (16, 24, 32, 48, 64, 128, 256)


@lru_cache(maxsize=1)
def app_icon() -> QIcon:
    """Return the multi-resolution HEK Desktop application icon."""
    icon = QIcon()
    for size in ICON_SIZES:
        path = ICON_DIR / f"hek-{size}.png"
        if path.is_file():
            icon.addFile(str(path), QSize(size, size))
    if os.name == "nt":
        # Native multi-size ICO gives Windows the best HICON/taskbar result.
        ico = ICON_DIR / "hek.ico"
        if ico.is_file():
            icon.addFile(str(ico))
    if icon.isNull():
        for fallback in (
            ICON_DIR / "hek.ico",
            ICON_DIR / "hek.icns",
            ICON_DIR.parent / "hek.svg",
        ):
            if fallback.is_file():
                icon.addFile(str(fallback))
                break
    return icon


def app_icon_path(size: int | None = None) -> Path:
    """Return the icon path for a PNG size, or the multi-size ICO by default."""
    return ICON_DIR / (f"hek-{size}.png" if size is not None else "hek.ico")


__all__ = ["ICON_DIR", "ICON_SIZES", "app_icon", "app_icon_path"]
