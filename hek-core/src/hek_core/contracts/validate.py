"""Minimal JSON Schema subset validator (no third-party dependency).

Supports the subset used by hek_core contracts: type, required, properties,
additionalProperties, enum, const, items, minItems, pattern, minimum.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..config import schema_dir

SCHEMA_VERSION = 1


class ContractError(ValueError):
    """Raised when data does not satisfy a contract."""


_TYPES: dict[str, tuple[type, ...]] = {
    "object": (dict,),
    "array": (list,),
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
    "null": (type(None),),
}


@lru_cache(maxsize=128)
def load_schema(schema_id: str, directory: Path | None = None) -> dict[str, Any]:
    base = directory or schema_dir()
    path = base / f"{schema_id}.json"
    if not path.is_file():
        raise ContractError(f"unknown contract schema: {schema_id}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ContractError(f"invalid schema {schema_id}: {exc}") from exc
    if not isinstance(data, dict):
        raise ContractError(f"schema must be an object: {schema_id}")
    return data


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    allowed = _TYPES.get(expected)
    return allowed is not None and isinstance(value, allowed)


def _check(
    value: Any,
    schema: dict[str, Any],
    path: str,
    errors: list[str],
    *,
    directory: Path | None = None,
) -> None:
    if "$ref" in schema:
        ref = schema["$ref"]
        if isinstance(ref, str):
            schema = load_schema(ref[:-5] if ref.endswith(".json") else ref, directory)
    expected = schema.get("type")
    if isinstance(expected, str) and not _type_ok(value, expected):
        errors.append(f"{path}: expected {expected}, got {type(value).__name__}")
        return
    if isinstance(expected, list) and not any(_type_ok(value, item) for item in expected):
        errors.append(f"{path}: expected one of {expected}, got {type(value).__name__}")
        return
    if "const" in schema and value != schema["const"]:
        errors.append(f"{path}: must equal {schema['const']!r}")
    if "enum" in schema and value not in schema["enum"]:
        errors.append(f"{path}: must be one of {schema['enum']!r}")
    if isinstance(value, str):
        if "minLength" in schema and len(value) < schema["minLength"]:
            errors.append(f"{path}: must be at least {schema['minLength']} characters")
        if "pattern" in schema and not re.search(schema["pattern"], value):
            errors.append(f"{path}: does not match pattern {schema['pattern']!r}")
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        if "minimum" in schema and value < schema["minimum"]:
            errors.append(f"{path}: must be >= {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            errors.append(f"{path}: must be <= {schema['maximum']}")
    if isinstance(value, dict):
        for key in schema.get("required", []):
            if key not in value:
                errors.append(f"{path}: missing required field {key!r}")
        properties = schema.get("properties", {})
        for key, item in value.items():
            if key in properties:
                _check(item, properties[key], f"{path}.{key}", errors, directory=directory)
            elif schema.get("additionalProperties") is False:
                errors.append(f"{path}: unexpected field {key!r}")
            elif isinstance(schema.get("additionalProperties"), dict):
                _check(item, schema["additionalProperties"], f"{path}.{key}", errors, directory=directory)
    if isinstance(value, list):
        if "minItems" in schema and len(value) < schema["minItems"]:
            errors.append(f"{path}: must have at least {schema['minItems']} items")
        if "maxItems" in schema and len(value) > schema["maxItems"]:
            errors.append(f"{path}: must have at most {schema['maxItems']} items")
        item_schema = schema.get("items")
        if isinstance(item_schema, dict):
            for index, item in enumerate(value):
                _check(item, item_schema, f"{path}[{index}]", errors, directory=directory)


def validate_against_schema(schema: dict[str, Any], data: Any, *, directory: Path | None = None) -> list[str]:
    """Validate data against an in-memory schema object using the supported subset."""
    errors: list[str] = []
    _check(data, schema, "$", errors, directory=directory)
    return errors


def validate(schema_id: str, data: Any, *, directory: Path | None = None) -> list[str]:
    schema = load_schema(schema_id, directory)
    return validate_against_schema(schema, data, directory=directory)


def ensure_valid(schema_id: str, data: Any, *, directory: Path | None = None) -> None:
    errors = validate(schema_id, data, directory=directory)
    if errors:
        raise ContractError(f"{schema_id} validation failed: " + "; ".join(errors))
