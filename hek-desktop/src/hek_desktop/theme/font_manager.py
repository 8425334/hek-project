"""Global font management with resolution-aware auto adaptation.

The manager owns two persisted preferences:

* ``font`` — either ``auto`` (pick the best typeface for the current screen)
  or an explicit font option code.
* ``font_scale`` — either ``auto`` (follow the resolution tier) or an explicit
  size scale.

Auto mode inspects the primary screen's logical resolution, DPI and device
pixel ratio.  Compact, non-HiDPI displays favour system-hinted CJK faces for
crisp small glyphs; standard and high-resolution displays use the bundled
MiSans; high-resolution / HiDPI and ultra-wide 4K screens additionally scale
the whole UI (typography, icon glyphs, QSS pixel metrics, layout metrics and
Markdown views) together so text never outgrows its containers.  Changing
either preference updates the application font, all existing widgets, QSS
metrics, layout metrics and Markdown documents in place.
"""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication, QScreen

from .tokens import TYPOGRAPHY

KEY_FONT = "font"
KEY_FONT_SCALE = "font_scale"
DEFAULT_FONT_MODE = "auto"
DEFAULT_FONT_SCALE_MODE = "auto"

AUTO = "auto"


@dataclass(frozen=True)
class FontOption:
    """A selectable UI typeface and its ordered fallback family list."""

    code: str
    label_key: str
    families: tuple[str, ...]
    bundled: bool = False
    check_family: str = ""


@dataclass(frozen=True)
class ScreenProfile:
    """Resolution facts and the resulting adaptation for the active display."""

    width: int
    height: int
    logical_dpi: float
    device_pixel_ratio: float
    tier: str
    scale: float
    recommended_font: str


@dataclass(frozen=True)
class ResolvedFont:
    """Effective font families and size scale produced by the manager."""

    mode: str
    scale_mode: str
    families: tuple[str, ...]
    scale: float
    profile: ScreenProfile


FONT_OPTIONS: dict[str, FontOption] = {
    "auto": FontOption("auto", "settings.font_auto", (), bundled=True),
    "misans": FontOption(
        "misans",
        "font.misans",
        ("MiSans", "Noto Sans SC", "Microsoft YaHei UI", "PingFang SC", "sans-serif"),
        bundled=True,
        check_family="MiSans",
    ),
    "yahei": FontOption(
        "yahei",
        "font.yahei",
        ("Microsoft YaHei UI", "Microsoft YaHei", "MiSans", "sans-serif"),
        check_family="Microsoft YaHei UI",
    ),
    "noto": FontOption(
        "noto",
        "font.noto",
        ("Noto Sans SC", "MiSans", "sans-serif"),
        check_family="Noto Sans SC",
    ),
    "pingfang": FontOption(
        "pingfang",
        "font.pingfang",
        ("PingFang SC", "MiSans", "sans-serif"),
        check_family="PingFang SC",
    ),
    "segoe": FontOption(
        "segoe",
        "font.segoe",
        ("Segoe UI", "Microsoft YaHei UI", "MiSans", "sans-serif"),
        check_family="Segoe UI",
    ),
}
FONT_OPTION_ORDER: tuple[str, ...] = (
    "auto",
    "misans",
    "yahei",
    "noto",
    "pingfang",
    "segoe",
)

# Auto scale by resolution tier.  Low/standard resolutions keep the design
# baseline (1.0) so existing layouts stay intact; large pixel counts scale up.
TIER_SCALES: dict[str, float] = {
    "compact": 1.0,
    "standard": 1.0,
    "high": 1.08,
    "ultra": 1.15,
}
TIER_LABEL_KEYS: dict[str, str] = {
    "compact": "settings.font_tier.compact",
    "standard": "settings.font_tier.standard",
    "high": "settings.font_tier.high",
    "ultra": "settings.font_tier.ultra",
}
FONT_SCALE_MODES: dict[str, float | None] = {
    "auto": None,
    "compact": 0.9,
    "standard": 1.0,
    "comfortable": 1.1,
    "large": 1.2,
}
FONT_SCALE_ORDER: tuple[str, ...] = (
    "auto",
    "compact",
    "standard",
    "comfortable",
    "large",
)

_COMPACT_FONT_PREFERENCE = ("yahei", "pingfang", "noto", "misans")
_MONO_FAMILIES = frozenset(
    {
        "cascadia mono",
        "jetbrains mono",
        "consolas",
        "dejavu sans mono",
        "courier new",
        "menlo",
        "monospace",
    }
)


def normalize_font_mode(code: str | None) -> str:
    value = str(code or "").strip().lower()
    return value if value in FONT_OPTIONS else DEFAULT_FONT_MODE


