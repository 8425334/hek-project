"""Shared display formatting for timestamps shown in the Desktop UI.

Backend payloads carry ISO-8601 UTC timestamps.  User-facing surfaces render
them in local time using one global pattern: ``yyyy-MM-dd HH:mm``.
"""

from __future__ import annotations

from datetime import datetime, timezone

DISPLAY_TIME_FORMAT = "%Y-%m-%d %H:%M"


def format_display_time(value: object, *, fallback: str = "-") -> str:
    """Format an ISO-8601 timestamp for display as ``yyyy-MM-dd HH:mm``.

    Missing values render as ``fallback``.  Timezone-aware timestamps are
    converted to local time; naive timestamps are treated as UTC.  Values that
    cannot be parsed are returned unchanged so legacy or non-standard data is
    not silently hidden.
    """

    if value is None:
        return fallback
    text = str(value).strip()
    if not text:
        return fallback
    normalized = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError:
        return text
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone().strftime(DISPLAY_TIME_FORMAT)


__all__ = ["DISPLAY_TIME_FORMAT", "format_display_time"]
