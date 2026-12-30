"""UI-independent per-conversation dock state for background Agent turns.

Each workbench conversation owns one :class:`ConversationDock`.  It keeps the
authoritative event log (including stream, tool calls, questions and gates)
and mirrors only the chat-worthy subset (user messages, final agent answers,
errors) into the visible ``AgentDock`` when the conversation is active.  All
Agent-run operations are rendered by the session workspace panel instead.
"""

from __future__ import annotations

import re
from typing import Any, Callable

from ..services.tool_call_filter import should_hide_tool_call, visible_tool_labels

CHAT_EVENT_TYPES = ("user", "agent", "error")
_NOISE_LINE_RE = re.compile(r"(?m)^\s*\[(?:status|tool)\][^\n]*\n?")


def clean_stream_text(text: str) -> str:
    """Drop raw driver trace noise such as ``[status]`` / ``[tool]`` lines."""
    raw = str(text or "")
    if "[status]" not in raw and "[tool]" not in raw:
        return raw
    cleaned = _NOISE_LINE_RE.sub("", raw)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip("\n")


def chat_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Return a copy of events that belong in the conversation feed."""
    result: list[dict[str, Any]] = []
    for item in events or []:
        if not isinstance(item, dict):
            continue
        if str(item.get("type") or "") not in CHAT_EVENT_TYPES:
            continue
        event = dict(item)
        if event.get("type") == "stream":
            event["live"] = False
            event["collapsed"] = True
        result.append(event)
    return result


class ConversationDock:
    """In-memory event/status store for one conversation's Agent session."""

    def __init__(
        self,
        events: list[Any] | None = None,
        *,
        agent_name: str = "",
        permission_mode: str = "approve-all",
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._events: list[dict[str, Any]] = []
        for item in events or []:
            if not isinstance(item, dict):
                continue
            event = dict(item)
            if event.get("type") == "stream":
                event["text"] = clean_stream_text(str(event.get("text") or ""))
                if not event["text"]:
                    continue
                event["live"] = False
                event.setdefault("collapsed", True)
            elif event.get("type") == "tool_calls":
                raw_tools = event.get("tools")
                items = raw_tools if isinstance(raw_tools, list) else []
                labels = visible_tool_labels(
                    [
                        item.get("label") if isinstance(item, dict) else item
                        for item in items
                    ]
                )
                if not labels:
                    continue
                event["tools"] = [{"label": label} for label in labels]
            self._events.append(event)
        self._ui: Any | None = None
        self._busy = False
        self._status = "idle"
        self._agent_name = str(agent_name or "")
        self._permission_mode = str(permission_mode or "approve-all")
        self._stream_event: dict[str, Any] | None = None
        self._on_change = on_change

    def set_on_change(self, callback: Callable[[], None] | None) -> None:
        self._on_change = callback

    def _notify_change(self) -> None:
        callback = self._on_change
        if callback is None:
            return
        try:
            callback()
        except Exception:  # noqa: BLE001 - UI notification is best-effort
            pass

    # ── properties ────────────────────────────────────────────────────────
    @property
    def events(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._events]

    def snapshot_events(self) -> list[dict[str, Any]]:
        """Return the authoritative full event log of this conversation."""
        return [dict(item) for item in self._events]

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def status(self) -> str:
        return self._status

    @property
    def permission_mode(self) -> str:
        return self._permission_mode or "approve-all"

    @property
    def agent_name(self) -> str:
        return self._agent_name

    @property
    def ui_attached(self) -> bool:
        return self._ui is not None

    @property
    def ui_events(self) -> list[dict[str, Any]]:
        return chat_events(self._events)

    # ── attachment to the visible AgentDock ───────────────────────────────
    def attach_ui(self, ui: Any) -> None:
        self._ui = ui
        ui.set_messages(chat_events(self._events))
        ui.set_permission_mode(self.permission_mode)
        ui.set_agent(self._agent_name)
        ui.set_busy(self._busy)
        ui.set_status(self._status)

    def detach_ui(self) -> None:
        self._ui = None

    # ── AgentDock-compatible API ──────────────────────────────────────────
    def set_permission_mode(self, mode: str) -> None:
        self._permission_mode = str(mode or "approve-all")

    def set_agent(self, agent_name: str) -> None:
        self._agent_name = str(agent_name or "")

    def set_status(self, status: str, *, text: str | None = None) -> None:
        self._status = str(status or "idle")
        if self._ui is not None:
            try:
                self._ui.set_status(self._status, text=text)
            except RuntimeError:
                self._ui = None
        self._notify_change()

    def set_busy(self, busy: bool) -> None:
        self._busy = bool(busy)
        if self._ui is not None:
            try:
                self._ui.set_busy(self._busy)
            except RuntimeError:
                self._ui = None
        self._notify_change()

    def append_event(self, event: dict[str, Any]) -> None:
        if not isinstance(event, dict):
            return
        payload = dict(event)
        self._events.append(payload)
        if str(payload.get("type") or "") in CHAT_EVENT_TYPES and self._ui is not None:
            try:
                self._ui.append_event(dict(payload))
            except RuntimeError:
                self._ui = None
        self._notify_change()

    def record_tool_call(self, group_id: str, tool: str) -> None:
        gid = str(group_id or "")
        label = str(tool or "tool").strip() or "tool"
        if not gid or should_hide_tool_call(label):
            return
        event = next(
            (
                item
                for item in self._events
                if isinstance(item, dict)
                and item.get("type") == "tool_calls"
                and str(item.get("id") or "") == gid
            ),
            None,
        )
        if event is None:
            event = {
                "type": "tool_calls",
                "id": gid,
                "tools": [],
                "expanded": False,
            }
            self._events.append(event)
        tools = event.get("tools")
        if not isinstance(tools, list):
            tools = []
            event["tools"] = tools
        tools.append({"label": label})
        self._notify_change()

    def resolve_question(
        self,
        question_id: str,
        selected: list[str],
        *,
        cancelled: bool = False,
    ) -> bool:
        qid = str(question_id or "")
        if not qid:
            return False
        labels = [str(item) for item in (selected or []) if str(item).strip()]
        updated = False
        for event in self._events:
            if (
                isinstance(event, dict)
                and event.get("type") == "question"
                and str(event.get("id") or event.get("question_id") or "") == qid
                and not event.get("resolved")
            ):
                event["resolved"] = True
                event["cancelled"] = bool(cancelled)
                event["selected"] = labels
                event.pop("options", None)
                updated = True
        self._notify_change()
        return updated

    def start_agent_output(self, agent_name: str = "") -> None:
        if self._stream_event is not None:
            self._stream_event["live"] = False
        event = {
            "type": "stream",
            "agent": str(agent_name or self._agent_name),
            "text": "",
            "live": True,
            "collapsed": True,
        }
        self._events.append(event)
        self._stream_event = event
        self._notify_change()

    def set_agent_output(self, text: str) -> None:
        payload = clean_stream_text(str(text or ""))
        event = self._stream_event
        if event is None:
            event = next(
                (
                    item
                    for item in reversed(self._events)
                    if item.get("type") == "stream" and item.get("live")
                ),
                None,
            )
            self._stream_event = event
        if event is not None and payload != str(event.get("text") or ""):
            event["text"] = payload
            self._notify_change()

    def finish_agent_output(self) -> None:
        if self._stream_event is not None:
            self._stream_event["live"] = False
        self._notify_change()


__all__ = ["CHAT_EVENT_TYPES", "ConversationDock", "chat_events", "clean_stream_text"]
