"""Requirement lifecycle management shared by the Core API, CLI and MCP.

OpenSpec owns the change lifecycle artifacts; HEK adds governance sidecar
validation, phase checks, gate evidence runs and transactional archive guards.
API/CLI/MCP callers use the same service so agents never maintain separate
lifecycle state or write conflicting artifacts.
"""

from __future__ import annotations

import json
import re
import shutil
from pathlib import Path
from typing import Any

from ...adapters.openspec import OpenSpecAdapter
from ...kernel.apply import bind_plan
from ...kernel.backup import restore_backup
from ...kernel.operation import Action, Plan
from ...kernel.plan_store import apply_stored_plan, delete_plan, load_plan_record, save_plan
from ...kernel.versioning import utc_now
from ..events import emit_event
from ..gates import service as gate_service
from ..gates.runner import VALID_STAGES, VALID_TIERS
from ..governance import change_skip_specs
from ..workflow.profiles import (
    PROFILE_IDS,
    profile_rules,
    normalize_profile,
    next_action_for_profile,
    resolve_workflow,
    workflow_view,
)
from ..workflow.reflection import validate_reflection
from .checks import PHASES, check_gate_evidence, check_phase
from .workspace import resolve_workspace_context, sync_workspace_binding

_CHANGE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9._-]{0,63}$")
_SKIP_SPECS_LINE_RE = re.compile(r"^skip_specs\s*:.*$")
_TASK_DONE_RE = re.compile(r"^\s*[-*]\s*\[[xX]\]\s+")
_TASK_OPEN_RE = re.compile(r"^\s*[-*]\s*\[\s\]\s+")


class LifecycleError(ValueError):
    """Invalid lifecycle operation request."""


def _diag(code: str, message: str, *, level: str = "blocked", remedy: str | None = None, area: str = "lifecycle") -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": area, "message": message}
    if remedy:
        item["remedy"] = remedy
    return item


def validate_change_id(change_id: object) -> str:
    value = str(change_id or "").strip()
    if (
        not value
        or not _CHANGE_ID_RE.match(value)
        or ".." in value
        or value == "archive"
        or value.endswith(".")
    ):
        raise LifecycleError(
            f"invalid change id: {change_id!r} (use lowercase letters, digits, '.', '_' or '-')"
        )
    return value


def change_dir(root: Path | str, change_id: str) -> Path:
    return Path(root) / "openspec" / "changes" / validate_change_id(change_id)


def _task_progress(change: Path) -> dict[str, int]:
    path = change / "tasks.md"
    total = 0
    completed = 0
    if path.is_file():
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            lines = []
        for line in lines:
            if _TASK_DONE_RE.match(line):
                total += 1
                completed += 1
            elif _TASK_OPEN_RE.match(line):
                total += 1
    return {"total": total, "completed": completed, "pending": total - completed}


def _ensure_openspec_skip_specs(change: Path) -> bool:
    """Mirror HEK skip_specs into .openspec.yaml so OpenSpec accepts zero deltas."""
    config = change / ".openspec.yaml"
    try:
        raw = config.read_text(encoding="utf-8") if config.is_file() else ""
    except OSError:
        return False
    lines = raw.splitlines()
    for index, line in enumerate(lines):
        if _SKIP_SPECS_LINE_RE.match(line):
            if line.strip() == "skip_specs: true":
                return True
            lines[index] = "skip_specs: true"
            break
    else:
        lines.append("skip_specs: true")
    try:
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        return False
    return True


def _spec_files(change: Path) -> list[str]:
    specs_dir = change / "specs"
    if not specs_dir.is_dir():
        return []
    return [
        path.relative_to(change).as_posix()
        for path in sorted(specs_dir.rglob("*.md"))
        if path.is_file()
    ]


