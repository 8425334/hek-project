"""Phase and gate evidence checks (REVIEW/SYNC only accept gate-report v1)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...contracts import validate
from ..gates.config import resolve_effective
from ..gates.runner import TIER_RANK, VALID_STAGES, VALID_TIERS
from ..governance import change_skip_specs
from ..workflow.profiles import resolve_workflow, workflow_view
from ..workflow.reflection import validate_reflection

PHASES = ("EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE")


def _diag(code: str, message: str, *, level: str = "blocked", remedy: str | None = None, area: str = "gates") -> dict[str, Any]:
    item: dict[str, Any] = {"code": code, "level": level, "area": area, "message": message}
    if remedy:
        item["remedy"] = remedy
    return item


def _find_gate_report(root: Path, change_id: str, stage: str, explicit: Path | None) -> tuple[Path | None, dict[str, Any] | None, list[dict[str, Any]]]:
    root = Path(root)
    evidence_dir = root / "openspec" / "changes" / change_id / "evidence"
    candidates: list[Path] = []
    if explicit is not None:
        candidates.append(explicit)
    candidates.append(evidence_dir / f"gates-{stage}.json")
    legacy_names = ("fitness-report.json", f"fitness-{stage}.json", "fitness-report.json")
    for path in candidates:
        if path.is_file():
            return path, None, []
    for name in legacy_names:
        legacy = evidence_dir / name
        if legacy.is_file():
            return None, None, [
                _diag(
                    "gates.legacy-report-rejected",
                    f"legacy fitness report is not accepted: {legacy.relative_to(root).as_posix()}",
                    remedy="Call MCP tool hek_gates_run to produce gate-report v1",
                )
            ]
    # Any other *.json report in evidence that is not gate-report v1 is rejected.
    if evidence_dir.is_dir():
        for path in sorted(evidence_dir.glob("*.json")):
            if path.name.startswith("gates-"):
                continue
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                continue
            if isinstance(payload, dict) and payload.get("kind") != "gate-report":
                return None, None, [
                    _diag(
                        "gates.legacy-report-rejected",
                        f"non gate-report evidence is not accepted: {path.relative_to(root).as_posix()}",
                    )
                ]
    return None, None, [
        _diag(
            "gates.report-invalid",
            f"gate report missing: openspec/changes/{change_id}/evidence/gates-{stage}.json",
            remedy="Call MCP tool hek_gates_run with change_id and stage",
        )
    ]


def check_gate_evidence(
    root: Path,
    change_id: str,
    stage: str,
    *,
    tier: str | None = None,
    min_tier: str | None = None,
    report_path: Path | None = None,
) -> dict[str, Any]:
    """Validate that a change carries a current, hard-gate-passing gate-report v1."""
    root = Path(root)
    diagnostics: list[dict[str, Any]] = []
    if stage not in VALID_STAGES:
        return {"ok": False, "stage": stage, "diagnostics": [_diag("gates.report-invalid", f"invalid stage: {stage}")], "report": None}
    path, _missing, find_diags = _find_gate_report(root, change_id, stage, report_path)
    if find_diags or path is None:
        return {"ok": False, "stage": stage, "diagnostics": find_diags, "report": None}
    try:
        raw = path.read_text(encoding="utf-8")
        report = json.loads(raw)
    except (OSError, json.JSONDecodeError) as exc:
        return {"ok": False, "stage": stage, "diagnostics": [_diag("gates.report-invalid", f"cannot parse gate report: {exc}")], "report": None}
    if not isinstance(report, dict):
        return {"ok": False, "stage": stage, "diagnostics": [_diag("gates.report-invalid", "gate report must be a JSON object")], "report": None}
    if report.get("kind") != "gate-report":
        return {
            "ok": False,
            "stage": stage,
            "diagnostics": [_diag("gates.legacy-report-rejected", "only gate-report v1 evidence is accepted")],
            "report": None,
        }
    schema_errors = validate("gate-report.v1", report)
    if schema_errors:
        return {
            "ok": False,
            "stage": stage,
            "diagnostics": [_diag("gates.report-invalid", "gate-report.v1 validation failed: " + "; ".join(schema_errors))],
            "report": report,
        }
    if report.get("stage") != stage:
        diagnostics.append(_diag("gates.report-invalid", f"report stage {report.get('stage')} does not match {stage}"))
    if tier is not None:
        if tier not in VALID_TIERS:
            diagnostics.append(_diag("gates.report-invalid", f"invalid tier: {tier}"))
        elif report.get("tier") != tier:
            diagnostics.append(_diag("gates.report-invalid", f"report tier {report.get('tier')} does not match {tier}"))
    if min_tier is not None:
        if min_tier not in VALID_TIERS:
            diagnostics.append(_diag("gates.report-invalid", f"invalid minimum tier: {min_tier}"))
        elif TIER_RANK.get(str(report.get("tier")), 2) < TIER_RANK[min_tier]:
            diagnostics.append(
                _diag(
                    "gates.tier-below-profile",
                    f"gate report tier {report.get('tier')!r} is below the profile minimum {min_tier!r}",
                    remedy=f"Rerun gates at tier {min_tier} or higher",
                )
            )
    effective_resolved = resolve_effective(root)
    if effective_resolved["blocked"]:
        diagnostics.extend(item.to_dict() for item in effective_resolved["diagnostics"] if item.level == "blocked")
        return {"ok": False, "stage": stage, "diagnostics": diagnostics, "report": report}
    effective = effective_resolved["effective"]
    if report.get("effective_config_digest") != effective["effective_config_digest"]:
        diagnostics.append(
            _diag(
                "gates.report-stale",
                "gate report effective_config_digest does not match the current gates configuration/catalog",
                remedy="Rerun MCP tool hek_gates_run to regenerate the report",
            )
        )
    stored_inputs = report.get("inputs_digest")
    if isinstance(stored_inputs, str) and stored_inputs:
        from ..gates.inputs import change_inputs_digest

        try:
            current_inputs = change_inputs_digest(root, change_id)
        except Exception:  # noqa: BLE001 - keep evidence check deterministic
            current_inputs = ""
        if current_inputs and stored_inputs != current_inputs:
            diagnostics.append(
                _diag(
                    "gates.report-stale",
                    "gate report inputs_digest does not match the current change artifacts/source changes",
                    remedy="Rerun MCP tool hek_gates_run to regenerate the report",
                )
            )
    report_tier = report.get("tier", "normal")
    max_rank = TIER_RANK.get(report_tier, 2)
    results = {item.get("id"): item for item in report.get("gates", []) if isinstance(item, dict)}
    for gate in effective["gates"]:
        if not gate.get("enabled") or not gate.get("hard_gate"):
            continue
        if stage not in gate.get("stages", []):
            continue
        if TIER_RANK.get(gate.get("tier", "normal"), 2) > max_rank:
            continue
        entry = results.get(gate["id"])
        if entry is None:
            diagnostics.append(_diag("gates.report-invalid", f"enabled hard gate missing from report: {gate['id']}", remedy="Rerun gates"))
            continue
        if entry.get("status") != "passed":
            skipped_with_tool = entry.get("status") == "skipped" and any(
                isinstance(item, dict) and item.get("code") in ("gates.tool-missing", "gates.skipped")
                for item in entry.get("diagnostics", [])
            )
            if not skipped_with_tool:
                diagnostics.append(
                    _diag(
                        "gates.hard-gate-failed",
                        f"enabled hard gate {gate['id']} has status {entry.get('status')}",
                        remedy="Fix the gate failure and rerun gates",
                    )
                )
        if entry.get("hard_gate") is not True:
            diagnostics.append(_diag("gates.report-invalid", f"report mislabels hard gate {gate['id']} as soft"))
    # Recompute summary from report rows; reject inconsistent/misreported summaries.
    computed_hard = computed_soft = computed_skipped = 0
    for item in report.get("gates", []):
        status = item.get("status")
        if status == "skipped":
            computed_skipped += 1
        elif status != "passed":
            if item.get("hard_gate"):
                computed_hard += 1
            else:
                computed_soft += 1
    summary = report.get("summary") or {}
    if summary.get("hard_failures") != computed_hard or summary.get("soft_failures") != computed_soft or summary.get("skipped") != computed_skipped:
        diagnostics.append(_diag("gates.report-invalid", "report summary counts do not match gate results"))
    expected_status = "blocked" if computed_hard else ("passed_with_warnings" if computed_soft else "passed")
    if summary.get("status") != expected_status:
        if computed_soft and summary.get("status") == "passed":
            diagnostics.append(
                _diag(
                    "gates.report-invalid",
                    "soft gate failures were misreported as passed; summary must be passed_with_warnings",
                )
            )
        elif computed_hard and summary.get("status") != "blocked":
            diagnostics.append(_diag("gates.hard-gate-failed", "hard gate failures must report summary status blocked"))
        else:
            diagnostics.append(_diag("gates.report-invalid", f"summary status {summary.get('status')} does not match computed {expected_status}"))
    if summary.get("status") in ("blocked", "failed"):
        if not any(item["code"] == "gates.hard-gate-failed" for item in diagnostics):
            diagnostics.append(_diag("gates.hard-gate-failed", f"gate report summary status is {summary.get('status')}"))
    ok = not diagnostics
    return {"ok": ok, "stage": stage, "report": report, "report_path": path.relative_to(root).as_posix() if path.is_relative_to(root) else str(path), "diagnostics": diagnostics}


def _workspace_block(change_dir: Path) -> dict[str, Any] | None:
    governance = change_dir / "governance.json"
    if not governance.is_file():
        return None
    try:
        payload = json.loads(governance.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    if isinstance(payload, dict) and isinstance(payload.get("workspace"), dict):
        return payload["workspace"]
    return None


def check_phase(
    root: Path,
    change_id: str,
    phase: str,
    *,
    tier: str | None = None,
    gate_report_path: Path | None = None,
) -> dict[str, Any]:
    """Deterministic phase check used by lifecycle gates and the CLI."""
    root = Path(root)
    phase = phase.upper()
    diagnostics: list[dict[str, Any]] = []
    if phase not in PHASES:
        return {"ok": False, "phase": phase, "change_id": change_id, "exit_code": 2, "diagnostics": [_diag("configuration.invalid", f"unknown phase: {phase}", area="lifecycle")]}
    change_dir = root / "openspec" / "changes" / change_id
    if not change_dir.is_dir():
        return {
            "ok": False,
            "phase": phase,
            "change_id": change_id,
            "exit_code": 2,
            "diagnostics": [_diag("spec.missing", f"change not found: openspec/changes/{change_id}", area="lifecycle")],
        }
    resolved = resolve_workflow(change_dir)
    workflow = workflow_view(resolved)
    if not resolved["valid"]:
        return {
            "ok": False,
            "phase": phase,
            "change_id": change_id,
            "exit_code": 2,
            "profile": resolved.get("profile"),
            "workflow": workflow,
            "diagnostics": list(resolved.get("diagnostics") or []),
        }
    rules = resolved["rules"]
    profile = str(resolved["profile"])
    active_phases = list(rules["active_phases"])
    if phase not in active_phases:
        info = _diag(
            "workflow.phase-inactive",
            f"phase {phase} is not active for the {profile} workflow profile",
            level="info",
            area="workflow",
        )
        return {
            "ok": True,
            "phase": phase,
            "change_id": change_id,
            "exit_code": 0,
            "profile": profile,
            "workflow": workflow,
            "diagnostics": [info],
        }
    workspace = _workspace_block(change_dir)
    skip_specs = change_skip_specs(change_dir)
    for required in ("proposal.md", "tasks.md"):
        if not (change_dir / required).is_file():
            diagnostics.append(_diag("spec.missing", f"{required} is missing", area="lifecycle", remedy=f"Create openspec/changes/{change_id}/{required}"))
    if phase in ("DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE") and rules["requires_design_specs"]:
        if not (change_dir / "design.md").is_file() and not skip_specs:
            diagnostics.append(_diag("spec.missing", "design.md is missing", area="lifecycle", remedy="Create design.md or use a coordinator change"))
        specs_dir = change_dir / "specs"
        spec_files = list(specs_dir.rglob("*.md")) if specs_dir.is_dir() else []
        if not spec_files and not skip_specs:
            diagnostics.append(_diag("spec.missing", "at least one local spec is required under specs/**/*.md", area="lifecycle"))
    if phase in ("REVIEW", "SYNC"):
        stage = "review" if phase == "REVIEW" else "sync"
        if stage in rules["gate_stages"]:
            # A review report may satisfy review-phase checks; sync requires sync evidence.
            evidence = check_gate_evidence(
                root,
                change_id,
                stage,
                tier=tier,
                min_tier=rules.get("gate_min_tier"),
                report_path=gate_report_path,
            )
            if not evidence["ok"]:
                diagnostics.extend(evidence["diagnostics"])
    reflection_stages = set(rules["reflection_stages"])
    reflection_checks: list[str] = []
    if phase == "DESIGN" and "design" in reflection_stages:
        reflection_checks.append("design")
    if phase == "REVIEW" and "review" in reflection_stages:
        reflection_checks.append("review")
    if phase == "ARCHIVE" and not rules.get("legacy"):
        reflection_checks.extend(stage for stage in rules["reflection_stages"] if stage not in reflection_checks)
    for stage in reflection_checks:
        checked = validate_reflection(root, change_id, stage)
        if not checked["ok"]:
            diagnostics.extend(checked["diagnostics"])
    if phase == "REVIEW":
        from ..workflow.self_refine import validate_self_refine

        refined = validate_self_refine(root, change_id)
        if not refined["ok"]:
            diagnostics.extend(refined["diagnostics"])
    if phase in ("REVIEW", "SYNC", "ARCHIVE"):
        from .execution import validate_execution_evidence

        execution_path = change_dir / "execution-evidence.json"
        execution_required = profile in ("standard", "strict")
        if execution_required or execution_path.is_file():
            execution = validate_execution_evidence(root, change_id)
            if not execution["ok"]:
                diagnostics.extend(execution["diagnostics"])
    if phase == "SYNC":
        from .sync_evidence import validate_sync_evidence

        sync_evidence = validate_sync_evidence(root, change_id)
        if not sync_evidence["ok"]:
            diagnostics.extend(sync_evidence["diagnostics"])
    if phase == "ARCHIVE":
        if not rules.get("legacy"):
            for stage in rules["gate_stages"]:
                evidence = check_gate_evidence(
                    root,
                    change_id,
                    stage,
                    tier=tier,
                    min_tier=rules.get("gate_min_tier"),
                    report_path=gate_report_path if stage == "review" else None,
                )
                if not evidence["ok"]:
                    diagnostics.extend(evidence["diagnostics"])
        from ..lessons import validate_lesson_closure

        closure = validate_lesson_closure(root, change_id)
        if not closure["ok"]:
            diagnostics.extend(closure.get("diagnostics") or [])
        from .production import RECORD_NAME, load_production_policy, validate_production_record

        production_policy = load_production_policy(root)
        if not production_policy["ok"]:
            diagnostics.extend(production_policy["diagnostics"])
        production_required = bool(production_policy.get("required"))
        if production_required or (change_dir / RECORD_NAME).is_file():
            production = validate_production_record(root, change_id)
            if not production["ok"]:
                diagnostics.extend(production["diagnostics"])
        from ..federation.coordinator import check_coordinator_archive

        member_paths: dict[str, Path] | None = None
        if workspace and workspace.get("workspace_id"):
            from .workspace import discover_workspace_projects

            member_paths = discover_workspace_projects(root, str(workspace["workspace_id"]))
        coordinator_result = check_coordinator_archive(
            root, change_id, member_paths=member_paths or None
        )
        diagnostics.extend(coordinator_result["diagnostics"])
    ok = not any(item.get("level") == "blocked" for item in diagnostics)
    return {
        "ok": ok,
        "phase": phase,
        "change_id": change_id,
        "exit_code": 0 if ok else 2,
        "profile": profile,
        "workflow": workflow,
        "diagnostics": diagnostics,
    }
