"""Self-Refine policy and evidence validation (bounded inner quality loop)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ...kernel.paths import PathSafetyError, normalize_posix
from ...kernel.yaml import YamlError, parse_yaml

PROFILE_REL = ".hek/project/profile.yaml"
EVIDENCE_NAME = "self-refine-evidence.json"
POLICIES = ("disabled", "recommended", "required", "required-independent")
DEFAULT_POLICY = "recommended"
DEFAULT_MAX_ITERATIONS = 3
MAX_ITERATIONS_LIMIT = 10


def _diag(message: str, *, remedy: str | None = None, file: str | None = None) -> dict[str, Any]:
    item: dict[str, Any] = {
        "code": "self-refine.invalid",
        "level": "blocked",
        "area": "reflection",
        "message": message,
    }
    if remedy:
        item["remedy"] = remedy
    if file:
        item["file"] = file
    return item


def load_self_refine_policy(root: Path | str) -> dict[str, Any]:
    """Read optional self_refine block from .hek/project/profile.yaml."""
    root = Path(root)
    profile = root / PROFILE_REL
    policy = DEFAULT_POLICY
    max_iterations = DEFAULT_MAX_ITERATIONS
    configured = False
    diagnostics: list[dict[str, Any]] = []
    if profile.is_file():
        try:
            data = parse_yaml(profile.read_text(encoding="utf-8"))
        except (OSError, YamlError) as exc:
            return {
                "ok": False,
                "policy": policy,
                "max_iterations": max_iterations,
                "configured": False,
                "diagnostics": [_diag(f"cannot read {PROFILE_REL}: {exc}", file=PROFILE_REL)],
            }
        block = data.get("self_refine") if isinstance(data, dict) else None
        if block is not None:
            configured = True
            if not isinstance(block, dict):
                diagnostics.append(_diag("profile self_refine must be a mapping", file=PROFILE_REL))
            else:
                raw_policy = str(block.get("policy") or DEFAULT_POLICY).strip().lower()
                if raw_policy not in POLICIES:
                    diagnostics.append(
                        _diag(
                            f"invalid self_refine.policy: {raw_policy!r} (expected one of {', '.join(POLICIES)})",
                            file=PROFILE_REL,
                        )
                    )
                else:
                    policy = raw_policy
                raw_iterations = block.get("max_iterations", DEFAULT_MAX_ITERATIONS)
                if (
                    not isinstance(raw_iterations, int)
                    or isinstance(raw_iterations, bool)
                    or raw_iterations < 1
                    or raw_iterations > MAX_ITERATIONS_LIMIT
                ):
                    diagnostics.append(
                        _diag(
                            f"self_refine.max_iterations must be an integer between 1 and {MAX_ITERATIONS_LIMIT}",
                            file=PROFILE_REL,
                        )
                    )
                else:
                    max_iterations = raw_iterations
    return {
        "ok": not diagnostics,
        "policy": policy,
        "max_iterations": max_iterations,
        "configured": configured,
        "diagnostics": diagnostics,
    }


def validate_self_refine(root: Path | str, change_id: str) -> dict[str, Any]:
    """Validate Review self-refine evidence according to the profile policy."""
    root = Path(root)
    profile = load_self_refine_policy(root)
    if not profile["ok"]:
        return {"status": "invalid", "ok": False, "policy": profile["policy"], "path": None, "diagnostics": profile["diagnostics"]}
    policy = profile["policy"]
    max_iterations = profile["max_iterations"]
    relative = f"openspec/changes/{change_id}/{EVIDENCE_NAME}"
    path = root / relative
    if policy == "disabled":
        return {"status": "disabled", "ok": True, "policy": policy, "path": relative, "diagnostics": []}
    if not path.is_file():
        if policy in ("required", "required-independent"):
            return {
                "status": "missing",
                "ok": False,
                "policy": policy,
                "path": relative,
                "diagnostics": [
                    _diag(
                        f"self-refine evidence is missing for policy {policy!r}: {relative}",
                        remedy="Record the bounded self-critique/refinement iterations in self-refine-evidence.json",
                        file=relative,
                    )
                ],
            }
        return {"status": "not-required", "ok": True, "policy": policy, "path": relative, "diagnostics": []}
    diagnostics: list[dict[str, Any]] = []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        return {
            "status": "invalid",
            "ok": False,
            "policy": policy,
            "path": relative,
            "diagnostics": [_diag(f"invalid self-refine evidence: {exc}", file=relative)],
        }
    if not isinstance(payload, dict):
        return {
            "status": "invalid",
            "ok": False,
            "policy": policy,
            "path": relative,
            "diagnostics": [_diag("self-refine evidence must be an object", file=relative)],
        }
    if payload.get("schema_version") != 1:
        diagnostics.append(_diag("schema_version must be 1", file=relative))
    if str(payload.get("status") or "") != "passed":
        diagnostics.append(_diag("status must be 'passed'", file=relative))
    if not isinstance(payload.get("actor"), str) or not payload.get("actor", "").strip():
        diagnostics.append(_diag("actor is required", file=relative))
    iterations = payload.get("iterations")
    if (
        not isinstance(iterations, int)
        or isinstance(iterations, bool)
        or iterations < 1
        or iterations > max_iterations
    ):
        diagnostics.append(
            _diag(
                f"iterations must be an integer between 1 and max_iterations ({max_iterations})",
                file=relative,
            )
        )
    artifacts = payload.get("artifacts")
    if not isinstance(artifacts, list) or not artifacts:
        diagnostics.append(_diag("artifacts must be a non-empty list", file=relative))
    else:
        for index, item in enumerate(artifacts):
            if not isinstance(item, dict):
                diagnostics.append(_diag(f"artifacts[{index}] must be an object", file=relative))
                continue
            raw_path = item.get("path")
            try:
                normalize_posix(str(raw_path or ""))
            except PathSafetyError:
                diagnostics.append(_diag(f"artifacts[{index}].path must be a relative path", file=relative))
            for field in ("findings", "resolution"):
                value = item.get(field)
                if not isinstance(value, str) or not value.strip():
                    diagnostics.append(_diag(f"artifacts[{index}].{field} must be a non-empty string", file=relative))
    uncovered = payload.get("uncovered_risks")
    if not isinstance(uncovered, list):
        diagnostics.append(_diag("uncovered_risks must be a list", file=relative))
    independent = payload.get("independent_check")
    if independent is None:
        independent = {"status": "not-required"}
    if not isinstance(independent, dict):
        diagnostics.append(_diag("independent_check must be an object", file=relative))
        independent = {}
    if policy == "required-independent":
        status = str(independent.get("status") or "").strip().lower()
        if status in ("", "not-required", "skipped"):
            diagnostics.append(_diag("independent_check is required for policy required-independent", file=relative))
        if not isinstance(independent.get("actor"), str) or not independent.get("actor", "").strip():
            diagnostics.append(_diag("independent_check.actor is required", file=relative))
        if not isinstance(independent.get("evidence"), str) or not independent.get("evidence", "").strip():
            diagnostics.append(_diag("independent_check.evidence is required", file=relative))
    ok = not diagnostics
    return {
        "status": "ok" if ok else "invalid",
        "ok": ok,
        "policy": policy,
        "path": relative,
        "diagnostics": diagnostics,
    }


__all__ = [
    "DEFAULT_MAX_ITERATIONS",
    "DEFAULT_POLICY",
    "EVIDENCE_NAME",
    "POLICIES",
    "PROFILE_REL",
    "load_self_refine_policy",
    "validate_self_refine",
]
