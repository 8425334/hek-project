"""Controllers for requirement lifecycle overview and requirement detail page.

The workspace overview hosts the requirement list controller (load/filter/
create/open). Opening a requirement enters the dedicated requirement detail
page whose controller owns lifecycle operations (validate/gates/archive/approve)
for that requirement. Both pass the workspace id through to Core.
"""

from __future__ import annotations

import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QDialog, QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.confirm_dialog import ConfirmDialog
from ..components.desktop_requests import RequestDialog
from ..components.lifecycle import (
    AgentDock,
    AgentPromptDialog,
    AgentTerminalDialog,
    LifecycleView,
    RequirementDetailView,
    UpgradeProfileDialog,
)
from ..i18n import tr
from ..services.agent_cli import AGENT_SPECS, agent_argv, agent_label
from ..services.agent_output import extract_final_answer
from ..services.core_i18n import localize_diagnostic
from ..services.desktop_request_service import DesktopRequestService
from ..services.lifecycle_service import LifecycleService
from ..services.terminal_prompt import (
    TerminalPrompt,
    parse_terminal_prompt,
)
from ..ui.project_events import ProjectEventHub
from .agent_session_controller import AgentSessionController


def _payload_ok(payload: dict[str, Any]) -> bool:
    status = str(payload.get("status") or "")
    if status in ("ok", "passed", "preview"):
        return True
    if "ok" in payload:
        return bool(payload.get("ok"))
    return False


def _payload_errors(payload: dict[str, Any]) -> str:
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


class LifecycleController(QObject):
    """Requirement overview list controller for the workspace overview."""

    def __init__(
        self,
        parent_widget: QWidget,
        view: LifecycleView,
        service: LifecycleService,
        scope_provider: Callable[[], object | None],
        request_service: DesktopRequestService | None = None,
        *,
        events: ProjectEventHub | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self.view = view
        self._service = service
        self._scope_provider = scope_provider
        self._request_service = request_service
        self._hub = events
        self._root = ""
        self._workspace_id: str | None = None
        self._scope: object | None = None
        self._scope_paths: set[str] = set()
        self._state = "idle"
        self._request_seq = 0
        self._operation_seq = 0
        self._pending_select: str | None = None
        self._show_all = False
        self._member_options: list[tuple[str, str]] = []
        self._by_requirement: dict[str, dict[str, Any]] = {}

        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_overview_finished)
        self._load_signals.failed.connect(self._on_overview_failed)

        view.refresh_requested.connect(self.reload)
        view.filter_toggled.connect(self._on_filter_toggled)
        if events is not None:
            events.subscribe(self.on_events)

    # ── lifecycle ─────────────────────────────────────────────────────────
    @property
    def state(self) -> str:
        return self._state

    @property
    def root(self) -> str:
        return self._root

    def start(self, scope: object | None = None) -> None:
        target = scope if scope is not None else self._scope_provider()
        root = getattr(target, "lifecycle_root", None) if target is not None else None
        if not root:
            self.stop()
            return
        workspace_id = getattr(target, "core_workspace_id", None)
        if root != self._root or workspace_id != self._workspace_id:
            self._root = str(root)
            self._workspace_id = workspace_id
            self._pending_select = None
            self.view.set_result("")
        self._scope = target
        projects = list(getattr(target, "projects", ()) or ())
        root_norm = self._norm(self._root)
        options: list[tuple[str, str]] = []
        for project in projects:
            path = str(getattr(project, "path", "") or "")
            if not path or self._norm(path) == root_norm:
                continue
            name = str(getattr(project, "name", "") or Path(path).name)
            options.append((path, name))
        if options:
            self._member_options = options
        scope_paths = {
            self._norm(str(getattr(project, "path", "")))
            for project in projects
            if getattr(project, "path", "")
        }
        scope_paths.add(root_norm)
        self._scope_paths = scope_paths
        self.reload()

    def stop(self) -> None:
        self._request_seq += 1
        self._operation_seq += 1
        self._root = ""
        self._workspace_id = None
        self._scope = None
        self._scope_paths = set()
        self._state = "idle"

    def reload(self, *_args: object) -> None:
        if not self._root:
            return
        self._request_seq += 1
        seq = self._request_seq
        self._state = "loading"
        self.view.set_loading(tr("lifecycle.loading"))
        root = self._root
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._service.requirement_overview(
                root, workspace_id=workspace_id
            ),
            self._load_signals,
        )

    def refresh_quiet(self, select: str | None = None) -> None:
        if not self._root:
            return
        self._pending_select = select
        if self._state == "ready":
            self._request_seq += 1
            seq = self._request_seq
            root = self._root
            workspace_id = self._workspace_id
            submit(
                seq,
                lambda: self._service.requirement_overview(
                    root, workspace_id=workspace_id
                ),
                self._load_signals,
            )
        else:
            self.reload()

    def on_events(self, events: list[dict[str, Any]]) -> None:
        if self._state != "ready" or not self._root:
            return
        if any(
            isinstance(event, dict) and event.get("type") == "lifecycle.updated"
            for event in events
        ):
            self.refresh_quiet(select=self.view.current_requirement_id() or None)

    def _on_filter_toggled(self, show_all: bool) -> None:
        self._show_all = bool(show_all)
        self.refresh_quiet(select=self.view.current_requirement_id() or None)

    def _norm(self, path: str) -> str:
        try:
            return os.path.normcase(str(Path(path).resolve()))
        except OSError:
            return os.path.normcase(path)

    def _filter_payload(self, payload: dict[str, Any]) -> dict[str, Any]:
        raw = payload.get("requirements")
        requirements = [
            dict(item)
            for item in (raw if isinstance(raw, list) else [])
            if isinstance(item, dict) and item.get("requirement_id")
        ]
        self._by_requirement = {
            str(item["requirement_id"]): item for item in requirements
        }
        filtered = requirements
        if not self._show_all:
            root_norm = self._norm(self._root)
            scope_paths = self._scope_paths or {root_norm}
            filtered = []
            for item in requirements:
                projects = item.get("projects") if isinstance(item.get("projects"), list) else []
                matched = False
                for project in projects:
                    if not isinstance(project, dict):
                        continue
                    path = project.get("project_path")
                    if isinstance(path, str) and path and self._norm(path) in scope_paths:
                        matched = True
                        break
                if not matched and not projects and item.get("local") and root_norm in scope_paths:
                    matched = True
                if matched:
                    filtered.append(item)
        result = dict(payload)
        result["requirements"] = filtered
        result["count"] = len(filtered)
        return result

    def _on_overview_finished(self, seq: int, payload: object) -> None:
        if seq != self._request_seq:
            return
        if not isinstance(payload, dict):
            self._on_overview_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        select = self._pending_select
        self._pending_select = None
        projects = payload.get("projects") if isinstance(payload.get("projects"), list) else []
        root_norm = self._norm(self._root)
        options: list[tuple[str, str]] = []
        for item in projects:
            if not isinstance(item, dict) or not item.get("project_path"):
                continue
            raw_path = str(item["project_path"])
            if self._norm(raw_path) == root_norm:
                continue
            options.append((raw_path, str(item.get("project_name") or Path(raw_path).name)))
        self._member_options = options
        self.view.set_busy(False)
        self.view.set_data(self._filter_payload(payload), select=select)
        self._state = "ready"

    def _on_overview_failed(self, seq: int, error: object) -> None:
        if seq != self._request_seq:
            return
        self._state = "error"
        self.view.set_error(
            tr("lifecycle.error", error=str(error) or tr("common.unknown_error"))
        )

