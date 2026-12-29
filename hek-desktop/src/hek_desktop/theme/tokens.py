"""Material Design 3 tokens for HEK Desktop.

Implements the Material 3 color system (light scheme based on a blue seed),
shape scale, elevation scale, motion durations and typography scale.  The
``COLORS`` mapping is kept as a convenience facade over the role tokens so
older modules and tests continue to resolve semantic colours.
"""

from __future__ import annotations

# ── Material 3 light color scheme (blue seed) ─────────────────────────────
LIGHT_M3: dict[str, str] = {
    # Primary：保留品牌蓝，收敛浅底为克制的中性浅蓝
    "primary": "#0061A4",
    "on_primary": "#FFFFFF",
    "primary_container": "#E7EDFD",
    "on_primary_container": "#1D3F8A",
    "primary_hover": "#00558F",
    "primary_pressed": "#004A7D",
    # Secondary
    "secondary": "#5A5A5A",
    "on_secondary": "#FFFFFF",
    "secondary_container": "#E9E9E9",
    "on_secondary_container": "#2C2C2C",
    # Tertiary
    "tertiary": "#6B5778",
    "on_tertiary": "#FFFFFF",
    "tertiary_container": "#F2DAFF",
    "on_tertiary_container": "#251431",
    # Error
    "error": "#B3261E",
    "on_error": "#FFFFFF",
    "error_container": "#FCEAE8",
    "on_error_container": "#8C1D18",
    "error_hover": "#9A2019",
    "error_pressed": "#801A14",
    # Neutral surfaces：去除紫蓝底，改为中性浅灰画布与灰白面板
    "surface": "#F2F2F2",
    "on_surface": "#2C2C2C",
    "surface_variant": "#E4E4E4",
    "on_surface_variant": "#636363",
    "surface_container_lowest": "#FAFAFA",
    "surface_container_low": "#F7F7F7",
    "surface_container": "#EFEFEF",
    "surface_container_high": "#E8E8E8",
    "surface_container_highest": "#E0E0E0",
    "background": "#F2F2F2",
    "on_background": "#2C2C2C",
    # Outline：细边框基线
    "outline": "#C4C4C4",
    "outline_variant": "#E2E2E2",
    # Inverse
    "inverse_surface": "#2F3033",
    "inverse_on_surface": "#F0F0F7",
    "inverse_primary": "#9ECAFF",
    "surface_tint": "#0061A4",
    # Custom semantic roles（浅语义底 + 深语义字）
    "success": "#146C2E",
    "on_success": "#FFFFFF",
    "success_container": "#E6F4EA",
    "on_success_container": "#146C2E",
    "warning": "#7A4B00",
    "on_warning": "#FFFFFF",
    "warning_container": "#FDF3E0",
    "on_warning_container": "#7A4B00",
    # Scrim / state layers
    "scrim": "#000000",
    "state_hover": "#141A1C1E",   # on-surface at 8% (AARRGGBB)
    "state_focus": "#1F1A1C1E",   # 12% via style sheets as needed
    # 工作台语义色：与全局中性色阶保持一致
    "workspace_canvas": "#F2F2F2",
    "workspace_panel": "#FAFAFA",
    "workspace_subtle": "#EEEEEE",
    "workspace_border": "#E2E2E2",
    "workspace_border_strong": "#C9C9C9",
    "workspace_ink": "#2C2C2C",
    "workspace_muted": "#6B6B6B",
    "workspace_accent_soft": "#E7EDFD",
    "workspace_accent_ink": "#2F5FC4",
}

# ── Material 3 dark color scheme (blue seed) ──────────────────────────────
DARK_M3: dict[str, str] = {
    # Primary
    "primary": "#A6C8FF",
    "on_primary": "#003259",
    "primary_container": "#1E3152",
    "on_primary_container": "#D1E4FF",
    "primary_hover": "#BCD6FF",
    "primary_pressed": "#D0E3FF",
    # Secondary
    "secondary": "#BCC7DB",
    "on_secondary": "#263141",
    "secondary_container": "#2C3037",
    "on_secondary_container": "#D7E3F7",
    # Tertiary
    "tertiary": "#D7BDE4",
    "on_tertiary": "#3B2948",
    "tertiary_container": "#523F60",
    "on_tertiary_container": "#F2DAFF",
    # Error
    "error": "#FFB4AB",
    "on_error": "#690005",
    "error_container": "#4A1815",
    "on_error_container": "#FFDAD6",
    "error_hover": "#FFC9C2",
    "error_pressed": "#FFDAD6",
    # Neutral surfaces：中性深灰层级
    "surface": "#141517",
    "on_surface": "#E6E8EC",
    "surface_variant": "#353940",
    "on_surface_variant": "#A0A6B0",
    "surface_container_lowest": "#1B1D20",
    "surface_container_low": "#202327",
    "surface_container": "#262A30",
    "surface_container_high": "#2C3037",
    "surface_container_highest": "#333840",
    "background": "#141517",
    "on_background": "#E6E8EC",
    # Outline
    "outline": "#4A505A",
    "outline_variant": "#343940",
    # Inverse
    "inverse_surface": "#E1E2E9",
    "inverse_on_surface": "#2F3033",
    "inverse_primary": "#0061A4",
    "surface_tint": "#A6C8FF",
    # Custom semantic roles
    "success": "#6DD58C",
    "on_success": "#00391A",
    "success_container": "#123A22",
    "on_success_container": "#C6F0D0",
    "warning": "#FFB960",
    "on_warning": "#422B00",
    "warning_container": "#3D2B0D",
    "on_warning_container": "#FFE0B2",
    # Scrim / state layers
    "scrim": "#000000",
    "state_hover": "#14E1E2E9",
    "state_focus": "#1FE1E2E9",
    # 工作台语义色：与全局中性深灰层级保持一致
    "workspace_canvas": "#141517",
    "workspace_panel": "#1B1D20",
    "workspace_subtle": "#262A30",
    "workspace_border": "#343940",
    "workspace_border_strong": "#4A505A",
    "workspace_ink": "#E6E8EC",
    "workspace_muted": "#A0A6B0",
    "workspace_accent_soft": "#1E3152",
    "workspace_accent_ink": "#9EC2FF",
}

