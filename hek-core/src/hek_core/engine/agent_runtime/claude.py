"""Claude Code structured driver backed by the official ``claude-agent-sdk``.

The SDK drives the Claude Code CLI over its structured stdio protocol and
exposes a ``can_use_tool`` callback for permission prompts, so HEK Desktop no
longer parses the interactive TUI or injects keystrokes into a PTY.
"""

from __future__ import annotations

import asyncio
import os
import shutil
from typing import Any

from .. import operation_policy
from .base import AgentDriver, DriverUnavailable, EventEmitter, PermissionCallback
from .models import (
    AgentEvent,
    PermissionRequest,
    PromptOption,
    TurnRequest,
    TurnResult,
    UserPromptRequest,
    default_permission_options,
    normalize_permission_mode,
)

_CLAUDE_READ_ONLY_TOOLS = frozenset(
    {
        "Read",
        "Glob",
        "Grep",
        "LS",
        "NotebookRead",
        "WebFetch",
        "WebSearch",
        "TodoRead",
    }
)


def _safe_dict(value: Any) -> dict[str, Any]:
    if isinstance(value, dict):
        try:
            # Ensure the payload is JSON-serializable before it reaches the queue.
            import json

            json.dumps(value, ensure_ascii=False, default=str)
            return dict(value)
        except (TypeError, ValueError):
            return {"value": str(value)}
    if value is None:
        return {}
    return {"value": str(value)}


