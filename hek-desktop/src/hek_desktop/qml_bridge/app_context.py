"""QML bridge context: build bridges, register singletons, load preview QML."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from PySide6.QtCore import Property, QObject, QSettings, QUrl, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtQml import QQmlApplicationEngine, qmlRegisterSingletonInstance

from ..constants import APPLICATION, ORGANIZATION
from ..i18n import normalize_language
from ..theme.fonts import FONT_DIR, ICON_FILE, MISANS_FILES
from ..theme.manager import KEY_THEME, normalize_theme
from .app_bridge import AppBridge
from .font_bridge import FontBridge
from .i18n_bridge import I18nBridge
from .theme_bridge import ThemeBridge

QML_IMPORT_PATH: Path = Path(__file__).resolve().parent.parent / "qml"
PREVIEW_WINDOW_QML: str = "preview/PreviewWindow.qml"


def preview_settings() -> QSettings:
    """Isolated preview QSettings scope so dev previews never touch real user settings."""
    return QSettings(
        QSettings.Format.IniFormat,
        QSettings.Scope.UserScope,
        "HEK-Preview",
        "HEK Desktop Preview",
    )


class PreviewDataProvider(QObject):
    """Mock or real preview data injected into the preview page."""

    dataChanged = Signal()

    def __init__(self, mode: str = "mock", parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._mode = "real" if str(mode).lower() == "real" else "mock"
        self._summary: dict[str, str] = {}
        self._items: list[dict[str, str]] = []
        self._rebuild()

    def _rebuild(self) -> None:
        if self._mode == "real":
            self._items = [
                {"id": key, "labelKey": label_key, "value": value}
                for key, label_key, value in (
                    ("appName", "qml_preview.real_app_name", self._summary.get("appName", "")),
                    ("appVersion", "qml_preview.real_app_version", self._summary.get("appVersion", "")),
                    ("theme", "qml_preview.real_theme", self._summary.get("theme", "")),
                    (
                        "designTheme",
                        "qml_preview.real_design_theme",
                        self._summary.get("designTheme", ""),
                    ),
                    ("language", "qml_preview.real_language", self._summary.get("language", "")),
                    (
                        "fontFamily",
                        "qml_preview.real_font_family",
                        self._summary.get("fontFamily", ""),
                    ),
                    ("scale", "qml_preview.real_scale", self._summary.get("scale", "")),
                )
            ]
        else:
            self._items = [
                {"id": "mock-1", "labelKey": "qml_preview.mock_item_1", "value": "mock"},
                {"id": "mock-2", "labelKey": "qml_preview.mock_item_2", "value": "mock"},
            ]

    def set_summary(self, summary: dict[str, Any]) -> None:
        self._summary = {str(k): "" if v is None else str(v) for k, v in summary.items()}
        self._rebuild()
        self.dataChanged.emit()

    def _get_mode(self) -> str:
        return self._mode

    mode = Property(str, _get_mode, notify=dataChanged)

    def _get_items(self) -> list[dict[str, str]]:
        return [dict(item) for item in self._items]

    sampleItems = Property("QVariantList", _get_items, notify=dataChanged)

    def _get_summary(self) -> dict[str, str]:
        return dict(self._summary)

    summary = Property("QVariantMap", _get_summary, notify=dataChanged)


@dataclass
class BridgeContext:
    settings: QSettings
    theme: ThemeBridge
    i18n: I18nBridge
    fonts: FontBridge
    app: AppBridge
    data: PreviewDataProvider


def _real_summary(context: BridgeContext) -> dict[str, str]:
    return {
        "appName": context.app.appName,
        "appVersion": context.app.appVersion,
        "theme": context.theme.mode,
        "designTheme": context.theme.designTheme,
        "language": context.i18n.language,
        "fontFamily": context.fonts.family,
        "scale": f"{context.fonts.scale:g}",
    }


def build_bridge_context(
    *,
    settings: QSettings | None = None,
    preview: bool = False,
    data_source: PreviewDataProvider | None = None,
    mode: str | None = None,
    theme_mode: str | None = None,
    language: str | None = None,
) -> BridgeContext:
    """Create bridges for a preview/app session; ``settings`` is injectable for tests."""
    if settings is None:
        settings = preview_settings() if preview else QSettings(ORGANIZATION, APPLICATION)
    if theme_mode is not None:
        settings.setValue(KEY_THEME, normalize_theme(theme_mode))
    if language is not None:
        settings.setValue("language", normalize_language(language))

    fonts = FontBridge(settings=settings)
    theme = ThemeBridge(settings=settings, fonts=fonts)
    i18n = I18nBridge(settings=settings)
    app = AppBridge(preview=preview)
    resolved_mode = mode or ("mock" if preview else "real")
    data = data_source if data_source is not None else PreviewDataProvider(resolved_mode)
    context = BridgeContext(
        settings=settings,
        theme=theme,
        i18n=i18n,
        fonts=fonts,
        app=app,
        data=data,
    )
    if data.mode == "real":
        data.set_summary(_real_summary(context))
    return context


def register_bridge_singletons(engine: QQmlApplicationEngine | None, context: BridgeContext) -> None:
    """Register the ``Hek.Bridge`` singletons.

    Call this before constructing ``QQmlApplicationEngine`` (PySide6 6.12
    corrupts default-property assignment if Python singleton types are
    registered after an engine exists); ``engine`` is accepted for API
    compatibility and may be ``None``.
    """
    qmlRegisterSingletonInstance(ThemeBridge, "Hek.Bridge", 1, 0, "ThemeBridge", context.theme)
    qmlRegisterSingletonInstance(I18nBridge, "Hek.Bridge", 1, 0, "I18nBridge", context.i18n)
    qmlRegisterSingletonInstance(FontBridge, "Hek.Bridge", 1, 0, "FontBridge", context.fonts)
    qmlRegisterSingletonInstance(AppBridge, "Hek.Bridge", 1, 0, "AppBridge", context.app)
    qmlRegisterSingletonInstance(
        PreviewDataProvider, "Hek.Bridge", 1, 0, "PreviewData", context.data
    )


def register_qml_fonts() -> int:
    """Register bundled fonts for QML text (no QWidget/QApplication needed)."""
    loaded = 0
    for filename in (*MISANS_FILES, ICON_FILE):
        path = FONT_DIR / filename
        if path.exists():
            if QFontDatabase.addApplicationFont(str(path)) >= 0:
                loaded += 1
    return loaded


def create_preview_engine(
    context: BridgeContext, warnings: list[str] | None = None
) -> QQmlApplicationEngine:
    """Create a QQmlApplicationEngine with the import path, singletons and preview window."""
    register_bridge_singletons(None, context)
    engine = QQmlApplicationEngine()
    if warnings is not None:
        engine.warnings.connect(
            lambda items: warnings.extend(str(item.toString()) for item in items)
        )
    engine.addImportPath(str(QML_IMPORT_PATH))
    engine.load(QUrl.fromLocalFile(str(QML_IMPORT_PATH / PREVIEW_WINDOW_QML)))
    return engine


__all__ = [
    "PREVIEW_WINDOW_QML",
    "QML_IMPORT_PATH",
    "BridgeContext",
    "PreviewDataProvider",
    "build_bridge_context",
    "create_preview_engine",
    "preview_settings",
    "register_bridge_singletons",
    "register_qml_fonts",
]
