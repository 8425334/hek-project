"""Controller for the workspace settings dialog (async orchestration only)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal

from ..async_task import AsyncTaskSignals, submit
from ..components.add_member_dialog import AddMemberDialog
from ..components.confirm_dialog import ConfirmDialog
from ..components.workspace_settings import (
    WorkspaceSettingsDialog,
    binding_status_text,
)
from ..i18n import tr
from ..services.agent_language import current_agent_language
from ..services.core_i18n import localize_diagnostic
from ..services.gates_service import GatesService
from ..services.membership_service import MembershipService
from ..services.workspace_settings_service import (
    MemberInfo,
    WorkspaceSettingsService,
    WorkspaceSettingsSnapshot,
)
from .gates_controller import WorkspaceGatesController


class WorkspaceSettingsController(QObject):
    """Drives WorkspaceSettingsDialog with async tasks and monotonic tokens."""

    workspace_changed = Signal()
    status_message = Signal(str)

    def __init__(
        self,
        parent: QObject,
        *,
        settings_service: WorkspaceSettingsService | None = None,
        membership_service: MembershipService | None = None,
        gates_service: GatesService | None = None,
        onboarding_callback: Any = None,
    ) -> None:
        super().__init__(parent)
        self._parent_widget = parent if hasattr(parent, "width") else None
        self._settings_service = settings_service or WorkspaceSettingsService()
        self._membership_service = membership_service or MembershipService()
        self._gates_service = gates_service or GatesService()
        self._onboarding_callback = onboarding_callback

        self._dialog: WorkspaceSettingsDialog | None = None
        self._gates_controller: WorkspaceGatesController | None = None
        self._workspace_id = ""
        self._snapshot: WorkspaceSettingsSnapshot | None = None
        self._pending_path = ""
        self._pending_message = ""
        self._pending_error = False
        self._pending_target = "basic"
        self._add_member_dialog: AddMemberDialog | None = None
        self._add_member_plan_id = ""
        self._add_member_plan_path = ""
        self._confirm: ConfirmDialog | None = None
        self._remove_request: tuple[str, str] = ("", "")
        self._pending_remove: tuple[str, str, str] = ("", "", "")
        self._primary_request_unit = ""
        self._pending_primary: tuple[str, str] = ("", "")

        self._load_seq = 0
        self._save_seq = 0
        self._resync_seq = 0
        self._preview_seq = 0
        self._relocate_seq = 0
        self._add_plan_seq = 0
        self._add_apply_seq = 0
        self._remove_plan_seq = 0
        self._remove_apply_seq = 0
        self._primary_plan_seq = 0
        self._primary_apply_seq = 0
        self._lang_seq = 0

        self._load_signals = self._signals("_on_loaded", "_on_load_failed")
        self._save_signals = self._signals("_on_saved", "_on_save_failed")
        self._resync_signals = self._signals("_on_resynced", "_on_resync_failed")
        self._preview_signals = self._signals("_on_path_previewed", "_on_path_preview_failed")
        self._relocate_signals = self._signals("_on_relocated", "_on_relocate_failed")
        self._add_plan_signals = self._signals("_on_add_plan_finished", "_on_add_plan_failed")
        self._add_apply_signals = self._signals("_on_add_apply_finished", "_on_add_apply_failed")
        self._remove_plan_signals = self._signals("_on_remove_plan_finished", "_on_remove_plan_failed")
        self._remove_apply_signals = self._signals("_on_remove_apply_finished", "_on_remove_apply_failed")
        self._primary_plan_signals = self._signals("_on_primary_plan_finished", "_on_primary_plan_failed")
        self._primary_apply_signals = self._signals("_on_primary_apply_finished", "_on_primary_apply_failed")
        self._lang_signals = self._signals("_on_language_saved", "_on_language_failed")

    def _signals(self, finished_name: str, failed_name: str) -> AsyncTaskSignals:
        signals = AsyncTaskSignals(self)
        signals.finished.connect(getattr(self, finished_name))
        signals.failed.connect(getattr(self, failed_name))
        return signals

    # ── public state ──────────────────────────────────────────────────────
    @property
    def dialog(self) -> WorkspaceSettingsDialog | None:
        return self._dialog

    @property
    def gates_controller(self) -> WorkspaceGatesController | None:
        return self._gates_controller

    @property
    def snapshot(self) -> WorkspaceSettingsSnapshot | None:
        return self._snapshot

    @property
    def workspace_id(self) -> str:
        return self._workspace_id

    # ── open / close ──────────────────────────────────────────────────────
    def open(self, workspace_id: str) -> None:
        self._workspace_id = str(workspace_id or "").strip()
        if not self._workspace_id:
            return
        if self._dialog is not None:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        dialog = WorkspaceSettingsDialog(self._parent_widget)
        self._dialog = dialog
        basic = dialog.basic_section
        basic.save_requested.connect(self._save_basic)
        basic.resync_requested.connect(self._resync)
        basic.path_relocate_requested.connect(self._preview_path)
        members = dialog.members_section
        members.add_requested.connect(self._open_add_member)
        members.remove_requested.connect(self._remove_member)
        members.set_primary_requested.connect(self._set_primary)
        dialog.preferences_section.agent_language_selected.connect(self._save_agent_language)
        self._gates_controller = WorkspaceGatesController(
            self,
            dialog.preferences_section.gates_panel,
            self._gates_service,
            on_applied=self._on_gates_applied,
        )
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_finished(d))
        dialog.open()
        self.load()

    def close(self) -> None:
        dialog = self._dialog
        if dialog is None:
            return
        dialog.close()
        self._on_dialog_finished(dialog)

    def _on_dialog_finished(self, dialog: WorkspaceSettingsDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None
        self._cancel_inflight()
        self._close_add_member()
        self._close_confirm()
        if self._gates_controller is not None:
            self._gates_controller.cancel()
            self._gates_controller.setParent(None)
            self._gates_controller.deleteLater()
            self._gates_controller = None
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _cancel_inflight(self) -> None:
        self._load_seq += 1
        self._save_seq += 1
        self._resync_seq += 1
        self._preview_seq += 1
        self._relocate_seq += 1
        self._add_plan_seq += 1
        self._add_apply_seq += 1
        self._remove_plan_seq += 1
        self._remove_apply_seq += 1
        self._primary_plan_seq += 1
        self._primary_apply_seq += 1
        self._lang_seq += 1
        self._pending_path = ""
        self._pending_message = ""
        self._pending_error = False
        self._add_member_plan_id = ""
        self._add_member_plan_path = ""

    # ── loading ───────────────────────────────────────────────────────────
    def load(self) -> None:
        if self._dialog is None or not self._workspace_id:
            return
        self._reload("")

    def _reload(
        self, message: str = "", *, error: bool = False, target: str = "basic"
    ) -> None:
        if self._dialog is None:
            return
        self._pending_message = message
        self._pending_error = error
        self._pending_target = target
        self._load_seq += 1
        seq = self._load_seq
        dialog = self._dialog
        dialog.basic_section.set_busy(True)
        dialog.members_section.set_busy(True)
        workspace_id = self._workspace_id
        submit(seq, lambda: self._settings_service.load(workspace_id), self._load_signals)

    def _on_loaded(self, seq: int, payload: object) -> None:
        if self._dialog is None or seq != self._load_seq:
            return
        if not self._apply_snapshot(
            payload,
            message=self._pending_message,
            error=self._pending_error,
            target=self._pending_target,
        ):
            self._on_load_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        self._pending_message = ""
        self._pending_error = False
        self._pending_target = "basic"

    def _apply_snapshot(
        self,
        payload: object,
        *,
        message: str = "",
        error: bool = False,
        target: str = "basic",
    ) -> bool:
        if self._dialog is None or not isinstance(payload, WorkspaceSettingsSnapshot):
            return False
        self._snapshot = payload
        dialog = self._dialog
        basic = dialog.basic_section
        members = dialog.members_section
        prefs = dialog.preferences_section
        workspace = payload.workspace
        dialog.set_workspace_name(workspace.name)
        basic.set_snapshot(workspace, payload.binding)
        basic.set_busy(False)
        members.set_members(list(payload.members))
        members.set_busy(False)
        prefs.set_agent_language(workspace.agent_language, current_agent_language())
        prefs.set_busy(False)
        if message:
            section = members if target == "members" else basic
            if error:
                section.set_error(message)
            else:
                section.set_message(message)
        if self._gates_controller is not None:
            self._gates_controller.set_workspace(workspace.workspace_id)
        return True

    def _on_load_failed(self, seq: int, error: object) -> None:
        if self._dialog is None or seq != self._load_seq:
            return
        self._dialog.basic_section.set_busy(False)
        self._dialog.members_section.set_busy(False)
        self._dialog.basic_section.set_error(str(error) or tr("common.unknown_error"))

    def _on_resync_failed(self, seq: int, error: object) -> None:
        if self._dialog is None or seq != self._resync_seq:
            return
        self._dialog.basic_section.set_busy(False)
        self._dialog.basic_section.set_error(str(error) or tr("common.unknown_error"))

    # ── basic info ────────────────────────────────────────────────────────
    def _save_basic(self, name: str, owner: str) -> None:
        if self._dialog is None:
            return
        self._save_seq += 1
        seq = self._save_seq
        self._dialog.basic_section.set_busy(True)
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._settings_service.update_basic(
                workspace_id, name=name, owner=owner
            ),
            self._save_signals,
        )

    def _on_saved(self, seq: int, payload: object) -> None:
        if self._dialog is None or seq != self._save_seq:
            return
        binding: dict[str, Any] | None = None
        if isinstance(payload, tuple) and len(payload) == 2:
            binding = payload[1] if isinstance(payload[1], dict) else None
        self._workspace_changed()
        message = tr("workspace_settings.saved")
        if isinstance(binding, dict) and str(binding.get("status") or "") not in ("", "ok"):
            status_text, _is_problem = binding_status_text(binding)
            message = f"{message} {status_text}"
        self._reload(message)

    def _on_save_failed(self, seq: int, error: object) -> None:
        if self._dialog is None or seq != self._save_seq:
            return
        self._dialog.basic_section.set_busy(False)
        self._dialog.basic_section.set_error(str(error) or tr("common.unknown_error"))

    def _resync(self) -> None:
        if self._dialog is None:
            return
        self._resync_seq += 1
        seq = self._resync_seq
        self._dialog.basic_section.set_busy(True)
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._settings_service.load(workspace_id),
            self._resync_signals,
        )

    def _on_resynced(self, seq: int, payload: object) -> None:
        if self._dialog is None or seq != self._resync_seq:
            return
        if not self._apply_snapshot(
            payload, message=tr("workspace_settings.binding_resynced")
        ):
            self._on_resync_failed(seq, RuntimeError(tr("detail.invalid_data")))

    # ── path relocation ───────────────────────────────────────────────────
    def _preview_path(self, path: str) -> None:
        if self._dialog is None:
            return
        if not path:
            self._dialog.basic_section.set_error(tr("workspace_settings.path_required"))
            return
        self._preview_seq += 1
        seq = self._preview_seq
        self._dialog.basic_section.clear_message()
        self._dialog.basic_section.set_busy(True)
        submit(seq, lambda: self._settings_service.preview_path(path), self._preview_signals)

    def _on_path_previewed(self, seq: int, payload: object) -> None:
        if self._dialog is None or seq != self._preview_seq:
            return
        self._dialog.basic_section.set_busy(False)
        projects = list(payload) if isinstance(payload, list) else []
        if not projects:
            self._dialog.basic_section.set_error(
                tr("workspace_settings.error_no_projects", path=self._pending_path)
            )
            return
        path = self._dialog.basic_section.path_field.text().strip()
        self._pending_path = path
        names = ", ".join(str(getattr(project, "name", "") or Path(getattr(project, "path", "")).name) for project in projects)
        resolved = str(getattr(projects[0], "path", path))
        confirm = ConfirmDialog(
            self._dialog,
            title_key="workspace_settings.path_confirm_title",
            message_key="workspace_settings.path_confirm_message",
            message_kwargs={
                "path": path,
                "count": len(projects),
                "projects": names,
            },
            confirm_key="workspace_settings.path_confirm",
            busy_key="workspace_settings.path_updating",
            danger=False,
        )
        confirm.confirmed.connect(self._apply_relocate)
        confirm.finished.connect(lambda _r, c=confirm: self._on_confirm_finished(c))
        self._confirm = confirm
        _ = resolved
        confirm.open()

    def _on_path_preview_failed(self, seq: int, error: object) -> None:
        if self._dialog is None or seq != self._preview_seq:
            return
        self._dialog.basic_section.set_busy(False)
        self._dialog.basic_section.set_error(str(error) or tr("common.unknown_error"))

    def _apply_relocate(self) -> None:
        confirm = self._confirm
        if confirm is None or self._dialog is None or not self._pending_path:
            return
        confirm.set_submitting(True)
        self._relocate_seq += 1
        seq = self._relocate_seq
        workspace_id = self._workspace_id
        path = self._pending_path
        submit(
            seq,
            lambda: self._settings_service.relocate_path(workspace_id, path),
            self._relocate_signals,
        )

    def _on_relocated(self, seq: int, payload: object) -> None:
        if seq != self._relocate_seq:
            return
        confirm = self._confirm
        binding: dict[str, Any] = {}
        if isinstance(payload, tuple) and len(payload) == 2 and isinstance(payload[1], dict):
            binding = payload[1]
        if confirm is not None:
            confirm.accept()
        self._pending_path = ""
        ok = str(binding.get("status") or "") == "ok"
        if ok:
            message = tr("workspace_settings.path_resync_saved")
        else:
            status_text, _ = binding_status_text(binding)
            message = tr("workspace_settings.path_resync_warning", reason=status_text)
        self._workspace_changed()
        self._reload(message, error=not ok)

    def _on_relocate_failed(self, seq: int, error: object) -> None:
        if seq != self._relocate_seq:
            return
        confirm = self._confirm
        if confirm is not None:
            confirm.set_submitting(False)
            confirm.set_error(str(error) or tr("common.unknown_error"))

    # ── member add ────────────────────────────────────────────────────────
    @staticmethod
    def _payload_error(payload: object) -> str:
        if not isinstance(payload, dict):
            return tr("common.unknown_error")
        messages: list[str] = []
        errors = payload.get("errors")
        if isinstance(errors, list):
            messages.extend(str(item) for item in errors if item)
        diagnostics = payload.get("diagnostics")
        if isinstance(diagnostics, list):
            for item in diagnostics:
                if isinstance(item, dict) and item.get("level", "blocked") != "info":
                    text = localize_diagnostic(item)
                    if text:
                        messages.append(text)
        if not messages and payload.get("message"):
            messages.append(str(payload["message"]))
        unique = list(dict.fromkeys(message for message in messages if message))
        return "; ".join(unique) or tr("common.unknown_error")

    def _open_add_member(self) -> None:
        if self._dialog is None:
            return
        if self._add_member_dialog is not None:
            self._add_member_dialog.raise_()
            self._add_member_dialog.activateWindow()
            return
        dialog = AddMemberDialog(self._dialog)
        dialog.plan_requested.connect(self._plan_add_member)
        dialog.confirm_requested.connect(self._apply_add_member)
        dialog.finished.connect(lambda _r, d=dialog: self._on_add_dialog_finished(d))
        self._add_member_dialog = dialog
        self._add_member_plan_id = ""
        self._add_member_plan_path = ""
        dialog.open()

    def _on_add_dialog_finished(self, dialog: AddMemberDialog) -> None:
        if self._add_member_dialog is dialog:
            self._add_member_dialog = None
        self._add_member_plan_id = ""
        self._add_member_plan_path = ""
        self._add_plan_seq += 1
        self._add_apply_seq += 1
        dialog.deleteLater()

    def _close_add_member(self) -> None:
        dialog = self._add_member_dialog
        self._add_member_dialog = None
        if dialog is None:
            return
        self._add_plan_seq += 1
        self._add_apply_seq += 1
        try:
            dialog.reject()
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _plan_add_member(self, path: str) -> None:
        dialog = self._add_member_dialog
        if dialog is None:
            return
        dialog.set_busy(True)
        self._add_plan_seq += 1
        seq = self._add_plan_seq
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._membership_service.plan_add(workspace_id, path),
            self._add_plan_signals,
        )

    def _on_add_plan_failed(self, seq: int, error: object) -> None:
        if seq != self._add_plan_seq or self._add_member_dialog is None:
            return
        self._add_member_dialog.set_busy(False)
        self._add_member_dialog.set_error(str(error) or tr("common.unknown_error"))

    def _on_add_plan_finished(self, seq: int, payload: object) -> None:
        if seq != self._add_plan_seq or self._add_member_dialog is None:
            return
        dialog = self._add_member_dialog
        if not isinstance(payload, dict):
            dialog.set_error(tr("detail.invalid_data"))
            return
        status = str(payload.get("status") or "")
        if status == "preview":
            plan_id = str(payload.get("plan_id") or "")
            path = str(dialog.path)
            if not plan_id:
                dialog.set_error(tr("detail.invalid_data"))
                return
            self._add_member_plan_id = plan_id
            self._add_member_plan_path = path
            unit_id = str(payload.get("unit_id") or Path(path).name)
            workspace_name = (
                self._snapshot.workspace.name if self._snapshot is not None else ""
            )
            summary = tr(
                "detail.add_project_preview",
                name=Path(path).name,
                unit_id=unit_id,
                workspace=workspace_name,
            )
            if payload.get("primary"):
                summary = f"{summary} {tr('detail.add_project_preview_primary')}"
            dialog.set_busy(False)
            dialog.show_preview(summary)
            return
        if status == "onboarding-required":
            prefill = payload.get("prefill") if isinstance(payload.get("prefill"), dict) else {}
            path = str(prefill.get("path") or dialog.path)
            dialog.accept()
            if callable(self._onboarding_callback):
                self._onboarding_callback(path, prefill)
            elif self._dialog is not None:
                self._dialog.members_section.set_message(
                    tr("workspace_settings.members_add_onboarding_hint", path=path)
                )
            return
        dialog.set_busy(False)
        dialog.set_error(self._payload_error(payload))

    def _apply_add_member(self) -> None:
        dialog = self._add_member_dialog
        if dialog is None or not self._add_member_plan_id or not self._add_member_plan_path:
            return
        dialog.set_busy(True)
        self._add_apply_seq += 1
        seq = self._add_apply_seq
        workspace_id = self._workspace_id
        plan_id = self._add_member_plan_id
        path = self._add_member_plan_path
        submit(
            seq,
            lambda: self._membership_service.apply_add(workspace_id, path, plan_id),
            self._add_apply_signals,
        )

    def _on_add_apply_failed(self, seq: int, error: object) -> None:
        if seq != self._add_apply_seq or self._add_member_dialog is None:
            return
        self._add_member_dialog.set_busy(False)
        self._add_member_dialog.set_error(str(error) or tr("common.unknown_error"))

    def _on_add_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._add_apply_seq or self._add_member_dialog is None:
            return
        dialog = self._add_member_dialog
        if not isinstance(payload, dict):
            dialog.set_error(tr("detail.invalid_data"))
            return
        status = str(payload.get("status") or "")
        if status not in ("ok", "preview"):
            dialog.set_busy(False)
            dialog.set_error(self._payload_error(payload))
            self._add_member_plan_id = ""
            self._add_member_plan_path = ""
            return
        self._add_member_plan_id = ""
        self._add_member_plan_path = ""
        dialog.accept()
        self.status_message.emit(tr("workspace_settings.members_added"))
        self._workspace_changed()
        self._reload(tr("workspace_settings.members_added"), target="members")

    # ── member remove / set primary ───────────────────────────────────────
    def _member_by_unit(self, unit_id: str) -> MemberInfo | None:
        if self._snapshot is None:
            return None
        for member in self._snapshot.members:
            if member.unit_id == unit_id:
                return member
        return None

    def _remove_member(self, unit_id: str, new_primary_unit_id: str) -> None:
        if self._dialog is None or not unit_id:
            return
        self._remove_request = (unit_id, new_primary_unit_id or "")
        self._dialog.members_section.set_busy(True)
        self._dialog.members_section.set_error("")
        self._remove_plan_seq += 1
        seq = self._remove_plan_seq
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._membership_service.plan_remove_member(
                workspace_id,
                unit_id,
                new_primary_unit_id=new_primary_unit_id or None,
            ),
            self._remove_plan_signals,
        )

    def _on_remove_plan_failed(self, seq: int, error: object) -> None:
        if self._dialog is None or seq != self._remove_plan_seq:
            return
        self._dialog.members_section.set_busy(False)
        self._dialog.members_section.set_error(str(error) or tr("common.unknown_error"))

    def _on_remove_plan_finished(self, seq: int, payload: object) -> None:
        if self._dialog is None or seq != self._remove_plan_seq:
            return
        members = self._dialog.members_section
        if not isinstance(payload, dict):
            members.set_busy(False)
            members.set_error(tr("detail.invalid_data"))
            return
        status = str(payload.get("status") or "")
        plan_id = str(payload.get("plan_id") or "")
        if status != "preview" or not plan_id:
            members.set_busy(False)
            members.set_error(self._payload_error(payload))
            return
        request_unit, request_new_primary = self._remove_request
        self._pending_remove = (request_unit, plan_id, request_new_primary)
        member = self._member_by_unit(request_unit)
        workspace_name = self._snapshot.workspace.name if self._snapshot is not None else ""
        name = member.name if member is not None else request_unit
        new_primary_name = ""
        if request_new_primary:
            new_member = self._member_by_unit(request_new_primary)
            new_primary_name = new_member.name if new_member is not None else request_new_primary
        member_count = len(self._snapshot.members) if self._snapshot is not None else 0
        if request_new_primary:
            message_key = "workspace_settings.members_remove_message_primary"
            kwargs: dict[str, object] = {
                "name": name,
                "workspace": workspace_name,
                "new_primary": new_primary_name,
            }
        elif member_count <= 1:
            message_key = "workspace_settings.members_remove_last_message"
            kwargs = {"name": name, "workspace": workspace_name}
        else:
            message_key = "workspace_settings.members_remove_message"
            kwargs = {"name": name, "workspace": workspace_name}
        members.set_busy(False)
        confirm = ConfirmDialog(
            self._dialog,
            title_key="workspace_settings.members_remove_title",
            message_key=message_key,
            message_kwargs=kwargs,
            confirm_key="workspace_settings.members_remove_confirm",
            busy_key="workspace_settings.members_removing",
        )
        confirm.confirmed.connect(self._apply_remove_member)
        confirm.finished.connect(lambda _r, c=confirm: self._on_confirm_finished(c))
        self._confirm = confirm
        confirm.open()

    def _apply_remove_member(self) -> None:
        confirm = self._confirm
        if confirm is None or not self._pending_remove[1]:
            return
        confirm.set_submitting(True)
        self._remove_apply_seq += 1
        seq = self._remove_apply_seq
        workspace_id = self._workspace_id
        plan_id = self._pending_remove[1]
        submit(
            seq,
            lambda: self._membership_service.apply_remove_member(workspace_id, plan_id),
            self._remove_apply_signals,
        )

    def _on_remove_apply_failed(self, seq: int, error: object) -> None:
        if seq != self._remove_apply_seq:
            return
        confirm = self._confirm
        if confirm is not None:
            confirm.set_submitting(False)
            confirm.set_error(str(error) or tr("common.unknown_error"))

    def _on_remove_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._remove_apply_seq:
            return
        confirm = self._confirm
        if not isinstance(payload, dict):
            if confirm is not None:
                confirm.set_submitting(False)
                confirm.set_error(tr("detail.invalid_data"))
            return
        status = str(payload.get("status") or "")
        if status != "ok":
            if confirm is not None:
                confirm.set_submitting(False)
                confirm.set_error(self._payload_error(payload))
            return
        if confirm is not None:
            confirm.accept()
        self._pending_remove = ("", "", "")
        self._remove_request = ("", "")
        self.status_message.emit(tr("workspace_settings.members_removed"))
        self._workspace_changed()
        self._reload(tr("workspace_settings.members_removed"), target="members")

    def _set_primary(self, unit_id: str) -> None:
        if self._dialog is None or not unit_id:
            return
        self._primary_request_unit = unit_id
        self._dialog.members_section.set_busy(True)
        self._dialog.members_section.set_error("")
        self._primary_plan_seq += 1
        seq = self._primary_plan_seq
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._membership_service.plan_set_primary(workspace_id, unit_id),
            self._primary_plan_signals,
        )

    def _on_primary_plan_failed(self, seq: int, error: object) -> None:
        if self._dialog is None or seq != self._primary_plan_seq:
            return
        self._dialog.members_section.set_busy(False)
        self._dialog.members_section.set_error(str(error) or tr("common.unknown_error"))

    def _on_primary_plan_finished(self, seq: int, payload: object) -> None:
        if self._dialog is None or seq != self._primary_plan_seq:
            return
        members = self._dialog.members_section
        if not isinstance(payload, dict):
            members.set_busy(False)
            members.set_error(tr("detail.invalid_data"))
            return
        status = str(payload.get("status") or "")
        plan_id = str(payload.get("plan_id") or "")
        if status == "preview" and payload.get("noop"):
            members.set_busy(False)
            members.set_message(tr("workspace_settings.members_already_primary"))
            return
        if status != "preview" or not plan_id:
            members.set_busy(False)
            members.set_error(self._payload_error(payload))
            return
        self._pending_primary = (self._primary_request_unit, plan_id)
        member = self._member_by_unit(self._primary_request_unit)
        workspace_name = self._snapshot.workspace.name if self._snapshot is not None else ""
        name = member.name if member is not None else self._primary_request_unit
        members.set_busy(False)
        confirm = ConfirmDialog(
            self._dialog,
            title_key="workspace_settings.members_primary_title",
            message_key="workspace_settings.members_primary_message",
            message_kwargs={"name": name, "workspace": workspace_name},
            confirm_key="workspace_settings.members_primary_confirm",
            busy_key="workspace_settings.members_applying",
            danger=False,
        )
        confirm.confirmed.connect(self._apply_set_primary)
        confirm.finished.connect(lambda _r, c=confirm: self._on_confirm_finished(c))
        self._confirm = confirm
        confirm.open()

    def _apply_set_primary(self) -> None:
        confirm = self._confirm
        if confirm is None or not self._pending_primary[1]:
            return
        confirm.set_submitting(True)
        self._primary_apply_seq += 1
        seq = self._primary_apply_seq
        workspace_id = self._workspace_id
        plan_id = self._pending_primary[1]
        submit(
            seq,
            lambda: self._membership_service.apply_set_primary(workspace_id, plan_id),
            self._primary_apply_signals,
        )

    def _on_primary_apply_failed(self, seq: int, error: object) -> None:
        if seq != self._primary_apply_seq:
            return
        confirm = self._confirm
        if confirm is not None:
            confirm.set_submitting(False)
            confirm.set_error(str(error) or tr("common.unknown_error"))

    def _on_primary_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._primary_apply_seq:
            return
        confirm = self._confirm
        if not isinstance(payload, dict):
            if confirm is not None:
                confirm.set_submitting(False)
                confirm.set_error(tr("detail.invalid_data"))
            return
        status = str(payload.get("status") or "")
        if status not in ("ok", "preview"):
            if confirm is not None:
                confirm.set_submitting(False)
                confirm.set_error(self._payload_error(payload))
            return
        if confirm is not None:
            confirm.accept()
        self._pending_primary = ("", "")
        self.status_message.emit(tr("workspace_settings.members_primary_changed"))
        self._workspace_changed()
        self._reload(tr("workspace_settings.members_primary_changed"), target="members")

    def _on_confirm_finished(self, confirm: ConfirmDialog) -> None:
        if self._confirm is confirm:
            self._confirm = None
        confirm.deleteLater()

    def _close_confirm(self) -> None:
        confirm = self._confirm
        self._confirm = None
        if confirm is None:
            return
        try:
            confirm.reject()
            confirm.deleteLater()
        except RuntimeError:
            pass

    # ── preferences ───────────────────────────────────────────────────────
    def _save_agent_language(self, code: str) -> None:
        if self._dialog is None:
            return
        prefs = self._dialog.preferences_section
        prefs.set_busy(True)
        self._lang_seq += 1
        seq = self._lang_seq
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._settings_service.save_agent_language(workspace_id, code),
            self._lang_signals,
        )

    def _on_language_saved(self, seq: int, payload: object) -> None:
        if self._dialog is None or seq != self._lang_seq:
            return
        workspace = payload if hasattr(payload, "agent_language") else None
        prefs = self._dialog.preferences_section
        prefs.set_busy(False)
        if workspace is not None:
            prefs.set_agent_language(workspace.agent_language, current_agent_language())
        self._dialog.set_status(tr("workspace_settings.agent_language_saved"))
        if self._snapshot is not None and workspace is not None:
            # Keep the cached snapshot in sync for subsequent saves.
            try:
                from dataclasses import replace

                self._snapshot = replace(self._snapshot, workspace=workspace)
            except Exception:  # noqa: BLE001
                pass

    def _on_language_failed(self, seq: int, error: object) -> None:
        if self._dialog is None or seq != self._lang_seq:
            return
        prefs = self._dialog.preferences_section
        prefs.set_busy(False)
        previous = (
            self._snapshot.workspace.agent_language
            if self._snapshot is not None
            else ""
        )
        prefs.set_agent_language(previous, current_agent_language())
        self._dialog.set_status(str(error) or tr("common.unknown_error"))

    # ── misc ──────────────────────────────────────────────────────────────
    def _on_gates_applied(self) -> None:
        self._workspace_changed()

    def _workspace_changed(self) -> None:
        self.workspace_changed.emit()


__all__ = ["WorkspaceSettingsController"]
