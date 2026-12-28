#!/usr/bin/env python3
"""Rasterize the HEK Desktop app icon (SVG) into PNGs, ICO and ICNS.

Requires PySide6 (QtSvg renderer) and Pillow for ICO export. The generated
binary assets are committed under ``hek-desktop/src/hek_desktop/assets/icons/app``
so normal builds and CI do not need these dependencies.

Usage:
    python scripts/build_app_icon.py
"""

from __future__ import annotations

import struct
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "hek-desktop" / "src" / "hek_desktop" / "assets" / "icons" / "hek.svg"
OUT_DIR = ROOT / "hek-desktop" / "src" / "hek_desktop" / "assets" / "icons" / "app"
PNG_SIZES = (16, 24, 32, 48, 64, 128, 256, 512, 1024)
ICNS_SIZES = {
    "icp4": 16,
    "icp5": 32,
    "icp6": 64,
    "ic07": 128,
    "ic08": 256,
    "ic09": 512,
    "ic10": 1024,
    "ic11": 32,
    "ic12": 64,
    "ic13": 256,
    "ic14": 512,
}


def render_pngs() -> dict[int, Path]:
    from PySide6.QtCore import QRectF, Qt
    from PySide6.QtGui import QColor, QImage, QPainter
    from PySide6.QtSvg import QSvgRenderer

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    renderer = QSvgRenderer(str(SOURCE))
    if not renderer.isValid():
        raise SystemExit(f"invalid SVG: {SOURCE}")
    paths: dict[int, Path] = {}
    for size in PNG_SIZES:
        image = QImage(size, size, QImage.Format.Format_ARGB32)
        image.fill(QColor(0, 0, 0, 0))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)
        renderer.render(painter, QRectF(0, 0, size, size))
        painter.end()
        path = OUT_DIR / f"hek-{size}.png"
        if not image.save(str(path), "PNG"):
            raise SystemExit(f"failed to save PNG: {path}")
        paths[size] = path
    return paths


def build_ico(paths: dict[int, Path]) -> Path:
    from PIL import Image

    target = OUT_DIR / "hek.ico"
    base = Image.open(paths[256]).convert("RGBA")
    sizes = [(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)]
    base.save(target, format="ICO", sizes=sizes)
    return target


def build_icns(paths: dict[int, Path]) -> Path:
    chunks = bytearray()
    for kind, size in ICNS_SIZES.items():
        data = paths[size].read_bytes()
        chunks += kind.encode("ascii") + struct.pack(">I", 8 + len(data)) + data
    payload = b"icns" + struct.pack(">I", 8 + len(chunks)) + bytes(chunks)
    target = OUT_DIR / "hek.icns"
    target.write_bytes(payload)
    return target


def main() -> int:
    paths = render_pngs()
    ico = build_ico(paths)
    icns = build_icns(paths)
    print(f"rendered {len(paths)} PNGs -> {OUT_DIR}")
    print(f"ico: {ico.name} ({ico.stat().st_size} bytes)")
    print(f"icns: {icns.name} ({icns.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
