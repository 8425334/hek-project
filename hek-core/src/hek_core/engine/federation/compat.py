"""Workspace contract compatibility and verification."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ...kernel.versioning import compare_versions, parse_version
from .binding import get_binding
from .identity import contract_graph, load_identity


def _diag(code: str, message: str, *, level: str = "blocked", remedy: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": "workspace", "message": message}
    if remedy:
        item["remedy"] = remedy
    return item


def _satisfies(version: str, constraint: str | None) -> bool:
    if not constraint or constraint in ("*", "any"):
        return True
    try:
        parsed = parse_version(version)
    except ValueError:
        return False
    constraint = constraint.strip()
    if constraint.startswith("^"):
        try:
            base = parse_version(constraint[1:])
        except ValueError:
            return False
        upper = f"{base.major + 1}.0.0" if base.major > 0 else f"0.{base.minor + 1}.0"
        return compare_versions(parsed, base) >= 0 and compare_versions(parsed, parse_version(upper)) < 0
    if constraint.startswith("~"):
        try:
            base = parse_version(constraint[1:])
        except ValueError:
            return False
        return compare_versions(parsed, base) >= 0 and (parsed.major, parsed.minor) == (base.major, base.minor)
    if constraint.startswith(">="):
        try:
            return compare_versions(parsed, parse_version(constraint[2:])) >= 0
        except ValueError:
            return False
    try:
        return compare_versions(parsed, parse_version(constraint)) == 0
    except ValueError:
        return False


def check_workspace_compat(workspace_id: str, *, binding: dict[str, Any] | None = None) -> dict[str, Any]:
    binding = binding or get_binding(workspace_id)
    if binding is None:
        return {"ok": False, "diagnostics": [_diag("workspace.binding-stale", f"binding not found: {workspace_id}")], "contracts": [], "edges": []}
    identities: list[dict[str, Any]] = []
    unit_paths: dict[str, Path] = {}
    for unit in binding.get("units", []):
        path = Path(unit["path"])
        if not path.is_dir() or unit.get("availability", "local") == "remote":
            continue
        unit_paths[unit["unit_id"]] = path
        if (path / ".hek" / "project" / "identity.yaml").is_file():
            try:
                identities.append(load_identity(path))
            except Exception:  # noqa: BLE001
                continue
    graph = contract_graph(identities)
    diagnostics: list[dict[str, Any]] = list(graph["diagnostics"])
    by_unit = {item.get("unit_id"): item for item in identities}
    for identity in identities:
        unit_id = identity.get("unit_id")
        for consume in identity.get("consumes", []) or []:
            if not isinstance(consume, dict):
                continue
            contract = consume.get("contract")
            provider_repo = consume.get("provider_repo")
            providers = [
                other for other in identities
                if any(isinstance(pub, dict) and pub.get("contract") == contract for pub in other.get("publishes", []) or [])
            ]
            for provider in providers:
                if provider_repo and provider.get("repo_url") and provider_repo != provider.get("repo_url"):
                    diagnostics.append(_diag("contract.provider-mismatch", f"{unit_id} expects {contract} from {provider_repo}, provider identity declares {provider.get('repo_url')}"))
            snapshot = consume.get("snapshot")
            if snapshot and unit_id in unit_paths:
                path = unit_paths[unit_id]
                if not (path / snapshot).is_file():
                    diagnostics.append(_diag("contract.version", f"{unit_id}: contract snapshot missing: {snapshot}", remedy="Update the contract snapshot"))
            version = consume.get("version")
            if version and providers:
                for provider in providers:
                    for pub in provider.get("publishes", []) or []:
                        if isinstance(pub, dict) and pub.get("contract") == contract:
                            provided = pub.get("version")
                            if provided and not _satisfies(str(provided), str(version)):
                                diagnostics.append(
                                    _diag("contract.version", f"{unit_id} requires {contract} {version}, provider {provider.get('unit_id')} publishes {provided}")
                                )
    unique: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in diagnostics:
        key = (item["code"], item["message"])
        if key not in seen:
            unique.append(item)
            seen.add(key)
    return {
        "ok": not any(item["level"] == "blocked" for item in unique),
        "workspace_id": workspace_id,
        "contracts": graph["contracts"],
        "edges": graph["edges"],
        "diagnostics": unique,
    }


__all__ = ["check_workspace_compat"]
