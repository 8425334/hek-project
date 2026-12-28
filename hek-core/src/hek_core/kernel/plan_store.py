"""Pending plan storage for Plan → Confirm → Apply across API/CLI calls."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from ..adapters.storage.jsonio import read_json, write_json
from ..contracts import ensure_valid
from .apply import apply_plan
from .operation import Plan
from .paths import ensure_safe_target

PLANS_REL = ".hek/state/plans"


def _plan_path(root: Path, plan_id: str) -> Path:
    if not plan_id or any(char in plan_id for char in "/\\") or ".." in plan_id:
        raise ValueError(f"invalid plan_id: {plan_id!r}")
    return ensure_safe_target(root, Path(root) / PLANS_REL / f"{plan_id}.json")


def save_plan(root: Path, plan: Plan, *, operation: str, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    data = plan.to_dict()
    ensure_valid("plan.v1", data)
    record = {"plan": data, "operation": operation, "extra": extra or {}}
    write_json(_plan_path(Path(root), str(plan.plan_id)), record)
    return data


def load_plan_record(root: Path, plan_id: str) -> dict[str, Any] | None:
    path = _plan_path(Path(root), plan_id)
    if not path.is_file():
        return None
    try:
        return read_json(path)
    except (OSError, ValueError):
        return None


def load_plan(root: Path, plan_id: str) -> Plan | None:
    record = load_plan_record(root, plan_id)
    if record is None or not isinstance(record.get("plan"), dict):
        return None
    return Plan.from_dict(record["plan"])


def delete_plan(root: Path, plan_id: str) -> None:
    try:
        path = _plan_path(Path(root), plan_id)
    except ValueError:
        return
    if path.is_file():
        try:
            path.unlink()
        except OSError:
            pass


def apply_stored_plan(
    root: Path,
    plan_id: str,
    *,
    operation: str | None = None,
    backup_keep: int = 5,
    on_progress=None,
    cancel_check=None,
) -> dict[str, Any]:
    """Load a stored plan by id and apply it; returns an outcome dict."""
    root = Path(root)
    record = load_plan_record(root, plan_id)
    if record is None:
        return {
            "status": "error",
            "operation": operation or "operation",
            "plan_id": plan_id,
            "errors": [f"plan not found: {plan_id}"],
            "error_code": "operation.not-found",
            "exit_code": 2,
            "rolled_back": False,
            "backup_id": None,
            "receipt": None,
        }
    plan = Plan.from_dict(record["plan"])
    outcome = apply_plan(
        root,
        plan,
        operation=operation or record.get("operation") or "operation",
        expected_plan_id=plan_id,
        backup_keep=backup_keep,
        on_progress=on_progress,
        cancel_check=cancel_check,
    )
    result = outcome.to_dict()
    result["extra"] = record.get("extra", {})
    if outcome.ok:
        delete_plan(root, plan_id)
    return result
