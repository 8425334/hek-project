"""Agent Client Protocol (ACP) structured driver.

Uses the official ``agent-client-protocol`` Python SDK to drive any
ACP-compatible CLI (Gemini CLI, OpenCode, adapters, ...). Streaming output
arrives as ``session/update`` notifications and permission prompts arrive as
first-class ``session/request_permission`` requests.
"""

from __future__ import annotations

import asyncio
import os
import re
import shutil
from pathlib import Path
from typing import Any

from ... import KIT_VERSION
from .base import (
    AgentDriver,
    DriverUnavailable,
    EventEmitter,
    PermissionCallback,
    UserPromptCallback,
)
from .models import (
    AgentEvent,
    PermissionOption,
    PermissionRequest,
    PromptField,
    PromptOption,
    TurnRequest,
    TurnResult,
    UserPromptDecision,
    UserPromptRequest,
    permission_decision_allows,
)

_OPTION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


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
            import json

            json.dumps(value, ensure_ascii=False, default=str)
            return dict(value)
        except (TypeError, ValueError):
            return {"value": str(value)}
    if value is None:
        return {}
    return {"value": str(value)}


def _text_content(update: Any) -> str:
    content = getattr(update, "content", None)
    if content is None:
        return ""
    if isinstance(content, dict):
        return str(content.get("text") or "")
    text = getattr(content, "text", None)
    if isinstance(text, str):
        return text
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, str):
                parts.append(item)
            else:
                value = getattr(item, "text", None)
                if isinstance(value, str):
                    parts.append(value)
        return "".join(parts)
    return ""


