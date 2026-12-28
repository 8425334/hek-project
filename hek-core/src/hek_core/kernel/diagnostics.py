"""Diagnostic model and stable ordering (fail-closed friendly)."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

BLOCKED = "blocked"
WARNING = "warning"
INFO = "info"

LEVEL_RANK = {BLOCKED: 0, WARNING: 1, INFO: 2}


@dataclass(frozen=True)
class Diagnostic:
    code: str
    level: str
    message: str
    area: str = "general"
    remedy: str | None = None
    unit_id: str | None = None

    def __post_init__(self) -> None:
        if self.level not in LEVEL_RANK:
            raise ValueError(f"invalid diagnostic level: {self.level}")

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "code": self.code,
            "level": self.level,
            "area": self.area,
            "message": self.message,
        }
        if self.remedy:
            data["remedy"] = self.remedy
        if self.unit_id:
            data["unit_id"] = self.unit_id
        return data


def sort_diagnostics(diagnostics: list[Diagnostic]) -> list[Diagnostic]:
    return sorted(
        diagnostics,
        key=lambda item: (LEVEL_RANK.get(item.level, 9), item.area, item.code, item.message),
    )


def has_blocked(diagnostics: list[Diagnostic]) -> bool:
    return any(item.level == BLOCKED for item in diagnostics)
