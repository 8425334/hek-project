"""Agent Client Protocol (ACP) structured driver.

Uses the official ``agent-client-protocol`` Python SDK to drive any
ACP-compatible CLI (Gemini CLI, OpenCode, adapters, ...). Streaming output
arrives as ``session/update`` notifications and permission prompts arrive as
first-class ``session/request_permission`` requests.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from pathlib import Path
from typing import Any

from ... import KIT_VERSION
from .base import AgentDriver, DriverUnavailable, EventEmitter, PermissionCallback
from .models import (
    AgentEvent,
    PermissionOption,
    PermissionRequest,
    TurnRequest,
    TurnResult,
    permission_decision_allows,
)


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
    ) -> None:
        self._agent_id = agent_id
        self._emit = emit
        self._request_permission = request_permission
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
        del message, mode, kwargs
        import acp.schema as schema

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
        )
        try:
            async with spawn_agent_process(
                client,
                command,
                *args,
                env=merged_env,
                cwd=request.root,
            ) as (conn, process):
                del process
                await conn.initialize(
                    acp.PROTOCOL_VERSION,
                    client_capabilities=schema.ClientCapabilities(),
                    client_info=schema.Implementation(
                        name="hek-desktop",
                        title="HEK Desktop",
                        version=str(KIT_VERSION),
                    ),
                )
                session_response = await conn.new_session(cwd=request.root)
                session_id = str(getattr(session_response, "session_id", "") or "")
                client.reset_message_buffer()
                prompt_response = await conn.prompt(
                    session_id,
                    [schema.TextContentBlock(text=request.prompt)],
                )
                stop_reason = str(getattr(prompt_response, "stop_reason", "") or "")
                return TurnResult(
                    text=client.message_text,
                    is_error=stop_reason in ("refusal", "error"),
                    error=stop_reason if stop_reason in ("refusal", "error") else "",
                    session_id=session_id,
                    stop_reason=stop_reason,
                )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - structured turn error
            return TurnResult(is_error=True, error=str(exc) or type(exc).__name__)


__all__ = ["AcpDriver"]
