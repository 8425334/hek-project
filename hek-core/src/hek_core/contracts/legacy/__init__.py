"""Legacy contract readers (migration path only).

Normal runtime paths must reject active legacy files with ``migration.required``
or ``schema.unsupported``. Only the one-time migration subsystem may pass
``migration=True`` to read and upgrade v1 records.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...kernel.yaml import YamlError, parse_yaml
from ..validate import ContractError, validate

SUPPORTED_CURRENT = {
    "identity": 2,
    "governance": 2,
    "approval": 2,
}
LEGACY_VERSIONS = {
    "identity": (1,),
    "governance": (1,),
    "approval": (1,),
}


class LegacyReadError(ValueError):
    """Structured legacy read rejection carrying a diagnostic code."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _load(path: Path, kind: str) -> dict[str, Any]:
    if not path.is_file():
        raise FileNotFoundError(str(path))
    raw = path.read_text(encoding="utf-8")
    try:
        if path.suffix.lower() in (".json",):
            import json

            data = json.loads(raw)
        else:
            data = parse_yaml(raw)
    except (YamlError, ValueError) as exc:
        raise LegacyReadError(f"{kind}.schema", f"cannot parse {path.name}: {exc}") from exc
    if not isinstance(data, dict):
        raise LegacyReadError(f"{kind}.schema", f"{path.name} must be a mapping/object")
    return data


def schema_version(data: Any) -> int | None:
    if not isinstance(data, dict):
        return None
    version = data.get("schema_version", 1)
    return version if isinstance(version, int) and not isinstance(version, bool) else None


def reject_active_legacy(kind: str, data: Any) -> None:
    """Reject legacy active records on normal (non-migration) paths."""
    version = schema_version(data)
    if version in LEGACY_VERSIONS.get(kind, ()):
        raise LegacyReadError(
            "migration.required",
            f"{kind} schema_version {version} is a legacy format; run the one-time migration wizard",
        )
    if version != SUPPORTED_CURRENT.get(kind):
        raise LegacyReadError(
            "schema.unsupported",
            f"unsupported {kind} schema_version: {version!r}",
        )


def upgrade_identity_v1(data: dict[str, Any], *, primary: bool = True) -> dict[str, Any]:
    """Upgrade a v1 identity (single workspace_id) to v2 membership list."""
    errors = validate("identity.v1", data)
    if errors:
        raise LegacyReadError("identity.schema", "identity v1 validation failed: " + "; ".join(errors))
    upgraded: dict[str, Any] = {
        "schema_version": 2,
        "kind": "harness-unit",
        "unit_id": data["unit_id"],
        "unit_kind": data.get("unit_kind", "backend"),
        "workspaces": [{"workspace_id": data["workspace_id"], "primary": bool(primary)}],
        "publishes": list(data.get("publishes", [])),
        "consumes": list(data.get("consumes", [])),
    }
    for optional in ("repo_url", "owner"):
        if data.get(optional):
            upgraded[optional] = data[optional]
    errors = validate("identity.v2", upgraded)
    if errors:
        raise LegacyReadError("identity.schema", "upgraded identity v2 validation failed: " + "; ".join(errors))
    return upgraded


def upgrade_governance_v1(data: dict[str, Any], *, workspace_id: str | None = None, primary_unit_id: str | None = None) -> dict[str, Any]:
    """Upgrade v1 governance workspace block to v2 workspace block."""
    errors = validate("governance.v1", data)
    if errors:
        raise LegacyReadError("governance.schema", "governance v1 validation failed: " + "; ".join(errors))
    workspace = data.get("workspace") if isinstance(data.get("workspace"), dict) else {}
    upgraded_ws: dict[str, Any] = {
        "schema_version": 2,
        "workspace_id": workspace.get("workspace_id") or workspace_id or "workspace",
        "unit_id": workspace.get("unit_id") or workspace.get("primary_unit_id") or primary_unit_id or "unit",
        "primary_unit_id": workspace.get("primary_unit_id") or primary_unit_id or workspace.get("unit_id") or "unit",
        "role": workspace.get("role") if workspace.get("role") in ("coordinator", "provider", "consumer", "independent") else "independent",
        "change_id": data.get("change_id", "change"),
        "related_changes": list(workspace.get("related_changes", [])) if isinstance(workspace.get("related_changes"), list) else [],
    }
    if workspace.get("derived_from") is not None:
        upgraded_ws["derived_from"] = workspace["derived_from"]
    if workspace.get("contracts"):
        upgraded_ws["contracts"] = workspace["contracts"]
    if workspace.get("integration"):
        upgraded_ws["integration"] = workspace["integration"]
    upgraded = {"schema_version": 2, "change_id": data.get("change_id", "change"), "workspace": upgraded_ws}
    errors = validate("governance.workspace.v2", upgraded_ws)
    if errors:
        raise LegacyReadError("governance.schema", "upgraded governance v2 validation failed: " + "; ".join(errors))
    return upgraded


def upgrade_approval_v1(data: dict[str, Any]) -> dict[str, Any]:
    """Normalize a legacy v1 approval (read only; new approvals must be v2)."""
    errors = validate("approval.v1", data)
    if errors:
        raise LegacyReadError("approval.invalid", "approval v1 validation failed: " + "; ".join(errors))
    normalized = {
        "schema_version": 1,
        "status": data.get("status", "approved"),
        "actor": data.get("actor"),
        "source": data.get("source"),
        "approval_id": data.get("approval_id"),
        "at": data.get("at"),
        "artifacts": dict(data.get("artifacts", {})),
    }
    if isinstance(data.get("subject"), dict):
        normalized["subject"] = data["subject"]
    return normalized


def read_identity(path: Path, *, migration: bool = False, primary: bool = True) -> dict[str, Any]:
    data = _load(path, "identity")
    version = schema_version(data)
    if version == 1:
        if not migration:
            raise LegacyReadError("migration.required", "identity.yaml v1 requires one-time migration")
        return upgrade_identity_v1(data, primary=primary)
    reject_active_legacy("identity", data)
    errors = validate("identity.v2", data)
    if errors:
        raise LegacyReadError("identity.schema", "identity v2 validation failed: " + "; ".join(errors))
    return data


def read_governance(path: Path, *, migration: bool = False) -> dict[str, Any]:
    data = _load(path, "governance")
    version = schema_version(data)
    if version == 1:
        if not migration:
            raise LegacyReadError("migration.required", "governance v1 requires one-time migration")
        return upgrade_governance_v1(data)
    reject_active_legacy("governance", data)
    workspace = data.get("workspace")
    if isinstance(workspace, dict):
        ws_errors = validate("governance.workspace.v2", workspace)
        if ws_errors:
            raise LegacyReadError("governance.schema", "governance workspace v2 invalid: " + "; ".join(ws_errors))
    return data


def read_approval(path: Path, *, migration: bool = False) -> dict[str, Any]:
    data = _load(path, "approval")
    version = schema_version(data)
    if version == 1:
        if not migration:
            raise LegacyReadError("migration.required", "approval v1 requires one-time migration")
        return upgrade_approval_v1(data)
    reject_active_legacy("approval", data)
    errors = validate("approval.v2", data)
    if errors:
        raise LegacyReadError("approval.invalid", "approval v2 validation failed: " + "; ".join(errors))
    return data


__all__ = [
    "LegacyReadError",
    "SUPPORTED_CURRENT",
    "LEGACY_VERSIONS",
    "schema_version",
    "reject_active_legacy",
    "upgrade_identity_v1",
    "upgrade_governance_v1",
    "upgrade_approval_v1",
    "read_identity",
    "read_governance",
    "read_approval",
]