def _workspace_role(change: Path) -> str | None:
    governance = change / "governance.json"
    if not governance.is_file():
        return None
    try:
        payload = json.loads(governance.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    workspace = payload.get("workspace") if isinstance(payload, dict) else None
    role = workspace.get("role") if isinstance(workspace, dict) else None
    return str(role) if isinstance(role, str) and role else None


def _reflection_summary(
    root: Path, change_id: str, stage: str, *, required: bool
) -> dict[str, Any]:
    if not required:
        return {
            "required": False,
            "ok": True,
            "status": "not_required",
            "path": None,
            "diagnostics": [],
        }
    result = validate_reflection(root, change_id, stage)
    return {
        "required": True,
        "ok": bool(result.get("ok")),
        "status": result.get("status"),
        "path": result.get("path"),
        "expected_digest": result.get("expected_digest"),
        "diagnostics": list(result.get("diagnostics") or []),
    }


def _workflow_summary(
    root: Path, change_id: str, change: Path
) -> tuple[dict[str, Any], dict[str, Any], dict[str, list[dict[str, Any]]]]:
    resolved = resolve_workflow(change)
    workflow = workflow_view(resolved)
    rules = resolved.get("rules") if isinstance(resolved.get("rules"), dict) else {}
    reflection_stages = set(rules.get("reflection_stages") or ()) if resolved.get("valid") else set()
    reflections = {
        "design": _reflection_summary(
            root, change_id, "design", required="design" in reflection_stages
        ),
        "review": _reflection_summary(
            root, change_id, "review", required="review" in reflection_stages
        ),
    }
    return workflow, reflections, resolved


def _governance_summary(root: Path, change_id: str, change: Path) -> dict[str, Any] | None:
    if not (change / "governance.json").is_file():
        return None
    from ..federation.coordinator import validate_governance_change

    result = validate_governance_change(root, change_id)
    return {
        "ok": bool(result.get("ok")),
        "diagnostics": list(result.get("diagnostics") or []),
        "workspace": result.get("workspace"),
    }


def describe_change(root: Path | str, change_id: str, *, include_phases: bool = True) -> dict[str, Any]:
    root = Path(root)
    change = change_dir(root, change_id)
    if not change.is_dir():
        return {
            "change_id": change_id,
            "exists": False,
            "artifacts": {},
            "tasks": {"total": 0, "completed": 0, "pending": 0},
            "governance": None,
            "phases": [],
            "next_phase": None,
            "ok": False,
        }
    artifacts = {
        "proposal": (change / "proposal.md").is_file(),
        "design": (change / "design.md").is_file(),
        "tasks": (change / "tasks.md").is_file(),
        "specs": _spec_files(change),
        "governance": (change / "governance.json").is_file(),
    }
    role = _workspace_role(change)
    workflow, reflections, resolved = _workflow_summary(root, change_id, change)
    phases: list[dict[str, Any]] = []
    next_phase: str | None = None
    if include_phases:
        for phase in PHASES:
            result = check_phase(root, change_id, phase)
            phases.append(
                {
                    "phase": phase,
                    "ok": bool(result.get("ok")),
                    "diagnostics": list(result.get("diagnostics") or []),
                }
            )
            if next_phase is None and not result.get("ok"):
                next_phase = phase
    profile = str(workflow.get("profile") or "legacy")
    next_action = (
        next_action_for_profile(profile, next_phase)
        if resolved.get("valid")
        else "Fix the invalid workflow profile in governance.json"
    )
    return {
        "change_id": change_id,
        "exists": True,
        "path": change.relative_to(root).as_posix(),
        "role": role,
        "artifacts": artifacts,
        "tasks": _task_progress(change),
        "governance": _governance_summary(root, change_id, change),
        "workflow": workflow,
        "reflections": reflections,
        "phases": phases,
        "next_phase": next_phase,
        "next_action": next_action,
        "ok": next_phase is None if include_phases else True,
    }


def overview(root: Path | str) -> dict[str, Any]:
    """List active changes with artifacts, tasks, governance and phases."""
    root = Path(root)
    changes_dir = root / "openspec" / "changes"
    changes: list[dict[str, Any]] = []
    if changes_dir.is_dir():
        for change in sorted(changes_dir.iterdir()):
            if not change.is_dir() or change.name == "archive":
                continue
            item = describe_change(root, change.name)
            item["name"] = change.name
            changes.append(item)
    return {
        "status": "ok",
        "exit_code": 0,
        "root": str(root),
        "changes": changes,
        "count": len(changes),
    }


def check_phase_for_change(
    root: Path | str,
    change_id: str,
    phase: str,
    *,
    tier: str | None = None,
) -> dict[str, Any]:
    root = Path(root)
    change_id = validate_change_id(change_id)
    result = check_phase(root, change_id, phase.upper(), tier=tier)
    return {
        **result,
        "status": "ok" if result.get("ok") else "blocked",
        "exit_code": 0 if result.get("ok") else 2,
    }


def _adapter_ready(root: Path) -> tuple[OpenSpecAdapter | None, list[dict[str, Any]]]:
    adapter = OpenSpecAdapter()
    diagnostics = adapter.diagnostics()
    if diagnostics:
        return None, diagnostics
    return adapter, []


def _command_error(code: str, message: str, result: object | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "blocked",
        "exit_code": 2,
        "error_code": code,
        "errors": [message],
        "diagnostics": [_diag(code, message)],
    }
    if result is not None:
        payload["command"] = result.command  # type: ignore[attr-defined]
        payload["returncode"] = result.returncode  # type: ignore[attr-defined]
        payload["stdout"] = result.stdout  # type: ignore[attr-defined]
        payload["stderr"] = result.stderr  # type: ignore[attr-defined]
    return payload


def _parse_json(text: str) -> Any:
    try:
        return json.loads(text)
    except (ValueError, TypeError):
        return None


def create_change(
    root: Path | str,
    change_id: str,
    *,
    schema: str = "harness-engineering",
    description: str | None = None,
    goal: str | None = None,
    skip_specs: bool = False,
) -> dict[str, Any]:
    """Create a new OpenSpec change through the controlled OpenSpec CLI."""
    root = Path(root)
    try:
        change_id = validate_change_id(change_id)
    except LifecycleError as exc:
        return _command_error("lifecycle.change-id-invalid", str(exc))
    if not (root / "openspec" / "config.yaml").is_file():
        return _command_error(
            "project.not-initialized",
            "openspec/config.yaml is missing; initialize the project in HEK Desktop first",
        )
    target = change_dir(root, change_id)
    if target.exists():
        return _command_error("spec.exists", f"change already exists: {change_id}")
    adapter, diagnostics = _adapter_ready(root)
    if adapter is None:
        return {
            "status": "blocked",
            "exit_code": 2,
            "error_code": "environment.openspec-unavailable",
            "errors": [item["message"] for item in diagnostics],
            "diagnostics": diagnostics,
        }
    arguments = ["new", "change", change_id]
    schema_name = str(schema or "").strip()
    if schema_name:
        arguments.extend(["--schema", schema_name])
    if description:
        arguments.extend(["--description", str(description)])
    if goal:
        arguments.extend(["--goal", str(goal)])
    result = adapter.run(*arguments, cwd=root, isolated=True)
    if result.returncode != 0 or not target.is_dir():
        message = (result.stderr or result.stdout or "openspec new change failed").strip()
        return _command_error("openspec.exec-error", message, result)
    if skip_specs:
        _ensure_openspec_skip_specs(target)
    emit_event(root, "lifecycle.updated", {"action": "created", "change_id": change_id})
    return {
        "status": "ok",
        "exit_code": 0,
        "change_id": change_id,
        "path": target.relative_to(root).as_posix(),
        "schema": schema_name or None,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "command": result.command,
        "change": describe_change(root, change_id),
    }


def validate_change(root: Path | str, change_id: str) -> dict[str, Any]:
    """Run OpenSpec strict validation for a single change."""
    root = Path(root)
    try:
        change_id = validate_change_id(change_id)
    except LifecycleError as exc:
        return _command_error("lifecycle.change-id-invalid", str(exc))
    change = change_dir(root, change_id)
    if not change.is_dir():
        return _command_error("spec.missing", f"change not found: {change_id}")
    if change_skip_specs(change):
        # Legacy coordinator changes only carried skip_specs in governance.json.
        _ensure_openspec_skip_specs(change)
    adapter, diagnostics = _adapter_ready(root)
    if adapter is None:
        return {
            "status": "blocked",
            "exit_code": 2,
            "error_code": "environment.openspec-unavailable",
            "errors": [item["message"] for item in diagnostics],
            "diagnostics": diagnostics,
        }
    result = adapter.run(
        "validate", change_id, "--strict", "--json", "--no-interactive",
        cwd=root,
        isolated=True,
    )
    report = _parse_json(result.stdout or "")
    errors: list[str] = []
    if isinstance(report, dict):
        for item in report.get("items") or []:
            if not isinstance(item, dict):
                continue
            for issue in item.get("issues") or []:
                if isinstance(issue, dict):
                    message = issue.get("message") or issue.get("description") or str(issue)
                else:
                    message = str(issue)
                if message:
                    errors.append(message)
    ok = result.returncode == 0
    if not ok and not errors:
        errors.append((result.stderr or result.stdout or "openspec validate failed").strip())
    return {
        "status": "ok" if ok else "blocked",
        "exit_code": 0 if ok else 2,
        "change_id": change_id,
        "ok": ok,
        "report": report,
        "errors": errors,
        "diagnostics": [] if ok else [_diag("spec.invalid", "; ".join(errors) or "validation failed")],
        "stdout": result.stdout,
        "stderr": result.stderr,
    }


def run_gates(
    root: Path | str,
    change_id: str,
    *,
    stage: str = "review",
    tier: str = "normal",
) -> dict[str, Any]:
    """Run review/sync gates for a change and write gate-report v1 evidence."""
    root = Path(root)
    try:
        change_id = validate_change_id(change_id)
    except LifecycleError as exc:
        return _command_error("lifecycle.change-id-invalid", str(exc))
    if stage not in VALID_STAGES:
        return _command_error(
            "configuration.invalid",
            f"invalid gate stage: {stage} (expected one of {', '.join(VALID_STAGES)})",
        )
    if tier not in VALID_TIERS:
        return _command_error(
            "configuration.invalid",
            f"invalid gate tier: {tier} (expected one of {', '.join(VALID_TIERS)})",
        )
    if not change_dir(root, change_id).is_dir():
        return _command_error("spec.missing", f"change not found: {change_id}")
    try:
        result = gate_service.gates_run(root, stage=stage, tier=tier, change_id=change_id)
    except gate_service.GatesRunError as exc:
        return _command_error(exc.code, exc.message)
    if not isinstance(result, dict):
        result = {"status": "ok", "data": result}
    status = result.get("status")
    if status not in ("ok", "blocked", "plan-changed", "conflict", "error", "timeout", "cancelled"):
        if "ok" in result:
            status = "ok" if result.get("ok") else "blocked"
        elif result.get("passed") is False:
            status = "blocked"
        else:
            status = "ok"
    emit_event(
        root,
        "lifecycle.updated",
        {
            "action": "gates",
            "change_id": change_id,
            "stage": stage,
            "tier": tier,
            "status": status,
        },
    )
    return {
        **result,
        "status": status,
        "change_id": change_id,
        "stage": stage,
        "tier": tier,
    }


def archive_change(
    root: Path | str,
    change_id: str,
    *,
    confirm: bool = False,
    skip_specs: bool = False,
) -> dict[str, Any]:
    """Archive a change after HEK ARCHIVE phase checks pass and confirmation."""
    root = Path(root)
    try:
        change_id = validate_change_id(change_id)
    except LifecycleError as exc:
        return _command_error("lifecycle.change-id-invalid", str(exc))
    target = change_dir(root, change_id)
    if not target.is_dir():
        return _command_error("spec.missing", f"change not found: {change_id}")
    if not confirm:
        return _command_error(
            "confirmation.required",
            "archive requires confirm=true / explicit user confirmation after reviewing phase checks",
        )
    phase = check_phase(root, change_id, "ARCHIVE")
    if not phase.get("ok"):
        return {
            "status": "blocked",
            "exit_code": 2,
            "error_code": "lifecycle.phase-blocked",
            "errors": [item.get("message", "archive phase check failed") for item in phase.get("diagnostics") or [] if isinstance(item, dict)],
            "diagnostics": phase.get("diagnostics") or [],
            "change_id": change_id,
            "phase_check": phase,
        }
    adapter, diagnostics = _adapter_ready(root)
    if adapter is None:
        return {
            "status": "blocked",
            "exit_code": 2,
            "error_code": "environment.openspec-unavailable",
            "errors": [item["message"] for item in diagnostics],
            "diagnostics": diagnostics,
        }
    arguments = ["archive", change_id, "--yes", "--json"]
    if skip_specs:
        arguments.append("--skip-specs")
    result = adapter.run(*arguments, cwd=root, isolated=True)
    report = _parse_json(result.stdout or "")
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "openspec archive failed").strip()
        return _command_error("openspec.exec-error", message, result)
    emit_event(root, "lifecycle.updated", {"action": "archived", "change_id": change_id})
    return {
        "status": "ok",
        "exit_code": 0,
        "change_id": change_id,
        "archived": True,
        "skip_specs": bool(skip_specs),
        "report": report,
        "stdout": result.stdout,
        "stderr": result.stderr,
        "command": result.command,
        "phase_check": phase,
    }


# ── multi-repo requirements (coordinator + member implementation changes) ───

_REQUIREMENT_ROLE_DEFAULT = "provider"


