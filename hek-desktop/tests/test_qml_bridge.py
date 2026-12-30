"""Unit tests for qml_bridge (design themes, ThemeBridge, I18n/Font/App)."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from PySide6.QtCore import QSettings  # noqa: E402

from hek_desktop import __version__  # noqa: E402
from hek_desktop.qml_bridge import (  # noqa: E402
    AppBridge,
    DEFAULT_DESIGN_THEME,
    DesignTheme,
    DesignThemeRegistry,
    FontBridge,
    I18nBridge,
    ThemeBridge,
    default_registry,
)
from hek_desktop.qml_bridge.theme_bridge import KEY_DESIGN_THEME  # noqa: E402
from hek_desktop.theme.font_manager import FontManager  # noqa: E402
from hek_desktop.theme.tokens import (  # noqa: E402
    DARK_M3,
    ELEVATION,
    LIGHT_M3,
    MOTION,
    PALETTES,
    SHAPE,
    TYPOGRAPHY,
)


class _SettingsCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ini = Path(self._tmp.name) / "qml-bridge.ini"
        self.settings = QSettings(str(self.ini), QSettings.Format.IniFormat)
        self.addCleanup(self.settings.deleteLater)

    def reopen(self) -> QSettings:
        self.settings.sync()
        return QSettings(str(self.ini), QSettings.Format.IniFormat)


class DesignThemeRegistryTests(unittest.TestCase):
    def test_default_registry_only_has_m3(self) -> None:
        registry = default_registry()
        self.assertEqual(registry.ids(), ["m3"])
        theme = registry.get("m3")
        self.assertIsNotNone(theme)
        assert theme is not None
        self.assertEqual(theme.id, "m3")
        self.assertEqual(theme.label_key, "settings.design_theme_m3")
        self.assertEqual(theme.tokens, "m3")
        self.assertEqual(theme.qml_module, "Hek.Controls.m3")
        available = registry.available()
        self.assertEqual(len(available), 1)
        item = available[0]
        self.assertEqual(item["id"], "m3")
        self.assertEqual(item["label_key"], "settings.design_theme_m3")
        self.assertEqual(item["labelKey"], "settings.design_theme_m3")
        self.assertEqual(item["qml_module"], "Hek.Controls.m3")
        self.assertEqual(item["qmlModule"], "Hek.Controls.m3")
        self.assertEqual(DEFAULT_DESIGN_THEME, "m3")

    def test_registry_rejects_duplicates_and_invalid_ids(self) -> None:
        registry = default_registry()
        with self.assertRaises(ValueError):
            registry.register(DesignTheme("m3", "x", "m3", "Hek.Controls.m3"))
        with self.assertRaises(ValueError):
            registry.register(DesignTheme("Bad ID", "x", "m3", "Hek.Controls.m3"))
        with self.assertRaises(ValueError):
            registry.register(DesignTheme("empty-label", "", "m3", "Hek.Controls.m3"))
        extra = registry.register(
            DesignTheme("future-theme", "settings.design_theme_future", "m3", "Hek.Controls.future")
        )
        self.assertEqual(extra.id, "future-theme")
        self.assertEqual(registry.normalize("future-theme"), "future-theme")
        self.assertEqual(registry.normalize("unknown"), "m3")

    def test_registry_instances_are_independent(self) -> None:
        first = default_registry()
        second = default_registry()
        first.register(DesignTheme("other", "label", "m3", "Hek.Controls.other"))
        self.assertEqual(second.ids(), ["m3"])


class ThemeBridgeTests(_SettingsCase):
    def test_defaults_and_token_alignment(self) -> None:
        bridge = ThemeBridge(settings=self.settings)
        self.assertEqual(bridge.mode, "light")
        self.assertEqual(bridge.designTheme, "m3")
        self.assertEqual(bridge.scale, 1.0)
        self.assertEqual(bridge.palette, LIGHT_M3)
        self.assertEqual(bridge.shape, SHAPE)
        self.assertEqual(bridge.motion, MOTION)
        self.assertEqual(
            bridge.elevation,
            {str(level): [int(v) for v in values] for level, values in ELEVATION.items()},
        )
        self.assertEqual(set(bridge.typography), set(TYPOGRAPHY))
        for role, (size, line, weight) in TYPOGRAPHY.items():
            entry = bridge.typography[role]
            self.assertEqual(entry["size"], size)
            self.assertEqual(entry["lineHeight"], line)
            self.assertEqual(entry["weight"], weight)
        themes = bridge.availableDesignThemes
        self.assertEqual([item["id"] for item in themes], ["m3"])
        # No design_theme key is written merely by reading defaults.
        self.assertFalse(self.settings.contains(KEY_DESIGN_THEME))

    def test_apply_mode_switches_palette_persists_and_normalizes(self) -> None:
        bridge = ThemeBridge(settings=self.settings)
        events: list[tuple[str, object]] = []
        bridge.modeChanged.connect(lambda value: events.append(("mode", value)))
        bridge.paletteChanged.connect(lambda: events.append(("palette", bridge.palette)))

        self.assertEqual(bridge.applyMode("dark"), "dark")
        self.assertEqual(bridge.mode, "dark")
        self.assertEqual(bridge.palette, DARK_M3)
        self.assertEqual(self.reopen().value("theme"), "dark")
        self.assertIn(("mode", "dark"), events)
        self.assertTrue(any(kind == "palette" for kind, _ in events))

        self.assertEqual(bridge.applyMode("sepia"), "light")
        self.assertEqual(bridge.mode, "light")
        self.assertEqual(bridge.palette, LIGHT_M3)
        self.assertEqual(self.reopen().value("theme"), "light")

        # Invalid value persisted by another actor normalizes to light.
        self.settings.setValue("theme", "neon")
        self.settings.sync()
        reloaded = ThemeBridge(settings=self.settings)
        self.assertEqual(reloaded.mode, "light")
        self.assertEqual(reloaded.palette, LIGHT_M3)

    def test_invalid_design_theme_normalizes_to_m3_and_writes_back(self) -> None:
        self.settings.setValue(KEY_DESIGN_THEME, "neon")
        self.settings.sync()
        bridge = ThemeBridge(settings=self.settings)
        self.assertEqual(bridge.designTheme, "m3")
        self.assertEqual(self.reopen().value(KEY_DESIGN_THEME), "m3")

    def test_unregistered_design_theme_is_rejected(self) -> None:
        bridge = ThemeBridge(settings=self.settings)
        changed: list[str] = []
        bridge.designThemeChanged.connect(changed.append)
        self.assertFalse(bridge.setDesignTheme("unknown-theme"))
        self.assertEqual(bridge.designTheme, "m3")
        self.assertIsNone(self.settings.value(KEY_DESIGN_THEME))
        self.assertEqual(changed, [])

        self.assertTrue(bridge.setDesignTheme("m3"))
        self.assertEqual(bridge.designTheme, "m3")
        self.assertEqual(self.reopen().value(KEY_DESIGN_THEME), "m3")

        registry = DesignThemeRegistry(
            [
                DesignTheme(
                    "m3", "settings.design_theme_m3", "m3", "Hek.Controls.m3"
                ),
                DesignTheme("alt", "settings.design_theme_alt", "m3", "Hek.Controls.alt"),
            ]
        )
        bridge2 = ThemeBridge(settings=self.settings, registry=registry)
        self.assertTrue(bridge2.setDesignTheme("alt"))
        self.assertEqual(bridge2.designTheme, "alt")
        self.assertEqual(changed, [])
        emitted: list[str] = []
        bridge2.designThemeChanged.connect(emitted.append)
        self.assertTrue(bridge2.setDesignTheme("m3"))
        self.assertEqual(emitted, ["m3"])

    def test_font_scale_updates_typography_and_scale(self) -> None:
        settings = self.settings
        settings.setValue("font_scale", "large")
        settings.sync()
        manager = FontManager()
        fonts = FontBridge(settings=settings, manager=manager)
        self.assertAlmostEqual(fonts.scale, 1.2)
        theme = ThemeBridge(settings=settings, fonts=fonts)
        self.assertAlmostEqual(theme.scale, 1.2)
        for role, (size, line, weight) in TYPOGRAPHY.items():
            entry = theme.typography[role]
            self.assertEqual(entry["size"], int(round(size * 1.2)))
            self.assertEqual(entry["lineHeight"], int(round(line * 1.2)))
            self.assertEqual(entry["weight"], weight)

        scale_events: list[float] = []
        type_events: list[int] = []
        theme.scaleChanged.connect(lambda: scale_events.append(theme.scale))
        theme.typographyChanged.connect(lambda: type_events.append(1))
        fonts.setScaleMode("compact")
        self.assertAlmostEqual(fonts.scale, 0.9)
        self.assertAlmostEqual(theme.scale, 0.9)
        self.assertTrue(scale_events)
        self.assertTrue(type_events)
        self.assertEqual(
            theme.typography["body_medium"]["size"], int(round(14 * 0.9))
        )
        self.assertEqual(self.reopen().value("font_scale"), "compact")

    def test_palette_matches_shared_palette_map(self) -> None:
        for mode, expected in PALETTES.items():
            bridge = ThemeBridge(settings=self.settings)
            bridge.applyMode(mode)
            self.assertEqual(bridge.palette, expected)


class I18nBridgeTests(_SettingsCase):
    def tearDown(self) -> None:
        from hek_desktop.i18n import language_manager

        language_manager.set_language("en")
        super().tearDown()

    def test_language_switch_increments_revision_and_translates(self) -> None:
        bridge = I18nBridge(settings=self.settings)
        bridge.setLanguage("en")
        baseline = bridge.revision
        self.assertEqual(bridge.t("qml_preview.title"), "HEK Desktop QML Preview")
        language_events: list[str] = []
        revision_events: list[int] = []
        bridge.languageChanged.connect(language_events.append)
        bridge.revisionChanged.connect(lambda: revision_events.append(bridge.revision))

        self.assertEqual(bridge.setLanguage("zh-CN"), "zh-CN")
        self.assertEqual(bridge.language, "zh-CN")
        self.assertEqual(bridge.revision, baseline + 1)
        self.assertEqual(bridge.t("qml_preview.title"), "HEK Desktop QML 预览")
        self.assertEqual(self.reopen().value("language"), "zh-CN")
        self.assertEqual(language_events, ["zh-CN"])
        self.assertEqual(revision_events, [baseline + 1])

        self.assertEqual(bridge.setLanguage("en"), "en")
        self.assertEqual(bridge.revision, baseline + 2)
        self.assertEqual(bridge.t("qml_preview.title"), "HEK Desktop QML Preview")
        self.assertEqual(self.reopen().value("language"), "en")

    def test_missing_key_and_args(self) -> None:
        bridge = I18nBridge(settings=self.settings)
        bridge.setLanguage("en")
        self.assertEqual(bridge.t("does.not.exist"), "does.not.exist")
        self.assertEqual(
            bridge.t("qml_preview.current_value", {"value": "dark"}),
            "Current: dark",
        )
        self.assertEqual(bridge.t("qml_preview.current_value", "not-a-dict"), "Current: {value}")

    def test_initial_language_read_from_settings(self) -> None:
        self.settings.setValue("language", "zh-CN")
        self.settings.sync()
        bridge = I18nBridge(settings=self.settings)
        self.assertEqual(bridge.language, "zh-CN")
        self.assertEqual(bridge.t("qml_preview.mode_dark"), "深色")


class FontAndAppBridgeTests(_SettingsCase):
    def test_font_bridge_reads_preferences_and_normalizes(self) -> None:
        self.settings.setValue("font", "misans")
        self.settings.setValue("font_scale", "invalid-mode")
        self.settings.sync()
        manager = FontManager()
        fonts = FontBridge(settings=self.settings, manager=manager)
        self.assertEqual(fonts.fontMode, "misans")
        self.assertEqual(fonts.scaleMode, "auto")
        self.assertTrue(fonts.family)
        self.assertTrue(fonts.families)
        self.assertGreaterEqual(len(fonts.families), 1)
        self.assertIn(fonts.family, fonts.families)

    def test_app_bridge_constants(self) -> None:
        app = AppBridge(preview=True)
        self.assertEqual(app.appName, "HEK Desktop")
        self.assertEqual(app.appVersion, __version__)
        self.assertEqual(app.organization, "HEK")
        self.assertTrue(app.platform)
        self.assertTrue(app.preview)
        self.assertFalse(AppBridge().preview)


class ImportIsolationTests(unittest.TestCase):
    def test_importing_qml_bridge_does_not_load_qt_widgets(self) -> None:
        code = (
            "import sys; import hek_desktop.qml_bridge; "
            "print('PySide6.QtWidgets' in sys.modules)"
        )
        env = dict(os.environ)
        env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
        result = subprocess.run(
            [sys.executable, "-c", code],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=60,
            env=env,
        )
        self.assertEqual(result.returncode, 0, msg=result.stderr)
        self.assertEqual(result.stdout.strip(), "False")

    def test_qml_bridge_sources_do_not_import_qt_widgets(self) -> None:
        package = SRC / "hek_desktop" / "qml_bridge"
        for path in package.rglob("*.py"):
            text = path.read_text(encoding="utf-8")
            for line in text.splitlines():
                stripped = line.strip()
                self.assertFalse(
                    stripped.startswith("from PySide6.QtWidgets")
                    or stripped.startswith("import PySide6.QtWidgets"),
                    msg=f"{path.name}: {line}",
                )


if __name__ == "__main__":
    unittest.main()
