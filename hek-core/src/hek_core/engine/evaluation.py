"""Reproducible evaluation assets (eval.yaml) and report/bundle export.

An ``eval.yaml`` manifest freezes a baseline commit, blind/held-out task
splits, acceptance commands (argv arrays, no shell) and optional OpenSpec
change ids. Running the evaluation executes the acceptance commands in the
target project, records deterministic per-task evidence and produces a
``hek-eval-report-1`` report that can be exported with checksums and a
``REPRODUCE.md`` file.

``heldout`` tasks must declare ``tuning_used: false`` so held-out data cannot
be contaminated by tuning. A task succeeds only when every acceptance command
exits 0, and (when ``change_id`` is set) the OpenSpec change exists with all
tasks checked.
"""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

from ..kernel.process import run_command
from ..kernel.redact import redact_text, redact_value
from ..kernel.versioning import utc_now
from ..kernel.yaml import YamlError, parse_yaml

REPORT_FORMAT = "hek-eval-report-1"
MANIFEST_VERSION = 1
TASK_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SPLITS = ("blind", "heldout")
DEFAULT_COMMAND_TIMEOUT = 300
MAX_OUTPUT_CHARS = 4000
MAX_TASKS = 100
_UNCHECKED_TASK_RE = re.compile(r"^\s*-\s*\[\s\]", re.MULTILINE)


class EvaluationError(ValueError):
    """Raised when an evaluation manifest is invalid or unreadable."""


def _digest_bytes(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def validate_manifest(data: Any) -> list[str]:
    errors: list[str] = []
    if not isinstance(data, dict):
        return ["eval manifest must be a mapping"]
    name = data.get("name")
    if not isinstance(name, str) or not name.strip():
        errors.append("eval manifest name is required")
    version = data.get("version", MANIFEST_VERSION)
    if not isinstance(version, int) or isinstance(version, bool) or version < 1:
        errors.append("eval manifest version must be a positive integer")
    baseline = data.get("baseline")
    if not isinstance(baseline, str) or not baseline.strip():
        errors.append("eval manifest baseline commit is required")
    project = data.get("project")
    if project is not None and (not isinstance(project, str) or not project.strip()):
        errors.append("eval manifest project must be a non-empty string when present")
    for optional_number in ("manual_success_rate", "manual_revision_minutes"):
        value = data.get(optional_number)
        if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool)):
            errors.append(f"eval manifest {optional_number} must be a number")
    tasks = data.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        errors.append("eval manifest tasks must be a non-empty list")
        return errors
    if len(tasks) > MAX_TASKS:
        errors.append(f"eval manifest supports at most {MAX_TASKS} tasks")
    seen: set[str] = set()
    for index, task in enumerate(tasks):
        label = f"tasks[{index}]"
        if not isinstance(task, dict):
            errors.append(f"{label} must be a mapping")
            continue
        task_id = task.get("id")
        if not isinstance(task_id, str) or not TASK_ID_RE.match(task_id):
            errors.append(f"{label} id must match {TASK_ID_RE.pattern}")
        elif task_id in seen:
            errors.append(f"duplicate eval task id: {task_id}")
        else:
            seen.add(task_id)
        split = task.get("split")
        if split not in SPLITS:
            errors.append(f"{label} split must be blind or heldout")
        if split == "heldout" and task.get("tuning_used") is True:
            errors.append(f"{label} heldout task must not declare tuning_used: true")
        if task.get("tuning_used") is not None and not isinstance(task.get("tuning_used"), bool):
            errors.append(f"{label} tuning_used must be a boolean")
        acceptance = task.get("acceptance")
        if not isinstance(acceptance, list) or not acceptance:
            errors.append(f"{label} acceptance must be a non-empty list of argv commands")
        else:
            for command_index, argv in enumerate(acceptance):
                if (
                    not isinstance(argv, list)
                    or not argv
                    or not all(isinstance(part, str) and part for part in argv)
                ):
                    errors.append(f"{label} acceptance[{command_index}] must be a non-empty argv string list")
        change_id = task.get("change_id")
        if change_id is not None and (not isinstance(change_id, str) or not change_id.strip()):
            errors.append(f"{label} change_id must be a non-empty string when present")
        for number_key in ("manual_revision_minutes", "waiting_minutes"):
            value = task.get(number_key)
            if value is not None and (not isinstance(value, (int, float)) or isinstance(value, bool)):
                errors.append(f"{label} {number_key} must be a number")
        timeout = task.get("timeout_seconds")
        if timeout is not None and (
            not isinstance(timeout, int) or isinstance(timeout, bool) or timeout < 1 or timeout > 3600
        ):
            errors.append(f"{label} timeout_seconds must be between 1 and 3600")
    return errors


