"""Transactional agent selection bound to HEK project policy and normalization.

Selecting an Agent in HEK Desktop changes the active project agent through the
same Plan → Confirm → Apply → Receipt transaction as other HEK writes:

* update the ``agent`` field in ``.hek/project/agent-policy.yaml`` (a project
  fact: only that single field is edited, every other line is preserved),
* update the recorded ``agent`` in ``.hek/state/onboarding.json`` and
  ``.hek/state/kit-identity.json`` so drift detection and repair follow the
  selected agent,
* normalize the selected agent's managed assets, including the HEK MCP server
  configuration so the selected agent can communicate with HEK.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ...adapters.agents.registry import find_agent
from ...adapters.storage.jsonio import read_json
from ...kernel.apply import bind_plan
from ...kernel.operation import Action, Plan
from ...kernel.plan_store import apply_stored_plan, save_plan
from ...kernel.yaml import YamlError, parse_yaml
from ..events import emit_event
from ..onboarding.agent_mcp import agent_mcp_path, desired_agent_mcp_settings
from .plan import _actions as normalization_actions
from .service import analyze_agents

OPERATION = "agent.select"
POLICY_REL = ".hek/project/agent-policy.yaml"
ONBOARDING_REL = ".hek/state/onboarding.json"
KIT_IDENTITY_REL = ".hek/state/kit-identity.json"
VERSION_REL = ".hek/VERSION"

_AGENT_LINE_RE = re.compile(r"(?m)^(agent[ \t]*:[ \t]*)([^\r\n]*)")


def _blocked(code: str, message: str, *, agent: str = "") -> dict[str, Any]:
    return {
        "status": "blocked",
        "exit_code": 2,
        "blocked": True,
        "operation": OPERATION,
        "error_code": code,
        "errors": [message],
        "diagnostics": [
            {"code": code, "level": "blocked", "area": "agent", "message": message}
        ],
        "agent": agent,
        "plan_id": None,
        "actions": [],
    }


def selected_agent(root: Path | str) -> str | None:
    """Return the currently selected agent from policy or onboarding state."""
    root = Path(root)
    policy = root / POLICY_REL
    if policy.is_file():
        try:
            parsed = parse_yaml(policy.read_text(encoding="utf-8", errors="replace"))
            if isinstance(parsed, dict) and isinstance(parsed.get("agent"), str):
                value = parsed["agent"].strip().lower()
                if value and value != "none":
                    return value
        except (OSError, YamlError):
            pass
    onboarding = root / ONBOARDING_REL
    if onboarding.is_file():
        try:
            payload = read_json(onboarding)
            if isinstance(payload, dict) and isinstance(payload.get("agent"), str):
                value = payload["agent"].strip().lower()
                if value and value != "none":
                    return value
        except (OSError, ValueError):
            pass
    return None


def _replace_policy_agent(text: str, agent_id: str) -> str:
    """Replace only the ``agent:`` value while preserving all other project facts."""
    desired = f'"{agent_id}"'
    match = _AGENT_LINE_RE.search(text)
    if match is None:
        base = text if text.endswith("\n") or not text else text + "\n"
        return base + f"agent: {desired}\n"
    value = match.group(2)
    comment_index = -1
    for index, char in enumerate(value):
        if char == "#" and (index == 0 or value[index - 1] in " \t"):
            comment_index = index
            break
    suffix = value[comment_index:] if comment_index >= 0 else ""
    replacement = match.group(1) + desired + suffix
    return text[: match.start()] + replacement + text[match.end() :]


def _update_json_agent(text: str, agent_id: str) -> str | None:
    try:
        payload = json.loads(text)
    except (TypeError, ValueError):
        return None
    if not isinstance(payload, dict) or payload.get("agent") == agent_id:
        return None
    payload["agent"] = agent_id
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _state_actions(root: Path, agent_id: str) -> list[Action]:
    actions: list[Action] = []
    policy = root / POLICY_REL
    if policy.is_file():
        text = policy.read_text(encoding="utf-8", errors="replace")
        try:
            parsed = parse_yaml(text)
        except YamlError as exc:
            raise ValueError(f"{POLICY_REL} is invalid: {exc}") from exc
        if not isinstance(parsed, dict):
            raise ValueError(f"{POLICY_REL} must be a mapping")
        updated = _replace_policy_agent(text, agent_id)
        if updated != text:
            try:
                checked = parse_yaml(updated)
            except YamlError as exc:
                raise ValueError(f"cannot update {POLICY_REL}: {exc}") from exc
            if not isinstance(checked, dict) or str(checked.get("agent") or "").strip().strip('"\'') != agent_id:
                raise ValueError(f"cannot update {POLICY_REL} agent field")
            actions.append(
                Action(
                    kind="sync",
                    target=POLICY_REL,
                    reason="select active HEK agent in project policy",
                    content=updated,
                )
            )
    else:
        raise ValueError(f"project fact missing: {POLICY_REL}")

    for relative in (ONBOARDING_REL, KIT_IDENTITY_REL):
        path = root / relative
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        updated = _update_json_agent(text, agent_id)
        if updated is not None:
            actions.append(
                Action(
                    kind="sync",
                    target=relative,
                    reason="record selected HEK agent",
                    content=updated,
                )
            )
    return actions


def plan_select(
    root: Path | str,
    agent: str,
    *,
    expected_agent: str | None = None,
) -> dict[str, Any]:
    """Plan an atomic agent selection plus normalization for the chosen agent."""
    root = Path(root)
    agent_id = str(agent or "").strip().lower()
    spec = find_agent(agent_id)
    if spec is None or not spec.managed:
        return _blocked(
            "agent.unsupported",
            f"agent {agent_id or '(empty)'!r} is not a managed stable platform",
            agent=agent_id,
        )
    agent_id = spec.id
    if not (root / VERSION_REL).is_file():
        return _blocked(
            "configuration.invalid",
            "project is not initialized with HEK; run onboarding before selecting an agent",
            agent=agent_id,
        )
    current = selected_agent(root)
    if expected_agent and str(expected_agent).strip().lower() != (current or ""):
        return _blocked(
            "agent.drift-changed",
            "active agent changed before confirmation; refresh and select again",
            agent=agent_id,
        )

    try:
        actions = _state_actions(root, agent_id)
    except (OSError, ValueError) as exc:
        return _blocked("configuration.invalid", str(exc), agent=agent_id)

    analysis = analyze_agents(root, [agent_id], recorded=agent_id)
    seen = {action.target for action in actions}
    for action in normalization_actions(analysis):
        if action.target not in seen:
            seen.add(action.target)
            actions.append(action)
    actions.sort(key=lambda item: item.target)

    mcp = desired_agent_mcp_settings(root, agent_id)
    mcp_info = {
        "agent": agent_id,
        "path": str(mcp.get("path") or agent_mcp_path(agent_id) or ""),
        "server": "hek",
        "command": "hek mcp",
        "current": not bool(mcp.get("needs_update") or mcp.get("error")),
        "error": mcp.get("error"),
    }
    summary = [
        {"kind": action.kind, "target": action.target, "reason": action.reason}
        for action in actions
    ]
    if not actions:
        return {
            "status": "ok",
            "exit_code": 0,
            "blocked": False,
            "up_to_date": True,
            "operation": OPERATION,
            "agent": agent_id,
            "previous_agent": current,
            "plan_id": None,
            "actions": [],
            "findings": list(analysis.get("findings") or []),
            "mcp": mcp_info,
        }

    plan = Plan(
        project_root=str(root.resolve()),
        status="preview",
        tier=2,
        agent=agent_id,
        actions=actions,
    )
    plan.plan_id = bind_plan(plan, root)
    save_plan(
        root,
        plan,
        operation=OPERATION,
        extra={
            "agent": agent_id,
            "previous_agent": current,
            "mcp_path": mcp_info["path"],
        },
    )
    return {
        "status": "preview",
        "exit_code": 0,
        "blocked": False,
        "up_to_date": False,
        "operation": OPERATION,
        "agent": agent_id,
        "previous_agent": current,
        "plan_id": plan.plan_id,
        "actions": summary,
        "findings": list(analysis.get("findings") or []),
        "mcp": mcp_info,
        "plan": plan.to_dict(),
    }


def apply_select(
    root: Path | str,
    plan_id: str,
    *,
    confirm: bool = False,
) -> dict[str, Any]:
    """Apply stored agent-selection plan with backup/rollback/receipt."""
    root = Path(root)
    if confirm is not True:
        return _blocked(
            "confirmation.required",
            f"{OPERATION}.apply requires confirm=true after reviewing the plan",
        )
    outcome = apply_stored_plan(root, plan_id, operation=OPERATION)
    if outcome.get("status") != "ok":
        error_code = outcome.get("error_code")
        if error_code in (None, "operation.error"):
            error_code = "agent.select-failed"
        outcome["error_code"] = error_code
        errors = outcome.get("errors") if isinstance(outcome.get("errors"), list) else []
        outcome["diagnostics"] = [
            {
                "code": str(error_code),
                "level": "blocked",
                "area": "agent",
                "message": "; ".join(str(item) for item in errors) or "agent selection failed",
            }
        ]
        return outcome
    extra = outcome.get("extra") if isinstance(outcome.get("extra"), dict) else {}
    receipt = outcome.get("receipt") if isinstance(outcome.get("receipt"), dict) else {}
    receipt_path = str(receipt.get("receipt_path") or "")
    receipt_id = Path(receipt_path).stem if receipt_path else plan_id
    agent_id = str(extra.get("agent") or "")
    mcp_path = str(extra.get("mcp_path") or "")
    payload = {
        "plan_id": plan_id,
        "receipt_id": receipt_id,
        "receipt_path": receipt_path,
        "agent": agent_id,
        "mcp_path": mcp_path,
    }
    emit_event(root, "agent.selected", payload)
    outcome["receipt_id"] = receipt_id
    outcome["agent"] = agent_id
    outcome["mcp_path"] = mcp_path
    return outcome


__all__ = [
    "KIT_IDENTITY_REL",
    "ONBOARDING_REL",
    "OPERATION",
    "POLICY_REL",
    "apply_select",
    "plan_select",
    "selected_agent",
]
