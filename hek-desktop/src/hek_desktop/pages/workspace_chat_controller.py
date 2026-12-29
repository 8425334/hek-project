"""Controller for workspace conversation history and agent chat."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from ..components.workspace_chat_dialog import WorkspaceChatDialog
from ..i18n import tr
from ..services.agent_cli import agent_label
from ..services.agent_language import append_agent_language_instruction
from ..services.conversation_store import ConversationStore, conversation_key
from ..services.desktop_request_service import DesktopRequestService
from .agent_session_controller import AgentSessionController


_AUXILIARY_PROMPT_KEYS = {
    "requirement_create": "workspace.chat.prompt_requirement_create",
    "requirement_explore": "workspace.chat.prompt_requirement_explore",
    "code_analysis": "workspace.chat.prompt_code_analysis",
}


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conversation_title(events: list[dict[str, Any]]) -> str:
    for event in events:
        if not isinstance(event, dict) or event.get("type") != "user":
            continue
        text = " ".join(str(event.get("text") or "").split())
        if text:
            return text if len(text) <= 48 else text[:47].rstrip() + "…"
    return ""


class WorkspaceChatController(QObject):
    """Owns workspace conversations, agent session lifecycle and persistence."""

    conversations_changed = Signal()

    def __init__(
        self,
        parent_widget: QWidget,
        dialog: WorkspaceChatDialog,
        *,
        conversation_store: ConversationStore | None = None,
        desktop_request_service: DesktopRequestService | None = None,
        terminal_session_factory: object | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._dialog = dialog
        self._store = conversation_store or ConversationStore()
        self._dock = dialog.chat_dock
        self._key = ""
        self._bound = False
        self._workspace_id = ""
        self._workspace_name = ""
        self._workspace_path = ""
        self._core_workspace_id: str | None = None
        self._workspace_language = ""
        self._projects: list[dict[str, str]] = []
        self._selected_path = ""
        self._root = ""
        self._state: dict[str, Any] = {
            "version": 1,
            "workspace_id": "",
            "active_id": "",
            "conversations": [],
        }

        self._agent = AgentSessionController(
            dialog,
            self._dock,
            desktop_request_service,
            terminal_session_factory,
            session_kind="workspace",
            persistent_session=True,
            prompt_builder=self._build_prompt,
            header_title_builder=lambda label: f"{label} · {self._dialog_title()}",
            activity_detail_provider=lambda: self._selected_path or self._workspace_path,
            on_turn_finished=self._save_current,
            on_events_changed=self._save_current,
        )

        dialog.new_conversation_requested.connect(self.new_conversation)
        dialog.conversation_selected.connect(self.select_conversation)
        self._dock.auxiliary_action_requested.connect(self.on_auxiliary_action)

    # ── accessors ─────────────────────────────────────────────────────────
    @property
    def agent(self) -> AgentSessionController:
        return self._agent

    @property
    def state(self) -> dict[str, Any]:
        return self._state

    @property
    def active_id(self) -> str:
        return str(self._state.get("active_id") or "")

    @property
    def conversations(self) -> list[dict[str, Any]]:
        raw = self._state.get("conversations")
        return [dict(item) for item in raw] if isinstance(raw, list) else []

    @property
    def root(self) -> str:
        return self._root

    # ── binding ───────────────────────────────────────────────────────────
    def bind(self, scope: Any, selected_path: str = "") -> None:
        workspace = getattr(scope, "workspace", None)
        workspace_id = str(getattr(workspace, "workspace_id", "") or "")
        workspace_name = str(getattr(workspace, "name", "") or "")
        workspace_path = str(getattr(workspace, "path", "") or "")
        language = str(getattr(workspace, "agent_language", "") or "")
        projects: list[dict[str, str]] = []
        for project in list(getattr(scope, "projects", ()) or []):
            path = str(getattr(project, "path", "") or "")
            if path:
                projects.append(
                    {
                        "name": str(getattr(project, "name", "") or Path(path).name),
                        "path": path,
                    }
                )
        self._workspace_id = workspace_id
        self._workspace_name = workspace_name
        self._workspace_path = workspace_path
        self._core_workspace_id = getattr(scope, "core_workspace_id", None)
        self._workspace_language = language
        self._projects = projects
        key = conversation_key(workspace_id, workspace_path)
        if self._bound and key == self._key:
            self.set_selected_project(selected_path)
            return
        self._key = key
        self._bound = True
        self._state = self._store.load(key)
        self._state["workspace_id"] = workspace_id
        conversations = self._state.get("conversations")
        if not isinstance(conversations, list):
            conversations = []
            self._state["conversations"] = conversations
        if not conversations or not all(
            isinstance(item, dict) and item.get("id") for item in conversations
        ):
            conversations = [self._new_conversation_record()] + [
                item for item in conversations
                if isinstance(item, dict) and item.get("id")
            ]
            self._state["conversations"] = conversations
        active_id = str(self._state.get("active_id") or "")
        if not any(item.get("id") == active_id for item in conversations):
            active_id = str(conversations[0].get("id") or "")
        self._state["active_id"] = active_id
        self._show_active_conversation(selected_path=selected_path)
        self._persist_state()

    def set_selected_project(self, path: str) -> None:
        self._selected_path = str(path or "")
        root = self._selected_path or self._workspace_path
        self._root = root
        self._agent.set_root(root, self._core_workspace_id)
        self._sync_dock_context()
        if self._bound:
            self._save_current()

    def close(self) -> None:
        if self._bound:
            self._save_current()
        self._agent.shutdown()
        self._bound = False
        self._key = ""

    # ── conversations ─────────────────────────────────────────────────────
    def _new_conversation_record(self) -> dict[str, Any]:
        now = _now()
        return {
            "id": f"conv-{uuid.uuid4().hex[:12]}",
            "title": "",
            "created_at": now,
            "updated_at": now,
            "events": [],
        }

    def _conversations_list(self) -> list[dict[str, Any]]:
        raw = self._state.get("conversations")
        if not isinstance(raw, list):
            raw = []
            self._state["conversations"] = raw
        return raw

    def _active_conversation(self) -> dict[str, Any] | None:
        active_id = self.active_id
        for item in self._conversations_list():
            if isinstance(item, dict) and str(item.get("id") or "") == active_id:
                return item
        return None

    def _conversation_by_id(self, conversation_id: str) -> dict[str, Any] | None:
        for item in self._conversations_list():
            if isinstance(item, dict) and str(item.get("id") or "") == conversation_id:
                return item
        return None

    def _sync_dialog_conversations(self) -> None:
        items = [
            {"id": str(item.get("id") or ""), "title": str(item.get("title") or "")}
            for item in self._conversations_list()
            if isinstance(item, dict) and item.get("id")
        ]
        self._dialog.set_conversations(items, self.active_id)

    def _show_active_conversation(self, *, selected_path: str = "") -> None:
        if selected_path:
            self._selected_path = str(selected_path)
        root = self._selected_path or self._workspace_path
        self._root = root
        self._agent.set_root(root, self._core_workspace_id)
        self._sync_dialog_conversations()
        conversation = self._active_conversation()
        events = conversation.get("events") if isinstance(conversation, dict) else []
        self._dialog.set_conversation_events(
            [dict(item) for item in events if isinstance(item, dict)]
            if isinstance(events, list)
            else []
        )
        self._sync_dock_context()

    def _sync_dock_context(self) -> None:
        self._agent.set_root(self._root, self._core_workspace_id)
        agent_id = self._agent.agent_id()
        label = agent_label(agent_id)
        self._dock.set_agent(label)
        context = ""
        if self._selected_path:
            context = Path(self._selected_path).name
        if not context:
            context = self._workspace_name
        self._dock.set_context(context)

    def new_conversation(self) -> None:
        if not self._bound:
            return
        current = self._active_conversation()
        current_events = current.get("events") if isinstance(current, dict) else None
        if current is not None and not current_events:
            # Reuse an empty conversation instead of piling up blanks.
            self._dialog.set_conversations(
                [
                    {
                        "id": str(item.get("id") or ""),
                        "title": str(item.get("title") or ""),
                    }
                    for item in self._conversations_list()
                    if isinstance(item, dict)
                ],
                self.active_id,
            )
            return
        self._save_current()
        self._agent.stop(silent=True)
        conversation = self._new_conversation_record()
        self._conversations_list().insert(0, conversation)
        self._state["active_id"] = conversation["id"]
        self._show_active_conversation()
        self._persist_state()
        self.conversations_changed.emit()

    def select_conversation(self, conversation_id: str) -> None:
        if not self._bound or not conversation_id:
            return
        if conversation_id == self.active_id:
            return
        if self._conversation_by_id(conversation_id) is None:
            return
        self._save_current()
        self._agent.stop(silent=True)
        self._state["active_id"] = conversation_id
        self._show_active_conversation()
        self._persist_state()
        self.conversations_changed.emit()

    def on_auxiliary_action(self, action: str) -> None:
        key = _AUXILIARY_PROMPT_KEYS.get(str(action or ""))
        if key is None:
            return
        self._dock.set_draft(tr(key))
        self._dock.input_field.setFocus()

    # ── persistence ───────────────────────────────────────────────────────
    def _persist_state(self) -> None:
        if not self._bound or not self._key:
            return
        try:
            self._store.save(self._key, self._state)
        except OSError:
            pass

    def _save_current(self) -> None:
        if not self._bound or not self._key:
            return
        conversation = self._active_conversation()
        if conversation is None:
            return
        events = [dict(item) for item in self._dock.events if isinstance(item, dict)]
        conversation["events"] = events
        if not conversation.get("title"):
            title = _conversation_title(events)
            if title:
                conversation["title"] = title
                self._dialog.update_conversation_title(
                    str(conversation.get("id") or ""), title
                )
        conversation["updated_at"] = _now()
        self._persist_state()

    # ── prompt ────────────────────────────────────────────────────────────
    def _transcript_text(self, current_text: str) -> str:
        lines: list[str] = []
        for event in self._dock.events:
            if not isinstance(event, dict):
                continue
            kind = event.get("type")
            if kind == "user":
                text = str(event.get("text") or "").strip()
                if text:
                    lines.append(f"User: {text}")
            elif kind == "agent":
                text = str(event.get("text") or "").strip()
                if text:
                    lines.append(f"Assistant: {text}")
        current = f"User: {current_text.strip()}"
        if lines and lines[-1] == current:
            lines.pop()
        bounded: list[str] = []
        total = 0
        for line in reversed(lines):
            if len(bounded) >= 20 or total + len(line) > 12000:
                break
            bounded.append(line)
            total += len(line) + 1
        bounded.reverse()
        if len(bounded) < len(lines):
            bounded.insert(0, "(earlier conversation truncated)")
        return "\n".join(bounded)

    def _project_context(self) -> str:
        return ", ".join(
            f"{item['name']}={item['path']}"
            for item in self._projects
            if item.get("path")
        )

    def _dialog_title(self) -> str:
        return tr("workspace.chat.title")

    def _build_prompt(self, text: str) -> str:
        transcript = self._transcript_text(text)
        lines = [
            "[HEK workspace chat] "
            f"workspace={self._workspace_name or '-'}; workspace_id={self._workspace_id or '-'}; "
            f"root={self._root or '-'}; projects: {self._project_context() or '-'}. ",
            (
                "You are the engineering agent inside HEK Desktop for this workspace. "
                "Reply to the user's message and help with the project's code, requirements, "
                "gates and HEK operations. Follow the HEK engineering Skill via the HEK MCP "
                "server when useful; ask before destructive changes and never bypass HEK "
                "governance or gates."
            ),
        ]
        if transcript:
            lines.append("Conversation so far:\n" + transcript)
        lines.append(f"User: {text}")
        prompt = "\n".join(lines)
        return append_agent_language_instruction(
            prompt, workspace_language=self._workspace_language or None
        )


__all__ = ["WorkspaceChatController"]
