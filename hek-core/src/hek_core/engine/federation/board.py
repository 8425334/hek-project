"""Read-only workspace board aggregation with projection caching and pagination."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Any, Callable

from ... import KIT_VERSION
from ...adapters.storage.jsonio import read_json, write_json
from ...contracts.legacy import LegacyReadError
from ...kernel.git import GitError, is_git_repo, run_git
from ...kernel.versioning import read_version, utc_now
from ..approval.center import list_pending
from ..gitops import commit_summary, git_status
from ..gates.config import resolve_effective
from ..gates.runner import GatesRunCancelled, run_gates
from .binding import binding_digest, bindings_dir, get_binding, validate_binding
from .brief import brief_status
from .coordinator import validate_workspace_coordination, workspace_block
from .identity import contract_graph, identity_digest, load_identity

CACHE_DIR_REL = ".hek/state/board-cache"


def _file_sig(path: Path) -> str:
    try:
        info = path.stat()
        return f"{path.name}:{info.st_size}:{info.st_mtime_ns}"
    except OSError:
        return f"{path.name}:missing"


def _tree_sig(directory: Path) -> str:
    if not directory.is_dir():
        return "absent"
    entries = []
    count = 0
    for path in sorted(directory.rglob("*")):
        if not path.is_file():
            continue
        relative = path.relative_to(directory).as_posix()
        if any(part in (".git", "__pycache__", "node_modules") for part in path.parts):
            continue
        entries.append(_file_sig(path) + f":{relative}")
        count += 1
        if count > 5000:
            break
    return hashlib.sha256("|".join(entries).encode("utf-8")).hexdigest()


def cache_key(workspace_id: str, binding: dict[str, Any]) -> str:
    parts: list[Any] = [workspace_id, binding_digest(binding)]
    for unit in sorted(binding.get("units", []), key=lambda item: item.get("unit_id", "")):
        path = Path(unit.get("path", ""))
        if not path.is_dir():
            parts.append([unit.get("unit_id"), "missing"])
            continue
        identity = path / ".hek" / "project" / "identity.yaml"
        version = path / ".hek" / "VERSION"
        gates = path / ".hek" / "project" / "gates.yaml"
        changes = path / "openspec" / "changes"
        active = sorted(item.name for item in changes.iterdir() if item.is_dir() and item.name != "archive") if changes.is_dir() else []
        try:
            head = run_git(path, "rev-parse", "--verify", "HEAD").stdout.strip()
        except GitError:
            head = ""
        try:
            branch = run_git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
            porcelain = run_git(path, "status", "--porcelain=v1", "-uall").stdout
            porcelain = "\n".join(line for line in porcelain.splitlines() if "board-cache" not in line)
        except GitError:
            branch, porcelain = "", ""
        unit_sig = [
            unit.get("unit_id"),
            _file_sig(identity),
            _file_sig(version),
            _file_sig(gates),
            active,
            _tree_sig(changes) if changes.is_dir() else "absent",
            _tree_sig(path / ".hek" / "state" / "gates") if (path / ".hek" / "state" / "gates").is_dir() else "absent",
            _tree_sig(path / ".hek" / "state" / "approvals") if (path / ".hek" / "state" / "approvals").is_dir() else "absent",
            head,
            branch,
            hashlib.sha256(porcelain.encode("utf-8")).hexdigest(),
        ]
        parts.append(unit_sig)
    payload = json.dumps(parts, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _cache_file(workspace_id: str, binding: dict[str, Any]) -> Path:
    primary_entry = next((unit for unit in binding.get("units", []) if unit["unit_id"] == binding.get("primary_unit_id")), None)
    if primary_entry and Path(primary_entry["path"]).is_dir():
        return Path(primary_entry["path"]) / CACHE_DIR_REL / f"{workspace_id}.json"
    return bindings_dir() / "cache" / f"{workspace_id}.json"


def _tasks_progress(change_dir: Path) -> dict[str, int]:
    tasks = change_dir / "tasks.md"
    if not tasks.is_file():
        return {"done": 0, "total": 0}
    text = tasks.read_text(encoding="utf-8", errors="replace")
    done = text.count("- [x]") + text.count("- [X]")
    todo = text.count("- [ ]")
    return {"done": done, "total": done + todo}


def _unit_changes(root: Path, unit_id: str, workspace_id: str) -> list[dict[str, Any]]:
    changes_dir = root / "openspec" / "changes"
    if not changes_dir.is_dir():
        return []
    changes: list[dict[str, Any]] = []
    for change in sorted(changes_dir.iterdir()):
        if not change.is_dir() or change.name == "archive":
            continue
        workspace = workspace_block(change)
        role = workspace.get("role") if workspace else "independent"
        scope = "coordinator" if role == "coordinator" else "design"
        approval_state = "pending"
        approval_diag: list[dict[str, Any]] = []
        try:
            from ..approval.center import verify_approval

            verification = verify_approval(root, scope=scope, change_id=change.name)
            if verification["ok"]:
                approval_state = "approved"
            elif verification["path"]:
                approval_state = "invalid"
                approval_diag = verification["diagnostics"]
        except Exception as exc:  # noqa: BLE001 - board is read-only/best-effort
            approval_state = "invalid"
            approval_diag = [{"code": "approval.invalid", "level": "warning", "message": str(exc)}]
        gates_state: dict[str, Any] | None = None
        evidence = change / "evidence" / "gates-review.json"
        if evidence.is_file():
            try:
                report = read_json(evidence)
                gates_state = {"stage": "review", "summary": (report.get("summary") or {}).get("status"), "path": evidence.relative_to(root).as_posix()}
            except (OSError, ValueError):
                gates_state = None
        if gates_state is None:
            latest = root / ".hek" / "state" / "gates" / "latest-review.json"
            if latest.is_file():
                try:
                    report = read_json(latest)
                    gates_state = {"stage": "review", "summary": (report.get("summary") or {}).get("status"), "path": latest.relative_to(root).as_posix()}
                except (OSError, ValueError):
                    gates_state = None
        files = sorted(item.name for item in change.iterdir()) if change.is_dir() else []
        spec_dir = change / "specs"
        specs = len(list(spec_dir.rglob("*.md"))) if spec_dir.is_dir() else 0
        changes.append(
            {
                "unit_id": unit_id,
                "change_id": change.name,
                "role": role,
                "scope": scope,
                "has_proposal": "proposal.md" in files,
                "has_design": "design.md" in files,
                "has_tasks": "tasks.md" in files,
                "spec_count": specs,
                "tasks": _tasks_progress(change),
                "approval_status": approval_state,
                "approval_diagnostics": approval_diag,
                "gates": gates_state,
                "path": f"openspec/changes/{change.name}",
                "related_changes": (workspace or {}).get("related_changes", []) if workspace else [],
            }
        )
    return changes


def _collect_unit(unit: dict[str, Any], workspace_id: str, primary_unit_id: str) -> dict[str, Any]:
    unit_id = unit["unit_id"]
    path = Path(unit["path"])
    availability = unit.get("availability", "local")
    entry: dict[str, Any] = {
        "unit_id": unit_id,
        "path": unit["path"],
        "primary": unit_id == primary_unit_id,
        "availability": availability,
        "path_exists": path.is_dir(),
        "status": "path-missing",
        "kit_version": None,
        "unit_kind": None,
        "identity_digest": None,
        "memberships": [],
        "changes": [],
        "total_changes": 0,
        "git": None,
        "approvals": [],
        "gate_config": None,
        "brief": None,
        "diagnostics": [],
    }
    if availability == "remote":
        entry["status"] = "remote"
        return entry
    if not path.is_dir():
        entry["diagnostics"].append({"code": "workspace.path-missing", "level": "blocked", "area": "workspace", "unit_id": unit_id, "message": f"path missing: {path}"})
        return entry
    if not (path / ".hek" / "VERSION").is_file():
        entry["status"] = "not-onboarded"
        entry["diagnostics"].append({"code": "unit.no-harness", "level": "warning", "area": "workspace", "unit_id": unit_id, "message": "member is not onboarded to HEK"})
    else:
        entry["kit_version"] = read_version(path / ".hek" / "VERSION")
        try:
            identity = load_identity(path)
            entry["unit_kind"] = identity.get("unit_kind")
            entry["identity_digest"] = identity_digest(identity)
            entry["memberships"] = [item.get("workspace_id") for item in identity.get("workspaces", [])]
        except (LegacyReadError, ValueError) as exc:
            entry["diagnostics"].append({"code": getattr(exc, "code", "identity.schema"), "level": "blocked", "area": "identity", "unit_id": unit_id, "message": str(exc)})
        entry["status"] = "ok" if entry["kit_version"] == KIT_VERSION else "version-behind"
        changes = _unit_changes(path, unit_id, workspace_id)
        entry["changes"] = changes
        entry["total_changes"] = len(changes)
        try:
            entry["git"] = {k: v for k, v in git_status(path).items() if k in ("branch", "pending_count", "clean", "files", "author_configured")}
        except Exception:  # noqa: BLE001
            entry["git"] = None
        try:
            pending = list_pending(path)
            entry["approvals"] = pending.get("items", [])
        except Exception:  # noqa: BLE001
            entry["approvals"] = []
        try:
            resolved = resolve_effective(path, require_approval=False, workspace_id=workspace_id)
            if not resolved["blocked"]:
                groups: dict[str, int] = {"common": 0, "frontend": 0, "backend": 0, "custom": 0}
                enabled_total = 0
                for gate in resolved["effective"]["gates"]:
                    if gate["enabled"]:
                        groups[gate["group"]] = groups.get(gate["group"], 0) + 1
                        enabled_total += 1
                entry["gate_config"] = {
                    "preset": resolved["effective"]["preset"],
                    "enabled_total": enabled_total,
                    "groups": groups,
                    "digest": resolved["effective"]["effective_config_digest"],
                    "high_risk": resolved.get("high_risk", []),
                }
            else:
                entry["gate_config"] = {"blocked": True, "diagnostics": [item.to_dict() for item in resolved["diagnostics"] if item.level == "blocked"]}
        except Exception as exc:  # noqa: BLE001
            entry["gate_config"] = {"blocked": True, "diagnostics": [{"code": "gates.config-invalid", "message": str(exc)}]}
        try:
            brief_state = brief_status(path, workspace_id)
            entry["brief"] = {"stale": brief_state.get("stale", False), "missing": brief_state.get("missing", False)}
        except Exception:  # noqa: BLE001
            entry["brief"] = None
    return entry


def _build_board(workspace_id: str, binding: dict[str, Any]) -> dict[str, Any]:
    validation = validate_binding(binding)
    primary_unit_id = binding.get("primary_unit_id")
    units = [_collect_unit(unit, workspace_id, primary_unit_id) for unit in binding.get("units", [])]
    identities: list[dict[str, Any]] = []
    for unit in binding.get("units", []):
        path = Path(unit["path"])
        if path.is_dir() and (path / ".hek" / "project" / "identity.yaml").is_file():
            try:
                identities.append(load_identity(path))
            except Exception:  # noqa: BLE001
                pass
    contracts = contract_graph(identities)
    member_paths = {unit["unit_id"]: Path(unit["path"]) for unit in binding.get("units", []) if Path(unit["path"]).is_dir() and unit.get("availability", "local") != "remote"}
    coordination = validate_workspace_coordination(workspace_id, member_paths) if member_paths else {"ok": False, "diagnostics": [], "coordinator": None}
    primary_entry = next((unit for unit in binding.get("units", []) if unit["unit_id"] == primary_unit_id), None)
    coordinator_change = None
    if primary_entry and Path(primary_entry["path"]).is_dir():
        for unit in units:
            for change in unit["changes"]:
                if change["role"] == "coordinator":
                    coordinator_change = change
    all_changes = [change for unit in units for change in unit["changes"]]
    sessions = {
        "launchable": bool(primary_entry and Path(primary_entry["path"]).is_dir()),
        "primary_unit_id": primary_unit_id,
        "primary_path": primary_entry["path"] if primary_entry else None,
        "writable_units": [unit["unit_id"] for unit in units if unit["path_exists"] and unit["availability"] != "remote"],
        "env_keys": ["HEK_WORKSPACE_ID", "HEK_WORKSPACE_BINDING", "HEK_SESSION_SCOPE", "HEK_SESSION_ROOT", "HEK_PRIMARY_UNIT"],
    }
    diagnostics = list(validation["diagnostics"]) + list(coordination.get("diagnostics", [])) + list(contracts["diagnostics"])
    unique: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for item in diagnostics:
        key = (item.get("code", ""), item.get("message", ""))
        if key not in seen:
            unique.append(item)
            seen.add(key)
    return {
        "schema_version": 1,
        "generated_at": utc_now(),
        "workspace_id": workspace_id,
        "name": binding.get("name", workspace_id),
        "primary_unit_id": primary_unit_id,
        "binding_digest": binding_digest(binding),
        "health": "blocked" if any(item.get("level") == "blocked" for item in unique) else ("degraded" if unique else "ok"),
        "diagnostics": unique,
        "units": units,
        "coordinator_change": coordinator_change,
        "coordination": {"ok": coordination.get("ok", False), "diagnostics": coordination.get("diagnostics", [])},
        "contracts": contracts["contracts"],
        "contract_edges": contracts["edges"],
        "approvals": [item for unit in units for item in unit.get("approvals", [])],
        "sessions": sessions,
        "changes_total": len(all_changes),
        "extensions": {},
    }


def board(
    workspace_id: str,
    *,
    page: int = 1,
    page_size: int = 50,
    force_refresh: bool = False,
) -> dict[str, Any]:
    """Aggregate a read-only workspace board; derived cache never becomes an authority."""
    binding = get_binding(workspace_id)
    if binding is None:
        return {
            "status": "blocked",
            "exit_code": 2,
            "error_code": "workspace.binding-stale",
            "errors": [f"workspace binding not found: {workspace_id}"],
            "diagnostics": [{"code": "workspace.binding-stale", "level": "blocked", "area": "workspace", "message": f"binding not found: {workspace_id}"}],
            "data": None,
        }
    page = max(1, int(page or 1))
    page_size = max(1, min(int(page_size or 50), 500))
    key = cache_key(workspace_id, binding)
    cache_path = _cache_file(workspace_id, binding)
    cached_payload: dict[str, Any] | None = None
    cached = False
    if not force_refresh and cache_path.is_file():
        try:
            stored = read_json(cache_path)
            if stored.get("cache_key") == key and isinstance(stored.get("board"), dict):
                cached_payload = stored["board"]
                cached = True
        except (OSError, ValueError):
            cached_payload = None
    if cached_payload is None:
        cached_payload = _build_board(workspace_id, binding)
        try:
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            (cache_path.parent / ".gitignore").write_text("*\n", encoding="utf-8")
            write_json(cache_path, {"cache_key": key, "cached_at": utc_now(), "board": cached_payload})
        except OSError:
            pass
    data = json.loads(json.dumps(cached_payload))
    # Paginate changes per unit without mutating cache.
    start = (page - 1) * page_size
    total_changes = 0
    has_more = False
    for unit in data.get("units", []):
        changes = unit.get("changes", [])
        total_changes += len(changes)
        if len(changes) > start + page_size:
            has_more = True
        unit["changes"] = changes[start : start + page_size]
    data["pagination"] = {"page": page, "page_size": page_size, "total_changes": total_changes, "has_more": has_more}
    data["cached"] = cached
    return {
        "status": "ok",
        "exit_code": 0,
        "data": data,
        "cached": cached,
        "diagnostics": data.get("diagnostics", []),
    }


def board_commit_summary(workspace_id: str) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return {"status": "blocked", "exit_code": 2, "error_code": "workspace.binding-stale", "errors": [f"binding not found: {workspace_id}"]}
    units = [(unit["unit_id"], Path(unit["path"])) for unit in binding.get("units", []) if unit.get("availability", "local") != "remote" and Path(unit["path"]).is_dir()]
    return {"status": "ok", "exit_code": 0, **commit_summary(units)}


def board_run_gates(
    workspace_id: str,
    *,
    stage: str = "review",
    tier: str = "normal",
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    binding = get_binding(workspace_id)
    if binding is None:
        return {"status": "blocked", "exit_code": 2, "error_code": "workspace.binding-stale", "errors": [f"binding not found: {workspace_id}"], "units": []}
    results: list[dict[str, Any]] = []
    hard_blocked = False
    for unit in binding.get("units", []):
        if unit.get("availability", "local") == "remote":
            continue
        path = Path(unit["path"])
        if not path.is_dir() or not (path / ".hek" / "VERSION").is_file():
            results.append({"unit_id": unit["unit_id"], "status": "skipped", "exit_code": 0, "message": "member not onboarded or path missing"})
            continue
        if cancel_check is not None and cancel_check():
            raise GatesRunCancelled({"units": results})
        outcome = run_gates(path, stage=stage, tier=tier, on_progress=on_progress, cancel_check=cancel_check)
        results.append(
            {
                "unit_id": unit["unit_id"],
                "status": outcome["status"],
                "exit_code": outcome["exit_code"],
                "summary": outcome.get("summary"),
                "report_path": outcome.get("report_path"),
                "diagnostics": outcome.get("diagnostics", []),
            }
        )
        if outcome["status"] == "blocked":
            hard_blocked = True
    aggregated: dict[str, dict[str, int]] = {"common": {"passed": 0, "failed": 0}, "frontend": {"passed": 0, "failed": 0}, "backend": {"passed": 0, "failed": 0}}
    for item in results:
        summary = item.get("summary") or {}
        for key in ("hard_failures", "soft_failures"):
            if summary.get(key):
                aggregated["common"]["failed"] += int(summary[key])
    return {
        "status": "blocked" if hard_blocked else "ok",
        "exit_code": 2 if hard_blocked else 0,
        "units": results,
        "summary": aggregated,
    }


__all__ = [
    "board",
    "board_commit_summary",
    "board_run_gates",
    "cache_key",
]