class RequirementDetailController(QObject):
    """Operations controller for one requirement on the requirement detail page."""

    archived = Signal(str)
    loaded = Signal(str)
    configure_approvers_requested = Signal(str, str)

    def __init__(
        self,
        parent_widget: QWidget,
        view: RequirementDetailView,
        service: LifecycleService,
        scope_provider: Callable[[], object | None],
        requirement_id: str = "",
        request_service: DesktopRequestService | None = None,
        *,
        events: ProjectEventHub | None = None,
        agent_dock: AgentDock | None = None,
        terminal_session_factory: object | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self.view = view
        self._service = service
        self._scope_provider = scope_provider
        self._requirement_id = str(requirement_id or "")
        self._request_service = request_service
        self._hub = events
        self._agent_dock = agent_dock
        self._terminal_session_factory = terminal_session_factory
        self._root = ""
        self._workspace_id: str | None = None
        self._scope: object | None = None
        self._requirement: dict[str, Any] | None = None
        self._state = "idle"
        self._request_seq = 0
        self._operation_seq = 0
        self._upgrade_seq = 0
        self._approval_seq = 0
        self._archive_dialog: ConfirmDialog | None = None
        self._archive_change_id = ""
        self._upgrade_dialog: UpgradeProfileDialog | None = None
        self._approval_dialog: RequestDialog | None = None
        self._approval_queue: list[dict[str, Any]] = []
        self._approval_requirement_id = ""
        self._approval_busy = False
        self._handoff_summary = ""
        self._handoff_applied = False
        self._agent = AgentSessionController(
            parent_widget,
            agent_dock,
            request_service,
            terminal_session_factory,
            session_kind="requirement",
            persistent_session=False,
            prompt_builder=self._build_agent_prompt,
            header_title_builder=lambda label: f"{label} · {self._requirement_id}",
            activity_detail_provider=self._agent_phase_detail,
            on_turn_finished=self.refresh_quiet,
            event_flusher=lambda: self._hub.refresh_now() if self._hub is not None else None,
        )

        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_load_finished)
        self._load_signals.failed.connect(self._on_load_failed)
        self._validate_signals = AsyncTaskSignals(self)
        self._validate_signals.finished.connect(self._on_validate_finished)
        self._validate_signals.failed.connect(self._on_operation_failed)
        self._gates_signals = AsyncTaskSignals(self)
        self._gates_signals.finished.connect(self._on_gates_finished)
        self._gates_signals.failed.connect(self._on_operation_failed)
        self._archive_signals = AsyncTaskSignals(self)
        self._archive_signals.finished.connect(self._on_archive_finished)
        self._archive_signals.failed.connect(self._on_archive_failed)
        self._approval_signals = AsyncTaskSignals(self)
        self._approval_signals.finished.connect(self._on_approval_finished)
        self._approval_signals.failed.connect(self._on_approval_failed)
        self._upgrade_signals = AsyncTaskSignals(self)
        self._upgrade_signals.finished.connect(self._on_upgrade_plan_finished)
        self._upgrade_signals.failed.connect(self._on_upgrade_failed)
        self._upgrade_apply_signals = AsyncTaskSignals(self)
        self._upgrade_apply_signals.finished.connect(self._on_upgrade_apply_finished)
        self._upgrade_apply_signals.failed.connect(self._on_upgrade_failed)

        view.validate_requested.connect(self._validate)
        view.run_gates_requested.connect(self._run_gates)
        view.archive_requested.connect(self._open_archive_dialog)
        view.approve_requested.connect(self._start_approval)
        view.upgrade_requested.connect(self._open_upgrade_dialog)
        if agent_dock is not None:
            agent_dock.action_requested.connect(self._on_agent_action)
        if events is not None:
            events.subscribe(self.on_events)

    # ── lifecycle ─────────────────────────────────────────────────────────
    @property
    def state(self) -> str:
        return self._state

    @property
    def root(self) -> str:
        return self._root

    @property
    def requirement_id(self) -> str:
        return self._requirement_id

    def set_handoff(self, summary: str | None) -> None:
        self._handoff_summary = str(summary or "").strip()
        self._handoff_applied = False

    def _apply_handoff(self) -> None:
        if not self._handoff_summary or self._handoff_applied:
            return
        self._handoff_applied = True
        dock = self._agent_dock
        if dock is None:
            return
        try:
            dock.append_event(
                {
                    "type": "activity",
                    "icon": "assignment",
                    "text": tr("lifecycle.draft.handoff_title"),
                    "detail": self._handoff_summary,
                }
            )
            prompt = tr("lifecycle.draft.handoff_prompt")
            dock.set_draft(f"{prompt}\n\n{self._handoff_summary}")
        except RuntimeError:
            self._agent_dock = None

    def start(
        self,
        scope: object | None = None,
        requirement_id: str | None = None,
    ) -> None:
        target = scope if scope is not None else self._scope_provider()
        root = getattr(target, "lifecycle_root", None) if target is not None else None
        wanted = str(requirement_id if requirement_id is not None else self._requirement_id or "")
        changed = (
            str(root or "") != self._root
            or getattr(target, "core_workspace_id", None) != self._workspace_id
            or wanted != self._requirement_id
        )
        if not root or not wanted:
            self.view.set_error(tr("lifecycle.detail.missing", requirement_id=wanted))
            self._state = "error"
            return
        self._scope = target
        self._root = str(root)
        self._workspace_id = getattr(target, "core_workspace_id", None)
        self._requirement_id = wanted
        if self._agent is not None:
            self._agent.set_root(self._root, self._workspace_id)
        if changed:
            self.view.set_result("")
        self.view.set_loading("")
        self.reload()

    def stop(self) -> None:
        self._request_seq += 1
        self._operation_seq += 1
        self._upgrade_seq += 1
        self._approval_seq += 1
        self._approval_queue = []
        self._approval_busy = False
        self._stop_agent(silent=True)
        self._close_dialogs()
        self._root = ""
        self._workspace_id = None
        self._scope = None
        self._requirement = None
        self._requirement_id = ""
        self._handoff_summary = ""
        self._handoff_applied = False
        self._state = "idle"

    def reload(self, *_args: object) -> None:
        if not self._root or not self._requirement_id:
            return
        self._request_seq += 1
        seq = self._request_seq
        self._state = "loading"
        self.view.set_loading("")
        root = self._root
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._service.requirement_overview(
                root, workspace_id=workspace_id
            ),
            self._load_signals,
        )

    def refresh_quiet(self) -> None:
        if not self._root or not self._requirement_id:
            return
        if self._state == "ready":
            self._request_seq += 1
            seq = self._request_seq
            root = self._root
            workspace_id = self._workspace_id
            submit(
                seq,
                lambda: self._service.requirement_overview(
                    root, workspace_id=workspace_id
                ),
                self._load_signals,
            )
        else:
            self.reload()

    def on_events(self, events: list[dict[str, Any]]) -> None:
        if self._state != "ready" or not self._root:
            return
        refresh_lifecycle = False
        for event in events:
            if not isinstance(event, dict):
                continue
            event_type = event.get("type")
            if event_type == "lifecycle.updated":
                refresh_lifecycle = True
            elif event_type == "agent.reply" and self._agent is not None:
                self._agent.handle_event(event)
        if refresh_lifecycle:
            self.refresh_quiet()

    def _on_load_finished(self, seq: int, payload: object) -> None:
        if seq != self._request_seq:
            return
        if not isinstance(payload, dict):
            self._on_load_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        raw = payload.get("requirements")
        requirements = raw if isinstance(raw, list) else []
        requirement = next(
            (
                dict(item)
                for item in requirements
                if isinstance(item, dict)
                and str(item.get("requirement_id") or "") == self._requirement_id
            ),
            None,
        )
        if requirement is None:
            self._state = "error"
            self.view.set_error(
                tr("lifecycle.detail.missing", requirement_id=self._requirement_id)
            )
            return
        self._requirement = requirement
        self._state = "ready"
        self.view.set_requirement(requirement)
        self.view.set_busy(False)
        self._sync_agent_context(requirement)
        self._apply_handoff()
        self.loaded.emit(self._requirement_id)

    def _on_load_failed(self, seq: int, error: object) -> None:
        if seq != self._request_seq:
            return
        self._state = "error"
        self.view.set_error(
            tr("lifecycle.error", error=str(error) or tr("common.unknown_error"))
        )

    # ── validate / gates ──────────────────────────────────────────────────
    def _validate(self, requirement_id: str) -> None:
        self.view.set_busy(True)
        self._operation_seq += 1
        seq = self._operation_seq
        root = self._root
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._service.validate_requirement(
                root, requirement_id, workspace_id=workspace_id
            ),
            self._validate_signals,
        )

    def _on_validate_finished(self, seq: int, payload: object) -> None:
        if seq != self._operation_seq:
            return
        self.view.set_busy(False)
        if not isinstance(payload, dict):
            self.view.set_result(tr("detail.invalid_data"), error=True)
            return
        requirement_id = str(
            payload.get("requirement_id")
            or payload.get("change_id")
            or self.view.current_requirement_id()
        )
        ok = _payload_ok(payload)
        if ok:
            self.view.set_result(
                tr("lifecycle.result_validated", change_id=requirement_id), error=False
            )
            self._append_agent_event(
                {
                    "type": "activity",
                    "icon": "check_circle",
                    "text": tr("workflow.agent.validation_ok", change_id=requirement_id),
                }
            )
        else:
            reasons = _payload_errors(payload)
            self.view.set_result(
                tr(
                    "lifecycle.result_validation_failed",
                    change_id=requirement_id,
                    reasons=reasons,
                ),
                error=True,
            )
            self._append_agent_event(
                {
                    "type": "activity",
                    "icon": "error",
                    "text": tr("workflow.agent.validation_failed", change_id=requirement_id),
                    "detail": reasons,
                }
            )
        self.refresh_quiet()

    def _run_gates(self, requirement_id: str, stage: str) -> None:
        self.view.set_busy(True)
        self._operation_seq += 1
        seq = self._operation_seq
        root = self._root
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._service.run_requirement_gates(
                root, requirement_id, stage=stage, workspace_id=workspace_id
            ),
            self._gates_signals,
        )

    def _on_gates_finished(self, seq: int, payload: object) -> None:
        if seq != self._operation_seq:
            return
        self.view.set_busy(False)
        if not isinstance(payload, dict):
            self.view.set_result(tr("detail.invalid_data"), error=True)
            return
        requirement_id = str(
            payload.get("requirement_id")
            or payload.get("change_id")
            or self.view.current_requirement_id()
        )
        stage = str(payload.get("stage") or "review")
        ok = _payload_ok(payload)
        if ok:
            self.view.set_result(
                tr("lifecycle.result_gates_passed", change_id=requirement_id, stage=stage),
                error=False,
            )
            self._append_agent_event(
                {
                    "type": "gate",
                    "ok": True,
                    "title": tr("workflow.agent.gates_ok", stage=stage),
                    "text": _payload_errors(payload) if not ok else "",
                    "actions": [],
                }
            )
        else:
            reasons = _payload_errors(payload)
            self.view.set_result(
                tr(
                    "lifecycle.result_gates_failed",
                    change_id=requirement_id,
                    stage=stage,
                    reasons=reasons,
                ),
                error=True,
            )
            self._append_agent_event(
                {
                    "type": "gate",
                    "ok": False,
                    "title": tr("workflow.agent.gates_failed", stage=stage),
                    "text": reasons,
                    "actions": [
                        {"id": "fix_gates", "label": tr("workflow.agent.action_fix_gates")}
                    ],
                }
            )
        self.refresh_quiet()

    def _on_operation_failed(self, seq: int, error: object) -> None:
        if seq != self._operation_seq:
            return
        self.view.set_busy(False)
        self.view.set_result(str(error) or tr("common.unknown_error"), error=True)

    # ── archive ───────────────────────────────────────────────────────────
    def _open_archive_dialog(self, requirement_id: str) -> None:
        if self._archive_dialog is not None:
            self._archive_dialog.raise_()
            self._archive_dialog.activateWindow()
            return
        dialog = ConfirmDialog(
            self._parent,
            title_key="lifecycle.archive_title",
            message_key="lifecycle.archive_message",
            message_kwargs={"change_id": requirement_id},
            confirm_key="lifecycle.action_archive",
            busy_key="lifecycle.archiving",
            danger=True,
        )
        dialog.confirmed.connect(lambda rid=requirement_id: self._archive(rid))
        dialog.finished.connect(lambda _result, d=dialog: self._on_archive_closed(d))
        self._archive_dialog = dialog
        self._archive_change_id = requirement_id
        dialog.open()

    def _on_archive_closed(self, dialog: ConfirmDialog) -> None:
        if self._archive_dialog is dialog:
            self._archive_dialog = None
        dialog.deleteLater()

    def _archive(self, requirement_id: str) -> None:
        dialog = self._archive_dialog
        if dialog is not None:
            dialog.set_submitting(True)
        self.view.set_busy(True)
        self._operation_seq += 1
        seq = self._operation_seq
        root = self._root
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._service.archive_requirement(
                root, requirement_id, confirm=True, workspace_id=workspace_id
            ),
            self._archive_signals,
        )

    def _on_archive_finished(self, seq: int, payload: object) -> None:
        if seq != self._operation_seq:
            return
        dialog = self._archive_dialog
        if not isinstance(payload, dict):
            self._on_archive_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        if _payload_ok(payload):
            requirement_id = str(
                payload.get("requirement_id")
                or payload.get("change_id")
                or self._archive_change_id
            )
            if dialog is not None:
                dialog.accept()
            self.view.set_result(
                tr("lifecycle.result_archived", change_id=requirement_id), error=False
            )
            self.view.set_busy(False)
            self.archived.emit(requirement_id)
            return
        message = _payload_errors(payload)
        if dialog is not None:
            dialog.set_submitting(False)
            dialog.set_error(message)
        self.view.set_busy(False)
        self.view.set_result(message, error=True)

    def _on_archive_failed(self, seq: int, error: object) -> None:
        if seq != self._operation_seq:
            return
        dialog = self._archive_dialog
        message = str(error) or tr("common.unknown_error")
        if dialog is not None:
            dialog.set_submitting(False)
            dialog.set_error(message)
        self.view.set_busy(False)

    # ── approval (reuses RequestDialog) ───────────────────────────────────
    def _pending_approvals(self, requirement_id: str) -> list[dict[str, Any]]:
        requirement = self._requirement or self.view.current_requirement()
        if not isinstance(requirement, dict):
            return []
        pending: list[dict[str, Any]] = []
        for project in requirement.get("projects") or []:
            if not isinstance(project, dict) or project.get("status") != "active":
                continue
            approval = project.get("approval")
            if not isinstance(approval, dict) or approval.get("ok"):
                continue
            pending.append(
                {
                    "project_name": str(project.get("project_name") or project.get("unit_id") or ""),
                    "project_path": str(project.get("project_path") or self._root),
                    "change_id": str(project.get("change_id") or requirement_id),
                    "scope": str(approval.get("scope") or "design"),
                    "requester": "desktop-user",
                }
            )
        return pending

    def _start_approval(self, requirement_id: str) -> None:
        pending = self._pending_approvals(requirement_id)
        if not pending:
            self.view.set_result(tr("lifecycle.approval_none"), error=False)
            return
        if self._request_service is None:
            self.view.set_result(tr("lifecycle.approval_unavailable"), error=True)
            return
        self._approval_queue = pending
        self._approval_requirement_id = requirement_id
        self._approval_busy = False
        self._show_next_approval()

    def _show_next_approval(self) -> None:
        if not self._approval_queue:
            requirement_id = self._approval_requirement_id
            self._approval_requirement_id = ""
            self.view.set_result(
                tr("lifecycle.result_approved", change_id=requirement_id), error=False
            )
            self.refresh_quiet()
            return
        if self._request_service is None:
            return
        subject = self._approval_queue[0]
        request = {
            "request_id": "local-approval",
            "operation": "approval.apply",
            "params": {
                "scope": subject["scope"],
                "change_id": subject["change_id"],
                "subject_id": subject["change_id"],
                "requester": subject["requester"],
            },
        }
        dialog = RequestDialog(self._parent)
        dialog.set_request(request)
        preview = self._request_service.preview_approval(subject["project_path"], request)
        if (
            isinstance(preview, dict)
            and preview.get("status") == "ok"
            and isinstance(preview.get("preview"), dict)
        ):
            dialog.set_preview(preview["preview"])
        else:
            message = tr("common.unknown_error")
            error_code = ""
            if isinstance(preview, dict):
                error_code = str(preview.get("error_code") or "")
                errors = preview.get("errors")
                if isinstance(errors, list) and errors:
                    message = "; ".join(str(item) for item in errors if item)
                elif error_code:
                    message = error_code
            dialog.set_preview_error(message, error_code=error_code)
        dialog.confirm_requested.connect(
            lambda d=dialog, s=subject: self._confirm_approval(d, s)
        )
        dialog.configure_approvers_requested.connect(
            lambda d=dialog, s=subject: self._configure_approvers(d, s)
        )
        dialog.finished.connect(
            lambda result, d=dialog: self._on_approval_dialog_finished(d, result)
        )
        self._approval_dialog = dialog
        dialog.open()

    def _configure_approvers(
        self, dialog: RequestDialog, subject: dict[str, Any]
    ) -> None:
        if self._approval_dialog is not dialog:
            return
        root = str(subject.get("project_path") or self._root or "")
        if not root:
            return
        name = str(
            subject.get("project_name") or Path(root).name or ""
        )
        self._approval_dialog = None
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass
        self.configure_approvers_requested.emit(root, name)

    def resume_approval(self) -> None:
        if self._approval_requirement_id and self._approval_queue:
            self._approval_busy = False
            self._show_next_approval()

    def _confirm_approval(self, dialog: RequestDialog, subject: dict[str, Any]) -> None:
        if self._approval_busy or self._approval_dialog is not dialog:
            return
        approver_id = dialog.selected_approver_id()
        if not approver_id:
            dialog.set_error(tr("desktop_request.no_approvers"))
            return
        if self._request_service is None:
            return
        self._approval_busy = True
        dialog.set_busy(True)
        self._approval_seq += 1
        seq = self._approval_seq
        project_path = subject["project_path"]
        submit(
            seq,
            lambda: self._request_service.approve_local(
                project_path,
                scope=subject["scope"],
                change_id=subject["change_id"],
                approver_id=approver_id,
                requester=subject["requester"],
            ),
            self._approval_signals,
        )

    def _on_approval_finished(self, seq: int, payload: object) -> None:
        if seq != self._approval_seq:
            return
        dialog = self._approval_dialog
        self._approval_busy = False
        if not isinstance(payload, dict) or not _payload_ok(payload):
            message = (
                _payload_errors(payload)
                if isinstance(payload, dict)
                else tr("common.unknown_error")
            )
            if dialog is not None:
                dialog.set_busy(False)
                dialog.set_error(message)
            self.view.set_result(message, error=True)
            return
        if self._approval_queue:
            self._approval_queue.pop(0)
        if dialog is not None:
            dialog.accept()
        self._show_next_approval()

    def _on_approval_failed(self, seq: int, error: object) -> None:
        if seq != self._approval_seq:
            return
        self._approval_busy = False
        dialog = self._approval_dialog
        message = str(error) or tr("common.unknown_error")
        if dialog is not None:
            dialog.set_busy(False)
            dialog.set_error(message)
        self.view.set_result(message, error=True)

    def _on_approval_dialog_finished(self, dialog: RequestDialog, result: int) -> None:
        if self._approval_dialog is not dialog:
            return
        self._approval_dialog = None
        dialog.deleteLater()
        if result != int(QDialog.DialogCode.Accepted):
            self._approval_queue = []
            self._approval_requirement_id = ""
            self._approval_busy = False

    # ── workflow profile upgrade ──────────────────────────────────────────
    def _open_upgrade_dialog(self, requirement_id: str) -> None:
        if self._upgrade_dialog is not None:
            self._upgrade_dialog.raise_()
            self._upgrade_dialog.activateWindow()
            return
        requirement = self._requirement or self.view.current_requirement() or {}
        workflow = (
            requirement.get("workflow")
            if isinstance(requirement, dict) and isinstance(requirement.get("workflow"), dict)
            else {}
        )
        profile = str(workflow.get("profile") or "legacy")
        if profile not in ("simple", "standard"):
            return
        dialog = UpgradeProfileDialog(
            self._parent,
            requirement_id=requirement_id,
            current_profile=profile,
        )
        dialog.confirm_requested.connect(
            lambda target, d=dialog, rid=requirement_id: self._plan_upgrade(d, rid, target)
        )
        dialog.finished.connect(lambda _result, d=dialog: self._on_upgrade_closed(d))
        self._upgrade_dialog = dialog
        dialog.open()

    def _on_upgrade_closed(self, dialog: UpgradeProfileDialog) -> None:
        if self._upgrade_dialog is dialog:
            self._upgrade_dialog = None
        dialog.deleteLater()

    def _plan_upgrade(
        self, dialog: UpgradeProfileDialog, requirement_id: str, target_profile: str
    ) -> None:
        dialog.set_busy(True)
        self.view.set_busy(True)
        self._upgrade_seq += 1
        seq = self._upgrade_seq
        root = self._root
        workspace_id = self._workspace_id

        def _work() -> dict[str, Any]:
            return self._service.plan_workflow_upgrade(
                root, requirement_id, target_profile, workspace_id=workspace_id
            )

        submit(seq, _work, self._upgrade_signals)

    def _on_upgrade_plan_finished(self, seq: int, payload: object) -> None:
        if seq != self._upgrade_seq:
            return
        dialog = self._upgrade_dialog
        if not isinstance(payload, dict) or payload.get("status") != "preview":
            message = (
                _payload_errors(payload)
                if isinstance(payload, dict)
                else tr("detail.invalid_data")
            )
            if dialog is not None:
                dialog.set_busy(False)
                dialog.set_error(message)
            self.view.set_busy(False)
            self.view.set_result(message, error=True)
            return
        plan_id = str(payload.get("plan_id") or "")
        if not plan_id:
            message = tr("detail.invalid_data")
            if dialog is not None:
                dialog.set_busy(False)
                dialog.set_error(message)
            self.view.set_busy(False)
            return
        self._upgrade_seq += 1
        apply_seq = self._upgrade_seq
        root = self._root
        submit(
            apply_seq,
            lambda: self._service.apply_workflow_upgrade(root, plan_id),
            self._upgrade_apply_signals,
        )

    def _on_upgrade_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._upgrade_seq:
            return
        dialog = self._upgrade_dialog
        self.view.set_busy(False)
        if not isinstance(payload, dict) or not _payload_ok(payload):
            message = (
                _payload_errors(payload)
                if isinstance(payload, dict)
                else tr("detail.invalid_data")
            )
            if dialog is not None:
                dialog.set_busy(False)
                dialog.set_error(message)
            self.view.set_result(message, error=True)
            return
        target = str(
            payload.get("target_profile")
            or (dialog.target_profile if dialog is not None else "")
        )
        if dialog is not None:
            dialog.accept()
        self.view.set_result(
            tr("workflow.upgrade.result_applied", requirement_id=self._requirement_id, profile=target),
            error=False,
        )
        self._append_agent_event(
            {
                "type": "activity",
                "icon": "upgrade",
                "text": tr("workflow.upgrade.result_applied", requirement_id=self._requirement_id, profile=target),
            }
        )
        self.refresh_quiet()

    def _on_upgrade_failed(self, seq: int, error: object) -> None:
        if seq != self._upgrade_seq:
            return
        message = str(error) or tr("common.unknown_error")
        dialog = self._upgrade_dialog
        if dialog is not None:
            dialog.set_busy(False)
            dialog.set_error(message)
        self.view.set_busy(False)
        self.view.set_result(message, error=True)

    # ── agent collaboration dock ────────────────────────────────
    def __getattr__(self, name: str) -> Any:
        agent = self.__dict__.get("_agent")
        if agent is not None:
            mapping = {
                "_agent_session_id": "session_id",
                "_agent_busy": "busy",
                "_agent_prompt_dialog": "prompt_dialog",
                "_agent_terminal_prompt": "terminal_prompt",
                "_agent_terminal_dialog": "terminal_dialog",
                "_agent_questions": "questions",
                "_agent_seen_prompts": "seen_prompts",
                "_agent_reply_received": "reply_received",
                "_agent_dock_status": "dock_status",
            }
            attr = mapping.get(name)
            if attr is not None:
                return getattr(agent, attr)
        raise AttributeError(name)

    def _sync_agent_context(self, requirement: dict[str, Any]) -> None:
        dock = self._agent_dock
        if dock is None:
            return
        workflow = (
            requirement.get("workflow")
            if isinstance(requirement.get("workflow"), dict)
            else {}
        )
        profile = str(workflow.get("profile") or "legacy")
        phase = requirement.get("next_phase") or "DONE"
        agent_id = self._agent.agent_id() if self._agent is not None else "claude"
        dock.set_agent(agent_label(agent_id))
        dock.set_context(
            self._requirement_id,
            phase=str(phase),
            profile=profile,
        )
        if self._agent is not None and not self._agent.busy:
            status = self._agent.dock_status
            dock.set_status(status if status in ("done", "error") else "idle")

    def _append_agent_event(self, event: dict[str, Any]) -> None:
        if self._agent is not None:
            self._agent.append_event(event)

    def _agent_prompt(self, text: str, profile: str, phase: str, next_action: str) -> str:
        return (
            f"[HEK requirement {self._requirement_id}] workflow_profile={profile}; "
            f"next_phase={phase}; next_action={next_action}; project_root={self._root}. "
            "Use the HEK MCP tools (hek_workflow_profile, hek_requirement_check_phase, "
            "hek_skill_read) and follow the effective workflow profile before acting. "
            "End every reply by calling hek_agent_reply once with the complete final answer "
            "you show the user before finishing your turn. "
            f"User request: {text}"
        )

    def _agent_phase_detail(self) -> str:
        requirement = self._requirement or self.view.current_requirement() or {}
        if isinstance(requirement, dict):
            return str(requirement.get("next_phase") or "DONE")
        return "DONE"

    def _build_agent_prompt(self, text: str) -> str:
        requirement = self._requirement or self.view.current_requirement() or {}
        workflow = (
            requirement.get("workflow")
            if isinstance(requirement, dict)
            and isinstance(requirement.get("workflow"), dict)
            else {}
        )
        profile = str(workflow.get("profile") or "legacy")
        phase = (
            str(requirement.get("next_phase") or "DONE")
            if isinstance(requirement, dict)
            else "DONE"
        )
        next_action = (
            str(requirement.get("next_action") or "")
            if isinstance(requirement, dict)
            else ""
        )
        return self._agent_prompt(text, profile, phase, next_action)

    # Delegating wrappers kept for existing controller/test call sites.
    def _agent_send(self, text: str) -> None:
        if self._agent is not None:
            self._agent.send(text)

    def _poll_agent_prompts(self) -> None:
        if self._agent is not None:
            self._agent.poll_prompts()

    def _stop_agent(self, *, silent: bool = False) -> None:
        if self._agent is not None:
            self._agent.stop(silent=silent)

    def _agent_output_text(self) -> str:
        return self._agent.output_text() if self._agent is not None else ""

    def _on_agent_process_finished(self) -> None:
        if self._agent is not None:
            self._agent.on_process_finished()

    def _toggle_agent_terminal(self) -> None:
        if self._agent is not None:
            self._agent.toggle_terminal()

    def _on_agent_action(self, action_id: str, payload: object) -> None:
        if action_id == "open_approval":
            self._start_approval(self._requirement_id)
            return
        prompt_key = {
            "fix_gates": "workflow.agent.prompt_fix_gates",
            "open_reflection": "workflow.agent.prompt_open_reflection",
            "show_diff": "workflow.agent.prompt_show_diff",
            "open_validate": "workflow.agent.prompt_open_validate",
            "view_gates": "workflow.agent.prompt_view_gates",
        }.get(str(action_id))
        if prompt_key:
            self._agent_send(tr(prompt_key))

    # ── dialog cleanup ────────────────────────────────────────────────────
    def _close_dialogs(self) -> None:
        dialogs: list[object] = [
            self._archive_dialog,
            self._approval_dialog,
            self._upgrade_dialog,
        ]
        for dialog in dialogs:
            if dialog is None:
                continue
            try:
                dialog.blockSignals(True)  # type: ignore[attr-defined]
                dialog.reject()  # type: ignore[attr-defined]
                dialog.blockSignals(False)  # type: ignore[attr-defined]
                dialog.deleteLater()  # type: ignore[attr-defined]
            except RuntimeError:
                pass
        self._archive_dialog = None
        self._approval_dialog = None
        self._upgrade_dialog = None
        self._approval_busy = False
        if self._agent is not None:
            self._agent.shutdown()
