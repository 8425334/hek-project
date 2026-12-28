"""Identity v2 (multi-workspace memberships) validation and workspace projection."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from ...contracts import validate
from ...contracts.legacy import LegacyReadError, read_identity
from ...kernel.diagnostics import BLOCKED, WARNING, Diagnostic
from ...kernel.yaml import YamlError, dump_yaml, parse_yaml

IDENTITY_REL = ".hek/project/identity.yaml"
UNIT_KINDS = ("backend", "frontend", "mobile", "library", "docs", "infra")
WORKSPACE_ID_PATTERN = r"^[a-z0-9][a-z0-9-]{1,63}$"


def _diag(code: str, message: str, *, level: str = BLOCKED, area: str = "workspace", unit_id: str | None = None, remedy: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": area, "message": message}
    if unit_id:
        item["unit_id"] = unit_id
    if remedy:
        item["remedy"] = remedy
    return item


def load_identity(root: Path | str, *, migration: bool = False, primary: bool = True) -> dict[str, Any]:
    return read_identity(Path(root) / IDENTITY_REL, migration=migration, primary=primary)


def identity_digest(identity: dict[str, Any]) -> str:
    payload = json.dumps(identity, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return "sha256:" + hashlib.sha256(payload).hexdigest()


def validate_identity(identity: dict[str, Any], *, expected_unit_id: str | None = None) -> list[dict[str, Any]]:
    diagnostics: list[dict[str, Any]] = []
    version = identity.get("schema_version")
    if version == 1:
        return [_diag("migration.required", "identity.yaml v1 requires one-time migration", remedy="Run the migration wizard")]
    errors = validate("identity.v2", identity)
    if errors:
        diagnostics.extend(_diag("identity.schema", message) for message in errors)
        return diagnostics
    seen: set[str] = set()
    for membership in identity.get("workspaces", []):
        workspace_id = membership.get("workspace_id")
        if workspace_id in seen:
            diagnostics.append(_diag("workspace.duplicate-membership", f"duplicate workspace membership: {workspace_id}", unit_id=identity.get("unit_id")))
        seen.add(workspace_id)
    if expected_unit_id and identity.get("unit_id") != expected_unit_id:
        diagnostics.append(_diag("identity.duplicate", f"unit_id mismatch: expected {expected_unit_id}, got {identity.get('unit_id')}"))
    return diagnostics


def memberships(identity: dict[str, Any]) -> list[dict[str, Any]]:
    return [item for item in identity.get("workspaces", []) if isinstance(item, dict)]


def membership_for(identity: dict[str, Any], workspace_id: str) -> dict[str, Any] | None:
    for item in memberships(identity):
        if item.get("workspace_id") == workspace_id:
            return item
    return None


def is_primary_for(identity: dict[str, Any], workspace_id: str) -> bool:
    item = membership_for(identity, workspace_id)
    return bool(item and item.get("primary"))


def primary_workspaces(identity: dict[str, Any]) -> list[str]:
    return [item["workspace_id"] for item in memberships(identity) if item.get("primary")]


def add_membership(identity: dict[str, Any], workspace_id: str, *, primary: bool = False) -> dict[str, Any]:
    updated = json.loads(json.dumps(identity))
    existing = membership_for(updated, workspace_id)
    if existing is not None:
        existing["primary"] = bool(primary)
    else:
        updated.setdefault("workspaces", []).append({"workspace_id": workspace_id, "primary": bool(primary)})
    return updated


def remove_membership(identity: dict[str, Any], workspace_id: str) -> dict[str, Any]:
    updated = json.loads(json.dumps(identity))
    updated["workspaces"] = [item for item in updated.get("workspaces", []) if item.get("workspace_id") != workspace_id]
    return updated


def set_primary(identity: dict[str, Any], workspace_id: str, primary: bool) -> dict[str, Any]:
    updated = json.loads(json.dumps(identity))
    item = membership_for(updated, workspace_id)
    if item is not None:
        item["primary"] = bool(primary)
    return updated


def write_identity(root: Path, identity: dict[str, Any]) -> None:
    path = Path(root) / IDENTITY_REL
    errors = validate("identity.v2", identity)
    if errors:
        raise ValueError("identity.v2 validation failed: " + "; ".join(errors))
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(dump_yaml(identity), encoding="utf-8")


def project_workspace(
    identities: list[dict[str, Any]],
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Validate memberships across units and build per-workspace projections.

    Each workspace must have exactly one primary; missing/duplicate primaries
    yield ``workspace.primary-missing`` / ``workspace.primary-duplicate``.
    """
    diagnostics: list[dict[str, Any]] = []
    grouped: dict[str, list[tuple[dict[str, Any], dict[str, Any]]]] = {}
    for identity in identities:
        unit_id = identity.get("unit_id")
        seen_workspaces: set[Any] = set()
        for item in memberships(identity):
            ws_id = item.get("workspace_id")
            if ws_id in seen_workspaces:
                diagnostics.append(_diag("workspace.duplicate-membership", f"duplicate workspace membership {ws_id} for {unit_id}", unit_id=unit_id))
            seen_workspaces.add(ws_id)
            if ws_id is None:
                diagnostics.append(_diag("workspace.membership-invalid", f"membership missing workspace_id for {unit_id}", unit_id=unit_id))
                continue
            if not isinstance(ws_id, str) or len(ws_id) < 2:
                diagnostics.append(_diag("workspace.membership-invalid", f"invalid workspace_id {ws_id!r} for {unit_id}", unit_id=unit_id))
                continue
            grouped.setdefault(ws_id, []).append((identity, item))
    projections: dict[str, dict[str, Any]] = {}
    for ws_id, entries in sorted(grouped.items()):
        if workspace_id and ws_id != workspace_id:
            continue
        primaries = [identity for identity, item in entries if item.get("primary")]
        ws_diags: list[dict[str, Any]] = []
        if not primaries:
            ws_diags.append(_diag("workspace.primary-missing", f"workspace {ws_id} has no primary repository"))
        elif len(primaries) > 1:
            units = ", ".join(str(item.get("unit_id")) for item in primaries)
            ws_diags.append(_diag("workspace.primary-duplicate", f"workspace {ws_id} has multiple primaries: {units}"))
        unit_ids = [identity.get("unit_id") for identity, _item in entries]
        if len(set(unit_ids)) != len(unit_ids):
            ws_diags.append(_diag("identity.duplicate", f"duplicate unit_id in workspace {ws_id}"))
        members = [
            {
                "unit_id": identity.get("unit_id"),
                "unit_kind": identity.get("unit_kind"),
                "primary": bool(item.get("primary")),
                "repo_url": identity.get("repo_url"),
            }
            for identity, item in sorted(entries, key=lambda pair: str(pair[0].get("unit_id")))
        ]
        contracts = contract_graph([identity for identity, _item in entries])
        ws_diags.extend(contracts["diagnostics"])
        projections[ws_id] = {
            "workspace_id": ws_id,
            "primary_unit_id": primaries[0].get("unit_id") if len(primaries) == 1 else None,
            "members": members,
            "contracts": contracts["contracts"],
            "diagnostics": ws_diags,
        }
        diagnostics.extend(ws_diags)
    return {
        "schema_version": 1,
        "workspaces": [projections[key] for key in sorted(projections)],
        "projections": projections,
        "diagnostics": diagnostics,
        "blocked": any(item["level"] == BLOCKED for item in diagnostics),
    }


