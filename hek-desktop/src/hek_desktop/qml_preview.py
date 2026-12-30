"""Development-only QML preview entry point (not a shipped launcher).

Run with::

    python -m hek_desktop.qml_preview --mock
    python -m hek_desktop.qml_preview --real --theme dark --lang zh-CN

The preview creates a ``QGuiApplication`` (no QWidget/QApplication) with the
Material Quick Controls style and loads ``qml/preview/PreviewWindow.qml`` via
the ``Hek.Bridge`` singletons.  It never registers a formal script entry,
never touches the single-instance guard or ``ensure_guide()`` and never loads
``hek_desktop.app``.
"""

from __future__ import annotations

import argparse
import sys

from PySide6.QtCore import QSettings
from PySide6.QtGui import QGuiApplication
from PySide6.QtQuickControls2 import QQuickStyle

from .constants import APPLICATION, ORGANIZATION
from .qml_bridge import (
    BridgeContext,
    build_bridge_context,
    create_preview_engine,
    preview_settings,
    register_qml_fonts,
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m hek_desktop.qml_preview",
        description="HEK Desktop QML foundation preview (development only).",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--mock",
        action="store_true",
        help="Use isolated mock preview data and preview QSettings scope (default).",
    )
    mode.add_argument(
        "--real",
        action="store_true",
        help="Use real bridge/theme/i18n/font data and the real QSettings scope.",
    )
    parser.add_argument(
        "--theme",
        choices=("light", "dark"),
        default=None,
        help="Optional initial theme mode override.",
    )
    parser.add_argument(
        "--lang",
        choices=("en", "zh-CN"),
        default=None,
        help="Optional initial language override.",
    )
    return parser


def create_application(argv: list[str] | None = None) -> QGuiApplication:
    app = QGuiApplication.instance()
    if app is None:
        app = QGuiApplication(list(argv) if argv is not None else sys.argv[:1])
    if not app.organizationName():
        app.setOrganizationName(ORGANIZATION)
    if not app.applicationName():
        app.setApplicationName(APPLICATION + " Preview")
    return app


def build_preview_context(args: argparse.Namespace) -> BridgeContext:
    mode = "real" if args.real else "mock"
    settings: QSettings
    if mode == "mock":
        # Isolated preview scope: never pollutes the real HEK Desktop settings.
        settings = preview_settings()
    else:
        settings = QSettings(ORGANIZATION, APPLICATION)
    return build_bridge_context(
        settings=settings,
        preview=True,
        mode=mode,
        theme_mode=args.theme,
        language=args.lang,
    )


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv if argv is not None else sys.argv[1:])
    app = create_application(argv)
    QQuickStyle.setStyle("Material")
    context = build_preview_context(args)
    register_qml_fonts()
    warnings: list[str] = []
    engine = create_preview_engine(context, warnings)
    if not engine.rootObjects():
        for warning in warnings:
            print(warning, file=sys.stderr)
        print("Failed to load qml/preview/PreviewWindow.qml", file=sys.stderr)
        return 1
    if warnings:
        for warning in warnings:
            print(warning, file=sys.stderr)
    return int(app.exec())


if __name__ == "__main__":  # pragma: no cover - CLI entry
    raise SystemExit(main())
