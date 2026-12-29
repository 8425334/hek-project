"""Gate execution engine: dependency ordering, execution, aggregation and reports."""

from __future__ import annotations

import json
import os
import shlex
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ...adapters.storage.jsonio import write_json
from ...contracts import ensure_valid
from ...kernel.process import run_command, which
from ...kernel.redact import redact_text
from ...kernel.versioning import utc_now
from .builtins import run_builtin
from .config import resolve_effective

TIER_RANK = {"fast": 1, "normal": 2, "deep": 3}
VALID_STAGES = ("review", "sync")
VALID_TIERS = ("fast", "normal", "deep")


class GatesRunError(ValueError):
    def __init__(self, code: str, message: str, diagnostics: list[dict[str, Any]] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.diagnostics = diagnostics or []


class GatesRunCancelled(RuntimeError):
    def __init__(self, partial: dict[str, Any]) -> None:
        super().__init__("gate run cancelled")
        self.partial = partial


def topological_order(gates: list[dict[str, Any]]) -> tuple[list[dict[str, Any]], list[str]]:
    """Order gates by depends_on; return (ordered, cycle_members)."""
    by_id = {gate["id"]: gate for gate in gates}
    order: list[dict[str, Any]] = []
    state: dict[str, int] = {}
    cycle: list[str] = []

    def visit(gate_id: str, trail: list[str]) -> None:
        current = state.get(gate_id, 0)
        if current == 2:
            return
        if current == 1:
            cycle.extend(trail[trail.index(gate_id) :] if gate_id in trail else [gate_id])
            return
        state[gate_id] = 1
        gate = by_id.get(gate_id)
        if gate is None:
            state[gate_id] = 2
            return
        for dependency in gate.get("depends_on", []):
            if dependency in by_id:
                visit(dependency, trail + [gate_id])
            else:
                # Dependency not part of the selected set: record as skipped-order issue.
                state.setdefault(dependency, 2)
        state[gate_id] = 2
        order.append(gate)

    for gate_id in list(by_id):
        visit(gate_id, [])
    return order, cycle


def select_gates(
    effective: dict[str, Any],
    *,
    stage: str,
    tier: str,
) -> list[dict[str, Any]]:
    if stage not in VALID_STAGES:
        raise GatesRunError("gates.config-invalid", f"invalid stage: {stage}")
    if tier not in VALID_TIERS:
        raise GatesRunError("gates.config-invalid", f"invalid tier: {tier}")
    max_rank = TIER_RANK[tier]
    selected = []
    for gate in effective["gates"]:
        if not gate.get("enabled"):
            continue
        if stage not in gate.get("stages", []):
            continue
        if TIER_RANK.get(gate.get("tier", "normal"), 2) > max_rank:
            continue
        selected.append(gate)
    return selected


def _execute_gate(gate: dict[str, Any], root: Path, stage: str, cancel_check: Callable[[], bool] | None = None) -> dict[str, Any]:
    started = time.monotonic()
    runtime = gate.get("runtime") or {}
    entry = runtime.get("entry") or gate["id"]
    params = dict(gate.get("params") or {})
    missing = [tool for tool in gate.get("tool_requirements", []) if which(tool) is None]
    if missing:
        duration = int((time.monotonic() - started) * 1000)
        diagnostic = {
            "code": "gates.tool-missing",
            "level": "warning",
            "area": "gates",
            "message": f"{gate['id']} skipped: missing tool(s) {', '.join(missing)}",
            "remedy": f"Install {', '.join(missing)} or disable the gate through gates.yaml if it is a hard gate",
        }
        return {
            "id": gate["id"],
            "status": "skipped",
            "hard_gate": bool(gate.get("hard_gate")),
            "tier": gate.get("tier", "normal"),
            "duration_ms": duration,
            "exit_code": 127,
            "diagnostics": [diagnostic],
            "message": f"missing tools: {', '.join(missing)}",
        }
    ctx = {"root": root, "gate": gate, "params": params, "stage": stage}
    runtime_type = runtime.get("type", "builtin")
    try:
        if runtime_type == "command":
            command = params.get("command") or runtime.get("command")
            if not command:
                outcome = {"status": "skipped", "message": "no command configured", "exit_code": 0, "diagnostics": [{"code": "gates.skipped", "level": "info", "area": "gates", "message": "no command configured"}]}
            else:
                argv = _split_command(command) if isinstance(command, str) else list(command)
                if which(argv[0]) is None:
                    outcome = {
                        "status": "skipped",
                        "message": f"missing tool: {argv[0]}",
                        "exit_code": 127,
                        "diagnostics": [{"code": "gates.tool-missing", "level": "warning", "area": "gates", "message": f"missing tool: {argv[0]}", "remedy": f"Install {argv[0]}"}],
                    }
                else:
                    result = run_command(argv, cwd=root, timeout=int(runtime.get("timeout", 300)), max_output=16384, redact=True, cancel_check=cancel_check)
                    output = redact_text(f"{result.stdout}\n{result.stderr}").strip()
                    if result.cancelled or result.returncode == 130:
                        outcome = {"status": "cancelled", "message": "cancelled", "exit_code": 130, "diagnostics": []}
                    elif result.timed_out or result.returncode == 124:
                        outcome = {"status": "timeout", "message": "timed out", "exit_code": 124, "diagnostics": [{"code": "operation.timeout", "level": "blocked", "area": "gates", "message": f"{gate['id']} timed out"}]}
                    elif result.returncode == 0:
                        failure_pattern = runtime.get("failure_pattern") or params.get("pattern")
                        if failure_pattern and _matches(failure_pattern, output):
                            outcome = {"status": "failed", "message": "failure pattern matched", "exit_code": 1, "diagnostics": [{"code": "gates.hard-gate-failed", "level": "blocked", "area": "gates", "message": f"{gate['id']}: failure pattern matched", "remedy": "Inspect the gate output"}]}
                        else:
                            outcome = {"status": "passed", "message": output[:500], "exit_code": 0, "diagnostics": []}
                    elif runtime.get("success_pattern") and _matches(runtime["success_pattern"], output):
                        outcome = {"status": "passed", "message": output[:500], "exit_code": 0, "diagnostics": []}
                    else:
                        outcome = {"status": "failed", "message": output[-800:], "exit_code": result.returncode, "diagnostics": [{"code": "gates.hard-gate-failed", "level": "blocked", "area": "gates", "message": f"{gate['id']} exited with {result.returncode}", "remedy": "Fix the reported failures and rerun gates"}]}
        else:
            outcome = run_builtin(entry, ctx)
    except Exception as exc:  # noqa: BLE001 - gate boundary
        outcome = {
            "status": "error",
            "message": str(exc),
            "exit_code": 2,
            "diagnostics": [{"code": "operation.error", "level": "blocked", "area": "gates", "message": f"{gate['id']} error: {exc}"}],
        }
    duration = int((time.monotonic() - started) * 1000)
    return {
        "id": gate["id"],
        "status": outcome.get("status", "error"),
        "hard_gate": bool(gate.get("hard_gate")),
        "tier": gate.get("tier", "normal"),
        "duration_ms": duration,
        "exit_code": int(outcome.get("exit_code", 0)),
        "diagnostics": outcome.get("diagnostics", []),
        "message": outcome.get("message", ""),
    }


def _split_command(command: str) -> list[str]:
    """Split a gate command string without breaking Windows paths.

    POSIX ``shlex.split`` treats backslashes as escapes, which corrupts
    absolute Windows executable paths (for example ``C:\\Python\\python.exe``).
    On Windows use non-POSIX tokenization and strip surrounding quotes from
    each argument instead.
    """
    if os.name != "nt":
        return shlex.split(command)
    tokens = shlex.split(command, posix=False)
    cleaned: list[str] = []
    for token in tokens:
        if len(token) >= 2 and token[0] == token[-1] and token[0] in ("'", '"'):
            inner = token[1:-1]
            if token[0] == '"':
                inner = inner.replace('\\"', '"')
            token = inner
        cleaned.append(token)
    return cleaned


def _matches(pattern: str, text: str) -> bool:
    import re

    try:
        return re.search(pattern, text) is not None
    except re.error:
        return pattern in text


def summarize(results: list[dict[str, Any]]) -> dict[str, Any]:
    hard_failures = 0
    soft_failures = 0
    skipped = 0
    for item in results:
        status = item["status"]
        if status == "skipped":
            skipped += 1
        elif status != "passed":
            if item["hard_gate"]:
                hard_failures += 1
            else:
                soft_failures += 1
    if hard_failures > 0:
        summary_status = "blocked"
    elif soft_failures > 0:
        summary_status = "passed_with_warnings"
    else:
        summary_status = "passed"
    return {
        "status": summary_status,
        "hard_failures": hard_failures,
        "soft_failures": soft_failures,
        "skipped": skipped,
    }


def _report_path(root: Path, *, stage: str, change_id: str | None) -> Path:
    if change_id:
        change_dir = root / "openspec" / "changes" / change_id
        if change_dir.is_dir():
            return change_dir / "evidence" / f"gates-{stage}.json"
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    return root / ".hek" / "state" / "gates" / "reports" / f"{stage}-{stamp}.json"


def run_gates(
    root: Path,
    *,
    stage: str = "review",
    tier: str = "normal",
    change_id: str | None = None,
    config: dict[str, Any] | None = None,
    persist: bool = True,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
    cancel_check: Callable[[], bool] | None = None,
    workspace_id: str | None = None,
) -> dict[str, Any]:
    """Resolve effective config, run selected gates and build a gate-report v1."""
    root = Path(root)
    resolved = resolve_effective(
        root, config=config, workspace_id=workspace_id
    )
    if resolved["blocked"]:
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "diagnostics": [item.to_dict() for item in resolved["diagnostics"]],
            "effective": None,
            "report": None,
        }
    effective = resolved["effective"]
    selected = select_gates(effective, stage=stage, tier=tier)
    ordered, cycle = topological_order(selected)
    if cycle:
        diagnostic = {
            "code": "gates.dependency-cycle",
            "level": "blocked",
            "area": "gates",
            "message": "gate dependency cycle: " + " -> ".join(cycle),
            "remedy": "Remove the cyclic depends_on entries",
        }
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "diagnostics": [diagnostic],
            "effective": effective,
            "report": None,
        }
    started_at = utc_now()
    results: list[dict[str, Any]] = []
    total = len(ordered)
    for index, gate in enumerate(ordered, start=1):
        if cancel_check is not None and cancel_check():
            raise GatesRunCancelled({"results": results, "effective": effective, "stage": stage, "tier": tier})
        if on_progress is not None:
            on_progress({"step": index, "total": total, "gate": gate["id"], "target": gate["id"], "status": "running"})
        item = _execute_gate(gate, root, stage, cancel_check)
        if item["status"] == "cancelled" or (cancel_check is not None and cancel_check()):
            raise GatesRunCancelled({"results": results, "effective": effective, "stage": stage, "tier": tier, "cancelled_gate": gate["id"]})
        results.append(item)
        if on_progress is not None:
            on_progress({"step": index, "total": total, "gate": gate["id"], "target": gate["id"], "status": item["status"], "result": item["status"]})
    summary = summarize(results)
    report = {
        "schema_version": 1,
        "kind": "gate-report",
        "stage": stage,
        "tier": tier,
        "change_id": change_id,
        "effective_config_digest": effective["effective_config_digest"],
        "started_at": started_at,
        "completed_at": utc_now(),
        "gates": results,
        "summary": summary,
    }
    if change_id and (root / "openspec" / "changes" / change_id).is_dir():
        from .inputs import change_inputs_digest

        report["inputs_digest"] = change_inputs_digest(root, change_id)
    ensure_valid("gate-report.v1", report)
    report_path: str | None = None
    if persist:
        path = _report_path(root, stage=stage, change_id=change_id)
        write_json(path, report)
        latest = root / ".hek" / "state" / "gates" / f"latest-{stage}.json"
        try:
            write_json(latest, report)
        except OSError:
            pass
        try:
            report_path = path.relative_to(root).as_posix()
        except ValueError:
            report_path = str(path)
    exit_code = 2 if summary["status"] == "blocked" else 0
    return {
        "status": summary["status"],
        "exit_code": exit_code,
        "blocked": summary["status"] == "blocked",
        "diagnostics": [d for item in results for d in item.get("diagnostics", [])],
        "effective": effective,
        "report": report,
        "report_path": report_path,
        "summary": summary,
    }


def explain_gate(gate_id: str) -> dict[str, Any]:
    from .catalog import CatalogError, find_gate

    try:
        gate = find_gate(gate_id)
    except CatalogError as exc:
        raise GatesRunError("gates.unknown-gate", str(exc)) from exc
    return gate
