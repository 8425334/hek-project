"""Agent Client Protocol (ACP) structured driver backed by acpx.

Drives any ACP-compatible CLI (Gemini CLI, OpenCode, adapters, ...) through
the embedded ``acpx`` runtime. A small Node bridge asset
(``agent_runtime/acpx_bridge.mjs``) owns the acpx runtime connection and
exchanges newline-delimited JSON with Python so ACP
``session/request_permission`` and ``elicitation/create`` requests can still
be routed to the Desktop dialogs.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import subprocess
from contextlib import suppress
from pathlib import Path
from typing import Any

from ...config import assets_root
from .. import operation_policy
from .base import (
    AgentDriver,
    DriverUnavailable,
    EventEmitter,
    PermissionCallback,
    UserPromptCallback,
)
from .models import (
    AgentEvent,
    PermissionDecision,
    PermissionOption,
    PermissionRequest,
    PromptField,
    PromptOption,
    TurnRequest,
    TurnResult,
    UserPromptDecision,
    UserPromptRequest,
    normalize_permission_mode,
    permission_decision_allows,
)

_OPTION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")

MAX_BRIDGE_LINE_BYTES = 1024 * 1024
MAX_BRIDGE_MESSAGES = 20000
MAX_BRIDGE_MESSAGE_CHARS = 1_000_000
MAX_BRIDGE_STDERR_BYTES = 256 * 1024
_MAX_STDERR_LINE_CHARS = 4000


async def _terminate_process_tree(proc: Any) -> None:
    """Terminate a bridge process and its child tree, then wait briefly."""
    if proc.returncode is not None:
        return
    pid = getattr(proc, "pid", None)
    if isinstance(pid, int) and pid > 0:
        if os.name == "nt":
            with suppress(Exception):
                killer = await asyncio.create_subprocess_exec(
                    "taskkill",
                    "/T",
                    "/F",
                    "/PID",
                    str(pid),
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.DEVNULL,
                )
                await asyncio.wait_for(killer.wait(), timeout=5.0)
        else:
            import signal

            with suppress(Exception):
                child_group = os.getpgid(pid)
                if child_group != os.getpgid(0):
                    os.killpg(child_group, signal.SIGKILL)
                else:
                    proc.kill()
    with suppress(Exception):
        await asyncio.wait_for(proc.wait(), timeout=3.0)
    if proc.returncode is None:
        with suppress(Exception):
            proc.kill()
        with suppress(Exception):
            await asyncio.wait_for(proc.wait(), timeout=2.0)


def _safe_option_ids(raw_values: list[str]) -> list[str]:
    """Map arbitrary enum values to stable Desktop option ids."""

    ids: list[str] = []
    used: set[str] = set()
    for index, raw in enumerate(raw_values):
        candidate = re.sub(r"[^A-Za-z0-9._-]+", "-", str(raw).strip()).strip("-._")
        if not candidate or not _OPTION_ID_RE.match(candidate[:64]):
            candidate = f"option-{index + 1}"
        candidate = candidate[:64]
        base = candidate
        suffix = 2
        while candidate in used:
            candidate = f"{base[:56]}-{suffix}"
            suffix += 1
        used.add(candidate)
        ids.append(candidate)
    return ids


def _get_field(obj: Any, *names: str, default: Any = None) -> Any:
    if isinstance(obj, dict):
        for name in names:
            if name in obj:
                return obj[name]
        return default
    for name in names:
        if hasattr(obj, name):
            value = getattr(obj, name)
            if value is not None:
                return value
    return default


def _enum_options(
    prop: Any,
) -> tuple[list[tuple[str, str, str]], list[str], dict[str, str]]:
    """Return ``(raw options, raw default hints, id->raw map)`` for an ACP property."""

    one_of = _get_field(prop, "one_of", "oneOf")
    if isinstance(one_of, list) and one_of:
        labels: list[str] = []
        descriptions: list[str] = []
        raw_values: list[str] = []
        for entry in one_of:
            raw = str(_get_field(entry, "const") or "")
            raw_values.append(raw)
            labels.append(str(_get_field(entry, "title") or raw))
            descriptions.append(str(_get_field(entry, "description") or ""))
        ids = _safe_option_ids(raw_values)
        return (
            list(zip(ids, labels, descriptions)),
            raw_values,
            {option_id: raw for option_id, raw in zip(ids, raw_values)},
        )
    enum = _get_field(prop, "enum")
    if isinstance(enum, list) and enum:
        raw_values = [str(item) for item in enum]
        ids = _safe_option_ids(raw_values)
        return (
            [(option_id, raw, "") for option_id, raw in zip(ids, raw_values)],
            raw_values,
            {option_id: raw for option_id, raw in zip(ids, raw_values)},
        )
    return [], [], {}


def _is_form_mode(mode: Any) -> bool:
    if hasattr(mode, "root"):
        mode = getattr(mode, "root")
    if _get_field(mode, "requested_schema", "requestedSchema") is not None:
        return True
    mode_name = type(mode).__name__.lower()
    return "form" in mode_name and "url" not in mode_name


def _build_elicitation_prompt(
    message: str,
    mode: Any,
    agent_id: str,
) -> tuple[UserPromptRequest, Any] | None:
    if hasattr(mode, "root"):
        mode = getattr(mode, "root")
    requested = _get_field(mode, "requested_schema", "requestedSchema")
    if requested is None:
        return None
    properties = _get_field(requested, "properties")
    if not isinstance(properties, dict) or not properties:
        return None
    required_raw = _get_field(requested, "required", default=[]) or []
    required_set = {str(item) for item in required_raw if isinstance(item, str)}
    title = str(_get_field(requested, "title") or "").strip() or "Agent needs your input"
    description = str(message or "").strip()
    if not description:
        description = str(_get_field(requested, "description") or "").strip()

    def result_content(result: dict[str, Any]) -> dict[str, Any] | None:
        if not isinstance(result, dict):
            return None
        return dict(result.get("values") or {}) if result.get("kind") == "form" else None

    if len(properties) == 1:
        prop_name, prop = next(iter(properties.items()))
        prop_type = str(_get_field(prop, "type") or "")
        prop_title = str(_get_field(prop, "title") or "").strip()
        prop_description = str(_get_field(prop, "description") or "").strip()
        required = prop_name in required_set
        if prop_type == "boolean":
            prompt = UserPromptRequest(
                kind="confirm",
                title=prop_title or title,
                message=prop_description or description,
                agent=agent_id,
            )

            def convert_bool(result: dict[str, Any]) -> dict[str, Any] | None:
                if result.get("kind") != "confirm":
                    return None
                return {prop_name: bool(result.get("confirmed"))}

            return prompt, convert_bool
        if prop_type == "string":
            options_raw, _, id_to_raw = _enum_options(prop)
            if options_raw:
                default_raw = _get_field(prop, "default")
                default_id = next(
                    (option_id for option_id, raw in id_to_raw.items() if raw == default_raw),
                    "",
                )
                options = [
                    PromptOption(
                        id=option_id,
                        label=label,
                        description=desc,
                        default=option_id == default_id,
                    )
                    for option_id, label, desc in options_raw
                ]
                prompt = UserPromptRequest(
                    kind="single",
                    title=prop_title or title,
                    message=prop_description or description,
                    options=options,
                    agent=agent_id,
                )

                def convert_single(result: dict[str, Any]) -> dict[str, Any] | None:
                    selected = result.get("selected")
                    if result.get("kind") != "single" or not isinstance(selected, list) or not selected:
                        return None
                    return {prop_name: id_to_raw.get(str(selected[0]), str(selected[0]))}

                return prompt, convert_single
            default_text = str(_get_field(prop, "default") or "")
            max_length = int(_get_field(prop, "max_length", "maxLength", default=4000) or 4000)
            max_length = max(1, min(4000, max_length))
            prompt = UserPromptRequest(
                kind="text",
                title=prop_title or title,
                message=prop_description or description,
                default=default_text[:max_length],
                max_length=max_length,
                agent=agent_id,
            )

            def convert_text(result: dict[str, Any]) -> dict[str, Any] | None:
                if result.get("kind") != "text":
                    return None
                return {prop_name: str(result.get("text") or "")}

            return prompt, convert_text
        if prop_type == "array":
            items = _get_field(prop, "items")
            options_raw: list[tuple[str, str, str]] = []
            id_to_raw: dict[str, str] = {}
            if items is not None:
                # Reuse _enum_options by shaping the items description as a property.
                shaped = {"enum": _get_field(items, "enum"), "one_of": _get_field(items, "any_of", "anyOf")}
                options_raw, _, id_to_raw = _enum_options(shaped)
            if not options_raw:
                return None
            min_items = int(_get_field(prop, "min_items", "minItems", default=0) or 0)
            max_items = _get_field(prop, "max_items", "maxItems")
            max_selected = int(max_items) if isinstance(max_items, int) else len(options_raw)
            default_raw = _get_field(prop, "default", default=[]) or []
            default_raw_set = {str(item) for item in default_raw}
            options = [
                PromptOption(
                    id=option_id,
                    label=label,
                    description=desc,
                    default=id_to_raw.get(option_id) in default_raw_set,
                )
                for option_id, label, desc in options_raw
            ]
            prompt = UserPromptRequest(
                kind="multi",
                title=prop_title or title,
                message=prop_description or description,
                options=options,
                min_selected=min_items,
                max_selected=max_selected,
                agent=agent_id,
            )

            def convert_multi(result: dict[str, Any]) -> dict[str, Any] | None:
                selected = result.get("selected")
                if result.get("kind") != "multi" or not isinstance(selected, list):
                    return None
                return {
                    prop_name: [id_to_raw.get(str(item), str(item)) for item in selected]
                }

            return prompt, convert_multi
        if prop_type in ("integer", "number"):
            minimum = _get_field(prop, "minimum")
            maximum = _get_field(prop, "maximum")
            default = _get_field(prop, "default")
            field = PromptField(
                id=prop_name,
                type=prop_type,
                label=prop_title or prop_name,
                description=prop_description,
                required=required,
                default=default,
                min_value=float(minimum) if isinstance(minimum, (int, float)) else None,
                max_value=float(maximum) if isinstance(maximum, (int, float)) else None,
            )
            prompt = UserPromptRequest(
                kind="form",
                title=title,
                message=description,
                fields=[field],
                agent=agent_id,
            )

            def convert_number(result: dict[str, Any]) -> dict[str, Any] | None:
                if result.get("kind") != "form":
                    return None
                values = result.get("values")
                return {prop_name: values.get(prop_name)} if isinstance(values, dict) else None

            return prompt, convert_number
        return None

    fields: list[PromptField] = []
    field_maps: dict[str, dict[str, str]] = {}
    for prop_name, prop in properties.items():
        if not isinstance(prop_name, str) or not _OPTION_ID_RE.match(prop_name):
            return None
        prop_type = str(_get_field(prop, "type") or "")
        prop_title = str(_get_field(prop, "title") or "").strip() or prop_name
        prop_description = str(_get_field(prop, "description") or "").strip()
        required = prop_name in required_set
        if prop_type == "boolean":
            default = _get_field(prop, "default")
            fields.append(
                PromptField(
                    id=prop_name,
                    type="boolean",
                    label=prop_title,
                    description=prop_description,
                    required=required,
                    default=default if isinstance(default, bool) else None,
                )
            )
        elif prop_type == "string":
            options_raw, _, id_to_raw = _enum_options(prop)
            if options_raw:
                field_maps[prop_name] = id_to_raw
                default_raw = _get_field(prop, "default")
                default_id = next(
                    (option_id for option_id, raw in id_to_raw.items() if raw == default_raw),
                    None,
                )
                fields.append(
                    PromptField(
                        id=prop_name,
                        type="single",
                        label=prop_title,
                        description=prop_description,
                        required=required,
                        options=[
                            PromptOption(
                                id=option_id,
                                label=label,
                                description=desc,
                                default=option_id == default_id,
                            )
                            for option_id, label, desc in options_raw
                        ],
                        default=default_id,
                    )
                )
            else:
                default = _get_field(prop, "default")
                min_length = int(_get_field(prop, "min_length", "minLength", default=0) or 0)
                max_length = int(
                    _get_field(prop, "max_length", "maxLength", default=4000) or 4000
                )
                fields.append(
                    PromptField(
                        id=prop_name,
                        type="text",
                        label=prop_title,
                        description=prop_description,
                        required=required,
                        default=default if isinstance(default, str) else None,
                        min_length=max(0, min_length),
                        max_length=max(1, min(4000, max_length)),
                    )
                )
        elif prop_type == "array":
            items = _get_field(prop, "items")
            id_to_raw: dict[str, str] = {}
            options_raw: list[tuple[str, str, str]] = []
            if items is not None:
                shaped = {"enum": _get_field(items, "enum"), "one_of": _get_field(items, "any_of", "anyOf")}
                options_raw, _, id_to_raw = _enum_options(shaped)
            if not options_raw:
                return None
            field_maps[prop_name] = id_to_raw
            min_items = int(_get_field(prop, "min_items", "minItems", default=0) or 0)
            max_items = _get_field(prop, "max_items", "maxItems")
            max_selected = int(max_items) if isinstance(max_items, int) else len(options_raw)
            default_raw = _get_field(prop, "default", default=[]) or []
            default_raw_set = {str(item) for item in default_raw}
            default_ids = [
                option_id
                for option_id, _, _ in options_raw
                if id_to_raw.get(option_id) in default_raw_set
            ]
            fields.append(
                PromptField(
                    id=prop_name,
                    type="multi",
                    label=prop_title,
                    description=prop_description,
                    required=required,
                    options=[
                        PromptOption(
                            id=option_id,
                            label=label,
                            description=desc,
                            default=id_to_raw.get(option_id) in default_raw_set,
                        )
                        for option_id, label, desc in options_raw
                    ],
                    default=default_ids,
                    min_selected=min_items,
                    max_selected=max_selected,
                )
            )
        elif prop_type in ("integer", "number"):
            minimum = _get_field(prop, "minimum")
            maximum = _get_field(prop, "maximum")
            default = _get_field(prop, "default")
            fields.append(
                PromptField(
                    id=prop_name,
                    type=prop_type,
                    label=prop_title,
                    description=prop_description,
                    required=required,
                    default=default,
                    min_value=float(minimum) if isinstance(minimum, (int, float)) else None,
                    max_value=float(maximum) if isinstance(maximum, (int, float)) else None,
                )
            )
        else:
            return None
    prompt = UserPromptRequest(
        kind="form",
        title=title,
        message=description,
        fields=fields,
        agent=agent_id,
    )

    def convert_form(result: dict[str, Any]) -> dict[str, Any] | None:
        values = result_content(result)
        if values is None:
            return None
        converted: dict[str, Any] = {}
        for key, value in values.items():
            mapping = field_maps.get(key)
            if mapping is None:
                converted[key] = value
            elif isinstance(value, list):
                converted[key] = [mapping.get(str(item), str(item)) for item in value]
            elif isinstance(value, str):
                converted[key] = mapping.get(value, value)
            else:
                converted[key] = value
        return converted

    return prompt, convert_form


def _safe_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        try:
            json.dumps(value, ensure_ascii=False, default=str)
            return dict(value)
        except (TypeError, ValueError):
            return {"value": str(value)}
    if value is None:
        return {}
    return {"value": str(value)}


def _acpx_runtime_path() -> Path | None:
    """Return the installed acpx ``runtime.js`` module path, if available."""

    candidates: list[Path] = []

    def add(path: Path) -> None:
        if path not in candidates:
            candidates.append(path)

    override = os.environ.get("HEK_ACPX_ROOT")
    if override:
        root = Path(override).expanduser()
        add(root)
        add(root / "acpx")
    exe = shutil.which("acpx")
    if exe:
        exe_path = Path(exe)
        for base in (exe_path, exe_path.resolve()):
            for parent in (base.parent, *base.parents):
                if (parent / "dist" / "runtime.js").is_file():
                    add(parent)
                    break
            add(base.parent / "node_modules" / "acpx")
            add(base.parent.parent / "node_modules" / "acpx")
    node = shutil.which("node")
    if node:
        node_path = Path(node)
        for base in {node_path, node_path.resolve()}:
            add(base.parent / "node_modules" / "acpx")
            add(base.parent.parent / "lib" / "node_modules" / "acpx")
    appdata = os.environ.get("APPDATA")
    if appdata:
        add(Path(appdata) / "npm" / "node_modules" / "acpx")
    add(Path.home() / ".npm-global" / "lib" / "node_modules" / "acpx")

    for candidate in candidates:
        if candidate.is_file() and candidate.name == "runtime.js":
            return candidate
        runtime = candidate / "dist" / "runtime.js"
        if runtime.is_file():
            return runtime
    return None


def _permission_request_from_acp(
    params: Any, agent_id: str
) -> tuple[PermissionRequest, list[PermissionOption]]:
    """Translate an ACP ``session/request_permission`` payload."""

    tool_call: Any = params
    options_raw: Any = []
    message = ""
    if isinstance(params, dict):
        if params.get("tool_call") is not None:
            tool_call = params.get("tool_call")
        elif params.get("toolCall") is not None:
            tool_call = params.get("toolCall")
        options_raw = params.get("options") or []
        message = str(params.get("message") or "")
    else:
        tool_call = getattr(params, "tool_call", None) or getattr(
            params, "toolCall", None
        ) or params
        options_raw = getattr(params, "options", None) or []
        message = str(getattr(params, "message", "") or "")

    title = str(
        _get_field(tool_call, "title", default="")
        or _get_field(tool_call, "name", default="")
        or ""
    ).strip()
    if not title:
        title = "Permission required"
    permission_options: list[PermissionOption] = []
    for option in options_raw or []:
        option_id = str(
            _get_field(option, "option_id", "optionId", default="") or ""
        )
        if not option_id:
            continue
        permission_options.append(
            PermissionOption(
                id=option_id,
                label=str(
                    _get_field(option, "name", "label", default=option_id)
                    or option_id
                ),
                description=str(
                    _get_field(option, "description", default="") or ""
                ),
                kind=str(_get_field(option, "kind", default="") or ""),
            )
        )
    if not permission_options:
        permission_options = [
            PermissionOption(
                id="allow_once",
                label="Allow once",
                kind="allow_once",
            ),
            PermissionOption(id="deny", label="Deny", kind="reject_once"),
        ]
    request = PermissionRequest(
        tool_name=str(
            _get_field(tool_call, "name", "kind", default="") or ""
        ),
        title=title,
        message=message,
        input=_safe_dict(
            _get_field(tool_call, "raw_input", "rawInput", default=None)
        ),
        options=permission_options,
        agent=agent_id or "agent",
    )
    return request, permission_options


def _acpx_permission_decision(
    decision: PermissionDecision, options: list[PermissionOption]
) -> dict[str, Any]:
    """Map a Desktop permission decision to an acpx permission outcome."""

    chosen = str(decision.option_id or "")
    valid_ids = {item.id for item in options}
    if chosen not in valid_ids:
        if decision.allowed:
            allow = next(
                (
                    item.id
                    for item in options
                    if item.kind.startswith("allow")
                ),
                "",
            )
            chosen = allow or next(iter(valid_ids), "")
        else:
            reject = next(
                (
                    item.id
                    for item in options
                    if item.kind.startswith("reject")
                ),
                "",
            )
            chosen = reject
    if not chosen or (
        not permission_decision_allows(chosen, options) and decision.allowed
    ):
        return {"outcome": "cancel"}
    return {"outcome": "selected", "optionId": chosen}


def _agent_event_from_acpx(event: Any, agent_id: str) -> AgentEvent | None:
    """Translate one normalized acpx runtime event into a HEK AgentEvent."""

    if not isinstance(event, dict):
        return None
    kind = str(event.get("type") or "")
    if kind == "text_delta":
        text = str(event.get("text") or "")
        if not text:
            return None
        if (
            str(event.get("stream") or "") == "thought"
            or str(event.get("tag") or "") == "agent_thought_chunk"
        ):
            return AgentEvent(type="status", text=text, name=agent_id)
        return AgentEvent(type="message", text=text, name=agent_id)
    if kind == "status":
        text = str(event.get("text") or event.get("tag") or "status")
        data: dict[str, Any] = {}
        tag = str(event.get("tag") or "")
        if tag:
            data["tag"] = tag
        for key in (
            "used",
            "size",
            "cost",
            "entries",
            "availableCommands",
            "breakdown",
        ):
            if key in event and event[key] is not None:
                data[key] = event[key]
        return AgentEvent(type="status", text=text, name=agent_id, data=data)
    if kind == "tool_call":
        title = str(
            event.get("title") or event.get("text") or "tool call"
        )
        name = str(
            event.get("title")
            or event.get("kind")
            or event.get("text")
            or "tool"
        )
        data = {
            "status": str(event.get("status") or ""),
            "kind": str(event.get("kind") or ""),
            "tool_call_id": str(event.get("toolCallId") or ""),
        }
        if event.get("rawInput") is not None:
            data["input"] = _safe_dict(event.get("rawInput"))
        if event.get("text"):
            data["summary"] = str(event.get("text"))
        return AgentEvent(type="tool", name=name, text=title, data=data)
    return None


async def _acp_elicitation_response(
    request_payload: Any,
    *,
    agent_id: str,
    request_user_prompt: UserPromptCallback | None,
) -> dict[str, Any]:
    """Translate an ACP ``elicitation/create`` request into a response."""

    if request_user_prompt is None or not _is_form_mode(request_payload):
        return {"action": "decline"}
    message = str(_get_field(request_payload, "message", default="") or "")
    parsed = _build_elicitation_prompt(
        message, request_payload, agent_id or "agent"
    )
    if parsed is None:
        return {"action": "decline"}
    prompt_request, convert = parsed
    decision = await request_user_prompt(prompt_request)
    if not isinstance(decision, UserPromptDecision):
        return {"action": "decline"}
    if decision.status == "answered":
        content = convert(decision.result)
        if isinstance(content, dict) and content:
            return {"action": "accept", "content": content}
        return {"action": "decline"}
    if decision.status in ("cancelled", "expired"):
        return {"action": "cancel"}
    return {"action": "decline"}


def _acpx_error_text(error: Any) -> str:
    if isinstance(error, dict):
        acp = error.get("acp")
        if isinstance(acp, dict):
            data = acp.get("data")
            if isinstance(data, dict):
                details = str(
                    data.get("details") or data.get("message") or ""
                ).strip()
                if details:
                    return details
            message = str(acp.get("message") or "").strip()
            if message:
                return message
        message = str(error.get("message") or "").strip()
        if message:
            return message
        code = str(error.get("code") or "").strip()
        if code:
            return code
        return "ACP turn failed"
    text = str(error or "").strip()
    return text or "ACP turn failed"


class AcpDriver(AgentDriver):
    id = "acp"

    def __init__(self, *, agent_id: str, argv: list[str] | tuple[str, ...]) -> None:
        self._agent_id = str(agent_id or "")
        self._argv = [str(item) for item in argv if str(item)]

    def _command_available(self) -> bool:
        if not self._argv:
            return False
        return shutil.which(self._argv[0]) is not None

    def _unavailable_detail(self) -> tuple[str, str] | None:
        """Return ``(reason, remedy)`` when the ACP runtime cannot start."""
        if not self._argv:
            return ("no ACP command configured", "Configure the agent command")
        if not self._command_available():
            return (
                f"agent CLI not found: {self._argv[0]}",
                f"Install {self._argv[0]} and make sure it is available on PATH",
            )
        if shutil.which("node") is None:
            return (
                "Node.js is not installed",
                "Install Node.js 22.13+ (required by acpx)",
            )
        if _acpx_runtime_path() is None:
            return (
                "acpx runtime is not installed",
                "Run: npm install -g acpx",
            )
        bridge = assets_root() / "agent_runtime" / "acpx_bridge.mjs"
        if not bridge.is_file():
            return (
                f"acpx bridge asset is missing: {bridge}",
                "Repair or reinstall HEK Core assets",
            )
        return None

    def available(self) -> bool:
        return self._unavailable_detail() is None

    def info(self) -> dict[str, Any]:
        runtime_path = _acpx_runtime_path()
        detail = self._unavailable_detail()
        reason, remedy = detail if detail is not None else ("", "")
        return {
            "driver": self.id,
            "available": detail is None,
            "agent": self._agent_id,
            "command": list(self._argv),
            "backend": "acpx",
            "acpx_runtime": str(runtime_path) if runtime_path else "",
            "reason": reason,
            "remedy": remedy,
        }

    async def run(
        self,
        request: TurnRequest,
        *,
        emit: EventEmitter,
        request_permission: PermissionCallback,
        request_user_prompt: UserPromptCallback | None = None,
    ) -> TurnResult:
        if not self._argv:
            return TurnResult(is_error=True, error="no ACP command configured")
        runtime_path = _acpx_runtime_path()
        if runtime_path is None:
            raise DriverUnavailable(
                "acpx is not installed (install the acpx CLI/runtime: npm install -g acpx)"
            )
        node = shutil.which("node")
        if node is None:
            raise DriverUnavailable("Node.js is not installed (required by acpx)")
        bridge_path = assets_root() / "agent_runtime" / "acpx_bridge.mjs"
        if not bridge_path.is_file():
            raise DriverUnavailable(
                f"acpx bridge asset is missing: {bridge_path}"
            )

        agent_id = request.agent_id or self._agent_id
        merged_env = dict(os.environ)
        merged_env.update(
            {str(k): str(v) for k, v in request.session_env.items()}
        )
        hek_command = shutil.which("hek") or "hek"
        try:
            operation_policy_enabled = bool(
                operation_policy.load_policy().get("enabled")
            )
        except operation_policy.OperationPolicyError:
            # Fail closed: let the permission broker reject with the policy error.
            operation_policy_enabled = True
        start_payload = {
            "type": "start",
            "agent": self._agent_id or agent_id,
            "argv": list(self._argv),
            "cwd": request.root,
            "prompt": request.prompt,
            "sessionEnv": {
                str(k): str(v) for k, v in request.session_env.items()
            },
            "resumeSession": request.resume_session,
            "model": request.model,
            "permissionMode": normalize_permission_mode(
                request.permission_mode
            ),
            "operationPolicy": operation_policy_enabled,
            "mcpServer": {
                "name": "hek",
                "command": hek_command,
                "args": ["mcp"],
            },
            "mcpEnv": merged_env,
        }
        subprocess_kwargs: dict[str, Any] = {}
        if os.name == "nt":
            subprocess_kwargs["creationflags"] = getattr(
                subprocess, "CREATE_NO_WINDOW", 0
            )
        else:
            subprocess_kwargs["start_new_session"] = True
        try:
            proc = await asyncio.create_subprocess_exec(
                node,
                str(bridge_path),
                str(runtime_path),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=request.root or None,
                env=merged_env,
                limit=MAX_BRIDGE_LINE_BYTES,
                **subprocess_kwargs,
            )
        except Exception as exc:  # noqa: BLE001 - structured turn error
            return TurnResult(
                is_error=True, error=str(exc) or type(exc).__name__
            )

        write_lock = asyncio.Lock()
        result_future: asyncio.Future[dict[str, Any]] = (
            asyncio.get_running_loop().create_future()
        )
        message_parts: list[str] = []
        message_chars = 0
        stderr_lines: list[str] = []
        stderr_bytes = 0
        protocol_errors: list[str] = []
        request_tasks: set[asyncio.Task[None]] = set()

        async def send(payload: dict[str, Any]) -> None:
            data = (
                json.dumps(payload, ensure_ascii=False, default=str) + "\n"
            ).encode("utf-8")
            async with write_lock:
                stdin = proc.stdin
                if stdin is None:
                    raise RuntimeError("acpx bridge stdin is closed")
                stdin.write(data)
                await stdin.drain()

        async def handle_permission(msg: dict[str, Any]) -> None:
            request_id = msg.get("id")
            try:
                permission_request, options = _permission_request_from_acp(
                    msg.get("request"), agent_id
                )
                decision = await request_permission(permission_request)
                if not isinstance(decision, PermissionDecision):
                    decision = PermissionDecision(
                        option_id="deny",
                        allowed=False,
                        message="invalid permission decision",
                    )
                outcome = _acpx_permission_decision(decision, options)
            except Exception:  # noqa: BLE001 - permission boundary fails closed
                outcome = {"outcome": "cancel"}
            with suppress(Exception):
                await send(
                    {
                        "type": "permission_response",
                        "id": request_id,
                        "decision": outcome,
                    }
                )

        async def handle_elicitation(msg: dict[str, Any]) -> None:
            request_id = msg.get("id")
            try:
                response = await _acp_elicitation_response(
                    msg.get("request"),
                    agent_id=agent_id,
                    request_user_prompt=request_user_prompt,
                )
            except Exception:  # noqa: BLE001 - prompt boundary fails closed
                response = {"action": "decline"}
            with suppress(Exception):
                await send(
                    {
                        "type": "elicitation_response",
                        "id": request_id,
                        "response": response,
                    }
                )

        async def read_stderr() -> None:
            nonlocal stderr_bytes
            stderr = proc.stderr
            if stderr is None:
                return
            while True:
                try:
                    line = await stderr.readline()
                except ValueError:
                    break
                if not line:
                    break
                if stderr_bytes >= MAX_BRIDGE_STDERR_BYTES:
                    continue
                text = line.decode("utf-8", "replace").rstrip("\r\n")
                if len(text) > _MAX_STDERR_LINE_CHARS:
                    text = text[:_MAX_STDERR_LINE_CHARS] + "…[truncated]"
                if text:
                    stderr_bytes += len(text)
                    stderr_lines.append(text)
                    if len(stderr_lines) > 40:
                        del stderr_lines[: len(stderr_lines) - 40]

        stderr_task = asyncio.create_task(read_stderr())

        async def read_stdout() -> None:
            nonlocal message_chars
            stdout = proc.stdout
            if stdout is None:
                if not result_future.done():
                    result_future.set_result(
                        {"type": "exit", "code": proc.returncode, "stderr": ""}
                    )
                return
            message_count = 0
            while True:
                try:
                    line = await stdout.readline()
                except ValueError:
                    protocol_errors.append("bridge output line exceeded the maximum size")
                    break
                if not line:
                    break
                message_count += 1
                if message_count > MAX_BRIDGE_MESSAGES:
                    protocol_errors.append("bridge output exceeded the maximum event count")
                    break
                try:
                    msg = json.loads(line.decode("utf-8", "replace"))
                except Exception:  # noqa: BLE001 - ignore non-JSON noise
                    continue
                if not isinstance(msg, dict):
                    continue
                kind = msg.get("type")
                if kind == "event":
                    agent_event = _agent_event_from_acpx(
                        msg.get("event"), agent_id
                    )
                    if agent_event is None:
                        continue
                    if agent_event.type == "message":
                        if message_chars < MAX_BRIDGE_MESSAGE_CHARS:
                            chunk = agent_event.text[
                                : max(0, MAX_BRIDGE_MESSAGE_CHARS - message_chars)
                            ]
                            message_parts.append(chunk)
                            message_chars += len(chunk)
                    with suppress(Exception):
                        emit(agent_event)
                elif kind == "permission_request":
                    task = asyncio.create_task(handle_permission(msg))
                    request_tasks.add(task)
                    task.add_done_callback(request_tasks.discard)
                elif kind == "elicitation_request":
                    task = asyncio.create_task(handle_elicitation(msg))
                    request_tasks.add(task)
                    task.add_done_callback(request_tasks.discard)
                elif kind == "result":
                    if result_future.done():
                        protocol_errors.append("duplicate result event from acpx bridge")
                    else:
                        result_future.set_result(msg)
            if not result_future.done():
                try:
                    await asyncio.wait_for(
                        asyncio.shield(stderr_task), timeout=0.5
                    )
                except Exception:  # noqa: BLE001 - best effort stderr drain
                    pass
                if protocol_errors:
                    result_future.set_result(
                        {
                            "type": "protocol_error",
                            "errors": list(protocol_errors),
                            "code": proc.returncode,
                            "stderr": "\n".join(stderr_lines[-5:]),
                        }
                    )
                else:
                    result_future.set_result(
                        {
                            "type": "exit",
                            "code": proc.returncode,
                            "stderr": "\n".join(stderr_lines[-5:]),
                        }
                    )

        stdout_task = asyncio.create_task(read_stdout())

        async def watch_permission_mode() -> None:
            last_mode = normalize_permission_mode(start_payload.get("permissionMode"))
            while True:
                await asyncio.sleep(0.05)
                current_mode = normalize_permission_mode(request.permission_mode)
                if current_mode == last_mode:
                    continue
                last_mode = current_mode
                with suppress(Exception):
                    await send(
                        {
                            "type": "set_permission_mode",
                            "mode": current_mode,
                        }
                    )

        permission_task: asyncio.Task[None] | None = None
        try:
            await send(start_payload)
            permission_task = asyncio.create_task(watch_permission_mode())
            result_msg = await result_future
        except asyncio.CancelledError:
            with suppress(Exception):
                await send({"type": "cancel"})
            with suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=2.0)
            if proc.returncode is None:
                await _terminate_process_tree(proc)
            raise
        except Exception as exc:  # noqa: BLE001 - structured turn error
            return TurnResult(
                is_error=True, error=str(exc) or type(exc).__name__
            )
        finally:
            with suppress(Exception):
                if proc.stdin is not None:
                    proc.stdin.close()
            with suppress(Exception):
                await asyncio.wait_for(proc.wait(), timeout=5.0)
            if proc.returncode is None:
                await _terminate_process_tree(proc)
            for task in list(request_tasks):
                task.cancel()
            if permission_task is not None:
                permission_task.cancel()
            stdout_task.cancel()
            stderr_task.cancel()
            await asyncio.gather(
                stdout_task,
                stderr_task,
                *([permission_task] if permission_task is not None else []),
                *list(request_tasks),
                return_exceptions=True,
            )

        final_text = "".join(message_parts).strip()
        if protocol_errors or result_msg.get("type") == "protocol_error":
            errors = list(protocol_errors)
            if not errors and isinstance(result_msg.get("errors"), list):
                errors = [str(item) for item in result_msg.get("errors") or []]
            stderr_text = str(result_msg.get("stderr") or "").strip()
            detail = "; ".join(errors) or "invalid bridge protocol"
            if stderr_text:
                detail = f"{detail}: {stderr_text}"
            return TurnResult(
                text=final_text,
                is_error=True,
                error=f"acpx bridge protocol error: {detail}",
            )
        if result_msg.get("type") == "exit":
            code = result_msg.get("code")
            error = f"acpx bridge exited unexpectedly ({code})"
            stderr_text = str(result_msg.get("stderr") or "").strip()
            if stderr_text:
                error = f"{error}: {stderr_text}"
            return TurnResult(text=final_text, is_error=True, error=error)

        raw_result = (
            result_msg.get("result")
            if isinstance(result_msg.get("result"), dict)
            else {}
        )
        session_id = str(
            result_msg.get("sessionId")
            or raw_result.get("sessionId")
            or ""
        )
        status = str(raw_result.get("status") or "")
        stop_reason = str(
            raw_result.get("stopReason")
            or raw_result.get("stop_reason")
            or ""
        )
        if status == "failed":
            return TurnResult(
                text=final_text,
                is_error=True,
                error=_acpx_error_text(raw_result.get("error")),
                session_id=session_id,
                stop_reason=stop_reason,
            )
        if status == "cancelled":
            return TurnResult(
                text=final_text,
                session_id=session_id,
                stop_reason=stop_reason or "cancelled",
            )
        is_error = stop_reason == "refusal"
        return TurnResult(
            text=final_text,
            is_error=is_error,
            error="refusal" if is_error else "",
            session_id=session_id,
            stop_reason=stop_reason,
        )


__all__ = ["AcpDriver"]
