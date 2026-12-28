"""Per-member gitignored workspace briefs: generation, stale detection, relinking."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ... import KIT_VERSION
from ...adapters.storage.jsonio import read_json, write_json
from ...contracts import ensure_valid
from ...contracts.legacy import LegacyReadError
from ...kernel.diagnostics import BLOCKED
from ...kernel.paths import PathSafetyError, normalize_posix
from ...kernel.versioning import read_version, utc_now
from .binding import (
    binding_path,
    get_binding,
    save_binding,
    validate_binding,
)
from .identity import contract_graph, identity_digest, load_identity, membership_for

BRIEF_DIR_REL = ".hek/state/workspace"


def brief_dir(root: Path, workspace_id: str) -> Path:
    return Path(root) / BRIEF_DIR_REL / workspace_id


def brief_paths(root: Path, workspace_id: str) -> tuple[Path, Path]:
    directory = brief_dir(root, workspace_id)
    return directory / "brief.json", directory / "brief.md"


def brief_marks_dir(workspace_id: str) -> dict[str, str]:
    """Patch inserted into a member's .gitignore suggestion (at .hek level)."""
    return {f"{BRIEF_DIR_REL.replace('.hek/', '')}/{workspace_id}/": "workspace brief cache"}


def _coordinator_change(root: Path, workspace_id: str) -> dict[str, Any] | None:
    changes = Path(root) / "openspec" / "changes"
    if not changes.is_dir():
        return None
    candidates: list[dict[str, Any]] = []
    for change in sorted(changes.iterdir()):
        if not change.is_dir() or change.name == "archive":
            continue
        governance = change / "governance.json"
        if not governance.is_file():
            continue
        try:
            payload = json.loads(governance.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        workspace = payload.get("workspace") if isinstance(payload, dict) else None
        if not isinstance(workspace, dict):
            continue
        if workspace.get("role") == "coordinator" and workspace.get("workspace_id") == workspace_id:
            candidates.append(
                {
                    "unit_id": workspace.get("unit_id"),
                    "change_id": workspace.get("change_id") or change.name,
                    "path": f"openspec/changes/{change.name}",
                    "status": "in_progress",
                }
            )
    return candidates[0] if len(candidates) == 1 else (candidates[0] if candidates else None)


def _brief_digest(binding: dict[str, Any], identities: dict[str, dict[str, Any]]) -> str:
    payload = {
        "binding": binding,
        "identities": {unit_id: identity_digest(identity) for unit_id, identity in sorted(identities.items())},
    }
    return "sha256:" + __import__("hashlib").sha256(
        json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    ).hexdigest()


def compute_brief(workspace_id: str, binding: dict[str, Any]) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    """Build the brief payload for workspace; returns (brief_without_per_repo_fields, identities)."""
    identities: dict[str, dict[str, Any]] = {}
    unit_entries: list[dict[str, Any]] = []
    for unit in binding.get("units", []):
        unit_id = unit["unit_id"]
        availability = unit.get("availability", "local")
        path = Path(unit["path"])
        entry: dict[str, Any] = {
            "unit_id": unit_id,
            "primary": unit_id == binding.get("primary_unit_id"),
            "local_path": unit["path"],
            "repo_url": unit.get("repo_url"),
            "availability": availability,
            "path_exists": path.is_dir(),
        }
        if availability != "remote" and path.is_dir():
            entry["kit_version"] = read_version(path / ".hek" / "VERSION")
            identity_path = path / ".hek" / "project" / "identity.yaml"
            if identity_path.is_file():
                try:
                    identity = load_identity(path)
                    identities[unit_id] = identity
                    entry["unit_kind"] = identity.get("unit_kind")
                    entry["identity_digest"] = identity_digest(identity)
                    entry["memberships"] = [item.get("workspace_id") for item in identity.get("workspaces", [])]
                except (LegacyReadError, ValueError):
                    entry["unit_kind"] = None
        else:
            entry["availability"] = "remote" if availability == "remote" else "missing"
        unit_entries.append(entry)
    contracts = contract_graph(list(identities.values()))
    return {
        "workspace_id": workspace_id,
        "units": unit_entries,
        "contracts": contracts["contracts"],
        "diagnostics": contracts["diagnostics"],
        "identities": identities,
    }


def _render_brief_md(brief: dict[str, Any]) -> str:
    lines = [
        f"# Workspace Brief · {brief['workspace_id']}",
        "",
        f"- Current unit: `{brief['current_unit_id']}`" + (" (primary)" if brief.get("current_unit_id") == brief.get("primary_unit_id") else ""),
        f"- Primary unit: `{brief['primary_unit_id']}`",
        f"- Binding digest: `{brief.get('binding_digest')}`",
        f"- Generated at: `{brief.get('generated_at')}`",
        f"- Session scope: `{brief['session']['mode']}` · writable: {', '.join(brief['session']['writable_units']) or '-'}",
        "",
        "## Units",
        "",
        "| Unit | Kind | Primary | Path | Kit | Availability |",
        "| --- | --- | --- | --- | --- | --- |",
    ]
    for unit in brief.get("units", []):
        lines.append(
            f"| {unit.get('unit_id')} | {unit.get('unit_kind') or '-'} | {'yes' if unit.get('primary') else 'no'} | "
            f"{unit.get('local_path')} | {unit.get('kit_version') or '-'} | {unit.get('availability')} |"
        )
    lines.extend(["", "## Contracts", ""])
    if brief.get("contracts"):
        for contract in brief["contracts"]:
            lines.append(
                f"- `{contract['contract']}` provider `{contract['provider']}` → consumers: "
                f"{', '.join(contract.get('consumers', [])) or '-'}"
            )
    else:
        lines.append("- none")
    coordinator = brief.get("coordinator_change")
    lines.extend(["", "## Coordinator", ""])
    if coordinator:
        lines.append(f"- `{coordinator.get('change_id')}` in `{coordinator.get('unit_id')}` ({coordinator.get('path')})")
    else:
        lines.append("- none")
    lines.extend(["", "## Rules", "", brief["session"]["rules"], ""])
    return "\n".join(lines)


def generate_brief(root: Path | str, workspace_id: str, *, binding: dict[str, Any] | None = None) -> dict[str, Any]:
    """Write brief.json/brief.md for a member repo (gitignored)."""
    root = Path(root)
    binding = binding or get_binding(workspace_id)
    if binding is None:
        raise ValueError(f"workspace binding not found: {workspace_id}")
    computed = compute_brief(workspace_id, binding)
    identities = computed["identities"]
    current_unit_id = None
    resolved_root = root.resolve()
    for unit in binding.get("units", []):
        try:
            if Path(unit["path"]).resolve() == resolved_root:
                current_unit_id = unit["unit_id"]
                break
        except OSError:
            continue
    if current_unit_id is None:
        # Derive from identity membership as a fallback.
        identity_path = root / ".hek" / "project" / "identity.yaml"
        if identity_path.is_file():
            try:
                identity = load_identity(root)
                if membership_for(identity, workspace_id) is not None:
                    current_unit_id = identity.get("unit_id")
            except (LegacyReadError, ValueError):
                pass
    if current_unit_id is None:
        raise ValueError(f"root {root} is not a member of workspace {workspace_id}")
    primary_unit_id = binding.get("primary_unit_id")
    local_ids = [unit["unit_id"] for unit in binding.get("units", []) if Path(unit["path"]).is_dir() and unit.get("availability", "local") != "remote"]
    coordinator = None
    primary_entry = next((unit for unit in binding.get("units", []) if unit["unit_id"] == primary_unit_id), None)
    if primary_entry and Path(primary_entry["path"]).is_dir():
        coordinator = _coordinator_change(Path(primary_entry["path"]), workspace_id)
    brief = {
        "schema_version": 1,
        "workspace_id": workspace_id,
        "current_unit_id": current_unit_id,
        "primary_unit_id": primary_unit_id,
        "binding_digest": _brief_digest(binding, identities),
        "generated_at": utc_now(),
        "units": computed["units"],
        "contracts": computed["contracts"],
        "coordinator_change": coordinator,
        "session": {
            "mode": "workspace",
            "writable_units": local_ids,
            "rules": "可读写绑定成员仓；仓外/未绑定仓/嵌套仓阻断；每仓的 .hek 门禁、审批、fitness 保护与证据仍独立生效",
        },
        "extensions": {},
    }
    ensure_valid("workspace-brief.v1", brief)
    directory = brief_dir(root, workspace_id)
    directory.mkdir(parents=True, exist_ok=True)
    json_path, md_path = brief_paths(root, workspace_id)
    write_json(json_path, brief)
    md_path.write_text(_render_brief_md(brief), encoding="utf-8")
    # Ensure the derived brief directory is gitignored inside the member repo.
    (directory / ".gitignore").write_text("*\n", encoding="utf-8")
    return {"brief": brief, "path": json_path.relative_to(root).as_posix(), "md_path": md_path.relative_to(root).as_posix()}


def regenerate_briefs(workspace_id: str, *, binding: dict[str, Any] | None = None) -> dict[str, Any]:
    binding = binding or get_binding(workspace_id)
    if binding is None:
        return {"ok": False, "workspace_id": workspace_id, "results": [], "diagnostics": [{"code": "workspace.binding-stale", "level": "blocked", "area": "workspace", "message": f"binding not found: {workspace_id}"}]}
    results = []
    diagnostics = []
    for unit in binding.get("units", []):
        if unit.get("availability", "local") == "remote":
            continue
        path = Path(unit["path"])
        if not path.is_dir():
            diagnostics.append({"code": "workspace.path-missing", "level": "blocked", "area": "workspace", "unit_id": unit["unit_id"], "message": f"path missing: {unit['path']}"})
            continue
        try:
            generated = generate_brief(path, workspace_id, binding=binding)
            results.append({"unit_id": unit["unit_id"], "path": generated["path"], "brief": generated["brief"]})
        except (ValueError, PathSafetyError) as exc:
            diagnostics.append({"code": "workspace.membership-invalid", "level": "blocked", "area": "workspace", "unit_id": unit["unit_id"], "message": str(exc)})
    return {"ok": not any(item["level"] == "blocked" for item in diagnostics), "workspace_id": workspace_id, "results": results, "diagnostics": diagnostics}


def brief_status(root: Path | str, workspace_id: str, *, binding: dict[str, Any] | None = None) -> dict[str, Any]:
    root = Path(root)
    binding = binding or get_binding(workspace_id)
    diagnostics: list[dict[str, Any]] = []
    json_path, _md_path = brief_paths(root, workspace_id)
    if not json_path.is_file():
        return {
            "stale": True,
            "missing": True,
            "workspace_id": workspace_id,
            "diagnostics": [{"code": "brief.stale", "level": "warning", "area": "workspace", "message": f"brief missing for workspace {workspace_id}", "remedy": "Regenerate the brief"}],
        }
    try:
        stored = read_json(json_path)
    except (OSError, ValueError) as exc:
        return {"stale": True, "workspace_id": workspace_id, "diagnostics": [{"code": "brief.stale", "level": "warning", "area": "workspace", "message": f"brief unreadable: {exc}"}]}
    reasons: list[str] = []
    if binding is None:
        reasons.append("binding missing")
        diagnostics.append({"code": "workspace.binding-stale", "level": "warning", "area": "workspace", "message": f"local binding missing for {workspace_id}", "remedy": "Relink the workspace"})
    else:
        computed = compute_brief(workspace_id, binding)
        identities = computed["identities"]
        current_digest = _brief_digest(binding, identities)
        if stored.get("binding_digest") != current_digest:
            reasons.append("binding or identity digest changed")
            diagnostics.append({"code": "brief.stale", "level": "warning", "area": "workspace", "message": "workspace brief is stale (binding or identity changed)", "remedy": "Regenerate the brief from Desktop"})
        for unit in binding.get("units", []):
            if unit.get("availability", "local") != "remote" and not Path(unit["path"]).is_dir():
                reasons.append(f"path missing: {unit['unit_id']}")
                diagnostics.append({"code": "workspace.path-missing", "level": "blocked", "area": "workspace", "unit_id": unit["unit_id"], "message": f"member path missing: {unit['path']}", "remedy": "Relink the member path"})
    return {
        "stale": bool(reasons),
        "workspace_id": workspace_id,
        "brief": stored,
        "reasons": reasons,
        "diagnostics": diagnostics,
    }


def relink_workspace(workspace_id: str, unit_id: str, new_path: str) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return {"ok": False, "errors": [f"binding not found: {workspace_id}"], "diagnostics": [{"code": "workspace.binding-stale", "level": "blocked", "area": "workspace", "message": "binding not found"}]}
    target = None
    for unit in binding.get("units", []):
        if unit["unit_id"] == unit_id:
            target = unit
            break
    if target is None:
        return {"ok": False, "errors": [f"unit not in binding: {unit_id}"], "diagnostics": [{"code": "workspace.membership-invalid", "level": "blocked", "area": "workspace", "message": f"unit not in binding: {unit_id}"}]}
    path = Path(new_path)
    if not path.is_dir():
        return {"ok": False, "errors": [f"new path does not exist: {new_path}"], "diagnostics": [{"code": "workspace.path-missing", "level": "blocked", "area": "workspace", "message": f"new path does not exist: {new_path}"}]}
    target["path"] = str(path.resolve())
    validation = validate_binding(binding)
    if not validation["ok"]:
        return {"ok": False, "diagnostics": validation["diagnostics"], "errors": [item["message"] for item in validation["diagnostics"] if item["level"] == "blocked"]}
    save_binding(binding)
    briefs = regenerate_briefs(workspace_id, binding=binding)
    return {"ok": briefs["ok"], "workspace_id": workspace_id, "unit_id": unit_id, "binding": binding, "briefs": briefs, "diagnostics": briefs["diagnostics"]}


__all__ = [
    "BRIEF_DIR_REL",
    "brief_dir",
    "brief_paths",
    "brief_status",
    "compute_brief",
    "generate_brief",
    "regenerate_briefs",
    "relink_workspace",
]