def _governance_workspace(change: Path) -> dict[str, Any] | None:
    governance = change / "governance.json"
    if not governance.is_file():
        return None
    try:
        payload = json.loads(governance.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    workspace = payload.get("workspace") if isinstance(payload, dict) else None
    return workspace if isinstance(workspace, dict) else None


def _write_governance(change: Path, payload: dict[str, Any]) -> None:
    (change / "governance.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _archived_change_exists(project_root: Path, change_id: str) -> bool:
    archive_dir = project_root / "openspec" / "changes" / "archive"
    if not archive_dir.is_dir():
        return False
    try:
        for item in archive_dir.iterdir():
            if item.is_dir() and (item.name == change_id or item.name.endswith(f"-{change_id}")):
                return True
    except OSError:
        return False
    return False


def _requirement_entries(
    context: dict[str, Any], requirement_id: str
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    primary_path = Path(context["primary_path"])
    primary_unit = str(context["primary_unit_id"])
    projects: dict[str, Path] = dict(context.get("projects") or {})
    coord_change = primary_path / "openspec" / "changes" / requirement_id
    workspace = _governance_workspace(coord_change)
    if workspace is None:
        return [], None
    entries: list[dict[str, Any]] = [
        {
            "unit_id": primary_unit,
            "project_name": primary_path.name,
            "project_path": str(primary_path),
            "change_id": requirement_id,
            "role": "coordinator",
            "status": "active" if coord_change.is_dir() else "missing",
            "is_primary": True,
        }
    ]
    related = workspace.get("related_changes") if isinstance(workspace.get("related_changes"), list) else []
    for item in related:
        if not isinstance(item, dict):
            continue
        role = str(item.get("role") or "")
        if role == "coordinator":
            continue
        unit_id = str(item.get("unit") or "")
        change_id = str(item.get("change_id") or "")
        if not unit_id or not change_id:
            continue
        member_path = projects.get(unit_id)
        if member_path is None:
            entries.append(
                {
                    "unit_id": unit_id,
                    "project_name": unit_id,
                    "project_path": "",
                    "change_id": change_id,
                    "role": role or _REQUIREMENT_ROLE_DEFAULT,
                    "status": "missing-project",
                    "is_primary": False,
                }
            )
            continue
        member_path = Path(member_path)
        active = (member_path / "openspec" / "changes" / change_id).is_dir()
        if active:
            status = "active"
        elif _archived_change_exists(member_path, change_id):
            status = "archived"
        else:
            status = "missing"
        entries.append(
            {
                "unit_id": unit_id,
                "project_name": member_path.name,
                "project_path": str(member_path),
                "change_id": change_id,
                "role": role or _REQUIREMENT_ROLE_DEFAULT,
                "status": status,
                "is_primary": False,
            }
        )
    return entries, workspace


def _describe_requirement(context: dict[str, Any], requirement_id: str) -> dict[str, Any] | None:
    entries, workspace = _requirement_entries(context, requirement_id)
    if not entries or workspace is None:
        return None
    described: list[tuple[dict[str, Any], dict[str, Any] | None]] = []
    for entry in entries:
        desc = None
        if entry["status"] == "active" and entry["project_path"]:
            desc = describe_change(Path(entry["project_path"]), entry["change_id"])
        described.append((entry, desc))
    phases: list[dict[str, Any]] = []
    for phase in PHASES:
        results: list[dict[str, Any]] = []
        diagnostics: list[dict[str, Any]] = []
        for entry, desc in described:
            if entry["status"] == "archived":
                continue
            if entry["status"] == "active" and desc is not None:
                match = next(
                    (
                        item
                        for item in desc.get("phases") or []
                        if isinstance(item, dict) and item.get("phase") == phase
                    ),
                    None,
                )
                ok = bool(match.get("ok")) if match else False
                phase_diags = list(match.get("diagnostics") or []) if match else []
            else:
                ok = False
                phase_diags = [
                    {
                        "code": "spec.missing",
                        "level": "blocked",
                        "area": "lifecycle",
                        "message": f"{entry['unit_id']}/{entry['change_id']} is not available",
                    }
                ]
            results.append(
                {
                    "unit_id": entry["unit_id"],
                    "change_id": entry["change_id"],
                    "ok": ok,
                    "diagnostics": phase_diags,
                }
            )
            for diag in phase_diags:
                if isinstance(diag, dict):
                    item = dict(diag)
                    item["message"] = f"{entry['unit_id']}: {diag.get('message', '')}"
                    diagnostics.append(item)
        phases.append(
            {
                "phase": phase,
                "ok": all(item["ok"] for item in results) if results else True,
                "results": results,
                "diagnostics": diagnostics,
            }
        )
    next_phase = next((row["phase"] for row in phases if not row["ok"]), None)
    project_summaries: list[dict[str, Any]] = []
    total_tasks = {"total": 0, "completed": 0, "pending": 0}
    governance_ok = True
    for entry, desc in described:
        summary: dict[str, Any] = {
            "unit_id": entry["unit_id"],
            "project_name": entry["project_name"],
            "project_path": entry["project_path"],
            "change_id": entry["change_id"],
            "role": entry["role"],
            "status": entry["status"],
            "is_primary": entry["is_primary"],
        }
        if entry["status"] == "active" and desc is not None:
            tasks = desc.get("tasks") if isinstance(desc.get("tasks"), dict) else {}
            summary["tasks"] = tasks
            summary["next_phase"] = desc.get("next_phase")
            summary["governance"] = desc.get("governance")
            for key in ("total", "completed", "pending"):
                total_tasks[key] += int(tasks.get(key, 0) or 0)
            if not (isinstance(desc.get("governance"), dict) and desc["governance"].get("ok")):
                governance_ok = False
        elif entry["status"] in ("missing", "missing-project"):
            governance_ok = False
        project_summaries.append(summary)
    coordinator = next((item for item in project_summaries if item["is_primary"]), None)
    members = [item for item in project_summaries if not item["is_primary"]]
    primary_desc = next(
        (
            desc
            for entry, desc in described
            if desc is not None and entry.get("is_primary")
        ),
        next((desc for _entry, desc in described if desc is not None), None),
    )
    workflow = (
        dict(primary_desc.get("workflow"))
        if isinstance(primary_desc, dict) and isinstance(primary_desc.get("workflow"), dict)
        else workflow_view(resolve_workflow(Path(context["primary_path"]) / "openspec" / "changes" / requirement_id))
    )
    reflections = (
        dict(primary_desc.get("reflections"))
        if isinstance(primary_desc, dict) and isinstance(primary_desc.get("reflections"), dict)
        else {
            "design": {"required": False, "ok": True, "status": "not_required", "path": None, "diagnostics": []},
            "review": {"required": False, "ok": True, "status": "not_required", "path": None, "diagnostics": []},
        }
    )
    profile = str(workflow.get("profile") or "legacy")
    return {
        "requirement_id": requirement_id,
        "primary_unit_id": context["primary_unit_id"],
        "workspace_id": context["workspace_id"],
        "coordinator": coordinator,
        "members": members,
        "projects": project_summaries,
        "tasks": total_tasks,
        "workflow": workflow,
        "reflections": reflections,
        "phases": phases,
        "next_phase": next_phase,
        "next_action": next_action_for_profile(profile, next_phase),
        "governance_ok": governance_ok,
        "ok": next_phase is None,
    }


def _local_requirement_summary(
    change: dict[str, Any],
    project_root: Path,
    unit_id: str,
    workspace_id: str,
) -> dict[str, Any] | None:
    change_id = str(change.get("change_id") or "")
    if not change_id:
        return None
    tasks = change.get("tasks") if isinstance(change.get("tasks"), dict) else {}
    governance = change.get("governance") if isinstance(change.get("governance"), dict) else None
    phases: list[dict[str, Any]] = []
    for phase in change.get("phases") if isinstance(change.get("phases"), list) else []:
        if not isinstance(phase, dict):
            continue
        diagnostics = list(phase.get("diagnostics") or [])
        phases.append(
            {
                "phase": phase.get("phase"),
                "ok": bool(phase.get("ok")),
                "diagnostics": diagnostics,
                "results": [
                    {
                        "unit_id": unit_id,
                        "change_id": change_id,
                        "ok": bool(phase.get("ok")),
                        "diagnostics": diagnostics,
                    }
                ],
            }
        )
    workflow = change.get("workflow") if isinstance(change.get("workflow"), dict) else workflow_view(resolve_workflow(project_root / "openspec" / "changes" / change_id))
    reflections = change.get("reflections") if isinstance(change.get("reflections"), dict) else {}
    summary = {
        "unit_id": unit_id,
        "project_name": project_root.name,
        "project_path": str(project_root),
        "change_id": change_id,
        "role": "local",
        "status": "active",
        "is_primary": True,
        "tasks": tasks,
        "next_phase": change.get("next_phase"),
        "governance": governance,
        "workflow": workflow,
        "reflections": reflections,
    }
    return {
        "requirement_id": change_id,
        "primary_unit_id": unit_id,
        "workspace_id": workspace_id,
        "coordinator": summary,
        "members": [],
        "projects": [summary],
        "tasks": tasks,
        "workflow": workflow,
        "reflections": reflections,
        "phases": phases,
        "next_phase": change.get("next_phase"),
        "next_action": next_action_for_profile(str(workflow.get("profile") or "legacy"), change.get("next_phase")),
        "governance_ok": True if governance is None else bool(governance.get("ok")),
        "ok": change.get("next_phase") is None,
        "local": True,
        "artifacts": change.get("artifacts") if isinstance(change.get("artifacts"), dict) else {},
    }


def requirement_overview(project_root: Path | str, *, workspace_id: str | None = None) -> dict[str, Any]:
    """Aggregate requirements for a project: multi-repo requirements plus local ones."""
    requested_root = Path(project_root).resolve()
    context = resolve_workspace_context(requested_root, workspace_id)
    context_ok = bool(context.get("ok"))
    projects_map: dict[str, Path] = dict(context.get("projects") or {}) if context_ok else {}
    primary_path = Path(context["primary_path"]) if context_ok and context.get("primary_path") else None
    primary_unit = str(context.get("primary_unit_id") or "") if context_ok else ""
    ws_id = str(context.get("workspace_id") or "") if context_ok else ""
    root_unit = str(context.get("root_unit_id") or "").strip() or requested_root.name
    if context_ok:
        projects_list = [
            {
                "unit_id": unit_id,
                "project_name": path.name,
                "project_path": str(path),
                "primary": unit_id == primary_unit,
            }
            for unit_id, path in sorted(
                projects_map.items(),
                key=lambda item: (item[0] != primary_unit, item[1].name.casefold()),
            )
        ]
    else:
        projects_list = [
            {
                "unit_id": root_unit,
                "project_name": requested_root.name,
                "project_path": str(requested_root),
                "primary": True,
            }
        ]
    requirements: list[dict[str, Any]] = []
    linked: list[str] = []
    coordinator_ids: set[str] = set()
    if context_ok and primary_path is not None:
        changes_dir = primary_path / "openspec" / "changes"
        if changes_dir.is_dir():
            for change in sorted(changes_dir.iterdir()):
                if not change.is_dir() or change.name == "archive":
                    continue
                workspace = _governance_workspace(change)
                if not workspace or workspace.get("role") != "coordinator":
                    continue
                item = _describe_requirement(context, change.name)
                if item is None:
                    continue
                item["local"] = False
                coordinator_ids.add(change.name)
                requirements.append(item)
                for entry in [item.get("coordinator"), *(item.get("members") or [])]:
                    if not isinstance(entry, dict):
                        continue
                    entry_path = entry.get("project_path")
                    if not entry_path:
                        continue
                    try:
                        same = Path(str(entry_path)).resolve() == requested_root
                    except OSError:
                        same = False
                    if same:
                        change_id = str(entry.get("change_id") or "")
                        if change_id and change_id not in linked:
                            linked.append(change_id)
    local_data = overview(requested_root)
    for change in local_data.get("changes") if isinstance(local_data.get("changes"), list) else []:
        if not isinstance(change, dict):
            continue
        change_id = str(change.get("change_id") or "")
        if not change_id:
            continue
        if change_id in linked:
            continue
        if context_ok and primary_path is not None:
            try:
                in_primary = requested_root == primary_path.resolve()
            except OSError:
                in_primary = requested_root == primary_path
            if in_primary and change_id in coordinator_ids:
                continue
        summary = _local_requirement_summary(change, requested_root, root_unit, ws_id)
        if summary is not None:
            requirements.append(summary)
    result: dict[str, Any] = {
        "status": "ok",
        "exit_code": 0,
        "multi_repo": len(projects_list) > 1,
        "workspace_id": ws_id,
        "primary_unit_id": primary_unit or root_unit,
        "projects": projects_list,
        "requirements": requirements,
        "linked_change_ids": linked,
    }
    if not context_ok:
        result["error_code"] = context.get("error_code")
        result["diagnostics"] = [
            {
                "code": context.get("error_code") or "workspace.invalid",
                "level": "info",
                "area": "lifecycle",
                "message": context.get("error") or "workspace context unavailable",
            }
        ]
    return result

def _resolve_requirement(
    project_root: Path | str, requirement_id: str, workspace_id: str | None = None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None, list[dict[str, Any]]]:
    try:
        rid = validate_change_id(requirement_id)
    except LifecycleError as exc:
        return _command_error("lifecycle.change-id-invalid", str(exc)), None, []
    root = Path(project_root).resolve()
    context = resolve_workspace_context(root, workspace_id)
    if context.get("ok"):
        primary_path = Path(context["primary_path"])
        coord_change = primary_path / "openspec" / "changes" / rid
        workspace = _governance_workspace(coord_change)
        if workspace is not None and workspace.get("role") == "coordinator":
            entries, _ = _requirement_entries(context, rid)
            return None, {"mode": "multi", "context": context}, entries
    local_change = root / "openspec" / "changes" / rid
    if not local_change.is_dir():
        return _command_error("spec.missing", f"requirement not found: {rid}"), None, []
    return None, {"mode": "local", "root": root, "context": context if context.get("ok") else None}, []


def _local_project_identity(root: Path) -> tuple[str, str]:
    try:
        from ..federation.identity import load_identity

        identity = load_identity(root)
        unit_id = str(identity.get("unit_id") or "").strip()
        workspace_id = ""
        for item in identity.get("workspaces", []) or []:
            if isinstance(item, dict) and item.get("workspace_id"):
                workspace_id = str(item["workspace_id"])
                if item.get("primary"):
                    break
        return unit_id or root.name, workspace_id
    except Exception:  # noqa: BLE001
        return root.name, ""

def _derive_member_change_id(requirement_id: str, unit_id: str, used: set[str]) -> str:
    unit = re.sub(r"[^a-z0-9-]+", "-", unit_id.strip().lower()).strip("-") or "member"
    base = f"{requirement_id}-{unit}"
    if len(base) > 64:
        max_req = max(1, 64 - len(unit) - 1)
        prefix = requirement_id[:max_req].rstrip("-.") or "req"
        base = f"{prefix}-{unit}"
    candidate = base
    suffix = 2
    while candidate in used or len(candidate) > 64:
        tail = f"-{suffix}"
        candidate = base[: 64 - len(tail)].rstrip("-.") + tail
        suffix += 1
    used.add(candidate)
    return candidate


def _workflow_pin(profile: str) -> dict[str, Any]:
    now = utc_now()
    return {
        "profile": profile,
        "selected_at": now,
        "selected_by": "desktop-gui",
        "history": [
            {"from": None, "to": profile, "at": now, "actor": "desktop-gui"}
        ],
    }


def validate_requirement_draft(
    project_root: Path | str,
    draft: dict[str, Any] | object,
    *,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Validate and preview a pre-creation requirement draft without writing."""
    from .draft import validate_requirement_draft as _validate

    return _validate(project_root, draft, workspace_id=workspace_id)


def create_requirement(
    project_root: Path | str,
    change_id: str,
    member_paths: list[str] | None = None,
    *,
    schema: str = "harness-engineering",
    description: str | None = None,
    goal: str | None = None,
    workspace_id: str | None = None,
    profile: str | None = None,
) -> dict[str, Any]:
    """Create one multi-repo requirement: coordinator + member changes + governance."""
    try:
        rid = validate_change_id(change_id)
    except LifecycleError as exc:
        return _command_error("lifecycle.change-id-invalid", str(exc))
    selected_profile: str | None = None
    if profile is not None and str(profile).strip():
        selected_profile = normalize_profile(profile)
        if selected_profile is None:
            return _command_error(
                "workflow.profile-invalid",
                f"unknown workflow profile: {profile!r} (expected one of {', '.join(PROFILE_IDS)})",
            )
    nonempty_members = [str(item) for item in (member_paths or []) if str(item or "").strip()]
    if selected_profile == "simple" and nonempty_members:
        return _command_error(
            "workflow.simple-multi-repo-unsupported",
            "the simple workflow profile supports single-project requirements only",
        )
    effective_schema = (
        str(profile_rules(selected_profile)["schema"])
        if selected_profile is not None
        else schema
    )
    pin = _workflow_pin(selected_profile) if selected_profile is not None else None
    requested_paths = [Path(project_root).resolve()]
    for raw in member_paths or []:
        if not raw:
            continue
        try:
            requested_paths.append(Path(str(raw)).resolve())
        except OSError:
            return _command_error("project.root-missing", f"member project path is invalid: {raw}")
    participants: list[Path] = []
    for path in requested_paths:
        if path not in participants:
            participants.append(path)
    if len(participants) == 1:
        result = create_change(
            project_root,
            rid,
            schema=effective_schema,
            description=description,
            goal=goal,
        )
        if result.get("status") != "ok":
            return result
        if pin is not None:
            target = Path(project_root) / "openspec" / "changes" / rid
            try:
                _write_governance(
                    target,
                    {"schema_version": 2, "change_id": rid, "workflow": pin},
                )
            except OSError as exc:
                shutil.rmtree(target, ignore_errors=True)
                return _command_error("requirement.create-failed", f"cannot write governance.json: {exc}")
        overview_data = requirement_overview(project_root, workspace_id=workspace_id)
        requirement = next(
            (
                item
                for item in overview_data.get("requirements") or []
                if item.get("requirement_id") == rid
            ),
            None,
        )
        return {
            "status": "ok",
            "exit_code": 0,
            "requirement_id": rid,
            "change_id": rid,
            "members": [],
            "binding_synced": False,
            "binding_warning": None,
            "requirement": requirement,
        }
    context = resolve_workspace_context(project_root, workspace_id)
    if not context.get("ok"):
        return _command_error(
            context.get("error_code") or "workspace.invalid",
            context.get("error") or "workspace context unavailable",
        )
    ws = str(context["workspace_id"])
    primary_path = Path(context["primary_path"])
    primary_unit = str(context["primary_unit_id"])
    projects_map: dict[str, Path] = dict(context["projects"])
    from ..federation.identity import load_identity, membership_for

    for path in participants:
        if not path.is_dir():
            return _command_error("project.root-missing", f"member project directory does not exist: {path}")
        try:
            identity = load_identity(path)
        except Exception as exc:  # noqa: BLE001
            return _command_error("workspace.identity-missing", f"member identity is invalid for {path}: {exc}")
        if membership_for(identity, ws) is None:
            return _command_error(
                "workspace.membership-invalid",
                f"{path.name} is not a member of workspace {ws}",
            )
        unit_id = str(identity.get("unit_id") or "").strip()
        if not unit_id:
            return _command_error("workspace.identity-missing", f"member identity has no unit_id: {path}")
        projects_map[unit_id] = path
    implementation = [
        (unit_id, path)
        for unit_id, path in projects_map.items()
        if path in participants and path != primary_path
    ]
    if not implementation:
        return _command_error(
            "requirement.members-required",
            "select at least one non-primary project for a multi-repo requirement",
        )
    coord_dir = primary_path / "openspec" / "changes" / rid
    if coord_dir.exists():
        return _command_error("spec.exists", f"change already exists in primary: {rid}")
    used_ids = {rid}
    member_plans: list[dict[str, Any]] = []
    for unit_id, path in sorted(implementation, key=lambda item: item[0]):
        member_id = _derive_member_change_id(rid, unit_id, used_ids)
        if (path / "openspec" / "changes" / member_id).exists():
            return _command_error(
                "spec.exists", f"change already exists in {path.name}: {member_id}"
            )
        member_plans.append({"unit_id": unit_id, "path": path, "change_id": member_id})
    created: list[Path] = []
    try:
        coord_result = create_change(
            primary_path,
            rid,
            schema=effective_schema,
            description=description,
            goal=goal,
            skip_specs=True,
        )
        if coord_result.get("status") != "ok":
            return {
                **coord_result,
                "status": "blocked",
                "error_code": coord_result.get("error_code") or "requirement.create-failed",
                "errors": [f"{primary_path.name}: {item}" for item in coord_result.get("errors") or []],
            }
        created.append(coord_dir)
        for plan in member_plans:
            result = create_change(
                plan["path"], plan["change_id"], schema=effective_schema, description=description
            )
            if result.get("status") != "ok":
                for path in reversed(created):
                    shutil.rmtree(path, ignore_errors=True)
                return {
                    **result,
                    "status": "blocked",
                    "error_code": result.get("error_code") or "requirement.create-failed",
                    "errors": [f"{plan['path'].name}: {item}" for item in result.get("errors") or []],
                }
            created.append(plan["path"] / "openspec" / "changes" / plan["change_id"])
        related = [{"unit": primary_unit, "change_id": rid, "role": "coordinator", "specs": []}]
        integration_members = []
        for plan in member_plans:
            unit_id = plan["unit_id"]
            member_id = plan["change_id"]
            related.append(
                {
                    "unit": unit_id,
                    "change_id": member_id,
                    "role": _REQUIREMENT_ROLE_DEFAULT,
                    "specs": [
                        {
                            "unit": unit_id,
                            "path": f"openspec/changes/{member_id}/specs/{unit_id}/spec.md",
                        }
                    ],
                }
            )
            integration_members.append(
                {
                    "unit": unit_id,
                    "change_id": member_id,
                    "evidence": f"openspec/changes/{member_id}/evidence/events.jsonl",
                }
            )
        coordinator_governance = {
            "schema_version": 2,
            "change_id": rid,
            "workspace": {
                "schema_version": 2,
                "workspace_id": ws,
                "unit_id": primary_unit,
                "primary_unit_id": primary_unit,
                "role": "coordinator",
                "change_id": rid,
                "derived_from": None,
                "skip_specs": True,
                "related_changes": related,
                "integration": {"status": "pending", "members": integration_members},
            },
        }
        if pin is not None:
            coordinator_governance["workflow"] = pin
        _write_governance(coord_dir, coordinator_governance)
        for plan in member_plans:
            unit_id = plan["unit_id"]
            member_id = plan["change_id"]
            member_governance = {
                "schema_version": 2,
                "change_id": member_id,
                "workspace": {
                    "schema_version": 2,
                    "workspace_id": ws,
                    "unit_id": unit_id,
                    "primary_unit_id": primary_unit,
                    "role": _REQUIREMENT_ROLE_DEFAULT,
                    "change_id": member_id,
                    "derived_from": rid,
                    "related_changes": [
                        {
                            "unit": primary_unit,
                            "change_id": rid,
                            "role": "coordinator",
                            "specs": [],
                        }
                    ],
                },
            }
            if pin is not None:
                member_governance["workflow"] = dict(pin)
            _write_governance(
                plan["path"] / "openspec" / "changes" / member_id, member_governance
            )
    except Exception as exc:  # noqa: BLE001
        for path in reversed(created):
            shutil.rmtree(path, ignore_errors=True)
        return _command_error("requirement.create-failed", str(exc))
    binding_result = sync_workspace_binding(ws, primary_unit, projects_map)
    emit_event(
        root=project_root,
        event_type="lifecycle.updated",
        data={
            "action": "requirement-created",
            "requirement_id": rid,
            "change_id": rid,
            "workspace_id": ws,
        },
    )
    overview_data = requirement_overview(project_root, workspace_id=ws)
    requirement = next(
        (
            item
            for item in overview_data.get("requirements") or []
            if item.get("requirement_id") == rid
        ),
        None,
    )
    return {
        "status": "ok",
        "exit_code": 0,
        "requirement_id": rid,
        "change_id": rid,
        "workspace_id": ws,
        "primary_unit_id": primary_unit,
        "members": [
            {
                "unit_id": plan["unit_id"],
                "change_id": plan["change_id"],
                "project_path": str(plan["path"]),
            }
            for plan in member_plans
        ],
        "binding_synced": bool(binding_result.get("ok")),
        "binding_warning": None if binding_result.get("ok") else binding_result.get("error"),
        "requirement": requirement,
    }


def _requirement_error(
    requirement_id: str,
    code: str,
    message: str,
    *,
    results: list[Any] | None = None,
    phase: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "blocked",
        "exit_code": 2,
        "error_code": code,
        "errors": [message],
        "diagnostics": [_diag(code, message)],
        "requirement_id": requirement_id,
        "change_id": requirement_id,
        "results": list(results or []),
    }
    if phase:
        payload["phase"] = phase
    return payload


def validate_requirement(
    project_root: Path | str, requirement_id: str, *, workspace_id: str | None = None
) -> dict[str, Any]:
    error, context, entries = _resolve_requirement(project_root, requirement_id, workspace_id)
    if error is not None:
        return error
    if context is not None and context.get("mode") == "local":
        root = Path(context["root"])
        unit_id, _ws = _local_project_identity(root)
        result = validate_change(root, requirement_id)
        entry_ok = result.get("status") == "ok" or bool(result.get("ok"))
        errors = [str(item) for item in result.get("errors") or []]
        entry = {
            "unit_id": unit_id,
            "project_name": root.name,
            "project_path": str(root),
            "change_id": requirement_id,
            "ok": entry_ok,
            "status": "ok" if entry_ok else "blocked",
            "errors": errors,
            "report": result.get("report"),
        }
        return {
            "status": "ok" if entry_ok else "blocked",
            "exit_code": 0 if entry_ok else 2,
            "ok": entry_ok,
            "requirement_id": requirement_id,
            "change_id": requirement_id,
            "results": [entry],
            "errors": errors,
            "diagnostics": [] if entry_ok else list(result.get("diagnostics") or [_diag("spec.invalid", "validation failed")]),
        }
    results: list[dict[str, Any]] = []
    all_errors: list[str] = []
    ok = True
    for entry in entries:
        if entry["status"] == "archived":
            results.append({**entry, "ok": True, "status": "archived"})
            continue
        if entry["status"] != "active":
            ok = False
            message = f"{entry['unit_id']}: change {entry['change_id']} is not available"
            all_errors.append(message)
            results.append({**entry, "ok": False, "errors": [message]})
            continue
        result = validate_change(entry["project_path"], entry["change_id"])
        entry_ok = result.get("status") == "ok" or bool(result.get("ok"))
        ok = ok and entry_ok
        errors = [f"{entry['unit_id']}: {item}" for item in result.get("errors") or []]
        all_errors.extend(errors)
        results.append(
            {
                "unit_id": entry["unit_id"],
                "project_name": entry["project_name"],
                "project_path": entry["project_path"],
                "change_id": entry["change_id"],
                "ok": entry_ok,
                "status": "ok" if entry_ok else "blocked",
                "errors": errors,
                "report": result.get("report"),
            }
        )
    return {
        "status": "ok" if ok else "blocked",
        "exit_code": 0 if ok else 2,
        "ok": ok,
        "requirement_id": requirement_id,
        "change_id": requirement_id,
        "results": results,
        "errors": all_errors,
        "diagnostics": [] if ok else [_diag("spec.invalid", "; ".join(all_errors) or "validation failed")],
    }


def check_requirement_phase(
    project_root: Path | str,
    requirement_id: str,
    phase: str,
    *,
    tier: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    error, context, entries = _resolve_requirement(project_root, requirement_id, workspace_id)
    if error is not None:
        return error
    phase_name = str(phase or "").upper()
    if context is not None and context.get("mode") == "local":
        root = Path(context["root"])
        unit_id, _ws = _local_project_identity(root)
        result = check_phase_for_change(root, requirement_id, phase_name, tier=tier)
        entry_ok = bool(result.get("ok"))
        diagnostics = list(result.get("diagnostics") or [])
        workflow = result.get("workflow") if isinstance(result.get("workflow"), dict) else workflow_view(resolve_workflow(root / "openspec" / "changes" / requirement_id))
        profile = str(workflow.get("profile") or "legacy")
        return {
            "status": "ok" if entry_ok else "blocked",
            "exit_code": 0 if entry_ok else 2,
            "ok": entry_ok,
            "requirement_id": requirement_id,
            "change_id": requirement_id,
            "phase": phase_name,
            "profile": profile,
            "workflow": workflow,
            "next_action": next_action_for_profile(profile, phase_name if not entry_ok else None),
            "results": [
                {
                    "unit_id": unit_id,
                    "project_name": root.name,
                    "project_path": str(root),
                    "change_id": requirement_id,
                    "ok": entry_ok,
                    "diagnostics": diagnostics,
                }
            ],
            "diagnostics": diagnostics,
            "errors": [
                str(item.get("message"))
                for item in diagnostics
                if isinstance(item, dict) and item.get("message")
            ],
        }
    results: list[dict[str, Any]] = []
    diagnostics: list[dict[str, Any]] = []
    ok = True
    workflow: dict[str, Any] | None = None
    profile = "legacy"
    for entry in entries:
        if entry["status"] == "archived":
            continue
        if entry["status"] != "active":
            ok = False
            item = {
                "code": "spec.missing",
                "level": "blocked",
                "area": "lifecycle",
                "message": f"{entry['unit_id']}: change {entry['change_id']} is not available",
            }
            diagnostics.append(item)
            results.append(
                {
                    "unit_id": entry["unit_id"],
                    "change_id": entry["change_id"],
                    "project_path": entry["project_path"],
                    "ok": False,
                    "diagnostics": [item],
                }
            )
            continue
        result = check_phase(
            Path(entry["project_path"]), entry["change_id"], phase_name, tier=tier
        )
        entry_ok = bool(result.get("ok"))
        ok = ok and entry_ok
        if workflow is None and isinstance(result.get("workflow"), dict):
            workflow = dict(result["workflow"])
            profile = str(result.get("profile") or workflow.get("profile") or "legacy")
        entry_diags = list(result.get("diagnostics") or [])
        for diag in entry_diags:
            if isinstance(diag, dict):
                copy = dict(diag)
                copy["message"] = f"{entry['unit_id']}: {diag.get('message', '')}"
                diagnostics.append(copy)
        results.append(
            {
                "unit_id": entry["unit_id"],
                "project_name": entry["project_name"],
                "project_path": entry["project_path"],
                "change_id": entry["change_id"],
                "ok": entry_ok,
                "diagnostics": entry_diags,
            }
        )
    workflow_summary = workflow or {
        "profile": profile,
        "active_phases": [],
        "min_gate_tier": None,
        "reflection_stages": [],
        "legacy": False,
        "valid": True,
        "diagnostics": [],
    }
    return {
        "status": "ok" if ok else "blocked",
        "exit_code": 0 if ok else 2,
        "ok": ok,
        "requirement_id": requirement_id,
        "change_id": requirement_id,
        "phase": phase_name,
        "profile": profile,
        "workflow": workflow_summary,
        "next_action": next_action_for_profile(profile, phase_name if not ok else None),
        "results": results,
        "diagnostics": diagnostics,
        "errors": [
            str(item.get("message"))
            for item in diagnostics
            if isinstance(item, dict) and item.get("message")
        ],
    }


def _default_gate_tier_for_entries(
    *, local_root: Path | None, local_change_id: str | None, entries: list[dict[str, Any]]
) -> str:
    candidates: list[tuple[Path, str]] = []
    if local_root is not None and local_change_id:
        candidates.append((local_root, local_change_id))
    else:
        for entry in entries:
            if entry.get("status") == "active" and entry.get("project_path"):
                candidates.append((Path(entry["project_path"]), str(entry["change_id"])))
    for root_path, change_id in candidates:
        change_path = root_path / "openspec" / "changes" / change_id
        if not change_path.is_dir():
            continue
        resolved = resolve_workflow(change_path)
        if resolved.get("valid") and isinstance(resolved.get("rules"), dict):
            min_tier = resolved["rules"].get("gate_min_tier")
            if isinstance(min_tier, str) and min_tier in VALID_TIERS:
                return min_tier
    return "normal"


def run_requirement_gates(
    project_root: Path | str,
    requirement_id: str,
    *,
    stage: str = "review",
    tier: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    error, context, entries = _resolve_requirement(project_root, requirement_id, workspace_id)
    if error is not None:
        return error
    if tier is None:
        local_root = Path(context["root"]) if context and context.get("mode") == "local" else None
        tier = _default_gate_tier_for_entries(
            local_root=local_root,
            local_change_id=requirement_id if local_root is not None else None,
            entries=entries,
        )
    if tier not in VALID_TIERS:
        return _command_error(
            "configuration.invalid",
            f"invalid gate tier: {tier} (expected one of {', '.join(VALID_TIERS)})",
        )
    if context is not None and context.get("mode") == "local":
        root = Path(context["root"])
        unit_id, _ws = _local_project_identity(root)
        result = run_gates(root, requirement_id, stage=stage, tier=tier)
        status = str(result.get("status") or "ok")
        entry_ok = status in ("ok", "passed") or bool(result.get("ok")) and status != "blocked"
        diagnostics = list(result.get("diagnostics") or [])
        return {
            "status": "ok" if entry_ok else "blocked",
            "exit_code": 0 if entry_ok else 2,
            "ok": entry_ok,
            "requirement_id": requirement_id,
            "change_id": requirement_id,
            "stage": stage,
            "tier": tier,
            "results": [
                {
                    "unit_id": unit_id,
                    "project_name": root.name,
                    "project_path": str(root),
                    "change_id": requirement_id,
                    "status": status,
                    "ok": entry_ok,
                    "report_path": result.get("report_path"),
                    "errors": [str(item) for item in result.get("errors") or []],
                    "diagnostics": diagnostics,
                }
            ],
            "diagnostics": diagnostics,
            "errors": (
                [str(item) for item in result.get("errors") or []]
                or [
                    str(item.get("message"))
                    for item in diagnostics
                    if isinstance(item, dict) and item.get("message")
                ]
            ),
        }
    if stage not in VALID_STAGES:
        return _command_error(
            "configuration.invalid",
            f"invalid gate stage: {stage} (expected one of {', '.join(VALID_STAGES)})",
        )
    if tier not in VALID_TIERS:
        return _command_error(
            "configuration.invalid",
            f"invalid gate tier: {tier} (expected one of {', '.join(VALID_TIERS)})",
        )
    results: list[dict[str, Any]] = []
    all_diagnostics: list[dict[str, Any]] = []
    ok = True
    for entry in entries:
        if entry["status"] == "archived":
            continue
        if entry["status"] != "active":
            ok = False
            results.append({**entry, "status": "blocked", "errors": ["change is not available"]})
            continue
        try:
            result = gate_service.gates_run(
                Path(entry["project_path"]),
                stage=stage,
                tier=tier,
                change_id=entry["change_id"],
            )
        except gate_service.GatesRunError as exc:
            result = {"status": "blocked", "error_code": exc.code, "errors": [exc.message]}
        status = str(result.get("status") or "")
        if status not in ("ok", "blocked", "plan-changed", "conflict", "error", "timeout", "cancelled"):
            if "ok" in result:
                status = "ok" if result.get("ok") else "blocked"
            elif result.get("passed") is False:
                status = "blocked"
            else:
                status = "ok"
        entry_ok = status in ("ok", "passed")
        ok = ok and entry_ok
        entry_diags = [
            dict(item) for item in result.get("diagnostics") or [] if isinstance(item, dict)
        ]
        for diag in entry_diags:
            copy = dict(diag)
            copy["message"] = f"{entry['unit_id']}: {diag.get('message', '')}"
            all_diagnostics.append(copy)
        results.append(
            {
                "unit_id": entry["unit_id"],
                "project_name": entry["project_name"],
                "project_path": entry["project_path"],
                "change_id": entry["change_id"],
                "status": status,
                "ok": entry_ok,
                "report_path": result.get("report_path"),
                "errors": [f"{entry['unit_id']}: {item}" for item in result.get("errors") or []],
                "diagnostics": entry_diags,
            }
        )
    return {
        "status": "ok" if ok else "blocked",
        "exit_code": 0 if ok else 2,
        "ok": ok,
        "requirement_id": requirement_id,
        "change_id": requirement_id,
        "stage": stage,
        "tier": tier,
        "results": results,
        "diagnostics": all_diagnostics,
        "errors": [
            str(item.get("message"))
            for item in all_diagnostics
            if isinstance(item, dict) and item.get("message")
        ],
    }


_STAGE_PHASES = {"review": "REVIEW", "sync": "SYNC"}


def _due_gate_stages(rules: dict[str, Any], next_phase: str | None) -> list[str]:
    """Return gate stages that must run before ``next_phase`` can pass."""
    if not next_phase or next_phase not in PHASES:
        return []
    gate_stages = [
        str(stage)
        for stage in (rules.get("gate_stages") or ())
        if str(stage) in _STAGE_PHASES
    ]
    if not gate_stages:
        return []
    next_index = PHASES.index(next_phase)
    return [
        stage
        for stage in gate_stages
        if PHASES.index(_STAGE_PHASES[stage]) <= next_index
    ]


def run_pending_gates(
    project_root: Path | str,
    *,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Run workflow-required gates whose evidence is missing or stale.

    Scans active requirements and their participating changes, resolves the
    pinned workflow profile and current ``next_phase`` per change, and runs
    every review/sync stage that is due before that phase without a valid
    ``gate-report v1`` evidence file. Stages are only run after every task in
    ``tasks.md`` is checked, so review gates happen after implementation
    instead of being pulled forward to the DESIGN boundary. Used by the
    Desktop conversation runtime so SDD conversations execute gates
    automatically at phase boundaries.
    """
    root = Path(project_root).resolve()
    overview_data = requirement_overview(root, workspace_id=workspace_id)
    ws = str(overview_data.get("workspace_id") or workspace_id or "") or None
    runs: list[dict[str, Any]] = []
    errors: list[str] = []
    diagnostics: list[dict[str, Any]] = []
    seen: set[tuple[str, str, str]] = set()
    for requirement in overview_data.get("requirements") or []:
        if not isinstance(requirement, dict):
            continue
        requirement_id = str(requirement.get("requirement_id") or "")
        for entry in requirement.get("projects") or []:
            if not isinstance(entry, dict) or entry.get("status") != "active":
                continue
            change_id = str(entry.get("change_id") or "")
            raw_path = str(entry.get("project_path") or "")
            if not change_id or not raw_path:
                continue
            try:
                change_root = Path(raw_path).resolve()
            except OSError:
                continue
            change_path = change_root / "openspec" / "changes" / change_id
            if not change_path.is_dir():
                continue
            resolved = resolve_workflow(change_path)
            if not resolved.get("valid"):
                continue
            rules = resolved.get("rules") or {}
            tasks = _task_progress(change_path)
            if tasks["total"] > 0 and tasks["completed"] < tasks["total"]:
                # EXECUTE has no artifact gate of its own; do not run review
                # gates before the implementation tasks are all complete.
                continue
            described = describe_change(change_root, change_id, include_phases=True)
            due_stages = _due_gate_stages(rules, described.get("next_phase"))
            if not due_stages:
                continue
            min_tier = rules.get("gate_min_tier")
            tier = str(min_tier) if isinstance(min_tier, str) and min_tier in VALID_TIERS else "normal"
            for stage in due_stages:
                dedupe_key = (str(change_root), change_id, stage)
                if dedupe_key in seen:
                    continue
                seen.add(dedupe_key)
                try:
                    evidence = check_gate_evidence(
                        change_root, change_id, stage, min_tier=min_tier
                    )
                except Exception as exc:  # noqa: BLE001 - treat as missing evidence
                    evidence = {"ok": False, "diagnostics": [{"code": "gates.report-invalid", "level": "blocked", "area": "gates", "message": str(exc)}]}
                if evidence.get("ok"):
                    continue
                base = {
                    "requirement_id": requirement_id,
                    "change_id": change_id,
                    "unit_id": str(entry.get("unit_id") or ""),
                    "project_path": str(change_root),
                    "role": str(entry.get("role") or ""),
                    "stage": stage,
                    "tier": tier,
                }
                try:
                    result = gate_service.gates_run(
                        change_root,
                        stage=stage,
                        tier=tier,
                        change_id=change_id,
                        workspace_id=ws,
                    )
                except gate_service.GatesRunError as exc:
                    message = str(exc.message or exc)
                    errors.append(message)
                    item = _diag(exc.code, message, area="gates")
                    diagnostics.append(item)
                    runs.append({**base, "status": "blocked", "ok": False, "report_path": None, "summary": {}, "diagnostics": [item], "errors": [message]})
                    continue
                except Exception as exc:  # noqa: BLE001 - gate failure must not crash
                    message = str(exc) or type(exc).__name__
                    errors.append(message)
                    item = _diag("gates.run-failed", message, area="gates")
                    diagnostics.append(item)
                    runs.append({**base, "status": "error", "ok": False, "report_path": None, "summary": {}, "diagnostics": [item], "errors": [message]})
                    continue
                raw_status = str(result.get("status") or "")
                ok = raw_status in ("passed", "passed_with_warnings", "ok")
                report = result.get("report") if isinstance(result.get("report"), dict) else {}
                summary = (
                    result.get("summary")
                    if isinstance(result.get("summary"), dict)
                    else (report.get("summary") if isinstance(report.get("summary"), dict) else {})
                )
                entry_diags = [
                    dict(item) for item in result.get("diagnostics") or [] if isinstance(item, dict)
                ]
                entry_errors = [str(item) for item in result.get("errors") or [] if str(item)]
                if not ok and not entry_errors:
                    entry_errors = [
                        str(item.get("message"))
                        for item in entry_diags
                        if isinstance(item.get("message"), str) and item.get("message")
                    ]
                runs.append(
                    {
                        **base,
                        "status": raw_status or ("passed" if ok else "blocked"),
                        "ok": ok,
                        "report_path": result.get("report_path"),
                        "summary": summary,
                        "diagnostics": entry_diags[:20],
                        "errors": entry_errors,
                    }
                )
                diagnostics.extend(entry_diags)
                errors.extend(entry_errors)
                try:
                    emit_event(
                        change_root,
                        "lifecycle.updated",
                        {
                            "action": "gates",
                            "requirement_id": requirement_id,
                            "change_id": change_id,
                            "stage": stage,
                            "tier": tier,
                            "status": "ok" if ok else "blocked",
                        },
                    )
                except Exception:  # noqa: BLE001 - event emission is best-effort
                    pass
    if not runs:
        return {
            "status": "skipped",
            "exit_code": 0,
            "ok": True,
            "project_root": str(root),
            "workspace_id": ws,
            "runs": [],
            "diagnostics": [],
            "errors": [],
        }
    all_ok = all(item["ok"] for item in runs)
    return {
        "status": "ok" if all_ok else "blocked",
        "exit_code": 0 if all_ok else 2,
        "ok": all_ok,
        "project_root": str(root),
        "workspace_id": ws,
        "runs": runs,
        "diagnostics": diagnostics,
        "errors": errors,
    }


def archive_requirement(
    project_root: Path | str,
    requirement_id: str,
    *,
    confirm: bool = False,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    error, context, entries = _resolve_requirement(project_root, requirement_id, workspace_id)
    if error is not None:
        return error
    if not confirm:
        return _requirement_error(
            requirement_id,
            "confirmation.required",
            "archive requires confirm=true / explicit user confirmation after reviewing phase checks",
        )
    if context is not None and context.get("mode") == "local":
        root = Path(context["root"])
        unit_id, _ws = _local_project_identity(root)
        result = archive_change(root, requirement_id, confirm=True, skip_specs=False)
        ok = result.get("status") == "ok"
        errors = [str(item) for item in result.get("errors") or []]
        entry = {
            "unit_id": unit_id,
            "change_id": requirement_id,
            "project_path": str(root),
            "status": result.get("status"),
            "error_code": result.get("error_code"),
            "errors": errors,
            "diagnostics": result.get("diagnostics") or [],
        }
        return {
            "status": "ok" if ok else "blocked",
            "exit_code": 0 if ok else 2,
            "requirement_id": requirement_id,
            "change_id": requirement_id,
            "archived": bool(ok),
            "error_code": None if ok else result.get("error_code"),
            "errors": [] if ok else (errors or [result.get("error_code") or "archive failed"]),
            "diagnostics": result.get("diagnostics") or [],
            "results": [entry],
        }
    results: list[dict[str, Any]] = []
    members = [entry for entry in entries if not entry.get("is_primary")]
    coordinator = next((entry for entry in entries if entry.get("is_primary")), None)
    for entry in members:
        if entry["status"] == "archived":
            results.append(
                {
                    "unit_id": entry["unit_id"],
                    "change_id": entry["change_id"],
                    "project_path": entry["project_path"],
                    "status": "ok",
                    "skipped": True,
                }
            )
            continue
        if entry["status"] != "active":
            return _requirement_error(
                requirement_id,
                "spec.missing",
                f"{entry['unit_id']}: change {entry['change_id']} is not available",
                results=results,
            )
        result = archive_change(
            entry["project_path"], entry["change_id"], confirm=True, skip_specs=False
        )
        results.append(
            {
                "unit_id": entry["unit_id"],
                "change_id": entry["change_id"],
                "project_path": entry["project_path"],
                "status": result.get("status"),
                "error_code": result.get("error_code"),
                "errors": [f"{entry['unit_id']}: {item}" for item in result.get("errors") or []],
                "diagnostics": result.get("diagnostics") or [],
            }
        )
        if result.get("status") != "ok":
            return {
                "status": "blocked",
                "exit_code": 2,
                "error_code": result.get("error_code") or "requirement.archive-failed",
                "requirement_id": requirement_id,
                "change_id": requirement_id,
                "errors": results[-1]["errors"] or [result.get("error_code") or "archive failed"],
                "diagnostics": results[-1]["diagnostics"],
                "results": results,
            }
    if coordinator is not None:
        result = archive_change(
            coordinator["project_path"], coordinator["change_id"], confirm=True, skip_specs=True
        )
        results.append(
            {
                "unit_id": coordinator["unit_id"],
                "change_id": coordinator["change_id"],
                "project_path": coordinator["project_path"],
                "status": result.get("status"),
                "error_code": result.get("error_code"),
                "errors": [f"{coordinator['unit_id']}: {item}" for item in result.get("errors") or []],
                "diagnostics": result.get("diagnostics") or [],
            }
        )
        if result.get("status") != "ok":
            return {
                "status": "blocked",
                "exit_code": 2,
                "error_code": result.get("error_code") or "requirement.archive-failed",
                "requirement_id": requirement_id,
                "change_id": requirement_id,
                "errors": results[-1]["errors"] or [result.get("error_code") or "archive failed"],
                "diagnostics": results[-1]["diagnostics"],
                "results": results,
            }
    emit_event(
        root=project_root,
        event_type="lifecycle.updated",
        data={
            "action": "requirement-archived",
            "requirement_id": requirement_id,
            "change_id": requirement_id,
        },
    )
    return {
        "status": "ok",
        "exit_code": 0,
        "requirement_id": requirement_id,
        "change_id": requirement_id,
        "archived": True,
        "results": results,
    }

_UPGRADE_TRANSITIONS: dict[tuple[str, str], list[str]] = {
    ("simple", "standard"): [
        "openspec.design-specs",
        "gates.review-sync",
        "reflection.design-review",
    ],
    ("standard", "strict"): [],
}


def _upgrade_openspec_yaml(raw: str, schema: str, *, drop_skip_specs: bool) -> str:
    lines = raw.splitlines()
    output: list[str] = []
    schema_found = False
    for line in lines:
        stripped = line.strip()
        if stripped.startswith("schema:"):
            output.append(f"schema: {schema}")
            schema_found = True
        elif drop_skip_specs and stripped.startswith("skip_specs:"):
            continue
        else:
            output.append(line)
    if not schema_found:
        output.insert(0, f"schema: {schema}")
    return "\n".join(output).rstrip("\n") + "\n"


def _digest_text(text: str) -> str:
    import hashlib

    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def _blocked_plan_response(code: str, message: str, *, diagnostics: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    return {
        "status": "blocked",
        "exit_code": 2,
        "blocked": True,
        "error_code": code,
        "errors": [message],
        "diagnostics": list(diagnostics or [_diag(code, message)]),
    }


def plan_workflow_upgrade(
    project_root: Path | str,
    requirement_id: str,
    target_profile: str,
    *,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Build a snapshot-bound plan for a one-way workflow profile upgrade."""
    try:
        rid = validate_change_id(requirement_id)
    except LifecycleError as exc:
        return _bad_command("lifecycle.change-id-invalid", str(exc))
    target = normalize_profile(target_profile)
    if target is None:
        return _blocked_plan_response(
            "workflow.profile-invalid",
            f"unknown target workflow profile: {target_profile!r} (expected one of {', '.join(PROFILE_IDS)})",
        )
    error, context, entries = _resolve_requirement(project_root, rid, workspace_id)
    if error is not None:
        return error
    changes: list[tuple[Path, str]] = []
    if context is not None and context.get("mode") == "local":
        changes.append((Path(context["root"]), rid))
    else:
        for entry in entries:
            if entry["status"] == "archived":
                continue
            if entry["status"] != "active":
                return _blocked_plan_response(
                    "spec.missing",
                    f"{entry['unit_id']}: change {entry['change_id']} is not available",
                )
            changes.append((Path(entry["project_path"]), str(entry["change_id"])))
    if not changes:
        return _blocked_plan_response("spec.missing", f"requirement not found: {rid}")
    now = utc_now()
    subplans: list[dict[str, Any]] = []
    from_profiles: set[str] = set()
    added: list[str] = []
    for project_path, change_id in changes:
        project_root_path = project_path.resolve()
        change_path = project_root_path / "openspec" / "changes" / change_id
        resolved = resolve_workflow(change_path)
        if not resolved.get("valid"):
            return _blocked_plan_response(
                "workflow.profile-invalid",
                f"{change_id}: invalid workflow profile",
                diagnostics=list(resolved.get("diagnostics") or []),
            )
        current = str(resolved.get("profile") or "legacy")
        if current == "legacy":
            return _blocked_plan_response(
                "workflow.upgrade-legacy-unsupported",
                f"{change_id}: legacy changes without a pinned workflow profile cannot be upgraded",
            )
        key = (current, target)
        if key not in _UPGRADE_TRANSITIONS:
            return _blocked_plan_response(
                "workflow.upgrade-invalid-transition",
                f"{change_id}: workflow profile upgrade {current} -> {target} is not allowed",
            )
        governance_path = change_path / "governance.json"
        try:
            governance = json.loads(governance_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            return _blocked_plan_response("workflow.profile-invalid", f"{change_id}: cannot read governance.json: {exc}")
        workflow = governance.get("workflow") if isinstance(governance, dict) else None
        if not isinstance(workflow, dict):
            return _blocked_plan_response("workflow.profile-invalid", f"{change_id}: governance.json workflow is missing")
        updated_workflow = dict(workflow)
        updated_workflow["profile"] = target
        history = updated_workflow.get("history")
        history_list = list(history) if isinstance(history, list) else []
        history_list.append({"from": current, "to": target, "at": now, "actor": "desktop-gui"})
        updated_workflow["history"] = history_list
        from ...contracts import validate
        wf_errors = validate("workflow.v1", updated_workflow)
        if wf_errors:
            return _blocked_plan_response("workflow.profile-invalid", f"{change_id}: invalid workflow after upgrade: " + "; ".join(wf_errors))
        updated_governance = dict(governance)
        updated_governance["workflow"] = updated_workflow
        gov_content = json.dumps(updated_governance, ensure_ascii=False, indent=2) + "\n"
        actions = [
            Action(
                kind="sync",
                target=f"openspec/changes/{change_id}/governance.json",
                reason=f"upgrade workflow profile {current} -> {target}",
                content=gov_content,
                content_digest=_digest_text(gov_content),
            )
        ]
        if current == "simple" and target == "standard":
            config_path = change_path / ".openspec.yaml"
            try:
                raw = config_path.read_text(encoding="utf-8") if config_path.is_file() else ""
            except OSError as exc:
                return _blocked_plan_response("workflow.upgrade-failed", f"{change_id}: cannot read .openspec.yaml: {exc}")
            upgraded = _upgrade_openspec_yaml(raw, "harness-engineering", drop_skip_specs=True)
            actions.append(
                Action(
                    kind="sync" if config_path.is_file() else "create",
                    target=f"openspec/changes/{change_id}/.openspec.yaml",
                    reason="switch harness-quick change to harness-engineering",
                    content=upgraded,
                    content_digest=_digest_text(upgraded),
                )
            )
        subplan = Plan(project_root=str(project_root_path), status="preview", actions=actions)
        subplan.plan_id = bind_plan(subplan, project_root_path)
        save_plan(
            project_root_path,
            subplan,
            operation="workflow.upgrade",
            extra={
                "requirement_id": rid,
                "change_id": change_id,
                "from_profile": current,
                "target_profile": target,
            },
        )
        subplans.append(
            {
                "root": str(project_root_path),
                "plan_id": subplan.plan_id,
                "change_id": change_id,
                "from_profile": current,
            }
        )
        from_profiles.add(current)
        for item in _UPGRADE_TRANSITIONS[key]:
            if item not in added:
                added.append(item)
    outer_root = Path(changes[0][0]).resolve()
    outer = Plan(project_root=str(outer_root), status="preview", actions=[])
    outer.plan_id = bind_plan(outer, outer_root, targets={})
    save_plan(
        outer_root,
        outer,
        operation="workflow.upgrade",
        extra={
            "requirement_id": rid,
            "workspace_id": workspace_id,
            "target_profile": target,
            "from_profiles": sorted(from_profiles),
            "added_requirements": added,
            "subplans": subplans,
        },
    )
    return {
        "status": "preview",
        "exit_code": 0,
        "blocked": False,
        "plan_id": outer.plan_id,
        "requirement_id": rid,
        "from_profile": next(iter(from_profiles)) if len(from_profiles) == 1 else None,
        "from_profiles": sorted(from_profiles),
        "target_profile": target,
        "added_requirements": added,
        "plan": outer.to_dict(),
        "subplans": [
            {"change_id": item["change_id"], "root": item["root"], "from_profile": item["from_profile"]}
            for item in subplans
        ],
        "warnings": [],
        "errors": [],
    }


def apply_workflow_upgrade(project_root: Path | str, plan_id: str) -> dict[str, Any]:
    """Apply a stored workflow upgrade plan with cross-repository rollback."""
    root = Path(project_root).resolve()
    record = load_plan_record(root, plan_id)
    if not isinstance(record, dict) or record.get("operation") != "workflow.upgrade":
        return _bad_command("operation.not-found", f"workflow upgrade plan not found: {plan_id}")
    extra = record.get("extra") if isinstance(record.get("extra"), dict) else {}
    subplans = extra.get("subplans") if isinstance(extra.get("subplans"), list) else []
    if not subplans:
        return _bad_command("workflow.upgrade-invalid", "workflow upgrade plan has no subplans")
    applied: list[tuple[Path, str | None, str]] = []
    results: list[dict[str, Any]] = []
    for sub in subplans:
        if not isinstance(sub, dict):
            continue
        sub_root = Path(str(sub.get("root") or "")).resolve()
        sub_id = str(sub.get("plan_id") or "")
        outcome = apply_stored_plan(sub_root, sub_id, operation="workflow.upgrade")
        if outcome.get("status") != "ok":
            rolled_back_roots: list[str] = []
            for prev_root, backup_id, _change_id in reversed(applied):
                if not backup_id:
                    continue
                try:
                    restored = restore_backup(prev_root, backup_id)
                    if isinstance(restored, dict) and restored.get("status") in (None, "ok", "restored"):
                        rolled_back_roots.append(str(prev_root))
                except Exception:  # noqa: BLE001 - best-effort rollback
                    continue
            delete_plan(root, plan_id)
            return {
                **outcome,
                "status": outcome.get("status") or "error",
                "plan_id": plan_id,
                "rolled_back": bool(rolled_back_roots),
                "rolled_back_roots": rolled_back_roots,
                "results": results,
            }
        applied.append((sub_root, outcome.get("backup_id"), str(sub.get("change_id") or "")))
        results.append(
            {
                "root": str(sub_root),
                "change_id": sub.get("change_id"),
                "status": outcome.get("status"),
                "plan_id": outcome.get("plan_id"),
                "backup_id": outcome.get("backup_id"),
            }
        )
    delete_plan(root, plan_id)
    emit_event(
        root=root,
        event_type="lifecycle.updated",
        data={
            "action": "workflow-upgraded",
            "requirement_id": extra.get("requirement_id"),
            "change_id": extra.get("requirement_id"),
            "target_profile": extra.get("target_profile"),
        },
    )
    for prev_root, _backup_id, change_id in applied[1:]:
        try:
            emit_event(
                root=prev_root,
                event_type="lifecycle.updated",
                data={
                    "action": "workflow-upgraded",
                    "requirement_id": extra.get("requirement_id"),
                    "change_id": change_id,
                    "target_profile": extra.get("target_profile"),
                },
            )
        except Exception:  # noqa: BLE001 - event is best-effort
            pass
    return {
        "status": "ok",
        "exit_code": 0,
        "plan_id": plan_id,
        "requirement_id": extra.get("requirement_id"),
        "target_profile": extra.get("target_profile"),
        "from_profile": extra.get("from_profile"),
        "added_requirements": extra.get("added_requirements") or [],
        "results": results,
    }


def _bad_command(code: str, message: str) -> dict[str, Any]:
    return {
        "status": "blocked",
        "exit_code": 2,
        "error_code": code,
        "errors": [message],
        "diagnostics": [_diag(code, message)],
    }


def workflow_profile_info(
    project_root: Path | str,
    *,
    change_id: str | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Return resolved workflow profile rules for a change or the profile catalog."""
    root = Path(project_root).resolve()
    if not change_id:
        profiles = []
        for profile_id in PROFILE_IDS:
            rules = profile_rules(profile_id)
            profiles.append(
                {
                    "profile": profile_id,
                    "schema": rules["schema"],
                    "active_phases": list(rules["active_phases"]),
                    "requires_design_specs": rules["requires_design_specs"],
                    "gate_stages": list(rules["gate_stages"]),
                    "gate_min_tier": rules["gate_min_tier"],
                    "reflection_stages": list(rules["reflection_stages"]),
                }
            )
        return {
            "status": "ok",
            "exit_code": 0,
            "project_root": str(root),
            "profiles": profiles,
            "reflection_contract": "reflection.v1",
            "reflection_files": {
                "design": "openspec/changes/<id>/requirement-reflection.json",
                "review": "openspec/changes/<id>/review-reflection.json",
            },
        }
    try:
        rid = validate_change_id(change_id)
    except LifecycleError as exc:
        return _bad_command("lifecycle.change-id-invalid", str(exc))
    change_path = root / "openspec" / "changes" / rid
    if not change_path.is_dir():
        # Try workspace primary context when requirement lives in another member repo.
        error, context, entries = _resolve_requirement(root, rid, workspace_id)
        if error is None and context and context.get("mode") == "multi" and entries:
            primary = next((entry for entry in entries if entry.get("is_primary")), entries[0])
            change_path = Path(primary["project_path"]) / "openspec" / "changes" / primary["change_id"]
        if not change_path.is_dir():
            return _bad_command("spec.missing", f"change not found: {rid}")
    resolved = resolve_workflow(change_path)
    workflow = workflow_view(resolved)
    rules = resolved.get("rules") if isinstance(resolved.get("rules"), dict) else {}
    reflections = {
        stage: _reflection_summary(
            change_path.parents[2],
            change_path.name,
            stage,
            required=bool(resolved.get("valid") and stage in (rules.get("reflection_stages") or ())),
        )
        for stage in ("design", "review")
    }
    ok = bool(resolved.get("valid"))
    return {
        "status": "ok" if ok else "blocked",
        "exit_code": 0 if ok else 2,
        "project_root": str(root),
        "change_id": change_path.name,
        "profile": workflow.get("profile"),
        "workflow": workflow,
        "reflection_contract": "reflection.v1",
        "reflections": reflections,
        "reflection_paths": {
            stage: f"openspec/changes/{change_path.name}/{name}"
            for stage, name in (("design", "requirement-reflection.json"), ("review", "review-reflection.json"))
        },
        "diagnostics": list(resolved.get("diagnostics") or []),
        "next_action": next_action_for_profile(str(workflow.get("profile") or "legacy"), None)
        if not ok
        else "Query hek_requirement_check_phase for phase-specific exit criteria",
    }


__all__ = [
    "LifecycleError",
    "PHASES",
    "apply_workflow_upgrade",
    "archive_change",
    "archive_requirement",
    "change_dir",
    "check_phase_for_change",
    "check_requirement_phase",
    "create_change",
    "create_requirement",
    "describe_change",
    "overview",
    "plan_workflow_upgrade",
    "requirement_overview",
    "run_gates",
    "run_pending_gates",
    "run_requirement_gates",
    "validate_change",
    "validate_change_id",
    "validate_requirement",
    "workflow_profile_info",
]
