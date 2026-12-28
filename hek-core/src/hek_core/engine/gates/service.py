"""High-level gate operations shared by API and CLI."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from ...adapters.storage.jsonio import read_json, write_json
from ...contracts import validate
from ...kernel.diagnostics import BLOCKED
from ...kernel.plan_store import apply_stored_plan, save_plan
from ...kernel.paths import ensure_safe_target
from ...kernel.process import which
from ..events import emit_event
from .catalog import CatalogError, catalog, detect_stacks, find_gate, manifests
from .config import (
    GATES_CONFIG_REL,
    GatesConfigError,
    config_digest,
    effective_summary,
    global_gates_config_path,
    global_gates_risk,
    global_gates_root,
    load_gates_config,
    load_global_gates_config,
    load_preset,
    load_workspace_gates_config,
    plan_gates_config,
    plan_global_gates_config,
    plan_workspace_gates_config,
    record_global_gate_config_approval,
    record_workspace_gate_config_approval,
    resolve_effective,
    validate_config,
    validate_global_config,
    validate_workspace_config,
    validate_workspace_id,
    workspace_gates_config_path,
    workspace_gates_risk,
    workspace_gates_root,
)
from .runner import GatesRunCancelled, GatesRunError, explain_gate, run_gates


def _plan_response(plan, operation: str) -> dict[str, Any]:
    data = plan.to_dict()
    if plan.blocked:
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "plan_id": plan.plan_id,
            "plan": data,
            "diagnostics": list(plan.warnings),
            "errors": list(plan.errors),
        }
    return {
        "status": "preview",
        "exit_code": 0,
        "blocked": False,
        "plan_id": plan.plan_id,
        "plan": data,
        "warnings": list(plan.warnings),
        "errors": list(plan.errors),
    }


def gates_plan(root: Path, new_config: dict[str, Any], *, reason: str = "update gates config") -> dict[str, Any]:
    plan = plan_gates_config(root, new_config, reason=reason)
    if plan.blocked:
        response = _plan_response(plan, "gates.plan")
        try:
            resolved = resolve_effective(root, config=new_config, require_approval=False)
            response["config_digest"] = resolved.get("config_digest")
            response["high_risk"] = resolved.get("high_risk", [])
        except Exception:  # noqa: BLE001
            pass
        return response
    save_plan(root, plan, operation="gates.apply", extra={"config": new_config})
    return _plan_response(plan, "gates.plan")


def gates_apply(root: Path, plan_id: str) -> dict[str, Any]:
    outcome = apply_stored_plan(root, plan_id, operation="gates.apply")
    if outcome.get("status") == "ok":
        resolved = resolve_effective(root)
        if not resolved["blocked"]:
            write_json(Path(root) / ".hek" / "state" / "gates-effective.json", resolved["effective"])
            outcome["effective"] = resolved["effective"]
        try:
            emit_event(Path(root), "gates.updated", {"action": "applied", "scope": "project", "plan_id": plan_id})
        except Exception:  # noqa: BLE001 - event emission is best-effort
            pass
    return outcome


def gates_status(root: Path, *, workspace_id: str | None = None) -> dict[str, Any]:
    summary = effective_summary(root, workspace_id=workspace_id)
    summary.pop("effective", None)
    return summary


def gates_run(
    root: Path,
    *,
    stage: str = "review",
    tier: str = "normal",
    change_id: str | None = None,
    workspace_id: str | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
) -> dict[str, Any]:
    return run_gates(
        root,
        stage=stage,
        tier=tier,
        change_id=change_id,
        workspace_id=workspace_id,
        on_progress=on_progress,
        cancel_check=cancel_check,
    )


def _report_meta(root: Path, path: Path, kind: str, change_id: str | None = None) -> dict[str, Any] | None:
    try:
        payload = read_json(path)
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(payload, dict) or payload.get("kind") != "gate-report":
        return None
    summary = payload.get("summary") if isinstance(payload.get("summary"), dict) else {}
    try:
        rel = path.relative_to(root).as_posix()
    except ValueError:
        return None
    return {
        "kind": kind,
        "path": rel,
        "stage": payload.get("stage"),
        "tier": payload.get("tier"),
        "status": summary.get("status"),
        "summary": summary,
        "completed_at": payload.get("completed_at"),
        "started_at": payload.get("started_at"),
        "change_id": change_id if change_id is not None else payload.get("change_id"),
        "effective_config_digest": payload.get("effective_config_digest"),
    }


def list_gate_reports(root: Path, *, limit: int = 20) -> list[dict[str, Any]]:
    """List recent summary reports and known change evidence reports."""
    root = Path(root)
    reports: list[dict[str, Any]] = []
    seen: set[str] = set()
    state_dir = root / ".hek" / "state" / "gates"
    for stage in ("review", "sync"):
        latest = state_dir / f"latest-{stage}.json"
        if latest.is_file():
            meta = _report_meta(root, latest, "latest")
            if meta and meta["path"] not in seen:
                seen.add(meta["path"])
                reports.append(meta)
    reports_dir = state_dir / "reports"
    if reports_dir.is_dir():
        entries = sorted(
            (p for p in reports_dir.glob("*.json") if p.is_file()),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )[:limit]
        for path in entries:
            meta = _report_meta(root, path, "report")
            if meta and meta["path"] not in seen:
                seen.add(meta["path"])
                reports.append(meta)
    changes_dir = root / "openspec" / "changes"
    if changes_dir.is_dir():
        for change_dir in sorted(changes_dir.iterdir()):
            if not change_dir.is_dir() or change_dir.name == "archive":
                continue
            evidence = change_dir / "evidence"
            if not evidence.is_dir():
                continue
            for path in sorted(evidence.glob("gates-*.json")):
                meta = _report_meta(root, path, "evidence", change_id=change_dir.name)
                if meta and meta["path"] not in seen:
                    seen.add(meta["path"])
                    reports.append(meta)
    return reports[: max(limit * 2, limit)]


def read_gate_report(root: Path, report_path: str) -> dict[str, Any]:
    root = Path(root)
    raw = str(report_path or "").strip()
    if not raw:
        return {"status": "blocked", "error_code": "gates.report-invalid", "errors": ["report_path is required"]}
    try:
        target = ensure_safe_target(root, root / raw)
    except Exception as exc:  # noqa: BLE001
        return {"status": "blocked", "error_code": "gates.report-invalid", "errors": [f"report path escapes project: {exc}"]}
    if not target.is_file():
        return {"status": "blocked", "error_code": "gates.report-invalid", "errors": [f"report not found: {raw}"]}
    try:
        payload = read_json(target)
    except Exception as exc:  # noqa: BLE001
        return {"status": "blocked", "error_code": "gates.report-invalid", "errors": [f"invalid report: {exc}"]}
    if not isinstance(payload, dict) or payload.get("kind") != "gate-report":
        return {"status": "blocked", "error_code": "gates.report-invalid", "errors": ["not a gate-report v1 document"]}
    errors = validate("gate-report.v1", payload)
    if errors:
        return {"status": "blocked", "error_code": "gates.report-invalid", "errors": errors}
    return {"status": "ok", "report": payload, "path": target.relative_to(root).as_posix()}


def gates_overview(root: Path, *, workspace_id: str | None = None) -> dict[str, Any]:
    """Read-only gates overview for Desktop management UI."""
    root = Path(root)
    try:
        project_config = load_gates_config(root)
    except GatesConfigError as exc:
        project_config = None
        project_error = {"code": exc.code, "level": "blocked", "area": "gates", "message": exc.message}
    else:
        project_error = None
    try:
        global_config = load_global_gates_config()
        global_error = None
    except GatesConfigError as exc:
        global_config = None
        global_error = {"code": exc.code, "level": "blocked", "area": "gates", "message": exc.message}
    workspace_config = None
    workspace_error = None
    if workspace_id:
        try:
            workspace_config = load_workspace_gates_config(workspace_id)
        except GatesConfigError as exc:
            workspace_config = None
            workspace_error = {"code": exc.code, "level": "blocked", "area": "gates", "message": exc.message}
    resolved = resolve_effective(root, workspace_id=workspace_id)
    effective = resolved.get("effective")
    diagnostics = [
        item.to_dict() if hasattr(item, "to_dict") else item
        for item in resolved.get("diagnostics", [])
    ]
    if project_error:
        diagnostics.insert(0, project_error)
    if global_error:
        diagnostics.insert(0, global_error)
    if workspace_error:
        diagnostics.insert(0, workspace_error)
    missing_tools: list[str] = []
    if isinstance(effective, dict):
        for gate in effective.get("gates", []):
            if not gate.get("enabled"):
                continue
            for tool in gate.get("tool_requirements", []):
                if which(str(tool)) is None and str(tool) not in missing_tools:
                    missing_tools.append(str(tool))
    try:
        detected = detect_stacks(root)
    except Exception:  # noqa: BLE001
        detected = {"domains": {}, "detected": [], "evidence": []}
    try:
        recent = list_gate_reports(root, limit=8)
    except Exception:  # noqa: BLE001
        recent = []
    return {
        "status": "blocked" if resolved.get("blocked") else "ok",
        "blocked": bool(resolved.get("blocked")),
        "project_config": project_config,
        "global_config": global_config,
        "workspace_config": workspace_config,
        "workspace_id": workspace_id or None,
        "effective": effective,
        "detected": detected,
        "active_domains": (effective or {}).get("domains") if isinstance(effective, dict) else {},
        "missing_tools": missing_tools,
        "diagnostics": diagnostics,
        "high_risk": resolved.get("high_risk", []),
        "config_digest": resolved.get("config_digest"),
        "global_config_digest": resolved.get("global_config_digest"),
        "workspace_config_digest": resolved.get("workspace_config_digest"),
        "effective_config_digest": (effective or {}).get("effective_config_digest") if isinstance(effective, dict) else None,
        "catalog_digest": (effective or {}).get("catalog_digest") if isinstance(effective, dict) else None,
        "latest_reports": recent,
    }


def global_gates_get() -> dict[str, Any]:
    try:
        loaded = load_global_gates_config()
        error = None
    except GatesConfigError as exc:
        loaded = None
        error = {"code": exc.code, "message": exc.message}
    config = loaded or {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}}
    return {
        "status": "blocked" if error else "ok",
        "config": config,
        "present": loaded is not None,
        "digest": config_digest(config) if not error else None,
        "path": str(global_gates_config_path()),
        "error": error,
    }


def global_gates_plan(config: dict[str, Any], *, reason: str = "update global general gates config") -> dict[str, Any]:
    plan = plan_global_gates_config(config, reason=reason)
    if plan.blocked:
        response = _plan_response(plan, "gates.global.plan")
        errors, risk = global_gates_risk(config) if not validate_global_config(config) else ([], [])
        response["config_digest"] = config_digest(config)
        response["high_risk"] = risk
        response["validation_errors"] = validate_global_config(config) or errors
        return response
    save_plan(global_gates_root(), plan, operation="gates.global.apply", extra={"config": config})
    errors, risk = global_gates_risk(config)
    response = _plan_response(plan, "gates.global.plan")
    response["config_digest"] = config_digest(config)
    response["high_risk"] = risk
    return response


def global_gates_apply(plan_id: str) -> dict[str, Any]:
    return apply_stored_plan(global_gates_root(), plan_id, operation="gates.global.apply")


def approve_global_gate_config(
    digest: str, approver_id: str, *, requester: str = "desktop-user", channel: str = "desktop-gui"
) -> dict[str, Any]:
    try:
        record = record_global_gate_config_approval(
            digest, approver_id, requester=requester, channel=channel
        )
    except GatesConfigError as exc:
        return {"status": "blocked", "error_code": exc.code, "errors": [exc.message]}
    return {"status": "ok", "exit_code": 0, "approval": record}


def workspace_gates_get(workspace_id: str) -> dict[str, Any]:
    try:
        key = validate_workspace_id(workspace_id)
    except GatesConfigError as exc:
        return {
            "status": "blocked",
            "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}},
            "present": False,
            "digest": None,
            "path": "",
            "error": {"code": exc.code, "message": exc.message},
        }
    try:
        loaded = load_workspace_gates_config(key)
        error = None
    except GatesConfigError as exc:
        loaded = None
        error = {"code": exc.code, "message": exc.message}
    config = loaded or {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}}
    return {
        "status": "blocked" if error else "ok",
        "config": config,
        "present": loaded is not None,
        "digest": config_digest(config) if not error else None,
        "path": str(workspace_gates_config_path(key)),
        "error": error,
    }


def workspace_gates_plan(
    workspace_id: str,
    config: dict[str, Any],
    *,
    reason: str = "update workspace default gates config",
) -> dict[str, Any]:
    try:
        key = validate_workspace_id(workspace_id)
        plan = plan_workspace_gates_config(key, config, reason=reason)
    except GatesConfigError as exc:
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "plan_id": None,
            "plan": None,
            "diagnostics": [
                {"code": exc.code, "level": "blocked", "area": "gates", "message": exc.message}
            ],
            "errors": [exc.message],
            "config_digest": None,
            "high_risk": [],
            "validation_errors": [exc.message],
        }
    validation = validate_workspace_config(config)
    errors, risk = ([], []) if validation else workspace_gates_risk(config)
    response = _plan_response(plan, "gates.workspace.plan")
    response["config_digest"] = config_digest(config) if isinstance(config, dict) else None
    response["high_risk"] = risk
    if plan.blocked:
        response["validation_errors"] = validation or errors
        return response
    save_plan(
        workspace_gates_root(key),
        plan,
        operation="gates.workspace.apply",
        extra={"config": config, "workspace_id": key},
    )
    return response


def workspace_gates_apply(workspace_id: str, plan_id: str) -> dict[str, Any]:
    try:
        key = validate_workspace_id(workspace_id)
    except GatesConfigError as exc:
        return {
            "status": "blocked",
            "exit_code": 2,
            "error_code": exc.code,
            "errors": [exc.message],
            "rolled_back": False,
            "backup_id": None,
            "receipt": None,
        }
    return apply_stored_plan(workspace_gates_root(key), plan_id, operation="gates.workspace.apply")


def approve_workspace_gate_config(
    workspace_id: str,
    digest: str,
    approver_id: str,
    *,
    requester: str = "desktop-user",
    channel: str = "desktop-gui",
) -> dict[str, Any]:
    try:
        key = validate_workspace_id(workspace_id)
        record = record_workspace_gate_config_approval(
            key, digest, approver_id, requester=requester, channel=channel
        )
    except GatesConfigError as exc:
        return {"status": "blocked", "error_code": exc.code, "errors": [exc.message]}
    return {"status": "ok", "exit_code": 0, "approval": record}


__all__ = [
    "GATES_CONFIG_REL",
    "GatesConfigError",
    "GatesRunCancelled",
    "GatesRunError",
    "approve_global_gate_config",
    "catalog",
    "config_digest",
    "detect_stacks",
    "explain_gate",
    "find_gate",
    "gates_apply",
    "gates_overview",
    "gates_plan",
    "gates_run",
    "gates_status",
    "global_gates_apply",
    "global_gates_get",
    "global_gates_plan",
    "approve_workspace_gate_config",
    "list_gate_reports",
    "load_gates_config",
    "load_preset",
    "manifests",
    "read_gate_report",
    "resolve_effective",
    "validate_config",
    "workspace_gates_apply",
    "workspace_gates_get",
    "workspace_gates_plan",
]
