"""Controller for the requirement lifecycle hub on the workspace overview.

Single-repo and multi-repo workspaces are both workspace scopes; the controller
works on the scope primary project and passes the Core workspace id through to
the unified Core requirement service. It owns async work, dialogs, filtering
and user-initiated approvals (reusing RequestDialog).
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject
from PySide6.QtWidgets import QDialog, QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.confirm_dialog import ConfirmDialog
from ..components.desktop_requests import RequestDialog
from ..components.lifecycle import CreateChangeDialog, LifecycleView
from ..i18n import tr
from ..services.core_i18n import localize_diagnostic
from ..services.desktop_request_service import DesktopRequestService
from ..services.lifecycle_service import LifecycleService
from ..ui.project_events import ProjectEventHub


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
        self._approval_seq = 0
        self._pending_select: str | None = None
        self._show_all = False
        self._create_dialog: CreateChangeDialog | None = None
        self._archive_dialog: ConfirmDialog | None = None
        self._archive_change_id = ""
        self._approval_dialog: RequestDialog | None = None
        self._approval_queue: list[dict[str, Any]] = []
        self._approval_requirement_id = ""
        self._approval_busy = False
        self._member_options: list[tuple[str, str]] = []
        self._by_requirement: dict[str, dict[str, Any]] = {}

        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_overview_finished)
        self._load_signals.failed.connect(self._on_overview_failed)
        self._create_signals = AsyncTaskSignals(self)
        self._create_signals.finished.connect(self._on_create_finished)
        self._create_signals.failed.connect(self._on_create_failed)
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

        view.refresh_requested.connect(self.reload)
        view.create_requested.connect(self._open_create_dialog)
        view.filter_toggled.connect(self._on_filter_toggled)
        view.validate_requested.connect(self._validate)
        view.run_gates_requested.connect(self._run_gates)
        view.archive_requested.connect(self._open_archive_dialog)
        view.approve_requested.connect(self._start_approval)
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
        self._approval_seq += 1
        self._approval_queue = []
        self._approval_busy = False
        self._close_dialogs()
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

    # ── create ────────────────────────────────────────────────────────────
    def _open_create_dialog(self) -> None:
        if self._create_dialog is not None:
            self._create_dialog.raise_()
            self._create_dialog.activateWindow()
            return
        dialog = CreateChangeDialog(self._parent, projects=self._member_options)
        dialog.create_requested.connect(self._create_change)
        dialog.finished.connect(lambda _result, d=dialog: self._on_create_closed(d))
        self._create_dialog = dialog
        dialog.open()

    def _on_create_closed(self, dialog: CreateChangeDialog) -> None:
        if self._create_dialog is dialog:
            self._create_dialog = None
        dialog.deleteLater()

    def _create_change(self, change_id: str, description: str) -> None:
        dialog = self._create_dialog
        if dialog is not None:
            dialog.set_busy(True)
        self.view.set_busy(True)
        self._operation_seq += 1
        seq = self._operation_seq
        root = self._root
        workspace_id = self._workspace_id
        member_paths = dialog.selected_member_projects() if dialog is not None else []
        submit(
            seq,
            lambda: self._service.create_requirement(
                root,
                change_id,
                member_paths,
                description=description or None,
                workspace_id=workspace_id,
            ),
            self._create_signals,
        )

    def _on_create_finished(self, seq: int, payload: object) -> None:
        if seq != self._operation_seq:
            return
        dialog = self._create_dialog
        if not isinstance(payload, dict):
            self._on_create_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        if _payload_ok(payload):
            requirement_id = str(
                payload.get("requirement_id") or payload.get("change_id") or ""
            )
            if dialog is not None:
                dialog.accept()
            self.view.set_result(
                tr("lifecycle.result_created", change_id=requirement_id), error=False
            )
            self.view.set_busy(False)
            self.refresh_quiet(select=requirement_id)
            return
        if dialog is not None:
            dialog.set_busy(False)
            dialog.set_error(_payload_errors(payload))
        self.view.set_busy(False)

    def _on_create_failed(self, seq: int, error: object) -> None:
        if seq != self._operation_seq:
            return
        dialog = self._create_dialog
        if dialog is not None:
            dialog.set_busy(False)
            dialog.set_error(str(error) or tr("common.unknown_error"))
        self.view.set_busy(False)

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
        if _payload_ok(payload):
            self.view.set_result(
                tr("lifecycle.result_validated", change_id=requirement_id), error=False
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
        self.refresh_quiet(select=requirement_id)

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
        if _payload_ok(payload):
            self.view.set_result(
                tr("lifecycle.result_gates_passed", change_id=requirement_id, stage=stage),
                error=False,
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
        self.refresh_quiet(select=requirement_id)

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
            self.refresh_quiet()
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
        requirement = self._by_requirement.get(requirement_id) or self.view.current_requirement()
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
            self.refresh_quiet(select=requirement_id or None)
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
            if isinstance(preview, dict):
                errors = preview.get("errors")
                if isinstance(errors, list) and errors:
                    message = "; ".join(str(item) for item in errors if item)
                elif preview.get("error_code"):
                    message = str(preview["error_code"])
            dialog.set_preview_error(message)
        dialog.confirm_requested.connect(
            lambda d=dialog, s=subject: self._confirm_approval(d, s)
        )
        dialog.finished.connect(
            lambda result, d=dialog: self._on_approval_dialog_finished(d, result)
        )
        self._approval_dialog = dialog
        dialog.open()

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
        if self._approval_dialog is dialog:
            self._approval_dialog = None
            dialog.deleteLater()
        if result != int(QDialog.DialogCode.Accepted):
            self._approval_queue = []
            self._approval_requirement_id = ""
            self._approval_busy = False

    # ── dialog cleanup ────────────────────────────────────────────────────
    def _close_dialogs(self) -> None:
        dialogs: list[object] = [
            self._create_dialog,
            self._archive_dialog,
            self._approval_dialog,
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
        self._create_dialog = None
        self._archive_dialog = None
        self._approval_dialog = None
        self._approval_busy = False
