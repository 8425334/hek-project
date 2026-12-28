"""JSON-RPC 2.0 over stdio server used by the Desktop app and local clients.

Supports a unified envelope, progress notifications, cancellation, shutdown,
desktop-channel restrictions for GUI-only operations, and structured operation
logging.
"""

from __future__ import annotations

import json
import queue
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, TextIO

from ..adapters.agents.registry import AGENTS
from ..adapters.environment import handshake_data, probe_environment
from ..contracts import ContractError, ensure_valid
from ..engine import gitops, oplog
from ..engine.approval import center as approval_center
from ..engine.approval import config as approval_config
from ..engine.approval.protection import legacy_env_validation
from ..engine.federation import service as federation
from ..engine.federation.board import board, board_run_gates
from ..engine.federation.coordinator import validate_governance_change
from ..engine.federation.session import guard_path
from ..engine.gates.catalog import catalog as gates_catalog_data, detect_stacks as gates_detect_stacks
from ..engine.gates import service as gate_service
from ..engine.gates.runner import GatesRunCancelled
from ..engine.lifecycle import checks as lifecycle
from ..engine.migration import service as migration
from ..engine.onboarding import inspect as onboarding_inspect
from ..engine.onboarding import service as onboarding
from ..engine.onboarding.preset import PresetError, export_preset, prefill_from_preset, validate_preset
from ..engine.oplog import export_support_bundle, read_operations
from ..engine.repair import service as repair_service
from ..engine.repair.uninstall import apply_uninstall, plan_uninstall
from ..kernel.backup import list_backups, restore_backup
from ..kernel.plan_store import apply_stored_plan, save_plan
from .envelope import error as envelope_error
from .envelope import ok as envelope_ok

JSONRPC = "2.0"
DESKTOP_CHANNELS = ("desktop", "desktop-gui")
ALLOWED_STATUSES = ("ok", "preview", "blocked", "plan-changed", "partially-applied", "confirmation-required", "cancelled", "timeout", "conflict", "error")


