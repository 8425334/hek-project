"""Scale-aware layout metrics for the Desktop UI.

Every hard-coded pixel dimension in Python widget code should go through the
helpers in this module so layout stays proportional to typography at every
resolution tier (``compact`` / ``standard`` / ``high`` / ``ultra``) and when
the user changes the global font-size preference.

Values registered through these helpers are re-applied in place whenever the
effective scale changes at runtime, so live preference changes do not leave
already-created widgets at the previous scale.
"""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QLayout, QWidget

from ..theme.font_manager import current_scale

_BINDINGS: dict[int, tuple[object, list[Callable[[], None]]]] = {}


def px(value: int | float) -> int:
    """Scale a design pixel value by the active global UI scale."""
    number = float(value)
    if number == 0:
        return 0
    return max(1, int(round(number * current_scale())))


def _alive(obj: object) -> bool:
    if isinstance(obj, QObject):
        try:
            from shiboken6 import isValid

            return bool(isValid(obj))
        except Exception:  # noqa: BLE001 - optional dependency in tests
            return True
    return True


def bind(obj: QObject, apply: Callable[[], None]) -> Callable[[], None]:
    """Register a metric applier so it re-runs when the UI scale changes."""
    key = id(obj)
    entry = _BINDINGS.get(key)
    if entry is None or entry[0] is not obj:
        _BINDINGS[key] = (obj, [apply])
        try:
            obj.destroyed.connect(lambda *_args, k=key: _BINDINGS.pop(k, None))
        except Exception:  # noqa: BLE001 - non-QObject or already destroyed
            pass
    else:
        entry[1].append(apply)
    return apply


def refresh_metrics() -> None:
    """Re-apply every registered metric at the current global scale."""
    for key, (obj, appliers) in list(_BINDINGS.items()):
        if not _alive(obj):
            _BINDINGS.pop(key, None)
            continue
        for apply in list(appliers):
            try:
                apply()
            except RuntimeError:
                _BINDINGS.pop(key, None)
                break


# ── widget geometry ───────────────────────────────────────────────────────
def fixed_size(widget: QWidget, width: int, height: int) -> None:
    def apply() -> None:
        widget.setFixedSize(px(width), px(height))

    apply()
    bind(widget, apply)


def fixed_width(widget: QWidget, width: int) -> None:
    def apply() -> None:
        widget.setFixedWidth(px(width))

    apply()
    bind(widget, apply)


def fixed_height(widget: QWidget, height: int) -> None:
    def apply() -> None:
        widget.setFixedHeight(px(height))

    apply()
    bind(widget, apply)


def min_width(widget: QWidget, width: int) -> None:
    def apply() -> None:
        widget.setMinimumWidth(px(width))

    apply()
    bind(widget, apply)


def min_height(widget: QWidget, height: int) -> None:
    def apply() -> None:
        widget.setMinimumHeight(px(height))

    apply()
    bind(widget, apply)


def max_width(widget: QWidget, width: int) -> None:
    def apply() -> None:
        widget.setMaximumWidth(px(width))

    apply()
    bind(widget, apply)


def max_height(widget: QWidget, height: int) -> None:
    def apply() -> None:
        widget.setMaximumHeight(px(height))

    apply()
    bind(widget, apply)


def min_size(widget: QWidget, width: int, height: int) -> None:
    def apply() -> None:
        widget.setMinimumSize(px(width), px(height))

    apply()
    bind(widget, apply)


def max_size(widget: QWidget, width: int, height: int) -> None:
    def apply() -> None:
        widget.setMaximumSize(px(width), px(height))

    apply()
    bind(widget, apply)


# ── layouts ───────────────────────────────────────────────────────────────
def margins(layout: QLayout, left: int, top: int, right: int, bottom: int) -> None:
    def apply() -> None:
        layout.setContentsMargins(px(left), px(top), px(right), px(bottom))

    apply()
    bind(layout, apply)


def spacing(layout: QLayout, value: int) -> None:
    def apply() -> None:
        layout.setSpacing(px(value))

    apply()
    bind(layout, apply)


__all__ = [
    "bind",
    "fixed_height",
    "fixed_size",
    "fixed_width",
    "margins",
    "max_height",
    "max_size",
    "max_width",
    "min_height",
    "min_size",
    "min_width",
    "px",
    "refresh_metrics",
    "spacing",
]
