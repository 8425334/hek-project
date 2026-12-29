"""Execution evidence validation (migrated v1 check_execution for v2).

Validates openspec/changes/<id>/execution-evidence.json against OpenSpec
tasks.md task progress: every checked task has exactly one completed run, all
tasks are checked before review, isolation/capability and command evidence are
recorded, and integration matches the coordinator's run order.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from ...kernel.paths import PathSafetyError, normalize_posix

EXECUTION_EVIDENCE_FILE = "execution-evidence.json"
_TASK_LINE = re.compile(r"^- \[([ xX])\] ([0-9]+(?:\.[0-9]+)+)\s+(.+)$", re.MULTILINE)
_ISOLATION_MODES = {"worktree", "disjoint-write-scope", "single-workspace"}


def _diag(message: str, *, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": "execution.invalid",
        "level": "blocked",
        "area": "lifecycle",
        "message": message,
        "remedy": "Record completed task runs in execution-evidence.json using the workflow template (strategy, capability, task_runs, integration)",
    }
    if file:
        item["file"] = file
    return item


def _meaningful(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "{{" not in value and "}}" not in value


def _timestamp(value: Any) -> datetime | None:
    if not _meaningful(value):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo is not None else None


def _relative(value: Any) -> str | None:
    if not _meaningful(value):
        return None
    try:
        return normalize_posix(str(value))
    except PathSafetyError:
        return None


def _task_status(change_dir: Path) -> tuple[dict[str, bool], list[str]]:
    path = change_dir / "tasks.md"
    if not path.is_file():
        return {}, ["tasks.md is missing"]
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeError) as exc:
        return {}, [f"tasks.md is not readable: {exc}"]
    matches = _TASK_LINE.findall(text)
    if not matches:
        return {}, ["tasks.md must contain numbered OpenSpec tasks such as `- [ ] 1.1 Description`"]
    tasks: dict[str, bool] = {}
    errors: list[str] = []
    for mark, task_id, _title in matches:
        if task_id in tasks:
            errors.append(f"duplicate OpenSpec task id: {task_id}")
        tasks[task_id] = mark.lower() == "x"
    return tasks, errors


def _validate_commands(commands: Any, label: str, errors: list[str]) -> None:
    if not isinstance(commands, list) or not commands:
        errors.append(f"{label} requires at least one command result")
        return
    for item in commands:
        if (
            not isinstance(item, dict)
            or not _meaningful(item.get("command"))
            or not isinstance(item.get("exit_code"), int)
            or isinstance(item.get("exit_code"), bool)
            or item.get("exit_code") != 0
            or not _meaningful(item.get("evidence"))
        ):
            errors.append(
                f"every {label} command requires command, integer exit_code=0 and evidence"
            )


def validate_execution_evidence(root: Path | str, change_id: str) -> dict[str, Any]:
    """Validate execution-evidence.json for one change.

    Returns status ``missing`` when the file is absent (ok=False),
    ``passed`` when valid, or ``invalid`` with diagnostics.
    """
    root = Path(root)
    change_dir = root / "openspec" / "changes" / change_id
    relative = f"openspec/changes/{change_id}/{EXECUTION_EVIDENCE_FILE}"
    if not change_dir.is_dir():
        return {
            "status": "missing",
            "ok": False,
            "path": relative,
            "diagnostics": [_diag(f"change not found: {change_id}", file=relative)],
        }
    path = change_dir / EXECUTION_EVIDENCE_FILE
    if not path.is_file():
        return {
            "status": "missing",
            "ok": False,
            "path": relative,
            "diagnostics": [_diag(f"execution evidence is missing: {relative}", file=relative)],
        }
    try:
        evidence = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "invalid",
            "ok": False,
            "path": relative,
            "diagnostics": [_diag(f"invalid execution-evidence.json: {exc}", file=relative)],
        }
    if not isinstance(evidence, dict):
        return {
            "status": "invalid",
            "ok": False,
            "path": relative,
            "diagnostics": [_diag("execution-evidence.json must be an object", file=relative)],
        }
    errors: list[str] = []
    tasks, task_errors = _task_status(change_dir)
    errors.extend(task_errors)
    if evidence.get("schema_version") != 1:
        errors.append("execution-evidence.json schema_version must be 1")
    strategy = evidence.get("strategy")
    capability = evidence.get("capability") if isinstance(evidence.get("capability"), dict) else {}
    isolation = capability.get("isolation")
    max_concurrency = capability.get("max_concurrency")
    if strategy not in {"parallel", "sequential"}:
        errors.append("execution strategy must be parallel or sequential")
    if isolation not in _ISOLATION_MODES:
        errors.append(f"execution isolation must be one of {sorted(_ISOLATION_MODES)}")
    if (
        not isinstance(max_concurrency, int)
        or isinstance(max_concurrency, bool)
        or max_concurrency < 1
    ):
        errors.append("execution max_concurrency must be a positive integer")
    if strategy == "parallel" and (
        capability.get("agent_parallelism") is not True
        or not isinstance(max_concurrency, int)
        or max_concurrency < 2
    ):
        errors.append(
            "parallel execution requires agent_parallelism=true and max_concurrency >= 2"
        )
    if strategy == "sequential" and (
        max_concurrency != 1 or not _meaningful(evidence.get("fallback_reason"))
    ):
        errors.append(
            "sequential execution requires max_concurrency=1 and a fallback_reason"
        )
    started_at = _timestamp(evidence.get("started_at"))
    completed_at = _timestamp(evidence.get("completed_at"))
    if started_at is None or completed_at is None or started_at > completed_at:
        errors.append(
            "execution evidence requires ordered timezone-aware started_at and completed_at"
        )
    coordinator = evidence.get("coordinator")
    if not _meaningful(coordinator):
        errors.append("execution coordinator is required")

    runs = evidence.get("task_runs")
    if not isinstance(runs, list):
        errors.append("execution task_runs must be an array")
        runs = []
    run_ids: set[str] = set()
    for index, run in enumerate(runs):
        label = f"execution task_runs[{index}]"
        if not isinstance(run, dict):
            errors.append(f"{label} must be an object")
            continue
        task_id = str(run.get("task_id") or "")
        if task_id not in tasks:
            errors.append(f"{label} references unknown OpenSpec task: {task_id!r}")
            continue
        if task_id in run_ids:
            errors.append(f"duplicate execution run for task: {task_id}")
        run_ids.add(task_id)
        if run.get("status") != "completed":
            errors.append(f"execution run {task_id} status must be completed")
        for field in ("actor", "workspace", "result_ref"):
            if not _meaningful(run.get(field)):
                errors.append(f"execution run {task_id} requires {field}")
        if run.get("isolation") != isolation:
            errors.append(
                f"execution run {task_id} isolation must match the declared capability"
            )
        run_start = _timestamp(run.get("started_at"))
        run_end = _timestamp(run.get("completed_at"))
        if run_start is None or run_end is None or run_start > run_end:
            errors.append(
                f"execution run {task_id} requires ordered timezone-aware timestamps"
            )
        files = run.get("changed_files")
        if not isinstance(files, list) or not all(_relative(path) for path in files):
            errors.append(
                f"execution run {task_id} changed_files must be project-relative paths"
            )
        _validate_commands(run.get("commands"), f"execution run {task_id}", errors)
    completed = {task_id for task_id, done in tasks.items() if done}
    if tasks and completed != set(tasks):
        errors.append("all OpenSpec tasks must be checked before Engineering review")
    if tasks and run_ids != completed:
        errors.append(
            "execution task runs must cover every and only checked OpenSpec task"
        )

    integration = evidence.get("integration")
    if not isinstance(integration, dict):
        errors.append("execution integration must be an object")
    else:
        if integration.get("status") != "passed" or integration.get("actor") != coordinator:
            errors.append(
                "execution integration requires status=passed and the coordinator actor"
            )
        order = integration.get("order")
        if (
            not isinstance(order, list)
            or len(order) != len(run_ids)
            or {str(item) for item in order} != run_ids
        ):
            errors.append(
                "execution integration order must contain every completed OpenSpec task exactly once"
            )
        files = integration.get("changed_files")
        if not isinstance(files, list) or not all(_relative(path) for path in files):
            errors.append(
                "execution integration changed_files must be project-relative paths"
            )
        _validate_commands(integration.get("commands"), "execution integration", errors)
    if errors:
        return {
            "status": "invalid",
            "ok": False,
            "path": relative,
            "diagnostics": [_diag(message, file=relative) for message in errors],
        }
    return {
        "status": "passed",
        "ok": True,
        "path": relative,
        "diagnostics": [],
        "tasks": sorted(tasks),
    }


__all__ = ["EXECUTION_EVIDENCE_FILE", "validate_execution_evidence"]
