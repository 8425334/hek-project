"""Transactional normalized agent plan/apply helpers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from ...kernel.apply import bind_plan
from ...kernel.operation import Action, Plan
from ...kernel.plan_store import apply_stored_plan, save_plan
from ..events import emit_event
from .service import detect_drift, public_drift

OPERATION = "agent.normalize"


def _actions(analysis: dict[str, Any]) -> list[Action]:
    actions: list[Action] = []
    entries: list[tuple[str, dict[str, Any]]] = (
        [(str(item["target"]), item) for item in analysis["files"]]
        + [(str(item["target"]), item) for item in analysis["removes"]]
    )
    for _target, item in sorted(entries, key=lambda pair: pair[0]):
        if item["kind"] == "remove":
            actions.append(
                Action(
                    kind="remove",
                    target=str(item["target"]),
                    reason=str(item.get("reason") or "remove legacy engineering Skill copy"),
                )
            )
        else:
            actions.append(
                Action(
                    kind=str(item["kind"]),
                    target=str(item["target"]),
                    reason=str(item.get("reason") or "normalize agent asset"),
                    content=str(item.get("content") or ""),
                )
            )
    return actions


def _blocked(code: str, message: str, drift: dict[str, Any], *, extra: dict[str, Any] | None = None) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "status": "blocked",
        "exit_code": 2,
        "blocked": True,
        "error_code": code,
        "errors": [message],
        "diagnostics": [
            {"code": code, "level": "blocked", "area": "agent", "message": message}
        ],
        "fingerprint": drift.get("fingerprint"),
        "findings": list(drift.get("findings") or []),
        "agents": [
            {"id": item.get("id"), "status": item.get("status"), "managed": item.get("managed", False)}
            for item in drift.get("agents") or []
        ],
    }
    if extra:
        payload.update(extra)
    return payload


def plan_normalize(
    root: Path | str,
    agents: Iterable[str] | None = None,
    *,
    expected_fingerprint: str | None = None,
) -> dict[str, Any]:
    """Recompute drift and create a snapshot-bound normalization plan."""
    root = Path(root)
    drift = detect_drift(root, agents)
    if drift.get("status") == "blocked":
        return {
            **drift,
            "blocked": True,
            "plan_id": None,
            "actions": [],
            "plan": None,
        }
    if expected_fingerprint and expected_fingerprint != drift.get("fingerprint"):
        return _blocked(
            "agent.drift-changed",
            "agent configuration drift changed after the request was generated; refresh and confirm again",
            drift,
        )
    analysis = drift["_analysis"]
    actions = _actions(analysis)
    if not actions:
        return {
            "status": "ok",
            "exit_code": 0,
            "blocked": False,
            "up_to_date": True,
            "plan_id": None,
            "agents": [spec.id for spec in analysis["specs"]],
            "fingerprint": drift["fingerprint"],
            "findings": drift["findings"],
            "actions": [],
            "plan": None,
        }
    spec_ids = [spec.id for spec in analysis["specs"]]
    plan = Plan(
        project_root=str(root.resolve()),
        status="preview",
        tier=2,
        agent=spec_ids[0] if spec_ids else None,
        actions=actions,
    )
    plan.plan_id = bind_plan(plan, root)
    save_plan(
        root,
        plan,
        operation=OPERATION,
        extra={
            "agents": spec_ids,
            "fingerprint": drift["fingerprint"],
            "findings": drift["findings"],
        },
    )
    return {
        "status": "preview",
        "exit_code": 0,
        "blocked": False,
        "up_to_date": False,
        "plan_id": plan.plan_id,
        "agents": spec_ids,
        "fingerprint": drift["fingerprint"],
        "findings": drift["findings"],
        "actions": [
            {
                "kind": action.kind,
                "target": action.target,
                "reason": action.reason,
            }
            for action in actions
        ],
        "plan": plan.to_dict(),
        "drift": public_drift(drift),
    }


def apply_normalize(
    root: Path | str,
    plan_id: str,
    *,
    confirm: bool = False,
) -> dict[str, Any]:
    """Apply a stored normalization plan with backup/rollback/receipt."""
    root = Path(root)
    if confirm is not True:
        return {
            "status": "blocked",
            "exit_code": 2,
            "blocked": True,
            "error_code": "confirmation.required",
            "errors": ["agent.normalize.apply requires confirm=true after reviewing the plan"],
            "diagnostics": [
                {
                    "code": "confirmation.required",
                    "level": "blocked",
                    "area": "agent",
                    "message": "agent.normalize.apply requires confirm=true",
                }
            ],
            "plan_id": plan_id,
        }
    outcome = apply_stored_plan(root, plan_id, operation=OPERATION)
    if outcome.get("status") == "ok":
        extra = outcome.get("extra") if isinstance(outcome.get("extra"), dict) else {}
        receipt = outcome.get("receipt") if isinstance(outcome.get("receipt"), dict) else {}
        receipt_path = str(receipt.get("receipt_path") or "")
        receipt_id = Path(receipt_path).stem if receipt_path else plan_id
        agents = list(extra.get("agents") or [])
        fingerprint = str(extra.get("fingerprint") or "")
        emit_event(
            root,
            "agent.normalized",
            {
                "plan_id": plan_id,
                "receipt_id": receipt_id,
                "receipt_path": receipt_path,
                "agents": agents,
                "fingerprint": fingerprint,
            },
        )
        outcome["receipt_id"] = receipt_id
        outcome["agents"] = agents
        outcome["fingerprint"] = fingerprint
        return outcome
    if outcome.get("status") not in ("blocked", "plan-changed", "cancelled", "conflict"):
        error_code = outcome.get("error_code")
        if error_code in (None, "operation.error"):
            error_code = "agent.normalize-failed"
        outcome["error_code"] = error_code
        errors = outcome.get("errors") if isinstance(outcome.get("errors"), list) else []
        outcome["diagnostics"] = [
            {
                "code": error_code,
                "level": "blocked",
                "area": "agent",
                "message": "; ".join(str(item) for item in errors) or "agent normalization failed",
            }
        ]
    return outcome


__all__ = ["OPERATION", "apply_normalize", "plan_normalize"]
