"""Offscreen QML screenshot baseline generator (light/dark × en/zh-CN).

Usage (from ``hek-desktop``)::

    python -m hek_desktop.tools.qml_screenshots --out tests/baseline/qml

The script forces the offscreen platform and software Quick backend unless
the caller already configured them, builds the dev preview engine with an
isolated temporary QSettings file, switches theme/language through the
bridges, grabs the preview window and writes PNGs plus ``manifest.json``.
It never touches the real user QSettings, the single-instance guard or the
formal application entry point.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

# Must be set before QGuiApplication / QtQuick import initializes the platform.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

from PySide6 import __version__ as pyside_version  # noqa: E402
from PySide6.QtCore import QEventLoop, QSettings, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQuickControls2 import QQuickStyle  # noqa: E402

from ..qml_bridge import (  # noqa: E402
    build_bridge_context,
    create_preview_engine,
    register_qml_fonts,
)

MODES = ("light", "dark")
LANGUAGES = ("en", "zh-CN")
DEFAULT_OUT = "tests/baseline/qml"


def _wait(app: QGuiApplication, ms: int = 120) -> None:
    app.processEvents()
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()
    app.processEvents()


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _capture(
    app: QGuiApplication,
    root: object,
    ctx: object,
    out_dir: Path,
    mode: str,
) -> list[dict[str, object]]:
    shots: list[dict[str, object]] = []
    for theme_mode in MODES:
        for language in LANGUAGES:
            ctx.theme.applyMode(theme_mode)
            ctx.i18n.setLanguage(language)
            _wait(app)
            image = root.grabWindow()
            filename = f"preview-{theme_mode}-{language}.png"
            path = out_dir / filename
            if not image.save(str(path), "PNG"):
                raise RuntimeError(f"failed to save screenshot: {path}")
            data = path.read_bytes()
            shots.append(
                {
                    "file": filename,
                    "theme": theme_mode,
                    "language": language,
                    "mode": mode,
                    "width": image.width(),
                    "height": image.height(),
                    "bytes": len(data),
                    "sha256": _sha256(data),
                }
            )
    return shots


def generate_screenshots(out_dir: Path, mode: str = "mock") -> dict[str, object]:
    """Generate screenshots into ``out_dir`` and return the manifest dict."""
    out_dir.mkdir(parents=True, exist_ok=True)
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication(sys.argv[:1])
    QQuickStyle.setStyle("Material")

    tmp_dir = Path(tempfile.mkdtemp(prefix="hek-qml-shots-"))
    settings = QSettings(str(tmp_dir / "preview.ini"), QSettings.Format.IniFormat)
    ctx = build_bridge_context(settings=settings, preview=True, mode=mode)
    register_qml_fonts()
    warnings: list[str] = []
    engine = create_preview_engine(ctx, warnings)
    roots = engine.rootObjects()
    if not roots:
        raise RuntimeError("failed to load preview QML: " + "; ".join(warnings))
    root = roots[0]
    app.processEvents()
    _wait(app)
    shots = _capture(app, root, ctx, out_dir, mode)
    manifest: dict[str, object] = {
        "schema": "qml-screenshot-manifest.v1",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "platform": platform.platform(),
        "python": sys.version.split()[0],
        "pyside6": pyside_version,
        "mode": mode,
        "qpa_platform": os.environ.get("QT_QPA_PLATFORM", ""),
        "quick_backend": os.environ.get("QT_QUICK_BACKEND", ""),
        "warnings": warnings,
        "shots": shots,
    }
    (out_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m hek_desktop.tools.qml_screenshots",
        description="Generate offscreen QML preview screenshot baselines.",
    )
    parser.add_argument(
        "--out",
        default=DEFAULT_OUT,
        help=f"Output directory (default: {DEFAULT_OUT}).",
    )
    parser.add_argument(
        "--mode",
        choices=("mock", "real"),
        default="mock",
        help="Preview data mode (default: mock).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv if argv is not None else sys.argv[1:])
    try:
        manifest = generate_screenshots(Path(args.out), mode=args.mode)
    except Exception as exc:  # noqa: BLE001 - CLI error boundary
        print(f"qml_screenshots failed: {exc}", file=sys.stderr)
        return 1
    print(
        f"wrote {len(manifest['shots'])} screenshots + manifest.json to {args.out}"
    )
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