class RpcError(Exception):
    def __init__(self, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.data = data


class ServerContext:
    """Per-server state: cancellation events, progress notifications, shutdown."""

    def __init__(self, writer: Callable[[dict[str, Any]], None] | None = None) -> None:
        self.writer = writer
        self.notifications: list[dict[str, Any]] = []
        self._cancel_events: dict[str, threading.Event] = {}
        self._lock = threading.Lock()
        self.current_request_id: Any = None
        self.current_method: str = ""
        self.shutdown = False

    def _key(self, request_id: Any) -> str:
        return str(request_id)

    def event_for(self, request_id: Any) -> threading.Event:
        key = self._key(request_id)
        with self._lock:
            event = self._cancel_events.get(key)
            if event is None:
                event = threading.Event()
                self._cancel_events[key] = event
            return event

    def is_cancelled(self, request_id: Any) -> bool:
        key = self._key(request_id)
        event = self._cancel_events.get(key)
        return bool(event and event.is_set())

    def request_cancel(self, request_id: Any) -> bool:
        event = self.event_for(request_id)
        was_set = event.is_set()
        event.set()
        return not was_set

    def clear_request(self, request_id: Any) -> None:
        with self._lock:
            self._cancel_events.pop(self._key(request_id), None)

    def emit(self, payload: dict[str, Any]) -> None:
        self.notifications.append(payload)
        if self.writer is not None:
            try:
                self.writer(payload)
            except Exception:  # noqa: BLE001 - notification failure must not break handler
                pass

    def progress(self, request_id: Any, operation: str, payload: dict[str, Any]) -> None:
        params = {"request_id": request_id, "operation": operation, **payload}
        self.emit({"jsonrpc": JSONRPC, "method": "progress", "params": params})

    def event(self, name: str, payload: dict[str, Any]) -> None:
        self.emit({"jsonrpc": JSONRPC, "method": "event", "params": {"event": name, **payload}})


def _require_params(params: object) -> dict[str, Any]:
    if params is None:
        return {}
    if not isinstance(params, dict):
        raise RpcError(-32602, "params must be an object")
    return params


def _require_str(params: dict[str, Any], name: str, *, optional: bool = False) -> str | None:
    value = params.get(name)
    if value is None:
        if optional:
            return None
        raise RpcError(-32602, f"missing required parameter: {name}")
    if not isinstance(value, str) or not value:
        raise RpcError(-32602, f"{name} must be a non-empty string")
    return value


def _require_desktop(params: dict[str, Any], method: str) -> None:
    channel = params.get("channel")
    if channel not in DESKTOP_CHANNELS:
        raise RpcError(
            -32001,
            f"{method} is restricted to the Desktop GUI channel; initialization and migration are GUI-only",
            {"required_channel": "desktop", "provided": channel},
        )


def _errors_from(result: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    for item in result.get("errors") or []:
        if isinstance(item, str):
            errors.append(item)
    for item in result.get("diagnostics") or []:
        if isinstance(item, dict) and item.get("level") == "blocked" and item.get("message"):
            errors.append(str(item["message"]))
    if not errors and result.get("error_code"):
        errors.append(str(result.get("error_code")))
    return errors


def _envelope(operation: str, result: Any, *, data: Any = None) -> dict[str, Any]:
    if not isinstance(result, dict):
        return envelope_ok(operation, result)
    status = result.get("status")
    if status not in ALLOWED_STATUSES:
        if "ok" in result:
            status = "ok" if result.get("ok") else "blocked"
        else:
            status = "ok"
    exit_code = result.get("exit_code")
    if not isinstance(exit_code, int):
        exit_code = 2 if status in ("blocked", "plan-changed", "conflict", "error", "timeout") else (130 if status == "cancelled" else 0)
    error_code = result.get("error_code")
    if error_code is None and status in ("blocked", "plan-changed", "conflict", "error", "timeout", "cancelled"):
        diagnostics = result.get("diagnostics") or []
        codes = [item.get("code") for item in diagnostics if isinstance(item, dict) and item.get("code")]
        error_code = codes[0] if codes else status
    errors = _errors_from(result)
    payload = result if data is None else data
    response = {
        "schema_version": 1,
        "operation": operation,
        "status": status,
        "data": payload,
        "errors": errors,
        "error_code": error_code if error_code is not None else (None if status == "ok" else status),
        "exit_code": exit_code,
    }
    ensure_valid("api-envelope.v1", response)
    return response


def _blocked(operation: str, code: str, message: str, *, diagnostics: list[dict[str, Any]] | None = None, data: Any = None) -> dict[str, Any]:
    response = {
        "schema_version": 1,
        "operation": operation,
        "status": "blocked",
        "data": data if data is not None else {"diagnostics": diagnostics or []},
        "errors": [message],
        "error_code": code,
        "exit_code": 2,
    }
    ensure_valid("api-envelope.v1", response)
    return response


# ── handlers ────────────────────────────────────────────────────────────────
Handler = Callable[[dict[str, Any], ServerContext], dict[str, Any]]
HANDLERS: dict[str, Handler] = {}


def method(name: str):
    def decorator(func: Handler) -> Handler:
        HANDLERS[name] = func
        return func

    return decorator


@method("app.handshake")
def _app_handshake(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    return envelope_ok("app.handshake", handshake_data())


@method("app.capabilities")
def _app_capabilities(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    return envelope_ok("app.capabilities", handshake_data()["capabilities"])


@method("app.shutdown")
def _app_shutdown(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    ctx.shutdown = True
    return envelope_ok("app.shutdown", {"shutdown": True})


@method("cancel")
def _cancel(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    target = params.get("request_id", params.get("id"))
    if target is None:
        raise RpcError(-32602, "request_id is required")
    newly = ctx.request_cancel(target)
    return envelope_ok("cancel", {"request_id": target, "cancelled": newly})


@method("environment.probe")
def _environment_probe(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    return envelope_ok("environment.probe", probe_environment())


@method("environment.agents")
def _environment_agents(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..kernel.process import which

    agents = [
        {
            **spec.to_dict(),
            "available": bool(spec.command and which(spec.command)),
        }
        for spec in AGENTS
    ]
    return envelope_ok(
        "environment.agents",
        {"agents": agents, "workspace_mcp": False, "extensions": {}},
    )


@method("agent.status")
def _agent_status(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.agent_management import detect_drift, public_drift

    root = _root_from(params)
    agents = params.get("agents")
    if agents is not None and (
        not isinstance(agents, list) or not all(isinstance(item, str) for item in agents)
    ):
        raise RpcError(-32602, "agents must be a list of agent ids")
    result = public_drift(detect_drift(root, agents))
    return _envelope("agent.status", result)


@method("agent.normalize.plan")
def _agent_normalize_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.agent_management import plan_normalize

    _require_desktop(params, "agent.normalize.plan")
    root = _root_from(params)
    agents = params.get("agents")
    if agents is not None and (
        not isinstance(agents, list) or not all(isinstance(item, str) for item in agents)
    ):
        raise RpcError(-32602, "agents must be a list of agent ids")
    expected = params.get("expected_fingerprint")
    if expected is not None and not isinstance(expected, str):
        raise RpcError(-32602, "expected_fingerprint must be a string")
    result = plan_normalize(root, agents, expected_fingerprint=expected or None)
    return _envelope("agent.normalize.plan", result)


@method("agent.normalize.apply")
def _agent_normalize_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.agent_management import apply_normalize

    _require_desktop(params, "agent.normalize.apply")
    root = _root_from(params)
    plan_id = _require_str(params, "plan_id")
    result = apply_normalize(root, plan_id, confirm=params.get("confirm") is True)
    return _envelope("agent.normalize.apply", result)


@method("project.inspect")
def _project_inspect(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    path = params.get("path")
    if path is not None and not isinstance(path, str):
        raise RpcError(-32602, "path must be a string")
    inspection = onboarding_inspect.inspect_project(Path(path) if path else None)
    result = inspection.to_dict()
    result["extensions"] = {}
    if inspection.blocked:
        return envelope_error(
            "project.inspect",
            [item.message for item in inspection.diagnostics if item.level == "blocked"],
            error_code=inspection.diagnostics[0].code if inspection.diagnostics else "project.blocked",
            status="blocked",
            data=result,
        )
    return envelope_ok("project.inspect", result)


def _root_from(params: dict[str, Any], *, required: bool = True) -> Path:
    value = params.get("path") or params.get("project_root") or params.get("root")
    if value is None:
        if required:
            raise RpcError(-32602, "path (project_root) is required")
        return Path.cwd()
    if not isinstance(value, str):
        raise RpcError(-32602, "path must be a string")
    return Path(value)


@method("project.check")
def _project_check(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    result = onboarding.check_project(root)
    return _envelope("project.check", result)


@method("project.list")
def _project_list(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    paths = params.get("paths")
    if paths is None:
        bindings = federation.list_bindings()
        collected: list[str] = []
        for binding in bindings:
            for unit in binding.get("units", []):
                if unit.get("path") and unit["path"] not in collected:
                    collected.append(unit["path"])
        paths = collected
    if not isinstance(paths, list):
        raise RpcError(-32602, "paths must be a list")
    items = []
    for path in paths:
        if not isinstance(path, str):
            continue
        detected = onboarding.detect(Path(path))
        inspected = onboarding_inspect.inspect_project(path)
        items.append({**inspected.to_dict(), "state": detected.get("state"), "stacks": detected.get("stacks", {}).get("domains", {})})
    return envelope_ok("project.list", {"projects": items})


# onboarding (Desktop channel only)
@method("onboarding.detect")
def _onboarding_detect(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return envelope_ok("onboarding.detect", onboarding.detect(root))


@method("onboarding.plan")
def _onboarding_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "onboarding.plan")
    root = _root_from(params)
    plan_params = dict(params)
    plan_params.pop("path", None)
    plan_params.pop("project_root", None)
    plan_params.pop("channel", None)
    if plan_params.get("preset"):
        preset_data = plan_params.pop("preset")
        try:
            prefill = prefill_from_preset(preset_data) if isinstance(preset_data, dict) else {}
        except PresetError as exc:
            return _blocked("onboarding.plan", exc.code, exc.message)
        plan_params = {**prefill, **plan_params, "gates_config": plan_params.get("gates_config") or prefill.get("gates")}
    result = onboarding.plan_onboarding(root, plan_params)
    return _envelope("onboarding.plan", result)


@method("onboarding.apply")
def _onboarding_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "onboarding.apply")
    root = _root_from(params)
    plan_id = _require_str(params, "plan_id")
    result = onboarding.apply_onboarding(root, plan_id)
    ctx.event("receipt", {"operation": "onboarding.apply", "status": result.get("status")})
    return _envelope("onboarding.apply", result)


@method("onboarding.check")
def _onboarding_check(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return _envelope("onboarding.check", onboarding.check_installation(root))


@method("onboarding.handoff")
def _onboarding_handoff(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return envelope_ok("onboarding.handoff", onboarding.handoff(root, params.get("plan_id")))


@method("onboarding.agent-prompt")
def _onboarding_agent_prompt(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return envelope_ok("onboarding.agent-prompt", onboarding.handoff(root, params.get("plan_id")))


@method("onboarding.state.show")
def _onboarding_state_show(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.onboarding import agent_state as agent_state_mod

    root = _root_from(params)
    try:
        result = agent_state_mod.show(root)
    except agent_state_mod.AgentStateError as exc:
        return _blocked("onboarding.state.show", exc.code, exc.message, data=exc.data)
    return _envelope("onboarding.state.show", result)


@method("onboarding.state.begin")
def _onboarding_state_begin(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.onboarding import agent_state as agent_state_mod

    root = _root_from(params)
    plan_id = params.get("plan_id")
    try:
        result = agent_state_mod.begin(
            root,
            message=str(params.get("message") or ""),
            plan_id=str(plan_id) if isinstance(plan_id, str) and plan_id else None,
            actor=str(params.get("actor") or "agent"),
        )
    except agent_state_mod.AgentStateError as exc:
        return _blocked("onboarding.state.begin", exc.code, exc.message, data=exc.data)
    return _envelope("onboarding.state.begin", result)


@method("onboarding.state.set")
def _onboarding_state_set(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.onboarding import agent_state as agent_state_mod

    root = _root_from(params)
    target = _require_str(params, "state")
    try:
        result = agent_state_mod.transition(
            root,
            target,
            message=str(params.get("message") or ""),
            actor=str(params.get("actor") or "agent"),
        )
    except agent_state_mod.AgentStateError as exc:
        return _blocked("onboarding.state.set", exc.code, exc.message, data=exc.data)
    return _envelope("onboarding.state.set", result)


@method("upgrade.plan")
def _upgrade_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    mode = str(params.get("mode") or "upgrade")
    if mode not in ("upgrade", "reinstall"):
        return _blocked(
            "upgrade.plan",
            "configuration.invalid",
            f"invalid upgrade mode: {mode} (expected upgrade or reinstall)",
        )
    planner = onboarding.plan_reinstall if mode == "reinstall" else onboarding.plan_upgrade
    return _envelope("upgrade.plan", planner(root))


@method("upgrade.apply")
def _upgrade_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    plan_id = _require_str(params, "plan_id")
    mode = str(params.get("mode") or "upgrade")
    if mode not in ("upgrade", "reinstall"):
        return _blocked(
            "upgrade.apply",
            "configuration.invalid",
            f"invalid upgrade mode: {mode} (expected upgrade or reinstall)",
        )
    if params.get("confirm") is not True:
        return _blocked(
            "upgrade.apply",
            "confirmation.required",
            "upgrade.apply requires confirm=true after the upgrade plan has been reviewed",
            data={"plan_id": plan_id, "mode": mode},
        )
    applier = onboarding.apply_reinstall if mode == "reinstall" else onboarding.apply_upgrade
    result = applier(root, plan_id)
    ctx.event("receipt", {"operation": "upgrade.apply", "status": result.get("status")})
    return _envelope("upgrade.apply", result)


@method("preset.validate")
def _preset_validate(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    preset = params.get("preset")
    result = validate_preset(preset)
    data = dict(result)
    if result["ok"]:
        try:
            data["prefill"] = prefill_from_preset(preset)
        except PresetError as exc:
            data = {"ok": False, "errors": [exc.message], "diagnostics": []}
    return _envelope("preset.validate", {**data, "status": "ok" if data.get("ok") else "blocked", "exit_code": 0 if data.get("ok") else 2})


@method("preset.export")
def _preset_export(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    try:
        preset = export_preset(root, name=params.get("name"))
    except PresetError as exc:
        return _blocked("preset.export", exc.code, exc.message)
    return envelope_ok("preset.export", {"preset": preset})


# repair / uninstall
@method("repair.diagnose")
def _repair_diagnose(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return envelope_ok("repair.diagnose", repair_service.diagnose(root))


@method("repair.apply")
def _repair_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    plan_id = _require_str(params, "plan_id")
    return _envelope("repair.apply", repair_service.apply_repair(root, plan_id))


@method("uninstall.plan")
def _uninstall_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    keep = bool(params.get("keep_project_facts", True))
    return _envelope("uninstall.plan", plan_uninstall(root, keep_project_facts=keep))


@method("uninstall.apply")
def _uninstall_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    plan_id = _require_str(params, "plan_id")
    return _envelope("uninstall.apply", apply_uninstall(root, plan_id))


# gates
@method("gates.catalog")
def _gates_catalog(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    group = params.get("group")
    stack = params.get("stack")
    category = params.get("category")
    if group is not None and not isinstance(group, str):
        raise RpcError(-32602, "group must be a string")
    if stack is not None and not isinstance(stack, str):
        raise RpcError(-32602, "stack must be a string")
    if category is not None and not isinstance(category, str):
        raise RpcError(-32602, "category must be a string")
    try:
        data = gates_catalog_data(group=group, stack=stack, category=category)
    except Exception as exc:  # noqa: BLE001
        return envelope_error("gates.catalog", [str(exc)], error_code="gates.catalog-error", status="error")
    return envelope_ok("gates.catalog", data)


@method("gates.detect")
def _gates_detect(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params, required=False)
    return envelope_ok("gates.detect", gates_detect_stacks(root))


@method("gates.explain")
def _gates_explain(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    gate_id = _require_str(params, "gate_id")
    try:
        return envelope_ok("gates.explain", gate_service.explain_gate(gate_id))
    except gate_service.GatesRunError as exc:
        return _blocked("gates.explain", exc.code, exc.message)


@method("gates.status")
def _gates_status(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    legacy = onboarding.migration_required(root)
    if legacy is not None:
        return _blocked("gates.status", legacy.code, legacy.message, diagnostics=[legacy.to_dict()])
    workspace_id = params.get("workspace_id")
    return _envelope(
        "gates.status",
        gate_service.gates_status(
            root, workspace_id=str(workspace_id) if workspace_id else None
        ),
    )


@method("gates.overview")
def _gates_overview(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    workspace_id = params.get("workspace_id")
    return _envelope(
        "gates.overview",
        gate_service.gates_overview(
            root, workspace_id=str(workspace_id) if workspace_id else None
        ),
    )


@method("gates.reports")
def _gates_reports(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return envelope_ok("gates.reports", {"reports": gate_service.list_gate_reports(root)})


@method("gates.report.read")
def _gates_report_read(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    report_path = _require_str(params, "report_path")
    result = gate_service.read_gate_report(root, report_path)
    return _envelope("gates.report.read", result)


@method("gates.global.get")
def _gates_global_get(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    return _envelope("gates.global.get", gate_service.global_gates_get())


@method("gates.global.plan")
def _gates_global_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "gates.global.plan")
    config = params.get("config")
    if not isinstance(config, dict):
        return _blocked("gates.global.plan", "configuration.invalid", "config object is required")
    result = gate_service.global_gates_plan(
        config, reason=str(params.get("reason") or "update global general gates config")
    )
    return _envelope("gates.global.plan", result)


@method("gates.global.apply")
def _gates_global_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "gates.global.apply")
    plan_id = _require_str(params, "plan_id")
    result = gate_service.global_gates_apply(plan_id)
    ctx.event("receipt", {"operation": "gates.global.apply", "status": result.get("status")})
    return _envelope("gates.global.apply", result)


@method("gates.global.approve")
def _gates_global_approve(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "gates.global.approve")
    digest = _require_str(params, "digest")
    approver_id = _require_str(params, "approver_id")
    result = gate_service.approve_global_gate_config(
        digest,
        approver_id,
        requester=str(params.get("requester") or "desktop-user"),
        channel=str(params.get("channel") or "desktop-gui"),
    )
    return _envelope("gates.global.approve", result)


@method("gates.workspace.get")
def _gates_workspace_get(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    return _envelope("gates.workspace.get", gate_service.workspace_gates_get(workspace_id))


@method("gates.workspace.plan")
def _gates_workspace_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "gates.workspace.plan")
    workspace_id = _require_str(params, "workspace_id")
    config = params.get("config")
    if not isinstance(config, dict):
        return _blocked("gates.workspace.plan", "configuration.invalid", "config object is required")
    result = gate_service.workspace_gates_plan(
        workspace_id,
        config,
        reason=str(params.get("reason") or "update workspace default gates config"),
    )
    return _envelope("gates.workspace.plan", result)


@method("gates.workspace.apply")
def _gates_workspace_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "gates.workspace.apply")
    workspace_id = _require_str(params, "workspace_id")
    plan_id = _require_str(params, "plan_id")
    result = gate_service.workspace_gates_apply(workspace_id, plan_id)
    ctx.event("receipt", {"operation": "gates.workspace.apply", "status": result.get("status")})
    return _envelope("gates.workspace.apply", result)


@method("gates.workspace.approve")
def _gates_workspace_approve(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "gates.workspace.approve")
    workspace_id = _require_str(params, "workspace_id")
    digest = _require_str(params, "digest")
    approver_id = _require_str(params, "approver_id")
    result = gate_service.approve_workspace_gate_config(
        workspace_id,
        digest,
        approver_id,
        requester=str(params.get("requester") or "desktop-user"),
        channel=str(params.get("channel") or "desktop-gui"),
    )
    return _envelope("gates.workspace.approve", result)


@method("gates.plan")
def _gates_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    legacy = onboarding.migration_required(root)
    if legacy is not None:
        return _blocked("gates.plan", legacy.code, legacy.message, diagnostics=[legacy.to_dict()])
    config = params.get("config")
    if config is None:
        config = params.get("gates_config")
    if not isinstance(config, dict):
        return _blocked("gates.plan", "configuration.invalid", "config object is required")
    result = gate_service.gates_plan(root, config, reason=str(params.get("reason") or "update gates config"))
    return _envelope("gates.plan", result)


@method("gates.apply")
def _gates_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    plan_id = _require_str(params, "plan_id")
    result = gate_service.gates_apply(root, plan_id)
    ctx.event("receipt", {"operation": "gates.apply", "status": result.get("status")})
    return _envelope("gates.apply", result)


def _gates_run_impl(operation: str, params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    legacy = onboarding.migration_required(root)
    if legacy is not None:
        return _blocked(operation, legacy.code, legacy.message, diagnostics=[legacy.to_dict()])
    stage = str(params.get("stage") or "review")
    tier = str(params.get("tier") or "normal")
    change_id = params.get("change_id")
    workspace_id = params.get("workspace_id")
    request_id = ctx.current_request_id

    def on_progress(payload: dict[str, Any]) -> None:
        ctx.progress(request_id, operation, payload)

    try:
        result = gate_service.gates_run(
            root,
            stage=stage,
            tier=tier,
            change_id=change_id,
            workspace_id=str(workspace_id) if workspace_id else None,
            on_progress=on_progress,
            cancel_check=lambda: ctx.is_cancelled(request_id),
        )
    except GatesRunCancelled as exc:
        return _envelope(
            operation,
            {
                "status": "cancelled",
                "exit_code": 130,
                "error_code": "operation.cancelled",
                "errors": ["gate run cancelled"],
                "partial": exc.partial,
            },
        )
    ctx.event("gates.report", {"operation": operation, "status": result.get("status"), "report_path": result.get("report_path")})
    return _envelope(operation, result)


@method("gates.run")
def _gates_run(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    return _gates_run_impl("gates.run", params, ctx)


@method("gates.watch")
def _gates_watch(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    return _gates_run_impl("gates.watch", params, ctx)


# approval center
@method("approval.config.get")
def _approval_config_get(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    try:
        config = approval_config.load_approval_config(root)
    except ValueError as exc:
        return _blocked("approval.config.get", "approval.config-invalid", str(exc))
    if config is None:
        return envelope_ok("approval.config.get", {"config": None, "default": approval_config.default_approval_config(), "missing": True})
    errors = approval_config.validate_approval_config(config)
    return envelope_ok("approval.config.get", {"config": config, "missing": False, "valid": not errors, "errors": errors, "digest": approval_config.approver_config_digest(config)})


@method("approval.config.plan")
def _approval_config_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "approval.config.plan")
    root = _root_from(params)
    config = params.get("config")
    if not isinstance(config, dict):
        return _blocked("approval.config.plan", "approval.config-invalid", "config object is required")
    plan, diagnostics = approval_config.plan_approval_config(root, config, reason=str(params.get("reason") or "update approval configuration"))
    data = plan.to_dict()
    if plan.blocked:
        return _envelope(
            "approval.config.plan",
            {
                "status": "blocked",
                "exit_code": 2,
                "blocked": True,
                "plan_id": plan.plan_id,
                "plan": data,
                "errors": list(plan.errors),
                "diagnostics": [item.to_dict() for item in diagnostics],
            },
        )
    save_plan(root, plan, operation="approval.config.apply", extra={"config": config})
    return _envelope(
        "approval.config.plan",
        {"status": "preview", "exit_code": 0, "blocked": False, "plan_id": plan.plan_id, "plan": data, "warnings": plan.warnings, "diagnostics": [item.to_dict() for item in diagnostics]},
    )


@method("approval.config.apply")
def _approval_config_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "approval.config.apply")
    root = _root_from(params)
    plan_id = _require_str(params, "plan_id")
    outcome = apply_stored_plan(root, plan_id, operation="approval.config.apply")
    if outcome.get("status") == "ok":
        try:
            config = approval_config.load_approval_config(root)
            digest = approval_config.approver_config_digest(config) if config else None
            outcome["config_digest"] = digest
            outcome["audit"] = {"event": "approval.config.updated", "digest": digest, "plan_id": plan_id}
        except ValueError:
            pass
    return _envelope("approval.config.apply", outcome)


@method("approval.list")
def _approval_list(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return envelope_ok("approval.list", approval_center.list_pending(root))


@method("approval.preview")
def _approval_preview(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    scope = _require_str(params, "scope")
    subject_id = str(params.get("subject_id") or params.get("change_id") or "")
    requester = str(params.get("requester") or "")
    try:
        result = approval_center.preview_approval(
            root,
            scope=scope,
            subject_id=subject_id,
            requester=requester,
            change_id=params.get("change_id"),
            artifacts=params.get("artifacts"),
            digest=params.get("digest"),
        )
    except approval_center.ApprovalError as exc:
        return _blocked("approval.preview", exc.code, exc.message, diagnostics=exc.diagnostics)
    return envelope_ok("approval.preview", result)


@method("approval.apply")
def _approval_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    scope = _require_str(params, "scope")
    subject_id = str(params.get("subject_id") or params.get("change_id") or "")
    approver_id = _require_str(params, "approver_id")
    requester = str(params.get("requester") or "")
    channel = str(params.get("channel") or "")
    try:
        result = approval_center.approve_subject(
            root,
            scope=scope,
            subject_id=subject_id,
            approver_id=approver_id,
            requester=requester,
            channel=channel,
            attestation_method=str(params.get("attestation_method") or params.get("attestation") or "local-confirm"),
            change_id=params.get("change_id"),
            artifacts=params.get("artifacts"),
            expected_digest=params.get("expected_digest"),
            digest=params.get("digest"),
            subject_extra=params.get("subject"),
        )
    except approval_center.ApprovalError as exc:
        return _blocked("approval.apply", exc.code, exc.message, diagnostics=exc.diagnostics)
    ctx.event("approval.updated", {"scope": scope, "subject_id": subject_id, "approval_id": result["record"]["approval_id"]})
    return envelope_ok("approval.apply", result)


# git
@method("git.status")
def _git_status(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    repo = _require_str(params, "repo")
    return _envelope("git.status", gitops.git_status(repo))


@method("git.diff")
def _git_diff(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    repo = _require_str(params, "repo")
    files = params.get("files")
    if files is not None and not isinstance(files, list):
        raise RpcError(-32602, "files must be a list")
    return _envelope("git.diff", gitops.git_diff(repo, files=files, staged=bool(params.get("staged", False))))


@method("git.commit")
def _git_commit(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    repo = _require_str(params, "repo")
    files = params.get("files")
    if not isinstance(files, list):
        raise RpcError(-32602, "files must be a list")
    message = _require_str(params, "message")
    result = gitops.git_commit(repo, files=files, message=message)
    ctx.event("receipt", {"operation": "git.commit", "status": result.get("status"), "repo": repo})
    return _envelope("git.commit", result)


@method("git.commit-many")
def _git_commit_many(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    repositories = params.get("repositories")
    if not isinstance(repositories, list):
        raise RpcError(-32602, "repositories must be a list")
    return _envelope("git.commit-many", gitops.commit_many(repositories))


@method("workspace.commit-summary")
def _workspace_commit_summary(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    return _envelope("workspace.commit-summary", federation.board_commit_summary(workspace_id))


# migration
@method("migration.preflight")
def _migration_preflight(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return _envelope("migration.preflight", migration.preflight(root))


@method("migration.plan")
def _migration_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "migration.plan")
    root = _root_from(params)
    result = migration.plan_migration(root, confirmations=params.get("confirmations"), primary=bool(params.get("primary", True)), agent=params.get("agent"))
    return _envelope("migration.plan", result)


@method("migration.apply")
def _migration_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "migration.apply")
    root = _root_from(params)
    plan_id = _require_str(params, "plan_id")
    result = migration.apply_migration(root, plan_id)
    ctx.event("receipt", {"operation": "migration.apply", "status": result.get("status")})
    return _envelope("migration.apply", result)


@method("migration.rollback")
def _migration_rollback(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "migration.rollback")
    root = _root_from(params)
    backup_id = _require_str(params, "backup_id")
    return _envelope("migration.rollback", migration.rollback_migration(root, backup_id))


# backups
@method("backup.list")
def _backup_list(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return envelope_ok("backup.list", {"backups": list_backups(root)})


@method("backup.restore")
def _backup_restore(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    backup_id = _require_str(params, "backup_id")
    try:
        restored = restore_backup(root, backup_id)
    except FileNotFoundError as exc:
        return _blocked("backup.restore", "backup.not-found", str(exc))
    except Exception as exc:  # noqa: BLE001
        return _blocked("backup.restore", "operation.error", str(exc))
    ctx.event("receipt", {"operation": "backup.restore", "backup_id": backup_id, "status": "ok"})
    return envelope_ok("backup.restore", restored)


# workspace federation
@method("workspace.list")
def _workspace_list(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = params.get("path")
    return envelope_ok("workspace.list", federation.list_workspaces(root))


@method("workspace.get")
def _workspace_get(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    return _envelope("workspace.get", federation.get_workspace(workspace_id))


@method("workspace.validate")
def _workspace_validate(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = params.get("workspace_id")
    binding = params.get("binding")
    if binding is not None and not isinstance(binding, dict):
        raise RpcError(-32602, "binding must be an object")
    return _envelope("workspace.validate", federation.validate_workspace(workspace_id, binding=binding))


@method("workspace.create")
def _workspace_create(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    name = str(params.get("name") or workspace_id)
    primary_unit_id = _require_str(params, "primary_unit_id")
    units = params.get("units")
    if not isinstance(units, list):
        raise RpcError(-32602, "units must be a list")
    return _envelope("workspace.create", federation.create_workspace(workspace_id, name, primary_unit_id, units, generate_briefs=bool(params.get("generate_briefs", True))))


@method("workspace.update")
def _workspace_update(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    return _envelope("workspace.update", federation.update_workspace(workspace_id, name=params.get("name"), units=params.get("units")))


@method("workspace.remove")
def _workspace_remove(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    return _envelope("workspace.remove", federation.remove_workspace(workspace_id))


@method("workspace.relink")
def _workspace_relink(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    unit_id = _require_str(params, "unit_id")
    new_path = _require_str(params, "path")
    result = federation.relink_workspace(workspace_id, unit_id, new_path)
    if not result.get("ok"):
        return _blocked("workspace.relink", (result.get("diagnostics") or [{}])[0].get("code", "workspace.path-missing"), "; ".join(result.get("errors") or ["relink failed"]), diagnostics=result.get("diagnostics"))
    return envelope_ok("workspace.relink", result)


@method("workspace.apply-binding")
def _workspace_apply_binding(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    _require_desktop(params, "workspace.apply-binding")
    binding = params.get("binding")
    if not isinstance(binding, dict):
        raise RpcError(-32602, "binding must be an object")
    return _envelope("workspace.apply-binding", federation.apply_binding(binding))


@method("workspace.brief")
def _workspace_brief(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    return _envelope("workspace.brief", federation.workspace_brief(workspace_id, root=params.get("path")))


@method("workspace.status")
def _workspace_status(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    return _envelope("workspace.status", federation.workspace_status(workspace_id))


@method("workspace.verify")
def _workspace_verify(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    return _envelope("workspace.verify", federation.workspace_verify(workspace_id))


@method("workspace.compat")
def _workspace_compat(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    from ..engine.federation.compat import check_workspace_compat

    result = check_workspace_compat(workspace_id)
    return _envelope("workspace.compat", {"status": "ok" if result["ok"] else "blocked", "exit_code": 0 if result["ok"] else 2, **result})


@method("workspace.graph")
def _workspace_graph(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    return _envelope("workspace.graph", federation.workspace_graph(workspace_id))


@method("workspace.run-gates")
def _workspace_run_gates(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    request_id = ctx.current_request_id
    try:
        result = board_run_gates(
            workspace_id,
            stage=str(params.get("stage") or "review"),
            tier=str(params.get("tier") or "normal"),
            on_progress=lambda payload: ctx.progress(request_id, "workspace.run-gates", payload),
            cancel_check=lambda: ctx.is_cancelled(request_id),
        )
    except GatesRunCancelled as exc:
        return _envelope(
            "workspace.run-gates",
            {"status": "cancelled", "exit_code": 130, "error_code": "operation.cancelled", "errors": ["workspace gate run cancelled"], "partial": exc.partial},
        )
    return _envelope("workspace.run-gates", result)


@method("workspace.board")
def _workspace_board(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    result = board(
        workspace_id,
        page=int(params.get("page", 1)),
        page_size=int(params.get("page_size", 50)),
        force_refresh=bool(params.get("force_refresh", False)),
    )
    if result.get("status") == "ok":
        return envelope_ok("workspace.board", result.get("data"))
    return _envelope("workspace.board", result)


@method("workspace.set-primary")
def _workspace_set_primary(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    new_primary = _require_str(params, "primary_unit_id")
    return _envelope("workspace.set-primary", federation.set_primary_plan(workspace_id, new_primary))


@method("workspace.set-primary.apply")
def _workspace_set_primary_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    plan_id = _require_str(params, "plan_id")
    return _envelope("workspace.set-primary.apply", federation.set_primary_apply(workspace_id, plan_id))


@method("workspace.set-membership")
def _workspace_set_membership(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    path = _require_str(params, "path")
    action = str(params.get("action") or "add")
    if action == "remove":
        unit_id = _require_str(params, "unit_id")
        return _envelope("workspace.set-membership", federation.remove_member_plan(workspace_id, unit_id, new_primary_unit_id=params.get("new_primary_unit_id")))
    return _envelope(
        "workspace.set-membership",
        federation.add_member_plan(workspace_id, path, primary=params.get("primary"), unit_id=params.get("unit_id"), unit_kind=params.get("unit_kind"), agent=params.get("agent")),
    )


@method("workspace.set-membership.apply")
def _workspace_set_membership_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    plan_id = _require_str(params, "plan_id")
    action = str(params.get("action") or "add")
    if action == "remove":
        return _envelope("workspace.set-membership.apply", federation.apply_remove_member(workspace_id, plan_id))
    path = _require_str(params, "path")
    return _envelope("workspace.set-membership.apply", federation.apply_member_plan(workspace_id, path, plan_id))


@method("workspace.session-config")
def _workspace_session_config(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    workspace_id = _require_str(params, "workspace_id")
    result = federation.build_session(workspace_id, root=params.get("path"))
    return _envelope("workspace.session-config", result)


@method("workspace.guard")
def _workspace_guard(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    target = _require_str(params, "path")
    result = guard_path(target, session_root=params.get("session_root"), env=params.get("env"))
    return _envelope("workspace.guard", result)


# lifecycle
@method("lifecycle.status")
def _lifecycle_status(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return _envelope("lifecycle.status", onboarding.check_project(root))


@method("lifecycle.changes")
def _lifecycle_changes(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    changes_dir = root / "openspec" / "changes"
    items = []
    if changes_dir.is_dir():
        for change in sorted(changes_dir.iterdir()):
            if not change.is_dir() or change.name == "archive":
                continue
            governance = change / "governance.json"
            governance_data: dict[str, Any] | None = None
            if governance.is_file():
                try:
                    governance_data = json.loads(governance.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    governance_data = None
            items.append({"change_id": change.name, "has_proposal": (change / "proposal.md").is_file(), "has_design": (change / "design.md").is_file(), "has_tasks": (change / "tasks.md").is_file(), "governance": governance_data})
    return envelope_ok("lifecycle.changes", {"changes": items})


@method("lifecycle.change")
def _lifecycle_change(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    change_id = _require_str(params, "change_id")
    validation = validate_governance_change(root, change_id)
    return envelope_ok("lifecycle.change", validation)


@method("lifecycle.evidence")
def _lifecycle_evidence(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    change_id = _require_str(params, "change_id")
    path = params.get("file") or "gates-review.json"
    if not isinstance(path, str) or ".." in path or path.startswith("/") or "\\" in path:
        raise RpcError(-32602, "file must be a safe relative name")
    target = root / "openspec" / "changes" / change_id / "evidence" / path
    if not target.is_file():
        return _blocked("lifecycle.evidence", "spec.missing", f"evidence not found: {path}")
    try:
        payload = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return _blocked("lifecycle.evidence", "configuration.invalid", str(exc))
    return envelope_ok("lifecycle.evidence", {"path": target.relative_to(root).as_posix(), "evidence": payload})


@method("lifecycle.check-phase")
def _lifecycle_check_phase(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    change_id = _require_str(params, "change_id")
    phase = _require_str(params, "phase")
    result = lifecycle.check_phase(root, change_id, phase, tier=params.get("tier"))
    return _envelope("lifecycle.check-phase", {**result, "status": "ok" if result["ok"] else "blocked"})


@method("lifecycle.requirement.overview")
def _lifecycle_requirement_overview(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    root = _root_from(params)
    return _envelope(
        "lifecycle.requirement.overview",
        lifecycle_service.requirement_overview(root, workspace_id=params.get("workspace_id")),
    )


@method("lifecycle.requirement.draft")
def _lifecycle_requirement_draft(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    root = _root_from(params)
    members = params.get("member_paths")
    if members is not None and not isinstance(members, list):
        raise RpcError(-32602, "member_paths must be a list")
    draft = {
        key: params[key]
        for key in (
            "change_id",
            "description",
            "goal",
            "summary",
            "profile",
            "workspace_id",
            "member_paths",
        )
        if key in params and params[key] is not None
    }
    result = lifecycle_service.validate_requirement_draft(
        root,
        draft,
        workspace_id=params.get("workspace_id")
        if isinstance(params.get("workspace_id"), str)
        else None,
    )
    return _envelope("lifecycle.requirement.draft", result)


@method("lifecycle.requirement.create")
def _lifecycle_requirement_create(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    _require_desktop(params, "lifecycle.requirement.create")
    root = _root_from(params)
    change_id = _require_str(params, "change_id")
    members = params.get("member_paths")
    if members is not None and not isinstance(members, list):
        raise RpcError(-32602, "member_paths must be a list")
    profile = params.get("profile")
    result = lifecycle_service.create_requirement(
        root,
        change_id,
        [str(item) for item in (members or [])],
        schema=str(params.get("schema") or "harness-engineering"),
        description=params.get("description"),
        goal=params.get("goal") if isinstance(params.get("goal"), str) else None,
        workspace_id=params.get("workspace_id"),
        profile=profile if isinstance(profile, str) else None,
    )
    return _envelope("lifecycle.requirement.create", result)


@method("lifecycle.requirement.workflow-plan")
def _lifecycle_requirement_workflow_plan(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    _require_desktop(params, "lifecycle.requirement.workflow-plan")
    root = _root_from(params)
    requirement_id = _require_str(params, "requirement_id")
    target_profile = _require_str(params, "target_profile")
    result = lifecycle_service.plan_workflow_upgrade(
        root,
        requirement_id,
        target_profile,
        workspace_id=params.get("workspace_id"),
    )
    return _envelope("lifecycle.requirement.workflow-plan", result)


@method("lifecycle.requirement.workflow-apply")
def _lifecycle_requirement_workflow_apply(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    _require_desktop(params, "lifecycle.requirement.workflow-apply")
    root = _root_from(params)
    plan_id = _require_str(params, "plan_id")
    result = lifecycle_service.apply_workflow_upgrade(root, plan_id)
    return _envelope("lifecycle.requirement.workflow-apply", result)


@method("lifecycle.workflow-profile")
def _lifecycle_workflow_profile(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    root = _root_from(params)
    result = lifecycle_service.workflow_profile_info(
        root,
        change_id=params.get("change_id"),
        workspace_id=params.get("workspace_id"),
    )
    return _envelope("lifecycle.workflow-profile", result)


@method("lifecycle.requirement.validate")
def _lifecycle_requirement_validate(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    root = _root_from(params)
    requirement_id = _require_str(params, "requirement_id")
    result = lifecycle_service.validate_requirement(
        root, requirement_id, workspace_id=params.get("workspace_id")
    )
    return _envelope("lifecycle.requirement.validate", result)


@method("lifecycle.requirement.check-phase")
def _lifecycle_requirement_check_phase(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    root = _root_from(params)
    requirement_id = _require_str(params, "requirement_id")
    phase = _require_str(params, "phase")
    result = lifecycle_service.check_requirement_phase(
        root,
        requirement_id,
        phase,
        tier=params.get("tier"),
        workspace_id=params.get("workspace_id"),
    )
    return _envelope("lifecycle.requirement.check-phase", result)


@method("lifecycle.requirement.run-gates")
def _lifecycle_requirement_run_gates(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    root = _root_from(params)
    requirement_id = _require_str(params, "requirement_id")
    raw_tier = params.get("tier")
    result = lifecycle_service.run_requirement_gates(
        root,
        requirement_id,
        stage=str(params.get("stage") or "review"),
        tier=str(raw_tier) if raw_tier not in (None, "") else None,
        workspace_id=params.get("workspace_id"),
    )
    return _envelope("lifecycle.requirement.run-gates", result)


@method("lifecycle.requirement.archive")
def _lifecycle_requirement_archive(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    from ..engine.lifecycle import service as lifecycle_service

    root = _root_from(params)
    requirement_id = _require_str(params, "requirement_id")
    result = lifecycle_service.archive_requirement(
        root,
        requirement_id,
        confirm=params.get("confirm") is True,
        workspace_id=params.get("workspace_id"),
    )
    return _envelope("lifecycle.requirement.archive", result)


# receipts / diagnostics / support
@method("receipts.list")
def _receipts_list(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    directory = root / ".hek" / "state" / "receipts"
    items = []
    if directory.is_dir():
        for path in sorted(directory.glob("*.json"), reverse=True)[: int(params.get("limit", 50))]:
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            items.append({"file": path.name, "operation": payload.get("operation"), "status": payload.get("status"), "generated_at": payload.get("generated_at"), "plan_id": payload.get("plan_id")})
    return envelope_ok("receipts.list", {"receipts": items})


@method("receipts.read")
def _receipts_read(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    name = _require_str(params, "file")
    if "/" in name or "\\" in name or ".." in name:
        raise RpcError(-32602, "invalid receipt file")
    target = root / ".hek" / "state" / "receipts" / name
    if not target.is_file():
        return _blocked("receipts.read", "operation.not-found", f"receipt not found: {name}")
    return envelope_ok("receipts.read", json.loads(target.read_text(encoding="utf-8")))


@method("operations.list")
def _operations_list(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    return envelope_ok("operations.list", {"operations": read_operations(root, limit=int(params.get("limit", 100)))})


@method("support.export")
def _support_export(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    root = _root_from(params)
    output = params.get("output")
    result = export_support_bundle(root, output)
    return envelope_ok("support.export", {k: v for k, v in result.items() if k != "manifest"})


@method("approval.legacy-env")
def _approval_legacy_env(params: dict[str, Any], ctx: ServerContext) -> dict[str, Any]:
    return envelope_ok("approval.legacy-env", legacy_env_validation())


# ── transport ───────────────────────────────────────────────────────────────
def _error_response(request_id: Any, code: int, message: str, data: Any = None) -> dict[str, Any]:
    err: dict[str, Any] = {"code": code, "message": message}
    if data is not None:
        err["data"] = data
    return {"jsonrpc": JSONRPC, "id": request_id, "error": err}


def handle_message(message: Any, *, context: ServerContext | None = None, request_id: Any = None) -> dict[str, Any] | None:
    if not isinstance(message, dict):
        return _error_response(None, -32600, "Invalid Request")
    jsonrpc_id = message.get("id")
    if message.get("jsonrpc") != JSONRPC or not isinstance(message.get("method"), str):
        return _error_response(jsonrpc_id, -32600, "Invalid Request")
    method_name = message["method"]
    is_notification = "id" not in message
    handler = HANDLERS.get(method_name)
    if handler is None:
        response = _error_response(jsonrpc_id, -32601, f"Method not found: {method_name}")
        return None if is_notification else response
    ctx = context or ServerContext()
    previous_request = ctx.current_request_id
    previous_method = ctx.current_method
    ctx.current_request_id = jsonrpc_id if jsonrpc_id is not None else request_id
    ctx.current_method = method_name
    started = time.monotonic()
    try:
        params = _require_params(message.get("params"))
        result = handler(params, ctx)
    except RpcError as exc:
        response = _error_response(jsonrpc_id, exc.code, exc.message, exc.data)
    except ContractError as exc:
        response = _error_response(jsonrpc_id, -32603, str(exc))
    except Exception as exc:  # noqa: BLE001 - protocol boundary must not crash
        response = _error_response(jsonrpc_id, -32603, f"Internal error: {exc}")
    else:
        response = {"jsonrpc": JSONRPC, "id": jsonrpc_id, "result": result}
        if isinstance(result, dict):
            root = None
            try:
                raw_params = message.get("params") if isinstance(message.get("params"), dict) else {}
                if isinstance(raw_params.get("path"), str) and Path(raw_params["path"]).is_dir():
                    root = raw_params["path"]
            except OSError:
                root = None
            oplog.record_operation(
                root,
                operation=method_name,
                request_id=jsonrpc_id,
                status=result.get("status", "ok"),
                error_code=result.get("error_code"),
                duration_ms=int((time.monotonic() - started) * 1000),
                results=result.get("data", {}).get("results") if isinstance(result.get("data"), dict) else None,
                diagnostics=result.get("data", {}).get("diagnostics") if isinstance(result.get("data"), dict) else None,
            )
    finally:
        ctx.current_request_id = previous_request
        ctx.current_method = previous_method
    return None if is_notification else response


def serve_stdio(
    in_stream: TextIO | None = None,
    out_stream: TextIO | None = None,
) -> int:
    """Serve newline-delimited JSON-RPC until EOF or shutdown.

    Requests run sequentially on a worker thread so ``cancel`` notifications can
    be processed immediately by the reader loop while a long operation runs.
    """
    reader = in_stream or sys.stdin
    writer = out_stream or sys.stdout
    write_lock = threading.Lock()

    def write_line(payload: dict[str, Any]) -> None:
        with write_lock:
            writer.write(json.dumps(payload, ensure_ascii=False) + "\n")
            writer.flush()

    ctx = ServerContext(writer=write_line)
    work: "queue.Queue[Any]" = queue.Queue()
    sentinel = object()

    def worker() -> None:
        while True:
            item = work.get()
            if item is sentinel:
                return
            message = item
            raw_id = message.get("id") if isinstance(message, dict) else None
            if isinstance(message, list):
                responses = [r for r in (handle_message(entry, context=ctx) for entry in message) if r is not None]
                if responses:
                    write_line(responses)  # type: ignore[arg-type]
                else:
                    write_line(responses)  # type: ignore[arg-type]
                continue
            response = handle_message(message, context=ctx)
            if raw_id is not None:
                ctx.clear_request(raw_id)
            if response is None:
                continue
            write_line(response)

    thread = threading.Thread(target=worker, name="hek-rpc-worker", daemon=True)
    thread.start()
    for raw in reader:
        line = raw.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError as exc:
            write_line(_error_response(None, -32700, f"Parse error: {exc}"))
            continue
        # Handle cancellation inline so it can interrupt the running worker task.
        if isinstance(message, dict) and message.get("method") in ("cancel", "$/cancelRequest"):
            try:
                params = _require_params(message.get("params"))
                target = params.get("request_id", params.get("id"))
                ctx.request_cancel(target)
                if "id" in message:
                    write_line({"jsonrpc": JSONRPC, "id": message.get("id"), "result": envelope_ok("cancel", {"request_id": target, "cancelled": True})})
            except RpcError as exc:
                write_line(_error_response(message.get("id"), exc.code, exc.message))
            continue
        work.put(message)
        if ctx.shutdown:
            break
    work.put(sentinel)
    thread.join(timeout=30)
    return 0


def methods() -> list[str]:
    return sorted(HANDLERS)


__all__ = ["HANDLERS", "RpcError", "ServerContext", "handle_message", "methods", "serve_stdio"]