def load_manifest(path: Path | str) -> dict[str, Any]:
    manifest_path = Path(path)
    try:
        text = manifest_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise EvaluationError(f"cannot read eval manifest: {exc}") from exc
    try:
        data = parse_yaml(text)
    except YamlError as exc:
        raise EvaluationError(f"cannot parse eval manifest: {exc}") from exc
    errors = validate_manifest(data)
    if errors:
        raise EvaluationError("; ".join(errors))
    assert isinstance(data, dict)
    return {
        **data,
        "manifest_path": str(manifest_path),
        "manifest_digest": _digest_bytes(text.encode("utf-8")),
    }


def _change_checked(project_root: Path, change_id: str) -> tuple[bool, str]:
    change_dir = project_root / "openspec" / "changes" / change_id
    tasks_path = change_dir / "tasks.md"
    if not tasks_path.is_file():
        return False, f"OpenSpec change {change_id} or tasks.md is missing"
    try:
        text = tasks_path.read_text(encoding="utf-8")
    except OSError as exc:
        return False, f"cannot read tasks.md: {exc}"
    if _UNCHECKED_TASK_RE.search(text):
        return False, f"OpenSpec change {change_id} still has unchecked tasks"
    return True, f"OpenSpec change {change_id} tasks checked"


def _run_acceptance(
    project_root: Path,
    argv: list[str],
    *,
    timeout: int,
) -> dict[str, Any]:
    result = run_command(
        list(argv),
        cwd=project_root,
        timeout=timeout,
        max_output=65536,
        redact=True,
    )
    output = redact_text(f"{result.stdout}\n{result.stderr}").strip()
    if len(output) > MAX_OUTPUT_CHARS:
        output = output[-MAX_OUTPUT_CHARS:]
    passed = result.returncode == 0 and not result.timed_out and not result.cancelled
    return {
        "argv": list(argv),
        "exit_code": int(result.returncode),
        "passed": passed,
        "timed_out": bool(result.timed_out),
        "duration_ms": int(result.duration_ms),
        "output_preview": output,
    }