class _AcpClient:
    """ACP client callbacks connected to HEK's event and permission callbacks."""

    def __init__(
        self,
        *,
        agent_id: str,
        emit: EventEmitter,
        request_permission: PermissionCallback,
        request_user_prompt: UserPromptCallback | None = None,
    ) -> None:
        self._agent_id = agent_id
        self._emit = emit
        self._request_permission = request_permission
        self._request_user_prompt = request_user_prompt
        self._message_parts: list[str] = []
        self._connection: Any = None

    def reset_message_buffer(self) -> None:
        self._message_parts = []

    @property
    def message_text(self) -> str:
        return "\n".join(
            part.strip() for part in self._message_parts if part and part.strip()
        ).strip()

    def on_connect(self, connection: Any) -> None:
        self._connection = connection

    async def session_update(self, session_id: str, update: Any, **kwargs: Any) -> None:
        del session_id, kwargs
        update_type = type(update).__name__
        if update_type == "AgentMessageChunk":
            text = _text_content(update)
            if text:
                self._message_parts.append(text)
                self._emit(AgentEvent(type="message", text=text, name=self._agent_id))
            return
        if update_type == "AgentThoughtChunk":
            text = _text_content(update)
            if text:
                self._emit(AgentEvent(type="status", text=text, name=self._agent_id))
            return
        if update_type in ("ToolCallStart", "ToolCallProgress", "ToolCallUpdate"):
            name = str(
                getattr(update, "name", None)
                or getattr(update, "title", None)
                or getattr(update, "kind", None)
                or ""
            )
            data: dict[str, Any] = {
                "status": str(getattr(update, "status", "") or ""),
                "kind": str(getattr(update, "kind", "") or ""),
                "tool_call_id": str(getattr(update, "tool_call_id", "") or ""),
            }
            raw_input = getattr(update, "raw_input", None)
            if raw_input is not None:
                data["input"] = _safe_dict(raw_input)
            self._emit(
                AgentEvent(type="tool", name=name, text=name, data=data)
            )
            return
        if update_type == "AgentPlanUpdate":
            self._emit(
                AgentEvent(
                    type="status",
                    text="plan_updated",
                    name=self._agent_id,
                )
            )
            return
        if update_type in ("AvailableCommandsUpdate", "CurrentModeUpdate", "UsageUpdate"):
            self._emit(
                AgentEvent(
                    type="status",
                    text=update_type,
                    name=self._agent_id,
                    data={},
                )
            )

    async def request_permission(
        self,
        session_id: str,
        tool_call: Any,
        options: list[Any],
        **kwargs: Any,
    ) -> Any:
        del session_id, kwargs
        import acp.schema as schema

        title = str(
            getattr(tool_call, "title", "") or getattr(tool_call, "name", "") or ""
        ).strip()
        if not title:
            title = "Permission required"
        permission_options: list[PermissionOption] = []
        for option in options or []:
            option_id = str(getattr(option, "option_id", "") or getattr(option, "optionId", ""))
            if not option_id:
                continue
            permission_options.append(
                PermissionOption(
                    id=option_id,
                    label=str(getattr(option, "name", "") or option_id),
                    description="",
                    kind=str(getattr(option, "kind", "") or ""),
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
                getattr(tool_call, "name", None)
                or getattr(tool_call, "kind", None)
                or ""
            ),
            title=title,
            message="",
            input=_safe_dict(getattr(tool_call, "raw_input", None)),
            options=permission_options,
            agent=self._agent_id,
        )
        decision = await self._request_permission(request)
        chosen = str(decision.option_id or "")
        valid_ids = {item.id for item in permission_options}
        if chosen not in valid_ids:
            if decision.allowed:
                allow = next(
                    (
                        item.id
                        for item in permission_options
                        if item.kind.startswith("allow")
                    ),
                    "",
                )
                chosen = allow or next(iter(valid_ids))
            else:
                reject = next(
                    (
                        item.id
                        for item in permission_options
                        if item.kind.startswith("reject")
                    ),
                    "",
                )
                chosen = reject or ""
        if not chosen or (not permission_decision_allows(chosen, permission_options) and decision.allowed):
            return schema.RequestPermissionResponse(
                outcome=schema.DeniedOutcome()
            )
        return schema.RequestPermissionResponse(
            outcome=schema.AllowedOutcome(optionId=chosen)
        )

    async def write_text_file(
        self, session_id: str, path: str, content: str, **kwargs: Any
    ) -> Any:
        del session_id, kwargs
        import acp.schema as schema

        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(content), encoding="utf-8")
        return schema.WriteTextFileResponse()

    async def read_text_file(
        self,
        session_id: str,
        path: str,
        line: int | None = None,
        limit: int | None = None,
        **kwargs: Any,
    ) -> Any:
        del session_id, kwargs
        import acp.schema as schema

        text = Path(path).read_text(encoding="utf-8", errors="replace")
        if line is not None or limit is not None:
            lines = text.splitlines()
            start = max(0, int(line or 1) - 1)
            selected = lines[start : start + int(limit)] if limit is not None else lines[start:]
            text = "\n".join(selected)
        return schema.ReadTextFileResponse(content=text)

    async def create_terminal(
        self, session_id: str, command: str, **kwargs: Any
    ) -> Any:
        del session_id, command, kwargs
        raise RuntimeError("terminal capability is not advertised")

    async def terminal_output(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        del session_id, terminal_id, kwargs
        raise RuntimeError("terminal capability is not advertised")

    async def release_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        del session_id, terminal_id, kwargs
        import acp.schema as schema

        return schema.ReleaseTerminalResponse()

    async def wait_for_terminal_exit(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        del session_id, terminal_id, kwargs
        raise RuntimeError("terminal capability is not advertised")

    async def kill_terminal(
        self, session_id: str, terminal_id: str, **kwargs: Any
    ) -> Any:
        del session_id, terminal_id, kwargs
        import acp.schema as schema

        return schema.KillTerminalResponse()

    async def create_elicitation(
        self, message: str, mode: Any, **kwargs: Any
    ) -> Any:
        del kwargs
        import acp.schema as schema

        if not _is_form_mode(mode):
            return schema.DeclineElicitationResponse()
        parsed = _build_elicitation_prompt(
            message,
            mode,
            self._agent_id or "agent",
        )
        if parsed is None:
            return schema.DeclineElicitationResponse()
        prompt_request, convert = parsed
        if self._request_user_prompt is None:
            return schema.DeclineElicitationResponse()
        decision = await self._request_user_prompt(prompt_request)
        if not isinstance(decision, UserPromptDecision):
            return schema.DeclineElicitationResponse()
        if decision.status == "answered":
            content = convert(decision.result)
            if not isinstance(content, dict) or not content:
                return schema.DeclineElicitationResponse()
            return schema.AcceptElicitationResponse(content=content)
        if decision.status in ("cancelled", "expired"):
            return schema.CancelElicitationResponse()
        return schema.DeclineElicitationResponse()

    async def complete_elicitation(
        self, elicitation_id: str, **kwargs: Any
    ) -> None:
        del elicitation_id, kwargs
        return None

    async def mcp_message(
        self,
        server_id: str,
        request_id: str,
        method: str,
        params: dict[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        del server_id, method, params, kwargs
        import acp.schema as schema

        return schema.McpErrorResponse(
            jsonrpc="2.0",
            id=request_id,
            error={"code": -32601, "message": "MCP server forwarding is not supported"},
        )

    async def auth_status_update(self, state: Any, accounts: Any = None, **kwargs: Any) -> None:
        del state, accounts, kwargs
        return None

    async def quota_status_update(self, pools: Any, **kwargs: Any) -> None:
        del pools, kwargs
        return None

    async def ext_method(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        del method, params
        return {}

    async def ext_notification(self, method: str, params: dict[str, Any]) -> None:
        del method, params
        return None


class AcpDriver(AgentDriver):
    id = "acp"

    def __init__(self, *, agent_id: str, argv: list[str] | tuple[str, ...]) -> None:
        self._agent_id = str(agent_id or "")
        self._argv = [str(item) for item in argv if str(item)]

    def _command_available(self) -> bool:
        if not self._argv:
            return False
        return shutil.which(self._argv[0]) is not None

    def available(self) -> bool:
        if not self._command_available():
            return False
        try:
            import acp  # noqa: F401  # type: ignore[import-not-found]
        except Exception:  # noqa: BLE001 - optional import boundary
            return False
        return True

    def info(self) -> dict[str, Any]:
        return {
            "driver": self.id,
            "available": self.available(),
            "agent": self._agent_id,
            "command": list(self._argv),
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
        try:
            import acp
            import acp.schema as schema
            from acp.stdio import spawn_agent_process
        except Exception as exc:  # noqa: BLE001 - optional import boundary
            raise DriverUnavailable(
                f"agent-client-protocol is not installed: {exc}"
            ) from exc
        command = self._argv[0]
        args = self._argv[1:]
        merged_env = dict(os.environ)
        merged_env.update({str(k): str(v) for k, v in request.session_env.items()})
        client = _AcpClient(
            agent_id=request.agent_id or self._agent_id,
            emit=emit,
            request_permission=request_permission,
            request_user_prompt=request_user_prompt,
        )
        hek_command = shutil.which("hek") or "hek"
        mcp_server = schema.McpServerStdio(
            name="hek",
            command=hek_command,
            args=["mcp"],
            env=[
                schema.EnvVariable(name=str(key), value=str(value))
                for key, value in sorted(merged_env.items())
            ],
        )
        capabilities = schema.ClientCapabilities(
            elicitation=schema.ElicitationCapabilities(
                form=schema.ElicitationFormCapabilities()
            )
        )
        session_id = ""
        try:
            async with spawn_agent_process(
                client,
                command,
                *args,
                env=merged_env,
                cwd=request.root,
                use_unstable_protocol=True,
            ) as (conn, process):
                del process
                init_response = await conn.initialize(
                    acp.PROTOCOL_VERSION,
                    client_capabilities=capabilities,
                    client_info=schema.Implementation(
                        name="hek-desktop",
                        title="HEK Desktop",
                        version=str(KIT_VERSION),
                    ),
                )
                if request.resume_session:
                    agent_caps = getattr(init_response, "agent_capabilities", None)
                    session_caps = getattr(agent_caps, "session_capabilities", None)
                    if getattr(agent_caps, "load_session", False):
                        try:
                            await conn.load_session(
                                cwd=request.root,
                                session_id=request.resume_session,
                                mcp_servers=[mcp_server],
                            )
                            session_id = request.resume_session
                        except Exception:  # noqa: BLE001 - fallback to new session
                            session_id = ""
                    if not session_id and getattr(session_caps, "resume", None):
                        try:
                            await conn.resume_session(
                                session_id=request.resume_session,
                                cwd=request.root,
                                mcp_servers=[mcp_server],
                            )
                            session_id = request.resume_session
                        except Exception:  # noqa: BLE001 - fallback to new session
                            session_id = ""
                if not session_id:
                    session_response = await conn.new_session(
                        cwd=request.root,
                        mcp_servers=[mcp_server],
                    )
                    session_id = str(getattr(session_response, "session_id", "") or "")
                client.reset_message_buffer()
                try:
                    prompt_response = await conn.prompt(
                        session_id,
                        [schema.TextContentBlock(text=request.prompt)],
                    )
                except asyncio.CancelledError:
                    try:
                        await conn.cancel(session_id)
                    except Exception:  # noqa: BLE001 - best-effort graceful cancel
                        pass
                    raise
                stop_reason = str(getattr(prompt_response, "stop_reason", "") or "")
                return TurnResult(
                    text=client.message_text,
                    is_error=stop_reason == "refusal",
                    error="refusal" if stop_reason == "refusal" else "",
                    session_id=session_id,
                    stop_reason=stop_reason,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - structured turn error
            return TurnResult(is_error=True, error=str(exc) or type(exc).__name__)


__all__ = ["AcpDriver"]