PALETTES: dict[str, dict[str, str]] = {"light": LIGHT_M3, "dark": DARK_M3}
M3: dict[str, str] = dict(LIGHT_M3)

# ── Shape scale (dp) ──────────────────────────────────────────────────────
SHAPE: dict[str, int] = {
    "none": 0,
    "extra_small": 4,
    "small": 8,
    "medium": 12,
    "large": 16,
    "extra_large": 28,
    "full": 999,
}

# ── Spacing scale (dp) ────────────────────────────────────────────────────
SPACE: dict[str, int] = {
    "xs": 4,
    "sm": 8,
    "md": 12,
    "lg": 16,
    "xl": 20,
    "2xl": 24,
    "3xl": 32,
    "4xl": 48,
    "5xl": 64,
}

# ── Elevation (dp) and shadow parameters ──────────────────────────────────
ELEVATION: dict[int, tuple[int, int, int]] = {
    # level: (blur radius, y offset, alpha)
    0: (0, 0, 0),
    1: (12, 2, 38),
    2: (18, 4, 48),
    3: (28, 6, 64),
    4: (36, 8, 80),
    5: (44, 10, 96),
}

# ── Motion (ms) ───────────────────────────────────────────────────────────
MOTION: dict[str, int] = {
    "short": 100,
    "medium": 200,
    "long": 300,
    "extra_long": 400,
}

# Material Design 3 type scale: role -> (size px, line-height px, weight)
TYPOGRAPHY: dict[str, tuple[int, int, int]] = {
    "display_large": (57, 64, 400),
    "display_medium": (45, 52, 400),
    "display_small": (36, 44, 400),
    "headline_large": (32, 40, 400),
    "headline_medium": (28, 36, 400),
    "headline_small": (24, 32, 400),
    "title_large": (22, 28, 400),
    "title_medium": (16, 24, 500),
    "title_small": (14, 20, 500),
    "body_large": (16, 24, 400),
    "body_medium": (14, 20, 400),
    "body_small": (12, 16, 400),
    "label_large": (14, 20, 500),
    "label_medium": (12, 16, 500),
    "label_small": (11, 16, 500),
}

# (container, on-container, icon/semantic accent)
def build_tone_colors() -> dict[str, tuple[str, str, str]]:
    return {
        "success": (M3["success_container"], M3["on_success_container"], M3["success"]),
        "warning": (M3["warning_container"], M3["on_warning_container"], M3["warning"]),
        "danger": (M3["error_container"], M3["on_error_container"], M3["error"]),
        "info": (M3["primary_container"], M3["on_primary_container"], M3["primary"]),
        "neutral": (M3["surface_container_highest"], M3["on_surface_variant"], M3["on_surface_variant"]),
        "processing": (M3["tertiary_container"], M3["on_tertiary_container"], M3["tertiary"]),
    }


TONE_COLORS: dict[str, tuple[str, str, str]] = build_tone_colors()

STATUS_TONES: dict[str, str] = {
    "正常": "success",
    "已完成": "success",
    "已通过": "success",
    "启用": "success",
    "成功": "success",
    "待处理": "warning",
    "待审核": "warning",
    "进行中": "info",
    "处理中": "info",
    "禁用": "danger",
    "失败": "danger",
    "异常": "danger",
    "旧版": "warning",
    "按需": "neutral",
    "clean": "success",
    "drift": "warning",
    "fresh": "info",
    "blocked": "danger",
}

# Semantic facade used across the Desktop codebase.
def build_colors() -> dict[str, str]:
    return {
        "primary": M3["primary"],
        "primary_hover": M3["primary_hover"],
        "primary_soft": M3["primary_container"],
        "accent": M3["tertiary"],
        "background": M3["background"],
        "panel": M3["surface_container_lowest"],
        "surface_alt": M3["surface_container_low"],
        "border": M3["outline_variant"],
        "border_strong": M3["outline"],
        "control_border": M3["outline"],
        "text": M3["on_surface"],
        "heading": M3["on_surface"],
        "muted": M3["on_surface_variant"],
        "subtle": M3["on_surface_variant"],
        "success": M3["success"],
        "success_soft": M3["success_container"],
        "warning": M3["warning"],
        "warning_soft": M3["warning_container"],
        "danger": M3["error"],
        "danger_soft": M3["error_container"],
        "info": M3["primary"],
        "info_soft": M3["primary_container"],
    }


COLORS: dict[str, str] = build_colors()


def set_palette(theme: str) -> None:
    """Mutate the shared M3/derived dicts in place so existing imports update."""
    palette = PALETTES.get(theme, LIGHT_M3)
    M3.clear()
    M3.update(palette)
    TONE_COLORS.clear()
    TONE_COLORS.update(build_tone_colors())
    COLORS.clear()
    COLORS.update(build_colors())

# Material icon ligature names used by the component kit.
ICONS: dict[str, str] = {
    "info": "info",
    "success": "check_circle",
    "warning": "warning",
    "danger": "error",
    "error": "error",
    "close": "close",
    "arrow_drop_down": "arrow_drop_down",
    "check": "check",
    "progress": "pending",
    "none": "radio_button_unchecked",
}
