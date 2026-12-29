"""Controller for global workbench conversations and agent chat.

Conversations are stored in one global store and each carries its working
project (``project_path`` / ``project_name`` / ``workspace_id``). The sidebar
groups history by project, while the chat composer lets the user pick a working
project for a new conversation.
"""

from __future__ import annotations

import os
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from .workspace_chat_page import WorkspaceChatPage
from ..i18n import tr
from ..services.agent_cli import AGENT_LABELS, agent_label
from ..services.agent_language import append_agent_language_instruction
from ..services.agent_selection_service import AgentSelectionService
from ..services.conversation_store import ConversationStore, WORKBENCH_KEY
from ..services.desktop_request_service import DesktopRequestService
from ..services.markdown_service import (
    list_markdown_files,
    read_markdown_file,
    resolve_markdown_link,
)
from .agent_session_controller import AgentSessionController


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


def _conversation_preview(events: list[dict[str, Any]]) -> str:
    for event in reversed(events):
        if not isinstance(event, dict) or event.get("type") not in ("user", "agent"):
            continue
        text = " ".join(str(event.get("text") or "").split())
        if text:
            return text if len(text) <= 72 else text[:71].rstrip() + "…"
    return ""


def _same_path(first: str, second: str) -> bool:
    left = str(first or "").strip()
    right = str(second or "").strip()
    if not left or not right:
        return False
    try:
        return os.path.normcase(os.path.normpath(left)) == os.path.normcase(
            os.path.normpath(right)
        )
    except (OSError, ValueError):
        return left == right


