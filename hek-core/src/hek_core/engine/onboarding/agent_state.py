"""Agent onboarding state machine stored in ``.hek/state/agent-onboarding.json``.

Agents advance this file only through the HEK MCP tools
(``hek_onboarding_state_begin`` / ``hek_onboarding_state_set``), never by hand
and never through a CLI subcommand. The GUI and ``hek check`` read and validate
it so onboarding progress and completion can be recognized deterministically.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from ...kernel.versioning import utc_now
from ..events import emit_event
from .guide import AGENT_STATE_REL, ensure_guide, guide_path

AGENT_STATE_SCHEMA_VERSION = 1
STATES: tuple[str, ...] = (
    "pending",
    "inspecting",
    "configuring",
    "verifying",
    "ready",
    "blocked",
    "failed",
)
INITIAL_STATE = "pending"
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("inspecting", "blocked", "failed"),
    "inspecting": ("configuring", "verifying", "blocked", "failed"),
    "configuring": ("verifying", "inspecting", "blocked", "failed"),
    "verifying": ("ready", "configuring", "inspecting", "blocked", "failed"),
    "ready": ("verifying",),
    "blocked": ("inspecting", "configuring", "verifying"),
    "failed": ("inspecting", "configuring", "verifying"),
}


class AgentStateError(ValueError):
    def __init__(self, code: str, message: str, *, data: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data or {}


def state_path(root: Path | str) -> Path:
    return Path(root) / AGENT_STATE_REL


def allowed_next(state: str | None) -> list[str]:
    if not state:
        return [INITIAL_STATE]
    return list(TRANSITIONS.get(state, ()))


def _onboarding_meta(root: Path) -> dict[str, Any]:
    path = root / ".hek" / "state" / "onboarding.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _validate_record(data: Any, root: Path) -> list[str]:
    if not isinstance(data, dict):
        return ["state file must be a JSON object"]
    errors: list[str] = []
    if data.get("schema_version") != AGENT_STATE_SCHEMA_VERSION:
        errors.append(
            f"schema_version must be {AGENT_STATE_SCHEMA_VERSION}"
        )
    state = data.get("state")
    if state not in STATES:
        errors.append(f"unknown state: {state!r}")
    for key in ("created_at", "updated_at"):
        if not isinstance(data.get(key), str) or not data.get(key):
            errors.append(f"{key} must be a non-empty string")
    history = data.get("history")
    if not isinstance(history, list) or not history:
        errors.append("history must be a non-empty list")
    else:
        previous: Any = None
        for index, item in enumerate(history):
            if not isinstance(item, dict):
                errors.append(f"history[{index}] must be an object")
                break
            origin = item.get("from")
            target = item.get("to")
            if index == 0:
                if origin not in (None, ""):
                    errors.append("history[0].from must be null")
                if target != INITIAL_STATE:
                    errors.append(f"history[0].to must be '{INITIAL_STATE}'")
            else:
                if origin != previous:
                    errors.append(
                        f"history[{index}].from '{origin}' does not match previous state '{previous}'"
                    )
                if target not in TRANSITIONS.get(str(origin), ()):
                    errors.append(
                        f"history[{index}] transition {origin} -> {target} is not allowed"
                    )
            if not isinstance(item.get("at"), str) or not item.get("at"):
                errors.append(f"history[{index}].at must be a non-empty string")
            previous = target
        if previous != state:
            errors.append(
                f"last history state '{previous}' does not match current state '{state}'"
            )
    meta = _onboarding_meta(root)
    for key in ("unit_id", "workspace_id"):
        recorded = data.get(key)
        expected = meta.get(key)
        if recorded and expected and str(recorded) != str(expected):
            errors.append(f"{key} mismatch with .hek/state/onboarding.json")
    return errors


def inspect_state(root: Path | str) -> dict[str, Any]:
    """Non-raising inspection used by GUI and ``hek check``."""
    root = Path(root)
    path = state_path(root)
    base: dict[str, Any] = {
        "state_file": AGENT_STATE_REL,
        "path": str(path),
        "guide": str(guide_path()),
        "present": False,
        "valid": True,
        "state": None,
        "allowed_next": [INITIAL_STATE],
        "message": "",
        "errors": [],
    }
    if not path.is_file():
        return base
    base["present"] = True
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        base.update({"valid": False, "allowed_next": [], "errors": [f"invalid JSON: {exc}"]})
        return base
    errors = _validate_record(data, root)
    if errors:
        raw_state = data.get("state") if isinstance(data, dict) else None
        message = data.get("message") if isinstance(data, dict) else ""
        base.update(
            {
                "valid": False,
                "state": raw_state if isinstance(raw_state, str) else None,
                "message": str(message or ""),
                "allowed_next": [],
                "errors": errors,
            }
        )
        return base
    state = str(data["state"])
    base.update(
        {
            "valid": True,
            "state": state,
            "allowed_next": allowed_next(state),
            "message": str(data.get("message") or ""),
            "created_at": data.get("created_at"),
            "updated_at": data.get("updated_at"),
            "unit_id": data.get("unit_id"),
            "workspace_id": data.get("workspace_id"),
            "tier": data.get("tier"),
            "agent": data.get("agent"),
            "plan_id": data.get("plan_id"),
            "actor": data.get("actor"),
            "history_count": len(data.get("history") or []),
        }
    )
    return base


def _load_for_update(root: Path) -> dict[str, Any]:
    info = inspect_state(root)
    if not info["present"]:
        raise AgentStateError(
            "onboarding.state-not-started",
            "agent onboarding state does not exist; call MCP tool hek_onboarding_state_begin first",
            data={"state": info},
        )
    if not info["valid"]:
        raise AgentStateError(
            "onboarding.state-invalid",
            "agent onboarding state is invalid: " + "; ".join(info.get("errors") or []),
            data={"state": info},
        )
    try:
        data = json.loads(state_path(root).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AgentStateError(
            "onboarding.state-invalid",
            f"cannot read agent onboarding state: {exc}",
            data={"state": info},
        ) from exc
    return data if isinstance(data, dict) else {}


def _write_record(root: Path, record: dict[str, Any]) -> Path:
    path = state_path(root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(
            json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
            encoding="utf-8",
        )
        os.replace(temp, path)
    except OSError as exc:
        raise AgentStateError(
            "onboarding.state-write-failed",
            f"cannot write agent onboarding state: {exc}",
        ) from exc
    return path


def _ok_result(
    root: Path,
    record: dict[str, Any],
    *,
    previous: str | None = None,
    message: str = "",
) -> dict[str, Any]:
    state = str(record["state"])
    return {
        "status": "ok",
        "exit_code": 0,
        "state": state,
        "previous": previous,
        "allowed_next": allowed_next(state),
        "message": message or str(record.get("message") or ""),
        "state_file": AGENT_STATE_REL,
        "path": str(state_path(root)),
        "guide": str(ensure_guide()),
        "unit_id": record.get("unit_id"),
        "workspace_id": record.get("workspace_id"),
        "updated_at": record.get("updated_at"),
        "history_count": len(record.get("history") or []),
    }


def begin(
    root: Path | str,
    *,
    message: str = "",
    plan_id: str | None = None,
    actor: str = "agent",
) -> dict[str, Any]:
    root = Path(root)
    if not (root / ".hek" / "VERSION").is_file():
        raise AgentStateError(
            "onboarding.state-not-installed",
            "project is not initialized by HEK; complete the GUI onboarding apply step first",
        )
    path = state_path(root)
    if path.exists():
        info = inspect_state(root)
        if not info["valid"]:
            raise AgentStateError(
                "onboarding.state-invalid",
                "existing agent onboarding state is invalid: "
                + "; ".join(info.get("errors") or []),
                data={"state": info},
            )
        raise AgentStateError(
            "onboarding.state-exists",
            f"agent onboarding state already exists (state={info['state']}); "
            "use the MCP tool hek_onboarding_state_set instead",
            data={"state": info},
        )
    ensure_guide()
    now = utc_now()
    meta = _onboarding_meta(root)
    text = (message or "").strip() or "onboarding started"
    record: dict[str, Any] = {
        "schema_version": AGENT_STATE_SCHEMA_VERSION,
        "state": INITIAL_STATE,
        "message": text,
        "actor": actor,
        "unit_id": meta.get("unit_id"),
        "workspace_id": meta.get("workspace_id"),
        "tier": meta.get("tier"),
        "agent": meta.get("agent"),
        "plan_id": plan_id,
        "created_at": now,
        "updated_at": now,
        "history": [
            {
                "from": None,
                "to": INITIAL_STATE,
                "at": now,
                "message": text,
                "actor": actor,
            }
        ],
    }
    _write_record(root, record)
    emit_event(
        root,
        "onboarding.state",
        {
            "state": INITIAL_STATE,
            "previous": None,
            "message": text,
            "allowed_next": allowed_next(INITIAL_STATE),
            "actor": actor,
        },
    )
    return _ok_result(root, record, previous=None, message=text)


def transition(
    root: Path | str,
    target: str,
    *,
    message: str = "",
    actor: str = "agent",
    details: dict[str, Any] | None = None,
) -> dict[str, Any]:
    root = Path(root)
    target = str(target or "").strip()
    if target not in STATES:
        raise AgentStateError(
            "onboarding.state-unknown",
            f"unknown state '{target}'; valid states: {', '.join(STATES)}",
        )
    record = _load_for_update(root)
    current = str(record.get("state"))
    if target == current:
        raise AgentStateError(
            "onboarding.state-invalid-transition",
            f"already in state '{current}'",
            data={"state": inspect_state(root)},
        )
    allowed = allowed_next(current)
    if target not in allowed:
        raise AgentStateError(
            "onboarding.state-invalid-transition",
            f"transition {current} -> {target} is not allowed; allowed next: "
            + (", ".join(allowed) or "none"),
            data={"state": inspect_state(root)},
        )
    text = (message or "").strip()
    if target in ("blocked", "failed") and not text:
        raise AgentStateError(
            "onboarding.state-message-required",
            f"state '{target}' requires --message explaining the reason",
        )
    if target == "ready":
        from .service import check_installation

        check = check_installation(root)
        if not check.get("ok"):
            failures = [
                str(item.get("message") or "")
                for item in check.get("checks") or []
                if isinstance(item, dict) and item.get("status") == "failed"
            ]
            message_text = "cannot mark onboarding ready: hek_project_check is not passing"
            if failures:
                message_text += " (" + "; ".join(failures[:5]) + ")"
            raise AgentStateError(
                "onboarding.check-failed",
                message_text,
                data={"check": check, "state": inspect_state(root)},
            )
        if not text:
            text = "onboarding verified by hek_project_check"
    now = utc_now()
    entry: dict[str, Any] = {
        "from": current,
        "to": target,
        "at": now,
        "message": text,
        "actor": actor,
    }
    if details:
        entry["details"] = details
    history = record.get("history")
    if not isinstance(history, list):
        history = []
    history.append(entry)
    record["history"] = history[-200:]
    record["state"] = target
    record["message"] = text
    record["actor"] = actor
    record["updated_at"] = now
    _write_record(root, record)
    emit_event(
        root,
        "onboarding.state",
        {
            "state": target,
            "previous": current,
            "message": text,
            "allowed_next": allowed_next(target),
            "actor": actor,
        },
    )
    return _ok_result(root, record, previous=current, message=text)


def show(root: Path | str) -> dict[str, Any]:
    info = inspect_state(root)
    if not info["valid"]:
        raise AgentStateError(
            "onboarding.state-invalid",
            "agent onboarding state is invalid: " + "; ".join(info.get("errors") or []),
            data={"state": info},
        )
    result = dict(info)
    result["status"] = "ok"
    result["exit_code"] = 0
    result["guide"] = str(ensure_guide())
    return result


__all__ = [
    "AGENT_STATE_REL",
    "AGENT_STATE_SCHEMA_VERSION",
    "AgentStateError",
    "INITIAL_STATE",
    "STATES",
    "TRANSITIONS",
    "allowed_next",
    "begin",
    "inspect_state",
    "show",
    "state_path",
    "transition",
]