class ClaudeSdkDriver(AgentDriver):
    id = "claude-sdk"

    def __init__(self, *, sdk: Any | None = None, agent_id: str = "claude") -> None:
        self._sdk = sdk
        self._agent_id = agent_id

    def _load_sdk(self) -> Any:
        if self._sdk is not None:
            return self._sdk
        try:
            import claude_agent_sdk  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - optional import boundary
            raise DriverUnavailable(f"claude-agent-sdk is not installed: {exc}") from exc
        self._sdk = claude_agent_sdk
        return claude_agent_sdk

    def available(self) -> bool:
        try:
            self._load_sdk()
        except DriverUnavailable:
            return False
        return True

    def info(self) -> dict[str, Any]:
        return {"driver": self.id, "available": self.available(), "agent": self._agent_id}

    async def run(
        self,
        request: TurnRequest,
        *,
        emit: EventEmitter,
        request_permission: PermissionCallback,
        request_user_prompt: Any | None = None,
    ) -> TurnResult:
        sdk = self._load_sdk()
        agent_id = request.agent_id or self._agent_id

        async def ask_user_question(tool_input: dict[str, Any]) -> dict[str, str] | None:
            if request_user_prompt is None:
                return None
            questions = tool_input.get("questions")
            if not isinstance(questions, list) or not questions:
                return None
            answers: dict[str, str] = {}
            for index, question in enumerate(questions):
                if not isinstance(question, dict):
                    continue
                text = str(question.get("question") or "").strip()
                header = str(question.get("header") or "").strip()
                if not text:
                    text = header or f"Question {index + 1}"
                raw_options = question.get("options")
                options: list[PromptOption] = []
                label_by_id: dict[str, str] = {}
                if isinstance(raw_options, list):
                    for option_index, option in enumerate(raw_options):
                        if not isinstance(option, dict):
                            continue
                        label = str(option.get("label") or option.get("id") or "").strip()
                        if not label:
                            continue
                        option_id = f"option_{option_index + 1}"
                        label_by_id[option_id] = label
                        options.append(
                            PromptOption(
                                id=option_id,
                                label=label,
                                description=str(option.get("description") or ""),
                            )
                        )
                multi = bool(question.get("multiSelect"))
                if options:
                    prompt = UserPromptRequest(
                        kind="multi" if multi else "single",
                        title=header or text,
                        message=text if header and header != text else "",
                        options=options,
                        max_selected=len(options) if multi else 1,
                        agent=agent_id,
                    )
                    decision = await request_user_prompt(prompt)
                    if getattr(decision, "status", "") != "answered":
                        return None
                    result = getattr(decision, "result", {}) or {}
                    selected = result.get("selected") if isinstance(result, dict) else []
                    ids = [str(item) for item in (selected or []) if str(item)]
                    labels = [label_by_id.get(item, item) for item in ids]
                    if not labels:
                        return None
                    answers[text] = ", ".join(labels) if multi else labels[0]
                else:
                    prompt = UserPromptRequest(
                        kind="text",
                        title=header or text,
                        message=text if header and header != text else "",
                        agent=agent_id,
                    )
                    decision = await request_user_prompt(prompt)
                    if getattr(decision, "status", "") != "answered":
                        return None
                    result = getattr(decision, "result", {}) or {}
                    answer = str(result.get("text") or "").strip() if isinstance(result, dict) else ""
                    if not answer:
                        return None
                    answers[text] = answer
            return answers

        async def can_use_tool(
            tool_name: str,
            tool_input: dict[str, Any],
            context: Any,
        ) -> Any:
            if str(tool_name or "") in ("AskUserQuestion", "ask_user_question"):
                answers = await ask_user_question(_safe_dict(tool_input))
                if answers is None:
                    return sdk.PermissionResultDeny(
                        message="User cancelled the question"
                    )
                return sdk.PermissionResultAllow(
                    updated_input={**dict(tool_input or {}), "answers": answers}
                )
            try:
                policy = operation_policy.evaluate_policy(
                    str(tool_name or ""), _safe_dict(tool_input)
                )
            except operation_policy.OperationPolicyError as exc:
                return sdk.PermissionResultDeny(
                    message=f"HEK operation policy is invalid: {exc}"
                )
            policy_decision = (
                str(policy.get("decision") or "ask") if policy.get("enabled") else ""
            )
            if policy_decision == "deny":
                return sdk.PermissionResultDeny(
                    message=(
                        f"Denied by HEK operation policy ({policy.get('tier')}): "
                        f"{policy.get('reason')}"
                    )
                )
            mode = normalize_permission_mode(request.permission_mode)
            if mode == "deny-all":
                return sdk.PermissionResultDeny(
                    message="Denied by HEK permission mode (--deny-all)"
                )
            if mode == "approve-all" and policy_decision != "ask":
                return sdk.PermissionResultAllow()
            if (
                mode == "approve-reads"
                and str(tool_name or "") in _CLAUDE_READ_ONLY_TOOLS
                and policy_decision != "ask"
            ):
                return sdk.PermissionResultAllow()
            title = str(getattr(context, "title", "") or "").strip()
            description = str(getattr(context, "description", "") or "").strip()
            if not title:
                title = f"Allow tool: {tool_name}"
            permission = PermissionRequest(
                tool_name=str(tool_name or ""),
                title=title,
                message=description,
                input=_safe_dict(tool_input),
                options=default_permission_options(),
                agent=agent_id,
            )
            decision = await request_permission(permission)
            if decision.allowed:
                return sdk.PermissionResultAllow()
            return sdk.PermissionResultDeny(
                message=decision.message or "Denied by user in HEK Desktop"
            )

        env = dict(request.session_env)
        hek_command = shutil.which("hek") or "hek"
        mcp_env = dict(request.session_env)
        if os.environ.get("HEK_GLOBAL_DIR"):
            mcp_env["HEK_GLOBAL_DIR"] = str(os.environ["HEK_GLOBAL_DIR"])
        options_kwargs: dict[str, Any] = {
            "cwd": request.root,
            "env": env,
            "permission_mode": "default",
            "can_use_tool": can_use_tool,
            # Load the project's HEK MCP configuration (.mcp.json), root entry
            # instructions (CLAUDE.md) and local CLI settings just like the CLI.
            "setting_sources": ["user", "project", "local"],
            # Inject the HEK MCP server for this Desktop session explicitly so
            # the business channel does not depend on project config drift.
            "mcp_servers": {
                "hek": {
                    "type": "stdio",
                    "command": hek_command,
                    "args": ["mcp"],
                    "env": mcp_env,
                }
            },
        }
        if request.resume_session:
            options_kwargs["resume"] = request.resume_session
        if request.model:
            options_kwargs["model"] = request.model
        try:
            options = sdk.ClaudeAgentOptions(**options_kwargs)
        except Exception as exc:  # noqa: BLE001 - surface SDK construction errors
            return TurnResult(is_error=True, error=str(exc) or "cannot configure Claude SDK")

        final_text = ""
        result_text: str | None = None
        is_error = False
        error = ""
        session_id = ""
        stop_reason = ""
        message_parts: list[str] = []
        try:
            async for message in sdk.query(prompt=request.prompt, options=options):
                name = type(message).__name__
                if name == "AssistantMessage":
                    for block in getattr(message, "content", ()) or ():
                        block_name = type(block).__name__
                        if block_name == "TextBlock":
                            text = str(getattr(block, "text", "") or "")
                            if text:
                                message_parts.append(text)
                                emit(
                                    AgentEvent(
                                        type="message",
                                        text=text,
                                        name=agent_id,
                                    )
                                )
                        elif block_name == "ToolUseBlock":
                            tool_name = str(getattr(block, "name", "") or "")
                            emit(
                                AgentEvent(
                                    type="tool",
                                    name=tool_name,
                                    text=tool_name,
                                    data={"input": _safe_dict(getattr(block, "input", None))},
                                )
                            )
                        elif block_name == "ThinkingBlock":
                            emit(AgentEvent(type="status", text="thinking", name=agent_id))
                    sid = getattr(message, "session_id", None)
                    if sid:
                        session_id = str(sid)
                elif name == "UserMessage":
                    # Tool results are not tool calls; emitting them here only
                    # produced bogus ``call_<id>`` tool entries in the UI.
                    continue
                elif name == "ResultMessage":
                    raw_result = getattr(message, "result", None)
                    if raw_result is not None:
                        result_text = str(raw_result)
                    is_error = bool(getattr(message, "is_error", False))
                    stop_reason = str(
                        getattr(message, "stop_reason", None)
                        or getattr(message, "subtype", "")
                        or ""
                    )
                    if is_error:
                        errors = getattr(message, "errors", None) or []
                        error = "; ".join(str(item) for item in errors if item) or (
                            str(getattr(message, "subtype", "") or "")
                            or "Claude turn failed"
                        )
                    sid = getattr(message, "session_id", None)
                    if sid:
                        session_id = str(sid)
                elif name in ("StreamEvent", "SystemMessage"):
                    subtype = str(getattr(message, "subtype", "") or "")
                    if subtype:
                        emit(AgentEvent(type="status", text=subtype, name=agent_id))
            if result_text is not None and result_text.strip():
                final_text = result_text.strip()
            elif message_parts:
                final_text = "\n".join(part.strip() for part in message_parts if part.strip()).strip()
            return TurnResult(
                text=final_text,
                is_error=is_error,
                error=error,
                session_id=session_id,
                stop_reason=stop_reason,
            )
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001 - turn error is structured data
            return TurnResult(
                text=final_text,
                is_error=True,
                error=str(exc) or type(exc).__name__,
                session_id=session_id,
            )


__all__ = ["ClaudeSdkDriver"]
