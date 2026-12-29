"""Production change-record control (migrated v1 production readiness).

Opt-in per project via ``.hek/project/profile.yaml``:

    production:
      required: true

When required (or when a change already has ``production-record.json``),
ARCHIVE requires a valid CLOSED production record with technical/operational
readiness, ordered canary rollout evidence, rollback plan and audit log.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...kernel.paths import PathSafetyError, normalize_posix
from ...kernel.versioning import utc_now
from ...kernel.yaml import YamlError, parse_yaml

PROFILE_REL = ".hek/project/profile.yaml"
RECORD_NAME = "production-record.json"
RECORD_STATES = {
    "INTAKE", "CLASSIFIED", "CONTEXT_READY", "CONTRACT_READY", "PLAN_APPROVED",
    "IMPLEMENTING", "VERIFYING", "REVIEW_REQUIRED", "REMEDIATING", "RELEASE_READY",
    "DEPLOYED", "OBSERVING", "ROLLED_BACK", "CLOSED",
}
READY_STATES = {"RELEASE_READY", "DEPLOYED", "OBSERVING", "CLOSED"}
HIGH_RISK = {"high", "critical"}
TRANSITIONS = {
    "INTAKE": {"CLASSIFIED"},
    "CLASSIFIED": {"CONTEXT_READY"},
    "CONTEXT_READY": {"CONTRACT_READY"},
    "CONTRACT_READY": {"PLAN_APPROVED"},
    "PLAN_APPROVED": {"IMPLEMENTING"},
    "IMPLEMENTING": {"VERIFYING"},
    "VERIFYING": {"REVIEW_REQUIRED", "REMEDIATING"},
    "REMEDIATING": {"VERIFYING"},
    "REVIEW_REQUIRED": {"RELEASE_READY", "REMEDIATING"},
    "RELEASE_READY": {"DEPLOYED", "ROLLED_BACK"},
    "DEPLOYED": {"DEPLOYED", "OBSERVING", "ROLLED_BACK"},
    "OBSERVING": {"CLOSED", "ROLLED_BACK"},
    "ROLLED_BACK": {"REMEDIATING", "CLOSED"},
}
EVIDENCE_REQUIRED_STATES = {"RELEASE_READY", "DEPLOYED", "OBSERVING", "ROLLED_BACK", "CLOSED"}
REQUIRED_TOP = {
    "schema_version", "change_id", "title", "environment", "profile", "risk",
    "owner", "service", "state", "technical_done", "operational_done",
    "evidence", "observability", "rollout", "rollback", "approvals", "audit_log",
}


def _diag(message: str, *, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": "production.invalid",
        "level": "blocked",
        "area": "lifecycle",
        "message": message,
        "remedy": "Complete the production change record and close it with rollout evidence before archive",
    }
    if file:
        item["file"] = file
    return item


def _meaningful(value: Any) -> bool:
    if isinstance(value, str):
        return bool(value.strip()) and "{{" not in value and "}}" not in value
    if isinstance(value, list):
        return bool(value) and all(_meaningful(item) for item in value)
    if isinstance(value, dict):
        return bool(value) and all(_meaningful(item) for item in value.values())
    return value is not None


def _meaningful_text(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and "{{" not in value and "}}" not in value


def _meaningful_text_list(value: Any) -> bool:
    return isinstance(value, list) and bool(value) and all(_meaningful_text(item) for item in value)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _get(data: Any, *keys: str) -> Any:
    current = data
    for key in keys:
        if not isinstance(current, dict):
            return None
        current = current.get(key)
    return current


def _rollout_cycles(events: Any) -> list[list[Any]]:
    cycles: list[list[Any]] = [[]]
    if not isinstance(events, list):
        return cycles
    for item in events:
        if not isinstance(item, dict):
            continue
        if item.get("to") == "ROLLED_BACK":
            cycles.append([])
        elif item.get("to") == "DEPLOYED":
            cycles[-1].append(item.get("rollout_stage"))
    return cycles


def load_production_policy(root: Path | str) -> dict[str, Any]:
    """Read optional production opt-in from .hek/project/profile.yaml."""
    root = Path(root)
    profile = root / PROFILE_REL
    required = False
    diagnostics: list[dict[str, Any]] = []
    if profile.is_file():
        try:
            data = parse_yaml(profile.read_text(encoding="utf-8"))
        except (OSError, YamlError) as exc:
            return {"ok": False, "required": False, "diagnostics": [_diag(f"cannot read {PROFILE_REL}: {exc}", file=PROFILE_REL)]}
        block = data.get("production") if isinstance(data, dict) else None
        if block is not None:
            if not isinstance(block, dict):
                diagnostics.append(_diag("profile production must be a mapping", file=PROFILE_REL))
            else:
                raw = block.get("required", False)
                if not isinstance(raw, bool):
                    diagnostics.append(_diag("profile production.required must be a boolean", file=PROFILE_REL))
                else:
                    required = raw
    return {"ok": not diagnostics, "required": required, "diagnostics": diagnostics}


def _validate_record(change_id: str, record: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    missing = sorted(REQUIRED_TOP - set(record))
    errors.extend(f"missing top-level field: {key}" for key in missing)
    if record.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if record.get("change_id") != change_id:
        errors.append("change_id must match the OpenSpec change id")
    if record.get("environment") != "production":
        errors.append("environment must be production")
    if record.get("profile") not in ("standard", "strict"):
        errors.append("production changes require standard or strict workflow profile")
    if record.get("risk") not in ("low", "medium", "high", "critical"):
        errors.append("risk must be low, medium, high or critical")
    if record.get("state") not in RECORD_STATES:
        errors.append("state is invalid")
    for field in ("technical_done", "operational_done"):
        if not isinstance(record.get(field), bool):
            errors.append(f"{field} must be a boolean")
    text_fields = [
        ("change_id", record.get("change_id")),
        ("title", record.get("title")),
        ("owner", record.get("owner")),
        ("service", record.get("service")),
        ("evidence.spec", _get(record, "evidence", "spec")),
        ("evidence.review", _get(record, "evidence", "review")),
        ("observability.dashboard", _get(record, "observability", "dashboard")),
        ("observability.baseline", _get(record, "observability", "baseline")),
        ("observability.correlation", _get(record, "observability", "correlation")),
        ("rollout.strategy", _get(record, "rollout", "strategy")),
        ("rollout.operator", _get(record, "rollout", "operator")),
        ("rollback.strategy", _get(record, "rollback", "strategy")),
        ("rollback.runbook", _get(record, "rollback", "runbook")),
        ("rollback.owner", _get(record, "rollback", "owner")),
        ("rollback.tested_at", _get(record, "rollback", "tested_at")),
        ("rollback.data_plan", _get(record, "rollback", "data_plan")),
        ("approvals.reviewer", _get(record, "approvals", "reviewer")),
        ("approvals.approved_at", _get(record, "approvals", "approved_at")),
        ("audit_log", record.get("audit_log")),
    ]
    for name, value in text_fields:
        if not _meaningful_text(value):
            errors.append(f"missing or placeholder: {name}")
    list_fields = [
        ("evidence.tests", _get(record, "evidence", "tests")),
        ("evidence.gates", _get(record, "evidence", "gates")),
        ("observability.alerts", _get(record, "observability", "alerts")),
        ("rollout.stop_conditions", _get(record, "rollout", "stop_conditions")),
    ]
    for name, value in list_fields:
        if not _meaningful_text_list(value):
            errors.append(f"missing or placeholder: {name}")
    stages = _get(record, "rollout", "stages")
    if (
        not isinstance(stages, list)
        or not stages
        or not all(isinstance(item, str) and item.strip() for item in stages)
    ):
        errors.append("rollout.stages must be a non-empty array of stage names")
    elif len(set(stages)) != len(stages):
        errors.append("rollout.stages must not contain duplicate stages")
    window = _get(record, "observability", "observation_window_minutes")
    if not _is_int(window) or window <= 0:
        errors.append("observability.observation_window_minutes must be a positive integer")
    target_minutes = _get(record, "rollback", "target_minutes")
    if not _is_int(target_minutes) or target_minutes <= 0:
        errors.append("rollback.target_minutes must be a positive integer")
    audit_log = record.get("audit_log")
    if isinstance(audit_log, str) and audit_log.strip():
        try:
            normalize_posix(audit_log)
        except PathSafetyError:
            errors.append("audit_log must be a project-relative path without '..'")
    if record.get("risk") in HIGH_RISK:
        for field in ("threat_model", "audit"):
            if not _meaningful_text(_get(record, "evidence", field)):
                errors.append(f"high-risk change requires evidence.{field}")
    state = record.get("state")
    if state in READY_STATES:
        if record.get("technical_done") is not True:
            errors.append("technical_done must be true before release readiness")
        if record.get("operational_done") is not True:
            errors.append("operational_done must be true before release readiness")
    events = record.get("events", [])
    if not isinstance(events, list):
        errors.append("events must be an array")
        events = []
    if state in ("DEPLOYED", "OBSERVING", "CLOSED"):
        if not isinstance(stages, list):
            stages = []
        cycle = _rollout_cycles(events)[-1]
        if state == "CLOSED":
            if cycle != stages:
                errors.append("CLOSED requires every rollout stage to be deployed in order in the current cycle")
            def _has_closure_evidence(item: Any) -> bool:
                if not isinstance(item, dict) or item.get("to") != "CLOSED":
                    return False
                evidence = item.get("evidence")
                if isinstance(evidence, str):
                    return _meaningful_text(evidence)
                if isinstance(evidence, list):
                    return _meaningful_text_list(evidence)
                return False

            if not any(_has_closure_evidence(item) for item in events):
                errors.append("CLOSED requires a CLOSED transition event with evidence")
        elif cycle and cycle[0] is not None and stages and cycle[0] != stages[0]:
            errors.append("DEPLOYED rollout stages must follow rollout.stages order")
    return errors


def validate_production_record(root: Path | str, change_id: str) -> dict[str, Any]:
    root = Path(root)
    relative = f"openspec/changes/{change_id}/{RECORD_NAME}"
    path = root / relative
    if not path.is_file():
        return {
            "status": "missing",
            "ok": False,
            "path": relative,
            "diagnostics": [_diag(f"production record is missing: {relative}", file=relative)],
        }
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "invalid",
            "ok": False,
            "path": relative,
            "diagnostics": [_diag(f"invalid production record: {exc}", file=relative)],
        }
    if not isinstance(record, dict):
        return {
            "status": "invalid",
            "ok": False,
            "path": relative,
            "diagnostics": [_diag("production record must be an object", file=relative)],
        }
    errors = _validate_record(change_id, record)
    if record.get("state") != "CLOSED":
        errors.append("production record must be CLOSED before archive")
    if errors:
        return {
            "status": "invalid",
            "ok": False,
            "path": relative,
            "diagnostics": [_diag(message, file=relative) for message in errors],
        }
    return {"status": "passed", "ok": True, "path": relative, "diagnostics": []}


def transition_production_record(
    root: Path | str,
    change_id: str,
    next_state: str,
    *,
    actor: str,
    rollout_stage: str | None = None,
    evidence: str | list[str] | None = None,
) -> dict[str, Any]:
    root = Path(root)
    relative = f"openspec/changes/{change_id}/{RECORD_NAME}"
    path = root / relative
    if not path.is_file():
        return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.missing", "errors": [f"production record missing: {relative}"], "diagnostics": [_diag(f"production record missing: {relative}", file=relative)]}
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": [str(exc)], "diagnostics": [_diag(f"invalid production record: {exc}", file=relative)]}
    if not isinstance(record, dict):
        return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": ["record must be an object"], "diagnostics": [_diag("record must be an object", file=relative)]}
    current = str(record.get("state") or "")
    target = str(next_state or "").strip().upper()
    if target not in TRANSITIONS.get(current, set()):
        return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": [f"invalid transition: {current} -> {target}"], "diagnostics": [_diag(f"invalid transition: {current} -> {target}", file=relative)]}
    if not str(actor or "").strip():
        return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": ["actor is required"], "diagnostics": [_diag("actor is required", file=relative)]}
    evidence_list: list[str] = []
    if isinstance(evidence, str) and evidence.strip():
        evidence_list = [evidence.strip()]
    elif isinstance(evidence, list):
        evidence_list = [str(item).strip() for item in evidence if str(item).strip()]
    chain = {"RELEASE_READY", "DEPLOYED", "OBSERVING", "ROLLED_BACK", "CLOSED"}
    if target in chain and not evidence_list:
        return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": [f"{target} requires evidence"], "diagnostics": [_diag(f"{target} requires evidence", file=relative)]}
    stages = _get(record, "rollout", "stages") if isinstance(record.get("rollout"), dict) else []
    cycle = _rollout_cycles(record.get("events"))[-1]
    if target == "DEPLOYED":
        if not isinstance(stages, list) or not rollout_stage or rollout_stage not in stages:
            return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": ["DEPLOYED requires rollout_stage from rollout.stages"], "diagnostics": [_diag("DEPLOYED requires rollout_stage from rollout.stages", file=relative)]}
        expected = stages[len(cycle)] if len(cycle) < len(stages) else None
        if rollout_stage != expected:
            return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": [f"next rollout stage must be {expected}"], "diagnostics": [_diag(f"next rollout stage must be {expected}", file=relative)]}
    if target == "OBSERVING" and cycle != stages:
        return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": ["all rollout stages must complete before OBSERVING"], "diagnostics": [_diag("all rollout stages must complete before OBSERVING", file=relative)]}
    if target in ("RELEASE_READY", "DEPLOYED") and not (
        record.get("technical_done") is True and record.get("operational_done") is True
    ):
        return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": ["technical_done and operational_done must be true"], "diagnostics": [_diag("technical_done and operational_done must be true", file=relative)]}
    event = {
        "from": current,
        "to": target,
        "actor": str(actor),
        "at": utc_now(),
        "evidence": evidence_list,
        "rollout_stage": rollout_stage if target == "DEPLOYED" else None,
    }
    candidate = dict(record)
    candidate["state"] = target
    events = list(record.get("events") or []) if isinstance(record.get("events"), list) else []
    events.append(event)
    candidate["events"] = events
    errors = _validate_record(change_id, candidate)
    if errors:
        return {"status": "blocked", "exit_code": 2, "ok": False, "error_code": "production.invalid", "errors": errors, "diagnostics": [_diag(message, file=relative) for message in errors]}
    path.write_text(json.dumps(candidate, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "ok", "exit_code": 0, "ok": True, "record": candidate, "path": relative}


__all__ = [
    "PROFILE_REL",
    "RECORD_NAME",
    "RECORD_STATES",
    "TRANSITIONS",
    "load_production_policy",
    "transition_production_record",
    "validate_production_record",
]