def normalize_font_scale_mode(code: str | None) -> str:
    value = str(code or "").strip().lower()
    return value if value in FONT_SCALE_MODES else DEFAULT_FONT_SCALE_MODE


def available_font_codes() -> list[str]:
    """Return selectable font codes, filtered to bundled/installed faces."""
    installed: set[str] = set()
    if QGuiApplication.instance() is not None:
        installed = {str(name).casefold() for name in QFontDatabase.families()}
    codes = ["auto"]
    for code in FONT_OPTION_ORDER[1:]:
        option = FONT_OPTIONS[code]
        if option.bundled or (
            option.check_family and option.check_family.casefold() in installed
        ):
            codes.append(code)
    if len(codes) == 1:
        codes.append("misans")
    return codes


def classify_screen(
    width: int,
    height: int,
    logical_dpi: float = 96.0,
    device_pixel_ratio: float = 1.0,
) -> str:
    """Classify a display into a resolution adaptation tier.

    ``ultra`` covers 4K@100% displays where logical pixels are dense but the OS
    does not scale; ``high`` covers HiDPI and >=1440p displays; ``standard``
    covers 1080p class displays; ``compact`` covers smaller low-DPI screens.
    """
    width = max(0, int(width))
    height = max(0, int(height))
    dpi = float(logical_dpi or 96.0)
    dpr = float(device_pixel_ratio or 1.0)
    hidpi = dpr >= 1.5 or dpi >= 144.0
    if width >= 3200 and dpr < 1.5:
        return "ultra"
    if hidpi or width >= 2560 or height >= 1440:
        return "high"
    if width >= 1920 or height >= 1080:
        return "standard"
    return "compact"


def detect_screen_profile(screen: QScreen | None = None) -> ScreenProfile:
    """Inspect the primary screen and derive its recommended font settings."""
    if screen is None:
        app = QGuiApplication.instance()
        screen = app.primaryScreen() if app is not None else None
    if screen is None:
        return ScreenProfile(1920, 1080, 96.0, 1.0, "standard", 1.0, "misans")
    geometry = screen.geometry()
    width = max(1, int(geometry.width()))
    height = max(1, int(geometry.height()))
    dpi = float(screen.logicalDotsPerInch() or 96.0)
    dpr = float(screen.devicePixelRatio() or 1.0)
    tier = classify_screen(width, height, dpi, dpr)
    available = set(available_font_codes())
    if tier == "compact":
        recommended = next((code for code in _COMPACT_FONT_PREFERENCE if code in available), "misans")
    else:
        recommended = "misans"
    return ScreenProfile(
        width=width,
        height=height,
        logical_dpi=dpi,
        device_pixel_ratio=dpr,
        tier=tier,
        scale=TIER_SCALES[tier],
        recommended_font=recommended,
    )


def resolve_font(
    mode: str | None = None,
    scale_mode: str | None = None,
    profile: ScreenProfile | None = None,
) -> ResolvedFont:
    """Pure resolution of the effective font options (no widget mutation)."""
    resolved_mode = normalize_font_mode(mode)
    resolved_scale_mode = normalize_font_scale_mode(scale_mode)
    active_profile = profile or detect_screen_profile()
    code = (
        active_profile.recommended_font
        if resolved_mode == AUTO
        else resolved_mode
    )
    option = FONT_OPTIONS.get(code, FONT_OPTIONS["misans"])
    scale_override = FONT_SCALE_MODES[resolved_scale_mode]
    scale = active_profile.scale if scale_override is None else scale_override
    return ResolvedFont(
        mode=resolved_mode,
        scale_mode=resolved_scale_mode,
        families=option.families,
        scale=scale,
        profile=active_profile,
    )


def _match_typography_role(
    pixel_size: int,
    weight: int,
    previous_scale: float,
) -> str | None:
    """Reverse-map an existing widget font to the closest typography role."""
    if pixel_size <= 0:
        return None
    base_size = pixel_size / max(previous_scale, 0.01)
    best_role: str | None = None
    best_score = 1.6
    for role, (size, _line, role_weight) in TYPOGRAPHY.items():
        score = abs(size - base_size) + abs(int(weight) - int(role_weight)) / 100.0
        if score < best_score:
            best_role, best_score = role, score
    return best_role


