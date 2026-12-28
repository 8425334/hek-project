"""Controller for the pre-creation requirement discussion and confirmation page."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.lifecycle import (
    AgentDock,
    RequirementDraftForm,
    RequirementDraftProposalCard,
)
from ..i18n import tr
from ..services.agent_cli import agent_label
from ..services.agent_language import append_agent_language_instruction
from ..services.core_i18n import localize_diagnostic
from ..services.desktop_request_service import DesktopRequestService
from ..services.lifecycle_service import LifecycleService
from ..services.requirement_draft_store import RequirementDraftStore, draft_key
from .agent_session_controller import AgentSessionController


def _payload_ok(payload: dict[str, Any]) -> bool:
    status = str(payload.get("status") or "")
    if status in ("ok", "passed", "preview"):
        return True
    if "ok" in payload:
        return bool(payload.get("ok"))
    return False


def _payload_errors(payload: Any) -> str:
    if not isinstance(payload, dict):
        return tr("common.unknown_error")
    messages: list[str] = []
    errors = payload.get("errors")
    if isinstance(errors, list):
        messages.extend(str(item) for item in errors if item)
    diagnostics = payload.get("diagnostics")
    if isinstance(diagnostics, list):
        for item in diagnostics:
            if isinstance(item, dict) and item.get("level", "blocked") == "blocked":
                text = localize_diagnostic(item)
                if text:
                    messages.append(text)
    if not messages and payload.get("message"):
        messages.append(str(payload.get("message")))
    unique = list(dict.fromkeys(message for message in messages if message))
    return "; ".join(unique) or tr("common.unknown_error")


def _norm(path: str) -> str:
    try:
        return os.path.normcase(str(Path(path).resolve()))
    except OSError:
        return os.path.normcase(str(path))


class RequirementCreateController(QObject):
    busy_changed = Signal(bool)
    message = Signal(str, bool)
    preview_changed = Signal(object)
    created = Signal(str, str)
    discarded = Signal()
    back_requested = Signal()

    def __init__(
        self,
        parent_widget: QWidget,
        form: RequirementDraftForm,
        dock: AgentDock,
        proposal_card: RequirementDraftProposalCard,
        lifecycle_service: LifecycleService,
        request_service: DesktopRequestService | None = None,
        terminal_session_factory: object | None = None,
        draft_store: RequirementDraftStore | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._form = form
        self._dock = dock
        self._proposal_card = proposal_card
        self._service = lifecycle_service
        self._request_service = request_service
        self._store = draft_store or RequirementDraftStore()
        self._scope: object | None = None
        self._root = ""
        self._workspace_id = ""
        self._core_workspace_id: str | None = None
        self._workspace_language = ""
        self._draft_key = ""
        self._busy = False
        self._op_seq = 0
        self._applying = False
        self._restoring = False
        self._form_user_edited = False
        self._seen_draft_ids: set[str] = set()
        self._pending_draft: dict[str, Any] | None = None
        self._applied_proposal_id = ""
        self._state = "idle"

        dock.configure_presentation(
            title_key="lifecycle.discuss.agent_title",
            empty_key="lifecycle.discuss.agent_empty",
            placeholder_key="lifecycle.discuss.agent_placeholder",
            footer_key="lifecycle.discuss.agent_footer",
            quick_prompt_keys=(
                "lifecycle.discuss.quick_clarify",
                "lifecycle.discuss.quick_scope",
                "lifecycle.discuss.quick_draft",
            ),
        )
        self._agent = AgentSessionController(
            parent_widget,
            dock,
            request_service,
            terminal_session_factory,
            session_kind="requirement-draft",
            persistent_session=True,
            prompt_builder=self._build_discussion_prompt,
            header_title_builder=lambda label: f"{label} · {tr('lifecycle.discuss.agent_title')}",
            activity_detail_provider=lambda: tr("lifecycle.discuss.page_title"),
            on_turn_finished=self._on_turn_finished,
            on_events_changed=self._save_local,
        )
        self._poll_timer = QTimer(self)
        self._poll_timer.setInterval(900)
        self._poll_timer.timeout.connect(self.poll_drafts)

        self._validate_signals = AsyncTaskSignals(self)
        self._validate_signals.finished.connect(self._on_validate_finished)
        self._validate_signals.failed.connect(self._on_validate_failed)
        self._create_signals = AsyncTaskSignals(self)
        self._create_signals.finished.connect(self._on_create_finished)
        self._create_signals.failed.connect(self._on_create_failed)

        form.changed.connect(self._on_form_changed)
        proposal_card.apply_requested.connect(self._on_apply_proposal)
        proposal_card.dismiss_requested.connect(self._on_dismiss_proposal)

    # ── properties ────────────────────────────────────────────────────────
    @property
    def state(self) -> str:
        return self._state

    @property
    def busy(self) -> bool:
        return self._busy

    @property
    def agent(self) -> AgentSessionController:
        return self._agent

    @property
    def pending_draft(self) -> dict[str, Any] | None:
        return dict(self._pending_draft) if self._pending_draft else None

    @property
    def root(self) -> str:
        return self._root

    @property
    def workspace_id(self) -> str:
        return self._workspace_id

    @property
    def draft_key(self) -> str:
        return self._draft_key

    # ── lifecycle ─────────────────────────────────────────────────────────
    def start(self, scope: object | None) -> None:
        self.stop(save=False)
        if scope is None:
            self._state = "error"
            return
        self._scope = scope
        workspace = getattr(scope, "workspace", None)
        self._workspace_id = str(
            getattr(workspace, "workspace_id", "") or getattr(scope, "workspace_id", "")
        )
        self._workspace_language = str(getattr(workspace, "agent_language", "") or "")
        self._core_workspace_id = getattr(scope, "core_workspace_id", None)
        root = getattr(scope, "lifecycle_root", None)
        if not root:
            root = getattr(workspace, "path", "") if workspace is not None else ""
        self._root = str(root or "")
        self._draft_key = draft_key(self._workspace_id, self._root)
        options: list[tuple[str, str]] = []
        root_norm = _norm(self._root)
        for project in list(getattr(scope, "projects", ()) or ()):
            path = str(getattr(project, "path", "") or "")
            if not path or _norm(path) == root_norm:
                continue
            name = str(getattr(project, "name", "") or Path(path).name)
            options.append((path, name))
        self._applying = True
        try:
            self._form.set_members(options)
        finally:
            self._applying = False
        self._agent.set_root(self._root, self._core_workspace_id)
        self._dock.set_agent(agent_label(self._agent.agent_id()))
        self._dock.set_context("", phase="")
        self._dock.set_status("idle")
        self._dock.set_busy(False)
        restored = self._restore_local()
        self._poll_timer.start()
        self._state = "ready"
        if restored:
            self.message.emit(tr("lifecycle.draft.restored"), False)

    def stop(self, *, save: bool = True) -> None:
        self._poll_timer.stop()
        self._op_seq += 1
        if save and self._draft_key:
            self._save_local()
        self._busy = False
        self._form.set_busy(False)
        self.busy_changed.emit(False)
        self._state = "idle"
        self._agent.stop(silent=True)
        self._agent.shutdown()
        self._pending_draft = None
        self._proposal_card.clear()

    # ── form / local draft ────────────────────────────────────────────────
    def _form_state(self) -> dict[str, Any]:
        return {
            "change_id": self._form.name_field.text(),
            "description": self._form.description,
            "goal": self._form.goal or "",
            "summary": self._form.summary,
            "profile": self._form.selected_profile,
            "member_paths": self._form.selected_member_projects(),
            "_edited": self._form_user_edited,
        }

    def _has_content(self) -> bool:
        state = self._form_state()
        return bool(
            str(state.get("change_id") or "").strip()
            or str(state.get("description") or "").strip()
            or str(state.get("summary") or "").strip()
            or self._dock.events
        )

    def _save_local(self) -> None:
        if not self._draft_key or self._restoring:
            return
        if not self._has_content():
            return
        try:
            self._store.save(
                self._draft_key,
                {
                    "workspace_id": self._workspace_id,
                    "primary_root": self._root,
                    "events": self._dock.events,
                    "form": self._form_state(),
                },
            )
        except OSError:
            pass

    def _restore_local(self) -> bool:
        record = self._store.load(self._draft_key) if self._draft_key else None
        if not isinstance(record, dict):
            self._restoring = True
            try:
                self._reset_form()
                self._dock.clear_events()
            finally:
                self._restoring = False
            return False
        form_data = record.get("form")
        form_dict = dict(form_data) if isinstance(form_data, dict) else {}
        edited = bool(form_dict.pop("_edited", False))
        self._restoring = True
        self._applying = True
        try:
            self._form.set_values(form_dict)
            events = record.get("events")
            if isinstance(events, list) and events:
                self._dock.set_messages([dict(item) for item in events if isinstance(item, dict)])
            else:
                self._dock.clear_events()
        finally:
            self._restoring = False
            self._applying = False
        self._form_user_edited = edited
        return bool(form_dict or self._dock.events)

    def _reset_form(self) -> None:
        self._applying = True
        try:
            self._form.set_values(
                {
                    "change_id": "",
                    "description": "",
                    "goal": "",
                    "summary": "",
                    "profile": "standard",
                    "member_paths": [],
                }
            )
        finally:
            self._applying = False
        self._form_user_edited = False
        self.preview_changed.emit(None)

    def _on_form_changed(self) -> None:
        if self._restoring:
            return
        if not self._applying:
            self._form_user_edited = True
            self.preview_changed.emit(None)
        self._save_local()

    def _on_turn_finished(self) -> None:
        self.poll_drafts()
        self._save_local()

    # ── discussion prompt ─────────────────────────────────────────────────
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
        # Drop the current user message (already appended by the dock) from history.
        if lines and lines[-1] == f"User: {current_text.strip()}":
            lines.pop()
        bounded: list[str] = []
        total = 0
        for line in reversed(lines):
            if len(bounded) >= 12 or total + len(line) > 8000:
                break
            bounded.append(line)
            total += len(line) + 1
        bounded.reverse()
        if len(bounded) < len(lines):
            bounded.insert(0, "(earlier discussion truncated)")
        return "\n".join(bounded)

    def _project_context(self) -> str:
        scope = self._scope
        projects = []
        if scope is not None:
            for project in list(getattr(scope, "projects", ()) or ()):
                path = str(getattr(project, "path", "") or "")
                name = str(getattr(project, "name", "") or Path(path).name)
                if path:
                    projects.append(f"{name}={path}")
        return ", ".join(projects)

    def _build_discussion_prompt(self, text: str) -> str:
        transcript = self._transcript_text(text)
        lines = [
            "[HEK requirement draft] "
            f"workspace_root={self._root}; workspace_id={self._core_workspace_id or self._workspace_id}; "
            f"projects: {self._project_context() or '-'}. ",
            (
                "You are helping the user clarify a new requirement before it exists. This is a "
                "read-only exploration: do NOT create or modify any files, do NOT run "
                "openspec new change / openspec-propose, do NOT call hek_requirement_create or "
                "write openspec/changes or governance files. Use read-only tools and "
                "hek_workflow_profile when useful; use hek_ask_user for structured questions. "
                "When the intent is clear, call hek_requirement_propose with one structured draft "
                "(ASCII change_id, description, optional goal, summary, suggested profile, "
                "member_paths) for user confirmation in HEK Desktop. The user must confirm the "
                "draft in Desktop; you cannot create the requirement yourself."
            ),
        ]
        if transcript:
            lines.append("Conversation so far:\n" + transcript)
        lines.append(f"User request: {text}")
        prompt = "\n".join(lines)
        return append_agent_language_instruction(
            prompt, workspace_language=self._workspace_language or None
        )

    # ── draft proposals ───────────────────────────────────────────────────
    def poll_drafts(self) -> None:
        service = self._request_service
        session_id = self._agent.session_id
        if service is None or not self._root or not session_id:
            return
        try:
            items = service.list_requirement_drafts(
                self._root, session_id=session_id, status="pending"
            )
        except Exception:  # noqa: BLE001 - proposal polling is best-effort
            return
        for item in items if isinstance(items, list) else []:
            if not isinstance(item, dict) or item.get("operation") != "requirement.draft":
                continue
            request_id = str(item.get("request_id") or "")
            if not request_id or request_id in self._seen_draft_ids:
                continue
            self._seen_draft_ids.add(request_id)
            self._pending_draft = dict(item)
            self._proposal_card.set_proposal(item)
            params = item.get("params") if isinstance(item.get("params"), dict) else {}
            if not self._form_user_edited and self._form_is_pristine():
                self._apply_proposal_fields(params, user_action=False)
                self._applied_proposal_id = request_id
                self.message.emit(tr("lifecycle.draft.proposal_applied"), False)

    def _form_is_pristine(self) -> bool:
        return not (
            self._form.name_field.text().strip()
            or self._form.description
            or self._form.goal
            or self._form.summary
            or self._form.selected_member_projects()
        )

    def _apply_proposal_fields(self, params: dict[str, Any], *, user_action: bool = True) -> None:
        values: dict[str, Any] = {
            "change_id": str(params.get("change_id") or ""),
            "description": str(params.get("description") or ""),
            "goal": str(params.get("goal") or ""),
            "summary": str(params.get("summary") or ""),
        }
        profile = params.get("profile")
        if isinstance(profile, str) and profile in ("simple", "standard", "strict"):
            values["profile"] = profile
        members = params.get("member_paths")
        values["member_paths"] = members if isinstance(members, list) else []
        self._applying = True
        try:
            self._form.set_values(values)
        finally:
            self._applying = False
        self._form_user_edited = bool(user_action)
        self.preview_changed.emit(None)
        self._save_local()

    def _on_apply_proposal(self, request: object) -> None:
        if not isinstance(request, dict):
            return
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        self._apply_proposal_fields(params)
        self._applied_proposal_id = str(request.get("request_id") or "")
        self.message.emit(tr("lifecycle.draft.proposal_applied"), False)

    def _on_dismiss_proposal(self, request_id: str) -> None:
        rid = str(request_id or "")
        self._decide(rid, "rejected")
        auto_applied = not self._form_user_edited and self._applied_proposal_id == rid
        if self._pending_draft and str(self._pending_draft.get("request_id")) == rid:
            self._pending_draft = None
        self._applied_proposal_id = ""
        self._proposal_card.clear()
        if auto_applied:
            self._reset_form()
        self.message.emit(tr("lifecycle.draft.proposal_dismissed"), False)

    def _decide(self, request_id: str, status: str, *, result: Any = None, error: str | None = None) -> None:
        service = self._request_service
        if service is None or not self._root or not request_id:
            return
        try:
            service.decide(self._root, request_id, status, result=result, error=error)
        except Exception:  # noqa: BLE001 - best-effort request status update
            pass

    # ── create / discard ──────────────────────────────────────────────────
    def _draft_payload(self) -> dict[str, Any]:
        summary = self._form.summary or self._form.description
        payload: dict[str, Any] = {
            "change_id": self._form.change_id,
            "description": self._form.description,
            "summary": summary,
            "profile": self._form.selected_profile,
        }
        if self._form.goal:
            payload["goal"] = self._form.goal
        members = self._form.selected_member_projects()
        if members:
            payload["member_paths"] = members
        return payload

    def create(self) -> None:
        if self._busy or not self._root:
            return
        self.poll_drafts()
        payload = self._draft_payload()
        if not payload["change_id"] or not self._form.is_valid():
            self.message.emit(tr("lifecycle.create.name_invalid"), True)
            return
        self._busy = True
        self._op_seq += 1
        seq = self._op_seq
        self._form.set_busy(True)
        self.busy_changed.emit(True)
        self.preview_changed.emit(None)
        draft = dict(payload)
        core_ws = self._core_workspace_id
        submit(
            seq,
            lambda: self._service.validate_requirement_draft(
                self._root, draft, workspace_id=core_ws
            ),
            self._validate_signals,
        )

    def _on_validate_finished(self, seq: int, payload: object) -> None:
        if seq != self._op_seq or not self._busy:
            return
        if not isinstance(payload, dict) or payload.get("status") != "ok":
            self._creation_failed(
                payload,
                prefix_key="lifecycle.draft.validation_failed",
            )
            return
        self.preview_changed.emit(payload)
        draft = self._draft_payload()
        core_ws = self._core_workspace_id

        def do_create() -> dict[str, Any]:
            return self._service.create_requirement(
                self._root,
                str(draft.get("change_id") or ""),
                [str(path) for path in (draft.get("member_paths") or [])],
                description=str(draft.get("description") or "") or None,
                goal=str(draft.get("goal") or "") or None,
                workspace_id=core_ws,
                profile=str(draft.get("profile") or "standard"),
            )

        submit(seq, do_create, self._create_signals)

    def _on_validate_failed(self, seq: int, error: object) -> None:
        if seq != self._op_seq or not self._busy:
            return
        self._fail_message("lifecycle.draft.validation_failed", str(error))

    def _on_create_finished(self, seq: int, payload: object) -> None:
        if seq != self._op_seq or not self._busy:
            return
        if not isinstance(payload, dict) or not _payload_ok(payload):
            self._creation_failed(payload, prefix_key="lifecycle.draft.create_failed")
            return
        requirement_id = str(
            payload.get("requirement_id") or payload.get("change_id") or ""
        )
        if not requirement_id:
            requirement_id = self._form.change_id
        handoff = self._form.summary or self._form.description
        pending = self._pending_draft
        if pending is not None:
            request_id = str(pending.get("request_id") or "")
            self._decide(
                request_id,
                "approved",
                result={
                    "status": str(payload.get("status") or "ok"),
                    "requirement_id": requirement_id,
                    "change_id": requirement_id,
                    "members": list(payload.get("members") or []),
                    "workspace_id": payload.get("workspace_id") or self._core_workspace_id,
                },
            )
        self._busy = False
        self._op_seq += 1
        self._poll_timer.stop()
        self._form.set_busy(False)
        self.busy_changed.emit(False)
        self._proposal_card.clear()
        self._pending_draft = None
        self._applied_proposal_id = ""
        self._seen_draft_ids.clear()
        self._agent.stop(silent=True)
        self._store.clear(self._draft_key)
        self._draft_key = ""
        self._form_user_edited = False
        self._state = "idle"
        self.created.emit(requirement_id, handoff)

    def _on_create_failed(self, seq: int, error: object) -> None:
        if seq != self._op_seq or not self._busy:
            return
        self._fail_message("lifecycle.draft.create_failed", str(error))

    def _creation_failed(self, payload: object, *, prefix_key: str) -> None:
        self._fail_message(prefix_key, _payload_errors(payload))

    def _fail_message(self, prefix_key: str, reasons: str) -> None:
        self._busy = False
        self._form.set_busy(False)
        self.busy_changed.emit(False)
        self._save_local()
        self.message.emit(
            tr(prefix_key, reasons=reasons or tr("common.unknown_error")), True
        )

    def discard(self) -> None:
        pending = self._pending_draft
        if pending is not None:
            self._decide(str(pending.get("request_id") or ""), "rejected")
        self._busy = False
        self._poll_timer.stop()
        self._op_seq += 1
        self._form.set_busy(False)
        self.busy_changed.emit(False)
        self._agent.stop(silent=True)
        self._agent.shutdown()
        self._dock.clear_events()
        self._dock.set_status("idle")
        self._pending_draft = None
        self._applied_proposal_id = ""
        self._seen_draft_ids.clear()
        self._proposal_card.clear()
        self._store.clear(self._draft_key)
        self._draft_key = ""
        self._reset_form()
        self._state = "idle"
        self.message.emit(tr("lifecycle.draft.discard_done"), False)
        self.discarded.emit()


__all__ = ["RequirementCreateController"]