def contract_graph(identities: list[dict[str, Any]]) -> dict[str, Any]:
    """Build provider/consumer contract edges and detect orphans/duplicates/cycles."""
    diagnostics: list[dict[str, Any]] = []
    providers: dict[str, list[str]] = {}
    published: dict[str, dict[str, Any]] = {}
    for identity in identities:
        unit_id = str(identity.get("unit_id"))
        for item in identity.get("publishes", []) or []:
            if not isinstance(item, dict):
                continue
            contract = item.get("contract")
            if not contract:
                continue
            providers.setdefault(contract, []).append(unit_id)
            published[contract] = {"contract": contract, "provider": unit_id, "artifact": item.get("artifact"), "format": item.get("format")}
    for contract, owners in providers.items():
        if len(owners) > 1:
            diagnostics.append(_diag("contract.duplicate-provider", f"contract {contract} has multiple providers: {', '.join(owners)}"))
    edges: list[dict[str, Any]] = []
    for identity in identities:
        unit_id = str(identity.get("unit_id"))
        for item in identity.get("consumes", []) or []:
            if not isinstance(item, dict):
                continue
            contract = item.get("contract")
            if not contract:
                continue
            owners = providers.get(contract, [])
            if not owners:
                diagnostics.append(_diag("contract.orphan", f"consumer {unit_id} references contract {contract} with no provider"))
                edges.append({"contract": contract, "provider": None, "consumer": unit_id, "version": item.get("version"), "status": "orphan"})
                continue
            for owner in owners:
                edges.append(
                    {
                        "contract": contract,
                        "provider": owner,
                        "consumer": unit_id,
                        "version": item.get("version"),
                        "snapshot": item.get("snapshot"),
                        "provided_version": (published.get(contract) or {}).get("version"),
                        "status": "ok",
                    }
                )
    # Detect cycles in provider -> consumer graph.
    adjacency: dict[str, set[str]] = {}
    for edge in edges:
        if edge["provider"]:
            adjacency.setdefault(edge["provider"], set()).add(edge["consumer"])
    cycle = _find_cycle(adjacency)
    if cycle:
        diagnostics.append(_diag("contract.cycle", "contract graph contains a cycle: " + " -> ".join(cycle)))
    contracts = [
        {
            "contract": contract,
            "provider": provider,
            "consumers": sorted({edge["consumer"] for edge in edges if edge["contract"] == contract and edge["provider"] == provider}),
            "artifact": (published.get(contract) or {}).get("artifact"),
            "format": (published.get(contract) or {}).get("format"),
        }
        for contract, owners in sorted(providers.items())
        for provider in owners[:1]
    ]
    return {"contracts": contracts, "edges": edges, "diagnostics": diagnostics}


def _find_cycle(adjacency: dict[str, set[str]]) -> list[str] | None:
    visiting: list[str] = []
    visited: set[str] = set()

    def visit(node: str) -> list[str] | None:
        if node in visiting:
            return visiting[visiting.index(node) :] + [node]
        if node in visited:
            return None
        visiting.append(node)
        for neighbour in sorted(adjacency.get(node, set())):
            found = visit(neighbour)
            if found:
                return found
        visiting.pop()
        visited.add(node)
        return None

    for start in sorted(adjacency):
        found = visit(start)
        if found:
            return found
    return None


__all__ = [
    "IDENTITY_REL",
    "add_membership",
    "contract_graph",
    "identity_digest",
    "is_primary_for",
    "load_identity",
    "membership_for",
    "memberships",
    "primary_workspaces",
    "project_workspace",
    "remove_membership",
    "set_primary",
    "validate_identity",
    "write_identity",
]