class WorkspaceChatController(QObject):
    """Owns global conversations, agent session lifecycle and persistence."""

    conversations_changed = Signal()
    status_message = Signal(str, int)
    agent_selected = Signal(str)
    project_requested = Signal(str)
    project_browse_requested = Signal()
    active_project_changed = Signal(str)

    def __init__(
        self,
        parent_widget: QWidget,
        dialog: WorkspaceChatPage,
        *,
        conversation_store: ConversationStore | None = None,
        desktop_request_service: DesktopRequestService | None = None,
        selection_service: AgentSelectionService | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._dialog = dialog
        self._store = conversation_store or ConversationStore()
        self._selection = selection_service or AgentSelectionService()
        self._dock = dialog.chat_dock
        self._key = WORKBENCH_KEY
        self._bound = True
        self._workspace_id = ""
        self._workspace_name = ""
        self._workspace_path = ""
        self._core_workspace_id: str | None = None
        self._workspace_language = ""
        self._projects: list[dict[str, str]] = []
        self._selected_path = ""
        self._root = ""
        self._state: dict[str, Any] = self._store.load(self._key)
        self._ensure_active_conversation()
        self._enrich_legacy_projects()

        self._agent = AgentSessionController(
            dialog,
            self._dock,
            desktop_request_service,
            session_kind="workspace",
            persistent_session=True,
            prompt_builder=self._build_prompt,
            activity_detail_provider=lambda: self._selected_path or self._workspace_path,
            on_turn_finished=self._save_current,
            on_events_changed=self._save_current,
        )

        dialog.new_conversation_requested.connect(self.new_conversation)
        dialog.conversation_selected.connect(self.select_conversation)
        dialog.conversation_delete_requested.connect(self.delete_conversation)
        dialog.project_selected.connect(self.on_project_selected)
        dialog.project_browse_requested.connect(self.project_browse_requested.emit)
        dialog.agent_changed.connect(self.on_agent_changed)
        dialog.markdown_refresh_requested.connect(self.refresh_markdown_files)
        dialog.markdown_file_requested.connect(self.open_markdown_file)
        dialog.markdown_link_requested.connect(self.open_markdown_link)
        self._dock.auxiliary_action_requested.connect(self.on_auxiliary_action)
        self._agent_seq = 0
        self._selection_signals = AsyncTaskSignals(self)
        self._selection_signals.finished.connect(self._on_agent_selection_finished)
        self._selection_signals.failed.connect(self._on_agent_selection_failed)
        self._markdown_files_seq = 0
        self._markdown_doc_seq = 0
        self._markdown_files_signals = AsyncTaskSignals(self)
        self._markdown_files_signals.finished.connect(
            self._on_markdown_files_finished
        )
        self._markdown_files_signals.failed.connect(self._on_markdown_files_failed)
        self._markdown_doc_signals = AsyncTaskSignals(self)
        self._markdown_doc_signals.finished.connect(self._on_markdown_doc_finished)
        self._markdown_doc_signals.failed.connect(self._on_markdown_doc_failed)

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

    def active_project_path(self) -> str:
        conversation = self._active_conversation()
        if isinstance(conversation, dict):
            return str(conversation.get("project_path") or "")
        return ""

    def active_project_name(self) -> str:
        conversation = self._active_conversation()
        path = self.active_project_path()
        if isinstance(conversation, dict) and conversation.get("project_name"):
            return str(conversation.get("project_name") or "")
        return Path(path).name if path else ""

    # ── binding ───────────────────────────────────────────────────────────
    def set_projects(self, projects: list[dict[str, str]]) -> None:
        """Update known working projects offered in the chat composer."""
        merged: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in projects:
            if not isinstance(item, dict):
                continue
            path = str(item.get("path") or "")
            if not path:
                continue
            key = os.path.normcase(os.path.normpath(path))
            if key in seen:
                continue
            seen.add(key)
            merged.append(
                {
                    "name": str(item.get("name") or Path(path).name or path),
                    "path": path,
                    "workspace_id": str(item.get("workspace_id") or ""),
                }
            )
        self._projects = merged
        self._sync_project_options()
        self._enrich_legacy_projects()

    def bind(self, scope: Any, selected_path: str = "") -> None:
        """Apply workspace scope context without discarding global history."""
        workspace = getattr(scope, "workspace", None)
        self._workspace_id = str(getattr(workspace, "workspace_id", "") or "")
        self._workspace_name = str(getattr(workspace, "name", "") or "")
        self._workspace_path = str(getattr(workspace, "path", "") or "")
        self._core_workspace_id = getattr(scope, "core_workspace_id", None)
        self._workspace_language = str(getattr(workspace, "agent_language", "") or "")
        scope_projects: list[dict[str, str]] = []
        for project in list(getattr(scope, "projects", ()) or []):
            path = str(getattr(project, "path", "") or "")
            if path:
                scope_projects.append(
                    {
                        "name": str(getattr(project, "name", "") or Path(path).name),
                        "path": path,
                        "workspace_id": self._workspace_id,
                    }
                )
        combined = list(self._projects) + scope_projects
        self.set_projects(combined)
        wanted = str(selected_path or "")
        if wanted and not _same_path(wanted, self.active_project_path()):
            self.set_active_project(
                wanted,
                name=self._project_name_for(wanted),
                workspace_id=self._workspace_id,
                emit_change=False,
            )
        else:
            self._show_active_conversation()
            self._persist_state()
        self._dialog.set_scope(
            workspace_name=self._workspace_name,
            workspace_path=self._workspace_path,
            projects=scope_projects,
            selected_path=self.active_project_path(),
        )
        if self._dialog.is_markdown_panel_open():
            self.refresh_markdown_files()

    def set_active_project(
        self,
        path: str,
        *,
        name: str = "",
        workspace_id: str = "",
        emit_change: bool = True,
    ) -> None:
        """Bind the active conversation to a working project."""
        normalized = str(path or "")
        conversation = self._active_conversation()
        if conversation is None:
            return
        display = str(name or self._project_name_for(normalized) or "")
        conversation["project_path"] = normalized
        conversation["project_name"] = display
        conversation["workspace_id"] = str(workspace_id or "")
        self._selected_path = normalized
        self._root = normalized
        self._agent.set_root(normalized, self._core_workspace_id)
        self._sync_project_options()
        self._sync_dock_context()
        self._sync_dialog_conversations()
        self._persist_state()
        if self._dialog.is_markdown_panel_open():
            self.refresh_markdown_files()
        if emit_change:
            self.active_project_changed.emit(normalized)

    def show_active(self) -> None:
        """Render the active conversation and its project immediately."""
        self._show_active_conversation()

    def close(self) -> None:
        self._agent_seq += 1
        self._markdown_files_seq += 1
        self._markdown_doc_seq += 1
        self._save_current()
        self._agent.shutdown()
        self._bound = False

    # ── conversations ─────────────────────────────────────────────────────
    def _new_conversation_record(self) -> dict[str, Any]:
        now = _now()
        return {
            "id": f"conv-{uuid.uuid4().hex[:12]}",
            "title": "",
            "created_at": now,
            "updated_at": now,
            "project_path": "",
            "project_name": "",
            "workspace_id": "",
            "events": [],
        }

    def _conversations_list(self) -> list[dict[str, Any]]:
        raw = self._state.get("conversations")
        if not isinstance(raw, list):
            raw = []
            self._state["conversations"] = raw
        return raw

    def _ensure_active_conversation(self) -> None:
        conversations = self._conversations_list()
        conversations[:] = [
            item
            for item in conversations
            if isinstance(item, dict) and item.get("id")
        ]
        if not conversations:
            conversations.append(self._new_conversation_record())
        active_id = str(self._state.get("active_id") or "")
        if not any(str(item.get("id") or "") == active_id for item in conversations):
            active_id = str(conversations[0].get("id") or "")
        self._state["active_id"] = active_id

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

    def _project_name_for(self, path: str) -> str:
        for item in self._projects:
            if _same_path(item.get("path"), path):
                return str(item.get("name") or "")
        return Path(str(path or "")).name or ""

    def _workspace_id_for(self, path: str) -> str:
        for item in self._projects:
            if _same_path(item.get("path"), path):
                return str(item.get("workspace_id") or "")
        return ""

    def _enrich_legacy_projects(self) -> None:
        """Fill project facts for conversations migrated from v1 store files."""
        for item in self._conversations_list():
            if not isinstance(item, dict):
                continue
            workspace_id = str(item.get("workspace_id") or "")
            if not item.get("project_path") and workspace_id:
                match = next(
                    (
                        project
                        for project in self._projects
                        if project.get("workspace_id") == workspace_id
                    ),
                    None,
                )
                if match is not None:
                    item["project_path"] = match["path"]
                    item["project_name"] = match["name"]
            elif item.get("project_path") and not item.get("project_name"):
                item["project_name"] = self._project_name_for(
                    str(item.get("project_path") or "")
                )

    def _grouped_conversations(self) -> list[dict[str, Any]]:
        """Group conversations by project, most recently active project first."""
        items = self._conversations_list()
        buckets: dict[str, dict[str, Any]] = {}
        for item in items:
            if not isinstance(item, dict) or not item.get("id"):
                continue
            path = str(item.get("project_path") or "")
            key = os.path.normcase(os.path.normpath(path)) if path else ""
            events = item.get("events")
            event_list = (
                [event for event in events if isinstance(event, dict)]
                if isinstance(events, list)
                else []
            )
            entry = {
                "id": str(item.get("id") or ""),
                "title": str(item.get("title") or ""),
                "preview": _conversation_preview(event_list),
                "updated_at": str(item.get("updated_at") or ""),
                "project_path": path,
                "project_name": str(item.get("project_name") or ""),
            }
            if key not in buckets:
                name = (
                    str(item.get("project_name") or "")
                    or self._project_name_for(path)
                    or Path(path).name
                    if path
                    else tr("workspace.chat.unassigned_group")
                )
                buckets[key] = {
                    "key": key,
                    "name": name,
                    "path": path,
                    "conversations": [],
                }
            buckets[key]["conversations"].append(entry)
        groups = list(buckets.values())
        # Most recent non-empty project first, unassigned always last.
        groups.sort(
            key=lambda group: (
                group["key"] == "",
                -int(
                    max(
                        (
                            _timestamp(str(item.get("updated_at") or ""))
                            for item in group["conversations"]
                        ),
                        default=0,
                    )
                ),
            )
        )
        for group in groups:
            group["conversations"].sort(
                key=lambda item: _timestamp(str(item.get("updated_at") or "")),
                reverse=True,
            )
        return [
            {
                "key": group["key"],
                "name": group["name"],
                "conversations": group["conversations"],
            }
            for group in groups
        ]

    def _sync_dialog_conversations(self) -> None:
        self._dialog.set_grouped_conversations(
            self._grouped_conversations(), self.active_id
        )

    def _sync_project_options(self) -> None:
        self._dialog.set_project_options(self._projects, self.active_project_path())

    def _show_active_conversation(self, *, selected_path: str = "") -> None:
        if selected_path and not self.active_project_path():
            self.set_active_project(
                selected_path,
                name=self._project_name_for(selected_path),
                workspace_id=self._workspace_id,
                emit_change=False,
            )
            return
        path = self.active_project_path()
        self._selected_path = path
        self._root = path
        self._agent.set_root(path, self._core_workspace_id)
        self._sync_project_options()
        self._sync_dialog_conversations()
        conversation = self._active_conversation()
        events = conversation.get("events") if isinstance(conversation, dict) else []
        self._dialog.set_conversation_events(
            [dict(item) for item in events if isinstance(item, dict)]
            if isinstance(events, list)
            else []
        )
        self._sync_dock_context()
        if path and self._dialog.is_markdown_panel_open():
            self.refresh_markdown_files()

    def _sync_dock_context(self) -> None:
        self._agent.set_root(self._root, self._core_workspace_id)
        agent_id = self._agent.agent_id()
        label = agent_label(agent_id)
        self._dock.set_agent(label)
        agent_options = list(AGENT_LABELS.items()) or [(agent_id, label)]
        selected_agent = self._agent.selected_agent_id or agent_id
        self._dialog.set_agent_options(agent_options, selected_agent)
        project_name = self.active_project_name()
        context = project_name or (
            self._workspace_name if self._selected_path else ""
        )
        if not context:
            context = tr("workspace.chat.select_project")
        self._dock.set_context(context)

    def on_project_selected(self, path: str) -> None:
        """User picked a known project in the chat composer."""
        if not self._bound or not path:
            return
        self.project_requested.emit(str(path))

    def new_conversation(self) -> None:
        if not self._bound:
            return
        current = self._active_conversation()
        current_events = current.get("events") if isinstance(current, dict) else None
        if (
            current is not None
            and not current_events
            and not current.get("project_path")
        ):
            # Reuse an empty, unassigned conversation instead of piling up blanks.
            self._sync_dialog_conversations()
            self._sync_project_options()
            return
        self._save_current()
        self._agent.stop(silent=True)
        conversation = self._new_conversation_record()
        self._conversations_list().insert(0, conversation)
        self._state["active_id"] = conversation["id"]
        self._show_active_conversation()
        self._persist_state()
        self.conversations_changed.emit()
        self.active_project_changed.emit("")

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
        self.active_project_changed.emit(self.active_project_path())

    def delete_conversation(self, conversation_id: str) -> None:
        if not self._bound or not conversation_id:
            return
        items = self._conversations_list()
        index = next(
            (
                position
                for position, item in enumerate(items)
                if isinstance(item, dict) and str(item.get("id") or "") == conversation_id
            ),
            None,
        )
        if index is None:
            return
        was_active = conversation_id == self.active_id
        self._save_current()
        if was_active:
            self._agent.stop(silent=True)
        items.pop(index)
        if not items:
            conversation = self._new_conversation_record()
            items.append(conversation)
            self._state["active_id"] = conversation["id"]
            self._show_active_conversation()
        elif was_active:
            next_index = min(index, len(items) - 1)
            self._state["active_id"] = str(items[next_index].get("id") or "")
            self._show_active_conversation()
        else:
            self._sync_dialog_conversations()
        self._persist_state()
        self.conversations_changed.emit()
        if was_active:
            self.active_project_changed.emit(self.active_project_path())

    def on_auxiliary_action(self, action: str) -> None:
        self._dock.set_auxiliary_action(str(action or ""))
        self._dock.input_field.setFocus()

    # ── agent selection → HEK policy + MCP ────────────────────────────────
    def on_agent_changed(self, agent_id: str) -> None:
        """Persist the selected agent transactionally and normalize its HEK MCP."""
        candidate = str(agent_id or "").strip().lower()
        if not self._bound or not self._root or candidate not in AGENT_LABELS:
            return
        previous = self._agent.selected_agent_id or self._agent.agent_id()
        if candidate == previous:
            self._agent.set_selected_agent(candidate)
            return
        self._agent_seq += 1
        seq = self._agent_seq
        self._dialog.set_agent_selection_busy(True)
        self._agent.stop(silent=True)
        root = self._root
        expected = previous

        def work() -> dict[str, Any]:
            return self._selection.select(
                root, candidate, expected_agent=expected or None
            )

        submit(seq, work, self._selection_signals)

    def _on_agent_selection_finished(self, seq: int, payload: object) -> None:
        if seq != self._agent_seq or not self._bound:
            return
        self._dialog.set_agent_selection_busy(False)
        previous = self._agent.selected_agent_id or self._agent.agent_id()
        if not isinstance(payload, dict) or payload.get("status") != "ok":
            errors = payload.get("errors") if isinstance(payload, dict) else None
            detail = "; ".join(str(item) for item in errors or []) if errors else tr("common.unknown_error")
            self._dialog.select_agent(previous)
            self.status_message.emit(
                tr("workspace.chat.agent_select_failed", error=detail), 6000
            )
            return
        agent_id = str(payload.get("agent") or self._dialog.current_agent_id())
        self._agent.set_selected_agent(agent_id)
        self._sync_dock_context()
        self.status_message.emit(
            tr("workspace.chat.agent_selected", agent=agent_label(agent_id)), 6000
        )
        self.agent_selected.emit(agent_id)

    def _on_agent_selection_failed(self, seq: int, error: object) -> None:
        if seq != self._agent_seq or not self._bound:
            return
        self._dialog.set_agent_selection_busy(False)
        previous = self._agent.selected_agent_id or self._agent.agent_id()
        self._dialog.select_agent(previous)
        self.status_message.emit(
            tr("workspace.chat.agent_select_failed", error=str(error) or tr("common.unknown_error")),
            6000,
        )

    # ── Markdown document reader ──────────────────────────────────────────
    def refresh_markdown_files(self) -> None:
        if not self._bound:
            return
        self._markdown_files_seq += 1
        seq = self._markdown_files_seq
        root = self._root
        if not root:
            self._dialog.set_markdown_files([])
            return
        self._dialog.set_markdown_loading(True)

        def work() -> list[dict[str, Any]]:
            return list_markdown_files(root)

        submit(seq, work, self._markdown_files_signals)

    def _on_markdown_files_finished(self, seq: int, payload: object) -> None:
        if seq != self._markdown_files_seq or not self._bound:
            return
        files = [dict(item) for item in payload] if isinstance(payload, list) else []
        self._dialog.set_markdown_files(files)
        if files and not self._dialog.current_markdown_path():
            self.open_markdown_file(str(files[0].get("path") or ""))

    def _on_markdown_files_failed(self, seq: int, error: object) -> None:
        if seq != self._markdown_files_seq or not self._bound:
            return
        self._dialog.set_markdown_files([])
        self._dialog.set_markdown_error(
            str(error) or tr("common.unknown_error")
        )

    def open_markdown_file(self, path: str) -> None:
        if not self._bound:
            return
        relative = str(path or "").strip()
        if not relative:
            return
        self._markdown_doc_seq += 1
        seq = self._markdown_doc_seq
        root = self._root
        self._dialog.set_markdown_loading(True)

        def work() -> dict[str, Any]:
            return read_markdown_file(root, relative)

        submit(seq, work, self._markdown_doc_signals)

    def _on_markdown_doc_finished(self, seq: int, payload: object) -> None:
        if seq != self._markdown_doc_seq or not self._bound:
            return
        if not isinstance(payload, dict):
            self._dialog.set_markdown_error(tr("detail.invalid_data"))
            return
        self._dialog.set_markdown_document(payload)

    def _on_markdown_doc_failed(self, seq: int, error: object) -> None:
        if seq != self._markdown_doc_seq or not self._bound:
            return
        self._dialog.set_markdown_error(
            str(error) or tr("common.unknown_error")
        )

    def open_markdown_link(self, href: str) -> None:
        if not self._bound:
            return
        current = self._dialog.current_markdown_path()
        resolved = resolve_markdown_link(self._root, current, href)
        if not resolved:
            return
        if not self._dialog.is_markdown_panel_open():
            self._dialog.show_markdown_panel()
            self.refresh_markdown_files()
        self._dialog.select_markdown_file(resolved)
        self.open_markdown_file(resolved)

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
        preview = _conversation_preview(events)
        if preview != str(conversation.get("preview") or ""):
            conversation["preview"] = preview
            self._dialog.update_conversation_preview(
                str(conversation.get("id") or ""), preview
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
            "[HEK workbench chat] "
            f"workspace={self._workspace_name or '-'}; workspace_id={self._workspace_id or '-'}; "
            f"project={self.active_project_name() or '-'}; root={self._root or '-'}; "
            f"projects: {self._project_context() or '-'}. ",
            (
                "You are the engineering agent inside HEK Desktop for the selected "
                "working project. Reply to the user's message and help with the "
                "project's code, requirements, gates and HEK operations. Follow the "
                "HEK engineering Skill via the HEK MCP server when useful; ask "
                "before destructive changes and never bypass HEK governance or gates."
            ),
        ]
        if transcript:
            lines.append("Conversation so far:\n" + transcript)
        lines.append(f"User: {text}")
        prompt = "\n".join(lines)
        return append_agent_language_instruction(
            prompt, workspace_language=self._workspace_language or None
        )


def _timestamp(value: str) -> int:
    try:
        from datetime import datetime

        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError):
        return 0


__all__ = ["WorkspaceChatController"]