def _split_summary(tasks: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    summary: dict[str, dict[str, Any]] = {}
    for split in SPLITS:
        selected = [item for item in tasks if item.get("split") == split]
        passed = sum(1 for item in selected if item.get("success"))
        summary[split] = {
            "tasks": len(selected),
            "passed": passed,
            "success_rate": (passed / len(selected)) if selected else None,
        }
    return summary


def run_evaluation(
    project_root: Path | str,
    manifest_path: Path | str,
    *,
    project: Path | str | None = None,
    out_path: Path | str | None = None,
    bundle_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Run the evaluation manifest and return ``{"status": "ok", "report": ...}``."""
    manifest = load_manifest(manifest_path)
    manifest_file = Path(manifest_path).resolve()
    if project is not None:
        root = Path(project).resolve()
    elif manifest.get("project"):
        candidate = Path(str(manifest["project"]))
        root = candidate if candidate.is_absolute() else (manifest_file.parent / candidate).resolve()
    else:
        root = manifest_file.parent.resolve()
    if not root.is_dir():
        raise EvaluationError(f"evaluation project root is not a directory: {root}")
    task_results: list[dict[str, Any]] = []
    for raw_task in manifest["tasks"]:
        task = raw_task if isinstance(raw_task, dict) else {}
        timeout = int(task.get("timeout_seconds") or DEFAULT_COMMAND_TIMEOUT)
        commands: list[dict[str, Any]] = []
        for argv in task.get("acceptance") or []:
            commands.append(_run_acceptance(root, [str(part) for part in argv], timeout=timeout))
        acceptance_ok = all(item["passed"] for item in commands)
        change_ok = True
        change_detail = ""
        if task.get("change_id"):
            change_ok, change_detail = _change_checked(root, str(task["change_id"]))
        task_results.append(
            {
                "id": str(task.get("id") or ""),
                "kind": str(task.get("kind") or ""),
                "split": str(task.get("split") or ""),
                "change_id": str(task.get("change_id") or ""),
                "tuning_used": bool(task.get("tuning_used", False)),
                "success": bool(acceptance_ok and change_ok),
                "acceptance_ok": acceptance_ok,
                "change_ok": change_ok,
                "change_detail": change_detail,
                "commands": commands,
                "failed_commands": sum(1 for item in commands if not item["passed"]),
            }
        )
    passed = sum(1 for item in task_results if item["success"])
    report: dict[str, Any] = {
        "format": REPORT_FORMAT,
        "schema_version": 1,
        "name": str(manifest.get("name") or ""),
        "version": int(manifest.get("version") or MANIFEST_VERSION),
        "baseline": str(manifest.get("baseline") or ""),
        "project": str(root),
        "manifest_digest": str(manifest.get("manifest_digest") or ""),
        "generated_at": utc_now(),
        "definitions": {
            "success": "every acceptance command exits 0 and, when change_id is set, the OpenSpec change has no unchecked tasks",
            "blind": "tasks visible during tuning/iteration",
            "heldout": "tasks kept out of tuning; tuning_used must be false",
        },
        "totals": {
            "tasks": len(task_results),
            "passed": passed,
            "success_rate": (passed / len(task_results)) if task_results else None,
            "by_split": _split_summary(task_results),
        },
        "tasks": task_results,
    }
    report_path = ""
    if out_path:
        target = Path(out_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        report_path = str(target)
    bundle_path = ""
    if bundle_dir:
        bundle_path = export_bundle(
            bundle_dir,
            report=report,
            manifest=manifest,
            project_root=root,
        )
    return {
        "status": "ok",
        "ok": True,
        "exit_code": 0,
        "report": report,
        "report_path": report_path,
        "bundle_path": bundle_path,
    }


def export_bundle(
    bundle_dir: Path | str,
    *,
    report: dict[str, Any],
    manifest: dict[str, Any],
    project_root: Path,
) -> str:
    """Write a reproducible artifact bundle with checksums and return its path."""
    target = Path(bundle_dir)
    target.mkdir(parents=True, exist_ok=True)
    safe_manifest = {
        key: value
        for key, value in manifest.items()
        if key not in ("manifest_path", "manifest_digest")
    }
    try:
        from . import operation_policy

        policy = operation_policy.load_policy()
    except Exception:  # noqa: BLE001 - policy snapshot is best-effort
        policy = {}
    policy_snapshot = {
        "enabled": bool(policy.get("enabled")) if isinstance(policy, dict) else False,
        "rules": policy.get("rules") if isinstance(policy.get("rules"), dict) else {},
        "deny_patterns": policy.get("deny_patterns") if isinstance(policy.get("deny_patterns"), list) else [],
    }
    payloads: dict[str, str] = {
        "report.json": json.dumps(redact_value(report), ensure_ascii=False, indent=2) + "\n",
        "manifest.json": json.dumps(redact_value(safe_manifest), ensure_ascii=False, indent=2) + "\n",
        "policy.json": json.dumps(policy_snapshot, ensure_ascii=False, indent=2) + "\n",
        "REPRODUCE.md": (
            "# HEK Evaluation Reproduction\n\n"
            f"- name: {report.get('name')}\n"
            f"- baseline: {report.get('baseline')}\n"
            f"- manifest_digest: {report.get('manifest_digest')}\n"
            f"- project: {project_root}\n"
            f"- generated_at: {report.get('generated_at')}\n\n"
            "```bash\n"
            "hek eval report --manifest <eval.yaml> --project <project-root> --out report.json\n"
            "```\n"
        ),
    }
    checksums: dict[str, str] = {}
    for name, content in payloads.items():
        path = target / name
        path.write_text(content, encoding="utf-8")
        checksums[name] = _digest_bytes(content.encode("utf-8"))
    checksums_path = target / "checksums.json"
    checksums_path.write_text(json.dumps(checksums, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return str(target)


__all__ = [
    "EvaluationError",
    "MAX_TASKS",
    "REPORT_FORMAT",
    "export_bundle",
    "load_manifest",
    "run_evaluation",
    "validate_manifest",
]
