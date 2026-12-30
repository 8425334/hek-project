"""Offscreen smoke tests for the dev QML preview and bridge context."""

from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QEventLoop, QSettings, QTimer  # noqa: E402
from PySide6.QtGui import QGuiApplication  # noqa: E402
from PySide6.QtQuickControls2 import QQuickStyle  # noqa: E402

from hek_desktop import qml_preview  # noqa: E402
from hek_desktop.qml_bridge import (  # noqa: E402
    AppBridge,
    build_bridge_context,
    create_preview_engine,
    register_qml_fonts,
)
from hek_desktop.theme.tokens import DARK_M3, LIGHT_M3  # noqa: E402


def _pump(app: QGuiApplication, ms: int = 60) -> None:
    app.processEvents()
    loop = QEventLoop()
    QTimer.singleShot(ms, loop.quit)
    loop.exec()
    app.processEvents()


class PreviewSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QGuiApplication.instance() or QGuiApplication(sys.argv[:1])
        QQuickStyle.setStyle("Material")
        cls._tmp = tempfile.TemporaryDirectory()
        cls.ini = Path(cls._tmp.name) / "preview-smoke.ini"
        settings = QSettings(str(cls.ini), QSettings.Format.IniFormat)
        cls.settings = settings
        cls.ctx = build_bridge_context(settings=settings, preview=True, mode="mock")
        register_qml_fonts()
        cls.warnings: list[str] = []
        cls.engine = create_preview_engine(cls.ctx, cls.warnings)

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def test_preview_loads_offscreen_without_errors(self) -> None:
        self.assertEqual(self.warnings, [])
        roots = self.engine.rootObjects()
        self.assertEqual(len(roots), 1)
        root = roots[0]
        self.assertTrue(root.property("visible"))
        self.assertGreater(root.property("width"), 0)
        self.assertGreater(root.property("height"), 0)
        self.assertEqual(self.ctx.data.mode, "mock")
        self.assertTrue(self.ctx.data.sampleItems)
        self.assertNotIn("PySide6.QtWidgets", sys.modules)

    def test_language_switch_rebinds_qml_title(self) -> None:
        root = self.engine.rootObjects()[0]
        self.ctx.i18n.setLanguage("en")
        _pump(self.app)
        self.assertEqual(root.property("title"), "HEK Desktop QML Preview")
        self.ctx.i18n.setLanguage("zh-CN")
        _pump(self.app)
        self.assertEqual(root.property("title"), "HEK Desktop QML 预览")
        self.ctx.i18n.setLanguage("en")
        _pump(self.app)
        self.assertEqual(root.property("title"), "HEK Desktop QML Preview")

    def test_theme_and_shape_switch(self) -> None:
        root = self.engine.rootObjects()[0]
        self.assertEqual(self.ctx.theme.mode, "light")
        self.ctx.theme.applyMode("dark")
        _pump(self.app)
        self.assertEqual(self.ctx.theme.mode, "dark")
        self.assertEqual(self.ctx.theme.palette, DARK_M3)
        self.assertTrue(self.settings.value("theme") == "dark")
        self.assertIsNotNone(root.grabWindow())

        self.ctx.theme.applyMode("light")
        _pump(self.app)
        self.assertEqual(self.ctx.theme.mode, "light")
        self.assertEqual(self.ctx.theme.palette, LIGHT_M3)

    def test_real_mode_context_injects_real_data(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            settings = QSettings(
                str(Path(tmp) / "real-smoke.ini"), QSettings.Format.IniFormat
            )
            real_ctx = build_bridge_context(
                settings=settings, preview=True, mode="real"
            )
            self.assertEqual(real_ctx.data.mode, "real")
            self.assertTrue(real_ctx.data.sampleItems)
            summary = real_ctx.data.summary
            self.assertEqual(summary["appName"], "HEK Desktop")
            self.assertEqual(summary["designTheme"], "m3")
            self.assertEqual(real_ctx.theme.designTheme, "m3")
            self.assertEqual(real_ctx.i18n.language, "en")
            self.assertIsInstance(real_ctx.app, AppBridge)

    def test_cli_parser_and_context_builders(self) -> None:
        parser = qml_preview.build_parser()
        mock_args = parser.parse_args(["--mock", "--theme", "dark", "--lang", "zh-CN"])
        self.assertTrue(mock_args.mock)
        self.assertEqual(mock_args.theme, "dark")
        self.assertEqual(mock_args.lang, "zh-CN")

        with tempfile.TemporaryDirectory() as tmp:
            old_preview = qml_preview.preview_settings
            try:
                qml_preview.preview_settings = lambda: QSettings(
                    str(Path(tmp) / "mock.ini"), QSettings.Format.IniFormat
                )
                mock_ctx = qml_preview.build_preview_context(mock_args)
            finally:
                qml_preview.preview_settings = old_preview
            self.assertEqual(mock_ctx.data.mode, "mock")
            self.assertEqual(mock_ctx.theme.mode, "dark")
            self.assertEqual(mock_ctx.i18n.language, "zh-CN")
            self.assertTrue(mock_ctx.app.preview)

        real_args = parser.parse_args(["--real"])
        self.assertTrue(real_args.real)


if __name__ == "__main__":
    unittest.main()