class FontManager(QObject):
    """Applies the active font choice across the whole application."""

    font_changed = Signal(str)
    font_scale_changed = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self._mode = DEFAULT_FONT_MODE
        self._scale_mode = DEFAULT_FONT_SCALE_MODE
        self._resolved = resolve_font(self._mode, self._scale_mode)
        self._applying = False

    @property
    def mode(self) -> str:
        return self._mode

    @property
    def scale_mode(self) -> str:
        return self._scale_mode

    def resolve(self) -> ResolvedFont:
        return self._resolved

    def current_families(self) -> tuple[str, ...]:
        return self._resolved.families

    def current_scale(self) -> float:
        return self._resolved.scale

    def profile(self) -> ScreenProfile:
        return self._resolved.profile

    def apply(
        self,
        code: str | None = None,
        *,
        scale_mode: str | None = None,
        emit: bool = True,
    ) -> ResolvedFont:
        new_mode = normalize_font_mode(code if code is not None else self._mode)
        new_scale_mode = normalize_font_scale_mode(
            scale_mode if scale_mode is not None else self._scale_mode
        )
        resolved = resolve_font(new_mode, new_scale_mode)
        previous = self._resolved
        if resolved == previous:
            self._mode, self._scale_mode = new_mode, new_scale_mode
            return resolved
        self._applying = True
        try:
            self._mode, self._scale_mode, self._resolved = (
                new_mode,
                new_scale_mode,
                resolved,
            )
            self._apply_to_runtime(previous, resolved)
        finally:
            self._applying = False
        if emit:
            self.font_changed.emit(new_mode)
            if new_scale_mode != previous.scale_mode:
                self.font_scale_changed.emit(new_scale_mode)
        return resolved

    def _apply_to_runtime(self, previous: ResolvedFont, current: ResolvedFont) -> None:
        # Import QtWidgets lazily so QML-only processes (QGuiApplication) never load it.
        from PySide6.QtCore import QCoreApplication

        app = QCoreApplication.instance()
        if app is None or app.metaObject().className() != "QApplication":
            return
        from PySide6.QtWidgets import QApplication
        from .fonts import ICON_FAMILY, make_font

        app.setFont(make_font("body_medium"))
        previous_families = {name.casefold() for name in previous.families}
        size_ratio = current.scale / max(previous.scale, 0.01)
        for widget in app.allWidgets():
            try:
                font = widget.font()
            except RuntimeError:
                continue
            families = {str(name).casefold() for name in font.families()}
            if ICON_FAMILY.casefold() in families:
                # Keep icon glyphs proportional to the scaled typography.
                scaled_size = max(1, int(round(font.pixelSize() * size_ratio)))
                if scaled_size != font.pixelSize():
                    icon_font = QFont(font)
                    icon_font.setPixelSize(scaled_size)
                    widget.setFont(icon_font)
                continue
            if families & _MONO_FAMILIES or font.styleHint() == QFont.StyleHint.Monospace:
                # Preserve monospace families but keep their size in sync.
                scaled_size = max(1, int(round(font.pixelSize() * size_ratio)))
                if scaled_size != font.pixelSize():
                    mono_font = QFont(font)
                    mono_font.setPixelSize(scaled_size)
                    widget.setFont(mono_font)
                continue
            role = str(widget.property("hekFontRole") or "")
            if not role:
                if not (families & previous_families):
                    continue
                role = _match_typography_role(
                    font.pixelSize(), int(font.weight()), previous.scale
                )
                if role is None:
                    continue
            try:
                widget.setFont(make_font(role))
            except RuntimeError:
                continue
        try:
            from ..ui.style import refresh_app_style

            refresh_app_style()
        except Exception:  # noqa: BLE001 - style module may be importing
            pass
        try:
            from ..ui.metrics import refresh_metrics

            refresh_metrics()
        except Exception:  # noqa: BLE001 - metrics module may be importing
            pass


font_manager = FontManager()


def current_families() -> tuple[str, ...]:
    return font_manager.current_families()


def current_scale() -> float:
    return font_manager.current_scale()


def set_font_mode(code: str | None) -> ResolvedFont:
    return font_manager.apply(code)


def set_font_scale_mode(code: str | None) -> ResolvedFont:
    return font_manager.apply(scale_mode=code)


__all__ = [
    "AUTO",
    "DEFAULT_FONT_MODE",
    "DEFAULT_FONT_SCALE_MODE",
    "FONT_OPTIONS",
    "FONT_OPTION_ORDER",
    "FONT_SCALE_MODES",
    "FONT_SCALE_ORDER",
    "KEY_FONT",
    "KEY_FONT_SCALE",
    "TIER_LABEL_KEYS",
    "TIER_SCALES",
    "FontManager",
    "FontOption",
    "ResolvedFont",
    "ScreenProfile",
    "available_font_codes",
    "classify_screen",
    "current_families",
    "current_scale",
    "detect_screen_profile",
    "font_manager",
    "normalize_font_mode",
    "normalize_font_scale_mode",
    "resolve_font",
    "set_font_mode",
    "set_font_scale_mode",
]
