"""Python → QML bridge for HEK Desktop (QtCore/QtGui/QtQml only, no QtWidgets)."""

from __future__ import annotations

from .app_bridge import AppBridge
from .app_context import (
    PREVIEW_WINDOW_QML,
    QML_IMPORT_PATH,
    BridgeContext,
    PreviewDataProvider,
    build_bridge_context,
    create_preview_engine,
    preview_settings,
    register_bridge_singletons,
    register_qml_fonts,
)
from .design_themes import (
    DEFAULT_DESIGN_THEME,
    DEFAULT_REGISTRY,
    DesignTheme,
    DesignThemeRegistry,
    default_registry,
)
from .font_bridge import FontBridge
from .i18n_bridge import I18nBridge
from .theme_bridge import KEY_DESIGN_THEME, ThemeBridge

__all__ = [
    "AppBridge",
    "BridgeContext",
    "DEFAULT_DESIGN_THEME",
    "DEFAULT_REGISTRY",
    "DesignTheme",
    "DesignThemeRegistry",
    "FontBridge",
    "I18nBridge",
    "KEY_DESIGN_THEME",
    "PREVIEW_WINDOW_QML",
    "PreviewDataProvider",
    "QML_IMPORT_PATH",
    "ThemeBridge",
    "build_bridge_context",
    "create_preview_engine",
    "default_registry",
    "preview_settings",
    "register_bridge_singletons",
    "register_qml_fonts",
]
