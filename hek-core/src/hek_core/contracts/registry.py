"""Contract registry: schema lookup, validation and diagnostic catalog."""

from __future__ import annotations

from ..config import package_root
from .validate import ContractError, ensure_valid, load_schema, validate, validate_against_schema

__all__ = [
    "ContractError",
    "available_schemas",
    "ensure_valid",
    "load_schema",
    "validate",
    "validate_against_schema",
    "load_diagnostic_catalog",
]


def available_schemas() -> list[str]:
    directory = package_root() / "contracts" / "schemas"
    return sorted(path.stem for path in directory.glob("*.json"))


def load_diagnostic_catalog() -> dict[str, dict[str, str]]:
    """Parse contracts/diagnostics.yaml: `code: level | message | remedy`."""
    path = package_root() / "contracts" / "diagnostics.yaml"
    catalog: dict[str, dict[str, str]] = {}
    if not path.is_file():
        return catalog
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or ":" not in line:
            continue
        code, rest = (part.strip() for part in line.split(":", 1))
        parts = [part.strip() for part in rest.split("|")]
        level = parts[0]
        entry = {"level": level, "area": code.split(".", 1)[0]}
        if len(parts) > 1 and parts[1]:
            entry["message"] = parts[1]
        if len(parts) > 2 and parts[2]:
            entry["remedy"] = parts[2]
        catalog[code] = entry
    return catalog
