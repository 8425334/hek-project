"""HEK MCP tool registry: thin, schema-typed adapters over Core engines.

Every tool returns the same ``api-envelope.v1`` dict used by the CLI and the
JSON-RPC API (``status``, ``data``, ``errors``, ``error_code``, ``exit_code``),
so agents see identical diagnostics regardless of transport.

Trust boundaries are preserved:

* HEK initialization/apply stays Desktop-GUI only: the MCP server can detect,
  preview plans, check installation and drive the onboarding state machine,
  but ``onboarding.plan``/``onboarding.apply`` are not exposed.
* Upgrade/reinstall plans are bound via a stored ``plan_id``; ``upgrade.apply``
  requires an explicit ``confirm: true`` flag after the plan was reviewed.
* Approvals remain Desktop GUI only and are exposed as read/preview tools.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from .. import KIT_VERSION
from ..api.envelope import error as envelope_error
from ..api.envelope import ok as envelope_ok
from ..api.server import HANDLERS, RpcError, ServerContext
from ..kernel.versioning import read_version

ToolHandler = Callable[[dict[str, Any]], dict[str, Any]]

_SPECS: list[dict[str, Any]] = []
_HANDLERS: dict[str, ToolHandler] = {}

_PATH = {
    "type": "string",
    "description": "Absolute path to the project/repository root.",
}
_WORKSPACE_ID = {
    "type": "string",
    "description": "HEK workspace id.",
}
_MESSAGE = {
    "type": "string",
    "description": "Human-readable progress or failure message.",
}
_TIER = {
    "type": "string",
    "enum": ["fast", "normal", "deep"],
    "description": "Gate tier (fast, normal or deep).",
}
_STAGE = {
    "type": "string",
    "enum": ["EXPLORE", "PROPOSE", "DESIGN", "EXECUTE", "REVIEW", "SYNC", "ARCHIVE"],
    "description": "Lifecycle phase / gate stage.",
}


def _register(
    name: str,
    description: str,
    properties: dict[str, Any],
    required: list[str] | None = None,
    *,
    operation: str | None = None,
    handler: ToolHandler | None = None,
) -> None:
    schema: dict[str, Any] = {"type": "object", "properties": properties}
    if required:
        schema["required"] = list(required)
    _SPECS.append({"name": name, "description": description, "inputSchema": schema})
    if handler is None:
        if not operation:
            raise ValueError(f"tool {name} needs an operation or handler")

        def _op_handler(arguments: dict[str, Any], _operation: str = operation) -> dict[str, Any]:
            return _call_operation(_operation, arguments)

        handler = _op_handler
    _HANDLERS[name] = handler


def _call_operation(operation: str, params: dict[str, Any]) -> dict[str, Any]:
    handler = HANDLERS.get(operation)
    if handler is None:
        return envelope_error(
            operation,
            f"operation is not available: {operation}",
            error_code="operation.not-found",
        )
    try:
        result = handler(dict(params), ServerContext())
    except RpcError as exc:
        return envelope_error(
            operation,
            exc.message,
            error_code="operation.error",
            data={"rpc_code": exc.code, "rpc_data": exc.data},
        )
    except Exception as exc:  # noqa: BLE001 - tool boundary must not crash the server
        return envelope_error(operation, str(exc) or "operation failed")
    if isinstance(result, dict):
        return result
    return envelope_ok(operation, result)


# ── custom handlers ─────────────────────────────────────────────────────────
def _onboarding_plan_preview(arguments: dict[str, Any]) -> dict[str, Any]:
    """Pure, side-effect-free preview of an install/upgrade/reinstall plan."""
    raw_path = arguments.get("path") or arguments.get("project_root")
    if not isinstance(raw_path, str) or not raw_path:
        return envelope_error("onboarding.plan-preview", "path is required")
    mode = str(arguments.get("mode") or "onboarding")
    if mode not in ("onboarding", "upgrade", "reinstall"):
        return envelope_error(
            "onboarding.plan-preview",
            f"invalid mode: {mode} (expected onboarding, upgrade or reinstall)",
        )
    from ..engine.onboarding import service as onboarding

    root = Path(raw_path).resolve()
    params = {
        key: value
        for key, value in arguments.items()
        if key not in ("path", "project_root", "root", "mode")
    }
    try:
        plan, diagnostics = onboarding.build_plan(root, params, mode=mode)
    except Exception as exc:  # noqa: BLE001
        return envelope_error("onboarding.plan-preview", str(exc) or "plan preview failed")
    version_file = root / ".hek" / "VERSION"
    installed_version = read_version(version_file) if version_file.is_file() else None
    blocked = bool(plan.blocked)
    data = {
        "status": "blocked" if blocked else "preview",
        "blocked": blocked,
        "mode": mode,
        "plan": plan.to_dict(),
        "diagnostics": [item.to_dict() for item in diagnostics],
        "errors": list(plan.errors),
        "installed_version": installed_version,
        "kit_version": KIT_VERSION,
        "writes": False,
        "note": (
            "Preview only: no files or plans were written. HEK onboarding/initialization "
            "apply is Desktop GUI only; upgrade/reinstall use hek_upgrade_plan followed by "
            "hek_upgrade_apply with confirm=true."
        ),
    }
    return envelope_ok(
        "onboarding.plan-preview",
        data,
        status="blocked" if blocked else "preview",
        exit_code=2 if blocked else 0,
    )


def _repair_apply(arguments: dict[str, Any]) -> dict[str, Any]:
    raw_path = arguments.get("path") or arguments.get("project_root")
    plan_id = arguments.get("plan_id")
    if not isinstance(raw_path, str) or not raw_path:
        return envelope_error("repair.apply", "path is required")
    if not isinstance(plan_id, str) or not plan_id:
        return envelope_error("repair.apply", "plan_id is required")
    if arguments.get("confirm") is not True:
        return envelope_error(
            "repair.apply",
            "repair.apply requires confirm=true after hek_repair_diagnose findings were reviewed",
            error_code="confirmation.required",
            status="blocked",
            exit_code=2,
            data={"plan_id": plan_id},
        )
    return _call_operation("repair.apply", {"path": raw_path, "plan_id": plan_id})


def _desktop_request_error(operation: str, exc: Exception) -> dict[str, Any]:
    code = getattr(exc, "code", "request.error")
    message = getattr(exc, "message", str(exc)) or "request failed"
    return envelope_error(operation, message, error_code=str(code), status="blocked", exit_code=2)


def _request_install(arguments: dict[str, Any]) -> dict[str, Any]:
    from ..engine import desktop_requests

    raw_path = arguments.get("path") or arguments.get("project_root")
    if not isinstance(raw_path, str) or not raw_path:
        return envelope_error("desktop.request.install", "path is required")
    params = {
        key: value
        for key, value in arguments.items()
        if key in ("agent", "tier", "unit_id", "workspace_id", "primary", "project_facts")
    }
    try:
        record = desktop_requests.create_request(
            Path(raw_path),
            "onboarding.install",
            params,
            requester=str(arguments.get("requester") or "mcp-agent"),
        )
    except desktop_requests.RequestError as exc:
        return _desktop_request_error("desktop.request.install", exc)
    except Exception as exc:  # noqa: BLE001
        return _desktop_request_error("desktop.request.install", exc)
    return envelope_ok(
        "desktop.request.install",
        {
            **record,
            "next": (
                "HEK onboarding apply is Desktop GUI only. Ask the user to review and confirm "
                "this request in HEK Desktop, then poll hek_desktop_request_status."
            ),
        },
    )


def _request_approval(arguments: dict[str, Any]) -> dict[str, Any]:
    from ..engine import desktop_requests

    raw_path = arguments.get("path") or arguments.get("project_root")
    if not isinstance(raw_path, str) or not raw_path:
        return envelope_error("desktop.request.approval", "path is required")
    params = {
        key: value
        for key, value in arguments.items()
        if key in ("scope", "change_id", "subject_id", "requester", "reason")
    }
    if "requester" not in params and isinstance(arguments.get("agent"), str):
        params["requester"] = arguments["agent"]
    try:
        record = desktop_requests.create_request(
            Path(raw_path),
            "approval.apply",
            params,
            requester=str(arguments.get("requester") or arguments.get("agent") or "mcp-agent"),
        )
    except desktop_requests.RequestError as exc:
        return _desktop_request_error("desktop.request.approval", exc)
    except Exception as exc:  # noqa: BLE001
        return _desktop_request_error("desktop.request.approval", exc)
    return envelope_ok(
        "desktop.request.approval",
        {
            **record,
            "next": (
                "Approvals are decided in Desktop GUI only. Ask the user to confirm this approval "
                "in HEK Desktop, then poll hek_desktop_request_status."
            ),
        },
    )


def _ask_user(arguments: dict[str, Any]) -> dict[str, Any]:
    from ..engine import desktop_requests

    raw_path = arguments.get("path") or arguments.get("project_root")
    if not isinstance(raw_path, str) or not raw_path:
        return envelope_error("desktop.request.user-prompt", "path is required")
    params = {
        key: value
        for key, value in arguments.items()
        if key
        in (
            "kind",
            "title",
            "message",
            "options",
            "min_selected",
            "max_selected",
            "timeout_seconds",
        )
    }
    try:
        record = desktop_requests.create_request(
            Path(raw_path),
            "user.prompt",
            params,
            requester=str(arguments.get("requester") or "mcp-agent"),
            session_id=os.environ.get("HEK_DESKTOP_SESSION_ID"),
            session_token=os.environ.get("HEK_DESKTOP_SESSION_TOKEN"),
        )
    except desktop_requests.RequestError as exc:
        return _desktop_request_error("desktop.request.user-prompt", exc)
    except Exception as exc:  # noqa: BLE001
        return _desktop_request_error("desktop.request.user-prompt", exc)
    return envelope_ok(
        "desktop.request.user-prompt",
        {
            **record,
            "next": (
                "Ask the user to answer this choice in HEK Desktop, then poll "
                "hek_desktop_request_status with request_id until status is "
                "answered, cancelled, expired or failed."
            ),
        },
    )


def _agent_reply(arguments: dict[str, Any]) -> dict[str, Any]:
    from ..engine import desktop_requests

    raw_path = arguments.get("path") or arguments.get("project_root")
    if raw_path is None or (isinstance(raw_path, str) and not raw_path.strip()):
        raw_path = os.getcwd()
    if not isinstance(raw_path, str) or not raw_path.strip():
        return envelope_error("agent.reply", "path is required")
    text = arguments.get("text")
    if not isinstance(text, str) or not text.strip():
        return _desktop_request_error(
            "agent.reply",
            desktop_requests.RequestError(
                "request.params-invalid", "text must be a non-empty string"
            ),
        )
    try:
        record = desktop_requests.publish_agent_reply(
            Path(raw_path),
            text,
            session_id=os.environ.get("HEK_DESKTOP_SESSION_ID"),
            session_token=os.environ.get("HEK_DESKTOP_SESSION_TOKEN"),
            requester=str(arguments.get("requester") or "mcp-agent"),
        )
    except desktop_requests.RequestError as exc:
        return _desktop_request_error("agent.reply", exc)
    except Exception as exc:  # noqa: BLE001
        return _desktop_request_error("agent.reply", exc)
    return envelope_ok(
        "agent.reply",
        {
            **record,
            "next": (
                "Final answer delivered to HEK Desktop. Finish your response now; "
                "call hek_agent_reply once per turn."
            ),
        },
    )


def _propose_requirement(arguments: dict[str, Any]) -> dict[str, Any]:
    from ..engine import desktop_requests
    from ..engine.lifecycle import service as lifecycle_service

    raw_path = arguments.get("path") or arguments.get("project_root")
    if not isinstance(raw_path, str) or not raw_path:
        return envelope_error("requirement.propose", "path is required")
    draft_keys = (
        "change_id",
        "description",
        "goal",
        "summary",
        "profile",
        "workspace_id",
        "member_paths",
    )
    params = {key: arguments[key] for key in draft_keys if key in arguments and arguments[key] is not None}
    validated = lifecycle_service.validate_requirement_draft(
        Path(raw_path),
        dict(params),
        workspace_id=params.get("workspace_id")
        if isinstance(params.get("workspace_id"), str)
        else None,
    )
    if validated.get("status") != "ok":
        messages = list(validated.get("errors") or [])
        if not messages:
            messages = [str(validated.get("error_code") or "requirement draft is blocked")]
        return envelope_error(
            "requirement.propose",
            messages,
            error_code=str(validated.get("error_code") or "requirement.draft-invalid"),
            status="blocked",
            exit_code=2,
            data=validated,
        )
    try:
        record = desktop_requests.create_request(
            Path(raw_path),
            "requirement.draft",
            params,
            requester=str(arguments.get("requester") or "mcp-agent"),
            session_id=os.environ.get("HEK_DESKTOP_SESSION_ID"),
            session_token=os.environ.get("HEK_DESKTOP_SESSION_TOKEN"),
        )
    except desktop_requests.RequestError as exc:
        return _desktop_request_error("requirement.propose", exc)
    except Exception as exc:  # noqa: BLE001
        return _desktop_request_error("requirement.propose", exc)
    return envelope_ok(
        "requirement.propose",
        {
            **record,
            "validation": {
                "change_id": validated.get("change_id"),
                "mode": validated.get("mode"),
                "effective_schema": validated.get("effective_schema"),
                "profile": validated.get("profile"),
                "coordinator": validated.get("coordinator"),
                "member_changes": validated.get("member_changes") or [],
            },
            "next": (
                "Draft submitted to HEK Desktop for user confirmation. It is NOT created yet. "
                "Ask the user to review and confirm the draft in the Desktop creation page, then "
                "poll hek_desktop_request_status until status is approved, rejected or cancelled."
            ),
        },
    )


def _request_status(arguments: dict[str, Any]) -> dict[str, Any]:
    from ..engine import desktop_requests

    raw_path = arguments.get("path") or arguments.get("project_root")
    request_id = arguments.get("request_id")
    if not isinstance(raw_path, str) or not raw_path:
        return envelope_error("desktop.request.status", "path is required")
    if not isinstance(request_id, str) or not request_id:
        return envelope_error("desktop.request.status", "request_id is required")
    try:
        record = desktop_requests.get_request(Path(raw_path), request_id)
    except desktop_requests.RequestError as exc:
        return _desktop_request_error("desktop.request.status", exc)
    return envelope_ok("desktop.request.status", record)


def _request_list(arguments: dict[str, Any]) -> dict[str, Any]:
    from ..engine import desktop_requests

    raw_path = arguments.get("path") or arguments.get("project_root")
    if not isinstance(raw_path, str) or not raw_path:
        return envelope_error("desktop.request.list", "path is required")
    status = arguments.get("status")
    if status is not None and not isinstance(status, str):
        return envelope_error("desktop.request.list", "status must be a string")
    try:
        items = desktop_requests.list_requests(Path(raw_path), status=status)
    except desktop_requests.RequestError as exc:
        return _desktop_request_error("desktop.request.list", exc)
    return envelope_ok("desktop.request.list", {"requests": items, "count": len(items)})


def _request_cancel(arguments: dict[str, Any]) -> dict[str, Any]:
    from ..engine import desktop_requests

    raw_path = arguments.get("path") or arguments.get("project_root")
    request_id = arguments.get("request_id")
    if not isinstance(raw_path, str) or not raw_path:
        return envelope_error("desktop.request.cancel", "path is required")
    if not isinstance(request_id, str) or not request_id:
        return envelope_error("desktop.request.cancel", "request_id is required")
    try:
        record = desktop_requests.cancel_request(Path(raw_path), request_id)
    except desktop_requests.RequestError as exc:
        return _desktop_request_error("desktop.request.cancel", exc)
    return envelope_ok("desktop.request.cancel", record)


def _agent_status(arguments: dict[str, Any]) -> dict[str, Any]:
    """Read-only normalized agent drift status for a project."""
    from ..engine.agent_management import detect_drift, public_drift
    from ..engine.desktop_requests import find_operator_requests

    raw_path = arguments.get("path") or arguments.get("project_root")
    if not isinstance(raw_path, str) or not raw_path.strip():
        return envelope_error("agent.status", "path is required")
    agents = arguments.get("agents")
    if agents is not None and (
        not isinstance(agents, list) or not all(isinstance(item, str) for item in agents)
    ):
        return envelope_error("agent.status", "agents must be a list of agent ids")
    root = Path(raw_path).resolve()
    if not root.is_dir():
        return envelope_error("agent.status", f"project directory does not exist: {root}")
    drift = public_drift(detect_drift(root, agents))
    pending = find_operator_requests(root, "agent.normalize", status="pending")
    drift["pending_requests"] = [
        {
            "request_id": item.get("request_id"),
            "status": item.get("status"),
            "fingerprint": (item.get("params") or {}).get("fingerprint")
            if isinstance(item.get("params"), dict)
            else None,
            "agents": (item.get("params") or {}).get("agents", [])
            if isinstance(item.get("params"), dict)
            else [],
            "findings_count": len((item.get("params") or {}).get("findings") or [])
            if isinstance(item.get("params"), dict)
            else 0,
            "requester": item.get("requester"),
        }
        for item in pending
    ]
    if drift.get("status") == "blocked":
        return envelope_error(
            "agent.status",
            list(drift.get("errors") or ["unsupported agent"]),
            error_code=str(drift.get("error_code") or "agent.unsupported"),
            status="blocked",
            exit_code=2,
            data=drift,
        )
    return envelope_ok("agent.status", drift)


def _skill_read(arguments: dict[str, Any]) -> dict[str, Any]:
    """Serve the Core-hosted engineering Skill (read-only, whitelisted paths)."""
    from ..engine.onboarding.engineering_skill import (
        ENGINEERING_SKILL_URI,
        engineering_skill_files,
        engineering_skill_version,
        resolve_engineering_skill_path,
    )

    files = engineering_skill_files()
    if not files:
        return envelope_error(
            "skill.read",
            f"engineering Skill assets are missing from HEK Core ({ENGINEERING_SKILL_URI})",
            error_code="skill.assets-missing",
            status="error",
            exit_code=2,
        )
    raw_path = arguments.get("path")
    if raw_path is None:
        raw_path = "SKILL.md"
    if not isinstance(raw_path, str) or not raw_path.strip():
        return envelope_error(
            "skill.read",
            "path must be a non-empty string",
            error_code="skill.path-invalid",
            status="error",
            exit_code=2,
            data={"files": sorted(files)},
        )
    relative = resolve_engineering_skill_path(raw_path)
    if relative is None or relative not in files:
        return envelope_error(
            "skill.read",
            f"unknown engineering Skill path: {raw_path}",
            error_code="skill.path-invalid",
            status="error",
            exit_code=2,
            data={"files": sorted(files)},
        )
    return envelope_ok(
        "skill.read",
        {
            "skill": "engineering",
            "kit_version": KIT_VERSION,
            "version": engineering_skill_version(),
            "path": relative,
            "content": files[relative].decode("utf-8", errors="replace"),
            "files": sorted(files),
        },
    )


_register(
    "hek_desktop_request_install",
    (
        "Request HEK onboarding/install apply for a project. HEK initialization apply is Desktop GUI "
        "only: this queues a pending request for the user to confirm in HEK Desktop (nothing is "
        "executed yet). Poll hek_desktop_request_status for the result."
    ),
    {
        "path": _PATH,
        "agent": {"type": "string", "description": "Agent id (claude, codex, opencode, cursor, gemini)."},
        "tier": {"type": "integer", "minimum": 1, "maximum": 2, "description": "Onboarding tier (1 or 2)."},
        "unit_id": {"type": "string", "description": "Workspace unit id (defaults from project directory name)."},
        "workspace_id": {"type": "string", "description": "HEK workspace id."},
        "primary": {"type": "boolean", "description": "Whether this unit is the workspace primary unit."},
        "project_facts": {"type": "object", "description": "Verified project facts (name, owner, commands, stack)."},
        "requester": {"type": "string", "description": "Requester label (default: mcp-agent)."},
    },
    ["path", "agent", "workspace_id"],
    handler=_request_install,
)
_register(
    "hek_desktop_request_approval",
    (
        "Request a HEK approval decision (design/coordinator/gate_config/fitness_change/production). "
        "Approvals are decided in Desktop GUI only: this queues a pending request for the user to "
        "confirm in HEK Desktop. Poll hek_desktop_request_status for the result."
    ),
    {
        "path": _PATH,
        "scope": {
            "type": "string",
            "enum": ["design", "coordinator", "gate_config", "fitness_change", "production"],
        },
        "change_id": {"type": "string", "description": "OpenSpec change id (required for design/coordinator)."},
        "subject_id": {"type": "string", "description": "Approval subject id (defaults to change_id)."},
        "requester": {"type": "string", "description": "Requester id/label."},
        "reason": {"type": "string", "description": "Short reason shown to the approver."},
    },
    ["path", "scope"],
    handler=_request_approval,
)
_register(
    "hek_requirement_propose",
    (
        "Propose a structured requirement draft for user confirmation in HEK Desktop before a "
        "requirement exists (no files are created and no OpenSpec change is scaffolded). Validates "
        "the draft, then queues a session-bound 'requirement.draft' request for the active Desktop "
        "session. Only available inside an active Desktop session; manual CLI sessions return "
        "desktop.channel-unavailable. The user edits/confirms the draft in the Desktop creation page; "
        "never create requirements or run openspec new change yourself."
    ),
    {
        "path": _PATH,
        "change_id": {
            "type": "string",
            "description": "Proposed ASCII change id (lowercase letters, digits, '.', '_' or '-'; max 64).",
        },
        "description": {"type": "string", "description": "Short requirement description (max 2000 chars)."},
        "goal": {"type": "string", "description": "Optional requirement goal (max 1000 chars)."},
        "summary": {
            "type": "string",
            "description": "Confirmed discussion summary for handoff to the requirement agent (max 4000 chars).",
        },
        "profile": {
            "type": "string",
            "enum": ["simple", "standard", "strict"],
            "description": "Non-binding suggested workflow profile; the Desktop user selects the actual profile.",
        },
        "workspace_id": {"type": "string", "description": "Optional HEK workspace id."},
        "member_paths": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional absolute paths of other participating projects (max 32).",
        },
        "requester": {"type": "string", "description": "Requester label (default: mcp-agent)."},
    },
    ["path", "change_id", "description", "summary"],
    handler=_propose_requirement,
)
_register(
    "hek_ask_user",
    (
        "Ask the user a structured question in HEK Desktop from a Desktop-launched Agent terminal "
        "session (kinds: confirm, single, multi). Only available inside an active Desktop session; "
        "manual CLI sessions return desktop.channel-unavailable and should fall back to chat/terminal. "
        "Poll hek_desktop_request_status for the answer. Never use this to replace approvals or "
        "onboarding apply."
    ),
    {
        "path": _PATH,
        "kind": {
            "type": "string",
            "enum": ["confirm", "single", "multi"],
            "description": "Prompt kind: confirm, single-select or multi-select.",
        },
        "title": {"type": "string", "description": "Short prompt title shown in Desktop."},
        "message": {"type": "string", "description": "Optional explanatory text."},
        "options": {
            "type": "array",
            "description": "Required for single/multi; each option has id, label, optional description and default.",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "string"},
                    "label": {"type": "string"},
                    "description": {"type": "string"},
                    "default": {"type": "boolean"},
                },
                "required": ["id", "label"],
            },
        },
        "min_selected": {"type": "integer", "minimum": 0},
        "max_selected": {"type": "integer", "minimum": 1},
        "timeout_seconds": {"type": "integer", "minimum": 10, "maximum": 3600},
        "requester": {"type": "string", "description": "Requester label (default: mcp-agent)."},
    },
    ["path", "kind", "title"],
    handler=_ask_user,
)
_register(
    "hek_agent_reply",
    (
        "Publish your final answer for the current turn to HEK Desktop's Agent collaboration "
        "conversation list from a Desktop-launched Agent terminal session. Call this once at "
        "the end of every turn with the complete answer you are showing the user, before "
        "finishing your response. This is the authoritative completion signal that marks the "
        "Desktop agent turn as done, so the Desktop conversation does not depend on scraping "
        "the terminal. Only available inside an active Desktop session; manual CLI sessions "
        "return desktop.channel-unavailable and can ignore this tool."
    ),
    {
        "text": {
            "type": "string",
            "description": "Complete final answer shown to the user (1-20000 characters).",
        },
        "path": {
            "type": "string",
            "description": "Project root (optional; defaults to the current working directory).",
        },
        "requester": {"type": "string", "description": "Requester label (default: mcp-agent)."},
    },
    ["text"],
    handler=_agent_reply,
)
_register(
    "hek_desktop_request_status",
    "Get the status/result of a Desktop confirmation request created by HEK MCP tools.",
    {
        "path": _PATH,
        "request_id": {"type": "string", "description": "Request id returned by hek_desktop_request_*."},
    },
    ["path", "request_id"],
    handler=_request_status,
)
_register(
    "hek_desktop_request_list",
    "List Desktop confirmation requests for a project, optionally filtered by status.",
    {
        "path": _PATH,
        "status": {
            "type": "string",
            "enum": [
                "pending",
                "approved",
                "rejected",
                "answered",
                "failed",
                "cancelled",
                "expired",
            ],
        },
    },
    ["path"],
    handler=_request_list,
)
_register(
    "hek_desktop_request_cancel",
    "Cancel a still-pending Desktop confirmation request.",
    {
        "path": _PATH,
        "request_id": {"type": "string"},
    },
    ["path", "request_id"],
    handler=_request_cancel,
)

# ── environment / project ───────────────────────────────────────────────────
_register(
    "hek_agent_status",
    (
        "Read-only normalized agent management status for a project: managed agent descriptors, "
        "per-agent drift findings, capability matrix summary, drift fingerprint and pending "
        "agent.normalize Desktop requests. Never writes project files or plans; normalization "
        "apply is Desktop-GUI only."
    ),
    {
        "path": _PATH,
        "agents": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Optional managed agent ids to filter (claude, codex, opencode, cursor, gemini).",
        },
    },
    ["path"],
    handler=_agent_status,
)
_register(
    "hek_environment_probe",
    "Probe the local HEK runtime environment (Python, Git, Node, OpenSpec, agent CLIs).",
    {},
    operation="environment.probe",
)
_register(
    "hek_environment_agents",
    "List supported agent CLIs and whether HEK workspace MCP is enabled.",
    {},
    operation="environment.agents",
)
_register(
    "hek_skill_read",
    (
        "Read the HEK engineering Skill hosted by HEK Core (default SKILL.md; optional path picks "
        "one of its profiles or references). No project or global Skill copy is required."
    ),
    {
        "path": {
            "type": "string",
            "description": "Relative path inside the engineering Skill tree (default: SKILL.md).",
        },
    },
    [],
    handler=_skill_read,
)
_register(
    "hek_project_inspect",
    "Inspect a project repository: HEK installation state, stacks, prerequisites, placeholders and diagnostics (read-only).",
    {"path": _PATH},
    ["path"],
    operation="project.inspect",
)
_register(
    "hek_project_check",
    "Run the deterministic HEK project check: kit identity, project facts, placeholders, hooks, agent onboarding state (read-only).",
    {"path": _PATH},
    ["path"],
    operation="project.check",
)
_register(
    "hek_project_list",
    "Inspect registered/bound HEK projects, optionally for explicit paths.",
    {"paths": {"type": "array", "items": {"type": "string"}}},
    operation="project.list",
)

# ── onboarding / installation collaboration ─────────────────────────────────
_register(
    "hek_onboarding_detect",
    "Detect onboarding state and recommended actions for a project (read-only).",
    {"path": _PATH},
    ["path"],
    operation="onboarding.detect",
)
_register(
    "hek_onboarding_check",
    "Check HEK installation in a project (kit identity, placeholders, hooks, skills, agent state).",
    {"path": _PATH},
    ["path"],
    operation="onboarding.check",
)
_register(
    "hek_onboarding_handoff",
    "Get the guided onboarding handoff prompt and instructions for the current project.",
    {"path": _PATH, "plan_id": {"type": "string", "description": "Optional onboarding plan id."}},
    ["path"],
    operation="onboarding.handoff",
)
_register(
    "hek_onboarding_plan_preview",
    (
        "Preview an HEK install/upgrade/reinstall plan without writing any files or creating an "
        "applicable plan (pure preview). Onboarding/initialization apply is Desktop GUI only."
    ),
    {
        "path": _PATH,
        "mode": {
            "type": "string",
            "enum": ["onboarding", "upgrade", "reinstall"],
            "description": "Plan mode (default: onboarding).",
        },
        "agent": {"type": "string", "description": "Agent id (claude, codex, opencode, cursor, gemini)."},
        "tier": {"type": "integer", "minimum": 1, "maximum": 2, "description": "Onboarding tier (1 or 2)."},
        "unit_id": {"type": "string", "description": "Workspace unit id."},
        "workspace_id": {"type": "string", "description": "HEK workspace id."},
        "primary": {"type": "boolean", "description": "Whether this unit is the workspace primary unit."},
    },
    ["path"],
    handler=_onboarding_plan_preview,
)
_register(
    "hek_onboarding_state_show",
    "Show the agent onboarding state machine record (.hek/state/agent-onboarding.json).",
    {"path": _PATH},
    ["path"],
    operation="onboarding.state.show",
)
_register(
    "hek_onboarding_state_begin",
    "Start the agent onboarding state machine (creates the `pending` record). Requires an installed project.",
    {
        "path": _PATH,
        "message": _MESSAGE,
        "plan_id": {"type": "string", "description": "Optional onboarding plan id."},
    },
    ["path"],
    operation="onboarding.state.begin",
)
_register(
    "hek_onboarding_state_set",
    (
        "Advance the onboarding state machine through an allowed transition. "
        "`ready` re-runs `hek_project_check` in Core and is rejected when checks fail; "
        "`blocked`/`failed` require a message."
    ),
    {
        "path": _PATH,
        "state": {
            "type": "string",
            "enum": ["pending", "inspecting", "configuring", "verifying", "ready", "blocked", "failed"],
        },
        "message": _MESSAGE,
    },
    ["path", "state"],
    operation="onboarding.state.set",
)

# ── upgrade / reinstall ─────────────────────────────────────────────────────
_register(
    "hek_upgrade_plan",
    (
        "Create a bound HEK upgrade or reinstall plan for review. Returns a plan_id and "
        "planned actions; writes only plan metadata under .hek/state/plans (no project files changed)."
    ),
    {
        "path": _PATH,
        "mode": {
            "type": "string",
            "enum": ["upgrade", "reinstall"],
            "description": "upgrade (default) or reinstall.",
        },
    },
    ["path"],
    operation="upgrade.plan",
)
_register(
    "hek_upgrade_apply",
    (
        "Apply a previously generated HEK upgrade/reinstall plan transactionally (backup, receipt, rollback). "
        "Requires confirm=true after the user has reviewed the plan."
    ),
    {
        "path": _PATH,
        "plan_id": {"type": "string", "description": "plan_id returned by hek_upgrade_plan."},
        "mode": {"type": "string", "enum": ["upgrade", "reinstall"]},
        "confirm": {"type": "boolean", "description": "Must be true to apply the plan."},
    },
    ["path", "plan_id", "confirm"],
    operation="upgrade.apply",
)
_register(
    "hek_repair_diagnose",
    "Diagnose HEK-managed asset drift and list repair actions (read-only).",
    {"path": _PATH},
    ["path"],
    operation="repair.diagnose",
)
_register(
    "hek_repair_apply",
    "Apply a repair plan returned by hek_repair_diagnose. Requires confirm=true after reviewing the findings.",
    {
        "path": _PATH,
        "plan_id": {"type": "string", "description": "plan_id returned by hek_repair_diagnose."},
        "confirm": {"type": "boolean", "description": "Must be true to apply the repair plan."},
    },
    ["path", "plan_id", "confirm"],
    handler=_repair_apply,
)

# ── gates ───────────────────────────────────────────────────────────────────
_register(
    "hek_gates_catalog",
    "List the HEK gates catalog, optionally filtered by group, stack or category.",
    {
        "group": {"type": "string", "enum": ["common", "backend", "frontend"]},
        "stack": {"type": "string"},
        "category": {"type": "string"},
    },
    operation="gates.catalog",
)
_register(
    "hek_gates_status",
    "Show the effective gates configuration and enablement for a project (read-only).",
    {
        "path": _PATH,
        "workspace_id": {"type": "string", "description": "Optional HEK workspace id; applies that workspace's default gates layer."},
    },
    ["path"],
    operation="gates.status",
)
_register(
    "hek_gates_explain",
    "Explain a single gate by id (purpose, detection, params, severity).",
    {"gate_id": {"type": "string", "description": "Gate id, e.g. common.sdd-quality."}},
    ["gate_id"],
    operation="gates.explain",
)
_register(
    "hek_gates_run",
    (
        "Run gates for a project at a stage/tier (optionally for a change) and write a "
        "gate-report v1 evidence file under openspec/changes/<change_id>/evidence/."
    ),
    {
        "path": _PATH,
        "stage": {
            "type": "string",
            "enum": ["review", "sync"],
            "description": "Gate run stage (default: review).",
        },
        "tier": _TIER,
        "change_id": {"type": "string", "description": "Optional OpenSpec change id."},
        "workspace_id": {"type": "string", "description": "Optional HEK workspace id; applies that workspace's default gates layer."},
    },
    ["path"],
    operation="gates.run",
)

# ── requirement lifecycle / workspace board ─────────────────────────────────
_register(
    "hek_lifecycle_status",
    "Show lifecycle and project check status for a repository.",
    {"path": _PATH},
    ["path"],
    operation="lifecycle.status",
)
_register(
    "hek_lifecycle_changes",
    "List active OpenSpec changes with artifact presence and governance.json sidecar.",
    {"path": _PATH},
    ["path"],
    operation="lifecycle.changes",
)
_register(
    "hek_lifecycle_change",
    "Validate one active change's governance.json (v2 coordinator/implementation rules).",
    {"path": _PATH, "change_id": {"type": "string", "description": "OpenSpec change id."}},
    ["path", "change_id"],
    operation="lifecycle.change",
)
_register(
    "hek_lifecycle_evidence",
    "Read a JSON evidence file under openspec/changes/<change_id>/evidence/.",
    {
        "path": _PATH,
        "change_id": {"type": "string"},
        "file": {
            "type": "string",
            "description": "Safe relative evidence file name, e.g. gates-review.json.",
        },
    },
    ["path", "change_id"],
    operation="lifecycle.evidence",
)
_register(
    "hek_lifecycle_check_phase",
    "Check lifecycle phase gate evidence (EXPLORE..ARCHIVE) for a change.",
    {
        "path": _PATH,
        "change_id": {"type": "string"},
        "phase": _STAGE,
        "tier": _TIER,
    },
    ["path", "change_id", "phase"],
    operation="lifecycle.check-phase",
)
_register(
    "hek_requirement_overview",
    (
        "List requirements for a project: multi-repo requirements (coordinator change in the "
        "primary repository plus linked implementation changes) and single-project local changes, "
        "with project participation, tasks, next phase, governance/approval status and phase checks."
    ),
    {"path": _PATH, "workspace_id": {"type": "string"}},
    ["path"],
    operation="lifecycle.requirement.overview",
)
_register(
    "hek_requirement_validate",
    "Run OpenSpec strict validation for every active change in a multi-repo requirement.",
    {
        "path": _PATH,
        "requirement_id": {"type": "string"},
        "workspace_id": {"type": "string"},
    },
    ["path", "requirement_id"],
    operation="lifecycle.requirement.validate",
)
_register(
    "hek_requirement_check_phase",
    "Run a lifecycle phase check across all active changes of a multi-repo requirement.",
    {
        "path": _PATH,
        "requirement_id": {"type": "string"},
        "phase": _STAGE,
        "tier": _TIER,
        "workspace_id": {"type": "string"},
    },
    ["path", "requirement_id", "phase"],
    operation="lifecycle.requirement.check-phase",
)
_register(
    "hek_requirement_run_gates",
    "Run review/sync gates for every active change of a multi-repo requirement.",
    {
        "path": _PATH,
        "requirement_id": {"type": "string"},
        "stage": {"type": "string", "enum": ["review", "sync"]},
        "tier": _TIER,
        "workspace_id": {"type": "string"},
    },
    ["path", "requirement_id"],
    operation="lifecycle.requirement.run-gates",
)
_register(
    "hek_requirement_archive",
    (
        "Archive a multi-repo requirement: archives active member implementation changes first, "
        "then the primary coordinator change. Requires confirm=true."
    ),
    {
        "path": _PATH,
        "requirement_id": {"type": "string"},
        "confirm": {"type": "boolean", "description": "Must be true to archive."},
        "workspace_id": {"type": "string"},
    },
    ["path", "requirement_id", "confirm"],
    operation="lifecycle.requirement.archive",
)
_register(
    "hek_workflow_profile",
    (
        "Read the effective workflow profile (simple/standard/strict or legacy) for a change, "
        "including active phases, gate minimum tier, required reflection stages, approval "
        "requirement and reflection artifact paths. With no change_id, lists the available profiles. "
        "Read-only: workflow selection and upgrades are Desktop-GUI only."
    ),
    {
        "path": _PATH,
        "change_id": {"type": "string", "description": "Optional OpenSpec change id."},
        "workspace_id": {"type": "string", "description": "Optional workspace id for multi-repo requirements."},
    },
    ["path"],
    operation="lifecycle.workflow-profile",
)
_register(
    "hek_workspace_status",
    "Show HEK workspace membership and status.",
    {"workspace_id": _WORKSPACE_ID},
    ["workspace_id"],
    operation="workspace.status",
)
_register(
    "hek_workspace_board",
    "Show the workspace requirement/change board (unit changes, task progress, gates) for the HEK UI.",
    {
        "workspace_id": _WORKSPACE_ID,
        "page": {"type": "integer", "minimum": 1},
        "page_size": {"type": "integer", "minimum": 1, "maximum": 200},
        "force_refresh": {"type": "boolean"},
    },
    ["workspace_id"],
    operation="workspace.board",
)
_register(
    "hek_workspace_brief",
    "Show the workspace brief for agents (scope, members, changes and coordination rules).",
    {
        "workspace_id": _WORKSPACE_ID,
        "path": {"type": "string", "description": "Optional local repository path."},
    },
    ["workspace_id"],
    operation="workspace.brief",
)
_register(
    "hek_workspace_guard",
    "Check whether a write target belongs to the current federated workspace session; blocked targets must not be edited.",
    {
        "path": {"type": "string", "description": "Target write path inside the repository."},
        "session_root": {"type": "string", "description": "Primary session repository root."},
        "env": {"type": "object", "description": "Optional environment overrides."},
    },
    ["path"],
    operation="workspace.guard",
)

# ── approvals / receipts / diagnostics ──────────────────────────────────────
_register(
    "hek_approval_list",
    "List pending HEK approvals for a project (read-only; approvals are decided in Desktop GUI).",
    {"path": _PATH},
    ["path"],
    operation="approval.list",
)
_register(
    "hek_approval_preview",
    "Preview an approval subject digest and policy for a scope/change (read-only).",
    {
        "path": _PATH,
        "scope": {"type": "string", "description": "Approval scope, e.g. design."},
        "subject_id": {"type": "string"},
        "change_id": {"type": "string"},
        "requester": {"type": "string"},
    },
    ["path", "scope"],
    operation="approval.preview",
)
_register(
    "hek_receipts_list",
    "List apply receipts recorded for a project.",
    {"path": _PATH, "limit": {"type": "integer", "minimum": 1}},
    ["path"],
    operation="receipts.list",
)
_register(
    "hek_receipts_read",
    "Read one apply receipt JSON by file name.",
    {"path": _PATH, "file": {"type": "string", "description": "Receipt file name."}},
    ["path", "file"],
    operation="receipts.read",
)
_register(
    "hek_operations_list",
    "List recent HEK operations recorded in the project operation log.",
    {"path": _PATH, "limit": {"type": "integer", "minimum": 1}},
    ["path"],
    operation="operations.list",
)
_register(
    "hek_git_status",
    "Show git status for a repository path.",
    {"repo": {"type": "string", "description": "Absolute repository path."}},
    ["repo"],
    operation="git.status",
)


# ── public API ──────────────────────────────────────────────────────────────
class UnknownTool(LookupError):
    """The requested MCP tool is not registered."""


def list_tools() -> list[dict[str, Any]]:
    return [dict(spec) for spec in _SPECS]


def call_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Invoke a tool and return an ``api-envelope.v1`` dict."""
    handler = _HANDLERS.get(name)
    if handler is None:
        raise UnknownTool(name)
    args = arguments if isinstance(arguments, dict) else {}
    return handler(args)


__all__ = ["UnknownTool", "list_tools", "call_tool"]
