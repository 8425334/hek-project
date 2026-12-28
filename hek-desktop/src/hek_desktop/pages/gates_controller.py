"""Controllers for global (Settings) and project (Project Detail) gate management."""

from __future__ import annotations

import getpass
import threading
from typing import Any

from PySide6.QtCore import QObject, Signal

from ..async_task import AsyncTaskSignals, submit, submit_progress
from ..components.confirm_dialog import ConfirmDialog
from ..components.desktop_requests.dialog import RequestDialog
from ..components.gates.custom_gate_dialog import CustomGateDialog
from ..components.gates.manager_dialog import GatesManagerDialog
from ..components.gates.panel import GatesConfigPanel
from ..i18n import tr
from ..services.desktop_request_service import DesktopRequestService
from ..services.gates_service import GatesService


class _GatesLayerController(QObject):
    """Shared async controller for one gates configuration layer (global/workspace)."""

    def __init__(
        self,
        parent: QObject,
        panel: GatesConfigPanel,
        service: GatesService | None = None,
    ) -> None:
        super().__init__(parent)
        self._service = service or GatesService()
        self.panel: GatesConfigPanel = panel
        self._load_seq = 0
        self._plan_seq = 0
        self._apply_seq = 0
        self._approve_seq = 0
        self._draft: dict[str, Any] | None = None
        self._digest = ""
        self._plan_id = ""
        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_load_finished)
        self._load_signals.failed.connect(self._on_load_failed)
        self._plan_signals = AsyncTaskSignals(self)
        self._plan_signals.finished.connect(self._on_plan_finished)
        self._plan_signals.failed.connect(self._on_plan_failed)
        self._apply_signals = AsyncTaskSignals(self)
        self._apply_signals.finished.connect(self._on_apply_finished)
        self._apply_signals.failed.connect(self._on_apply_failed)
        self._approve_signals = AsyncTaskSignals(self)
        self._approve_signals.finished.connect(self._on_approve_finished)
        self._approve_signals.failed.connect(self._on_approve_failed)
        self.panel.preview_requested.connect(self.preview)
        self.panel.apply_requested.connect(self.apply)
        self.panel.approve_requested.connect(self.approve)
        self.panel.explain_requested.connect(self.explain)

    # ── hooks ─────────────────────────────────────────────────────────────
    def _fetch(self) -> tuple[dict[str, Any], dict[str, Any]]:
        raise NotImplementedError

    def _overview_from_data(self, data: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def _plan_remote(self, config: dict[str, Any]) -> dict[str, Any]:
        raise NotImplementedError

    def _apply_remote(self, plan_id: str) -> dict[str, Any]:
        raise NotImplementedError

    def _approve_remote(self, digest: str, approver_id: str) -> dict[str, Any]:
        raise NotImplementedError

    def _after_apply(self, payload: dict[str, Any]) -> None:
        if str(payload.get("status") or "") == "ok":
            self.load()

    def _ready_to_load(self) -> bool:
        return True

    # ── lifecycle ─────────────────────────────────────────────────────────
    def cancel(self) -> None:
        self._load_seq += 1
        self._plan_seq += 1
        self._apply_seq += 1
        self._approve_seq += 1
        self._draft = None
        self._digest = ""
        self._plan_id = ""

    def load(self) -> None:
        if not self._ready_to_load():
            return
        self.panel.set_loading(tr("gates.loading"))
        self._load_seq += 1
        seq = self._load_seq
        submit(seq, self._fetch, self._load_signals)

    def _on_load_finished(self, seq: int, payload: object) -> None:
        if seq != self._load_seq:
            return
        if not (isinstance(payload, tuple) and len(payload) == 2 and isinstance(payload[0], dict) and isinstance(payload[1], dict)):
            self._on_load_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        data, catalog = payload
        overview = self._overview_from_data(data)
        self.panel.set_overview(overview, catalog)

    def _on_load_failed(self, seq: int, error: object) -> None:
        if seq != self._load_seq:
            return
        self.panel.set_error(str(error) or tr("common.unknown_error"))

    def preview(self, config: dict[str, Any]) -> None:
        if not self._ready_to_load():
            return
        self._draft = dict(config)
        self.panel.set_busy(True)
        self._plan_seq += 1
        seq = self._plan_seq
        submit(seq, lambda config=dict(config): self._plan_remote(config), self._plan_signals)

    def _on_plan_finished(self, seq: int, payload: object) -> None:
        if seq != self._plan_seq:
            return
        if not isinstance(payload, dict):
            self._on_plan_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        self._plan_id = str(payload.get("plan_id") or "") if str(payload.get("status")) == "preview" else ""
        self._digest = str(payload.get("config_digest") or "")
        self.panel.set_preview(payload)

    def _on_plan_failed(self, seq: int, error: object) -> None:
        if seq != self._plan_seq:
            return
        self.panel.set_error(str(error) or tr("common.unknown_error"))

    def approve(self) -> None:
        if not self._digest or not self._ready_to_load():
            return
        self.panel.set_busy(True)
        self._approve_seq += 1
        seq = self._approve_seq
        approver = getpass.getuser() or "desktop-user"
        digest = self._digest
        submit(
            seq,
            lambda: self._approve_remote(digest, approver),
            self._approve_signals,
        )

    def _on_approve_finished(self, seq: int, payload: object) -> None:
        if seq != self._approve_seq:
            return
        if isinstance(payload, dict) and str(payload.get("status") or "") == "ok":
            if self._draft is not None:
                self.preview(self._draft)
            return
        self.panel.set_busy(False)
        message = "; ".join(str(e) for e in (payload.get("errors") if isinstance(payload, dict) else []) or [tr("common.unknown_error")])
        self.panel.set_error(message)

    def _on_approve_failed(self, seq: int, error: object) -> None:
        if seq != self._approve_seq:
            return
        self.panel.set_busy(False)
        self.panel.set_error(str(error) or tr("common.unknown_error"))

    def apply(self) -> None:
        if not self._plan_id or not self._ready_to_load():
            return
        self.panel.set_busy(True)
        self._apply_seq += 1
        seq = self._apply_seq
        plan_id = self._plan_id
        submit(seq, lambda: self._apply_remote(plan_id), self._apply_signals)

    def _on_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._apply_seq:
            return
        result = payload if isinstance(payload, dict) else {"status": "error", "errors": [tr("detail.invalid_data")]}
        self.panel.set_applied(result)
        self._after_apply(result)

    def _on_apply_failed(self, seq: int, error: object) -> None:
        if seq != self._apply_seq:
            return
        self.panel.set_applied({"status": "error", "errors": [str(error) or tr("common.unknown_error")]})

    def explain(self, gate_id: str) -> None:
        try:
            info = self._service.explain(gate_id)
        except Exception as exc:  # noqa: BLE001
            self.panel.set_error(str(exc))
            return
        text = f"{info.get('title') or gate_id}: {info.get('description') or ''}".strip()
        self.panel.status_label.setText(text)
        self.panel.status_label.setVisible(True)


class GatesGlobalController(_GatesLayerController):
    """Drives the Settings General Gates section (global default layer)."""

    def __init__(self, parent: QObject, section: Any, service: GatesService | None = None) -> None:
        self._section = section
        super().__init__(parent, section.panel, service)

    def _fetch(self) -> tuple[dict[str, Any], dict[str, Any]]:
        return self._service.global_get(), self._service.catalog()

    def _overview_from_data(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"global_config": data.get("config") or {}, "effective": None}

    def _plan_remote(self, config: dict[str, Any]) -> dict[str, Any]:
        return self._service.global_plan(config)

    def _apply_remote(self, plan_id: str) -> dict[str, Any]:
        return self._service.global_apply(plan_id)

    def _approve_remote(self, digest: str, approver_id: str) -> dict[str, Any]:
        return self._service.approve_global_gate_config(
            digest=digest,
            approver_id=approver_id,
            requester="desktop-user",
            channel="desktop-gui",
        )


class WorkspaceGatesController(_GatesLayerController):
    """Drives the workspace default gates layer inside workspace settings."""

    def __init__(
        self,
        parent: QObject,
        panel: GatesConfigPanel,
        service: GatesService | None = None,
        *,
        on_applied: Any = None,
    ) -> None:
        self._workspace_id = ""
        self._on_applied = on_applied
        super().__init__(parent, panel, service)

    @property
    def workspace_id(self) -> str:
        return self._workspace_id

    def set_workspace(self, workspace_id: str) -> None:
        self.cancel()
        self._workspace_id = str(workspace_id or "").strip()
        if self._workspace_id:
            self.load()

    def _ready_to_load(self) -> bool:
        return bool(self._workspace_id)

    def _fetch(self) -> tuple[dict[str, Any], dict[str, Any]]:
        return (
            self._service.workspace_get(self._workspace_id),
            self._service.catalog(),
        )

    def _overview_from_data(self, data: dict[str, Any]) -> dict[str, Any]:
        return {"workspace_config": data.get("config") or {}, "effective": None}

    def _plan_remote(self, config: dict[str, Any]) -> dict[str, Any]:
        return self._service.workspace_plan(self._workspace_id, config)

    def _apply_remote(self, plan_id: str) -> dict[str, Any]:
        return self._service.workspace_apply(self._workspace_id, plan_id)

    def _approve_remote(self, digest: str, approver_id: str) -> dict[str, Any]:
        return self._service.approve_workspace_gate_config(
            self._workspace_id,
            digest=digest,
            approver_id=approver_id,
            requester="desktop-user",
            channel="desktop-gui",
        )

    def _after_apply(self, payload: dict[str, Any]) -> None:
        if str(payload.get("status") or "") == "ok":
            if callable(self._on_applied):
                self._on_applied()
            self.load()


class GatesController(QObject):
    """Drives the Project Detail gates dialog (custom gates, overrides, runs)."""

    configure_approvers_requested = Signal(str)

    def __init__(
        self,
        parent_widget: Any,
        service: GatesService | None = None,
        *,
        request_service: DesktopRequestService | None = None,
        on_applied: Any = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._service = service or GatesService()
        self._request_service = request_service or DesktopRequestService()
        self._on_applied = on_applied
        self._dialog: GatesManagerDialog | None = None
        self._root = ""
        self._overview: dict[str, Any] = {}
        self._draft: dict[str, Any] | None = None
        self._digest = ""
        self._plan_id = ""
        self._approval_dialog: RequestDialog | None = None
        self._approval_config_pending = False
        self._run_event: threading.Event | None = None
        self._load_seq = 0
        self._quiet_load = False
        self._plan_seq = 0
        self._apply_seq = 0
        self._approve_seq = 0
        self._run_seq = 0
        self._report_seq = 0
        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_load_finished)
        self._load_signals.failed.connect(self._on_load_failed)
        self._plan_signals = AsyncTaskSignals(self)
        self._plan_signals.finished.connect(self._on_plan_finished)
        self._plan_signals.failed.connect(self._on_plan_failed)
        self._apply_signals = AsyncTaskSignals(self)
        self._apply_signals.finished.connect(self._on_apply_finished)
        self._apply_signals.failed.connect(self._on_apply_failed)
        self._approve_signals = AsyncTaskSignals(self)
        self._approve_signals.finished.connect(self._on_approve_finished)
        self._approve_signals.failed.connect(self._on_approve_failed)
        self._run_signals = AsyncTaskSignals(self)
        self._run_signals.progress.connect(self._on_run_progress)
        self._run_signals.finished.connect(self._on_run_finished)
        self._run_signals.failed.connect(self._on_run_failed)
        self._report_signals = AsyncTaskSignals(self)
        self._report_signals.finished.connect(self._on_report_finished)
        self._report_signals.failed.connect(self._on_report_failed)
        self._report_view_signals = AsyncTaskSignals(self)
        self._report_view_signals.finished.connect(self._on_report_view_finished)
        self._report_view_signals.failed.connect(self._on_report_view_failed)

    @property
    def dialog(self) -> GatesManagerDialog | None:
        return self._dialog

    def open(self, root: str, project_name: str = "") -> None:
        self.close()
        self._root = str(root)
        dialog = GatesManagerDialog(self._parent, project_name=project_name)
        self._dialog = dialog
        panel = dialog.config_panel
        panel.preview_requested.connect(self.preview)
        panel.apply_requested.connect(self.apply)
        panel.approve_requested.connect(self.approve)
        panel.explain_requested.connect(self.explain)
        panel.custom_add_requested.connect(self._custom_add)
        panel.custom_edit_requested.connect(self._custom_edit)
        panel.custom_delete_requested.connect(self._custom_delete)
        run_panel = dialog.run_panel
        run_panel.run_requested.connect(self.run_gates)
        run_panel.cancel_requested.connect(self.cancel_run)
        run_panel.report_view_requested.connect(self.view_report)
        run_panel.refresh_reports_requested.connect(self.load_reports)
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_finished(d))
        dialog.open()
        self.load()

    def close(self) -> None:
        if self._run_event is not None:
            self._run_event.set()
        dialog = self._dialog
        self._dialog = None
        self._root = ""
        self._approval_config_pending = False
        self._close_approval()
        if dialog is not None:
            try:
                dialog.blockSignals(True)
                dialog.reject()
                dialog.blockSignals(False)
                dialog.deleteLater()
            except RuntimeError:
                pass

    def _on_dialog_finished(self, dialog: GatesManagerDialog) -> None:
        if self._dialog is dialog:
            self._dialog = None
            self._root = ""
            self._approval_config_pending = False
            if self._run_event is not None:
                self._run_event.set()
            self._close_approval()
        dialog.deleteLater()

    def on_events(self, events: list[dict[str, Any]]) -> None:
        if self._dialog is None or not self._root:
            return
        if any(isinstance(e, dict) and e.get("type") in ("gates.updated", "project.updated") for e in events):
            self.load()

    def load(self, quiet: bool = False) -> None:
        if self._dialog is None or not self._root:
            return
        panel = self._dialog.config_panel
        self._quiet_load = bool(quiet)
        if not quiet:
            panel.set_loading(tr("gates.loading"))
        self._load_seq += 1
        seq = self._load_seq
        root = self._root
        submit(seq, lambda: (self._service.overview(root), self._service.catalog(), self._service.reports(root)), self._load_signals)

    def _on_load_finished(self, seq: int, payload: object) -> None:
        if seq != self._load_seq or self._dialog is None:
            return
        if not (isinstance(payload, tuple) and len(payload) == 3 and isinstance(payload[0], dict) and isinstance(payload[1], dict) and isinstance(payload[2], list)):
            self._on_load_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        overview, catalog, reports = payload
        self._overview = overview
        self._dialog.config_panel.set_overview(
            overview, catalog, preserve_status=self._quiet_load
        )
        self._quiet_load = False
        self._dialog.run_panel.set_reports(reports)

    def _on_load_failed(self, seq: int, error: object) -> None:
        if seq != self._load_seq or self._dialog is None:
            return
        self._dialog.config_panel.set_error(str(error) or tr("common.unknown_error"))

    def load_reports(self) -> None:
        if self._dialog is None or not self._root:
            return
        self._report_seq += 1
        seq = self._report_seq
        root = self._root
        submit(seq, lambda: self._service.reports(root), self._report_signals)

    def _on_report_finished(self, seq: int, payload: object) -> None:
        if seq != self._report_seq or self._dialog is None or not isinstance(payload, list):
            return
        self._dialog.run_panel.set_reports(payload)

    def _on_report_failed(self, seq: int, error: object) -> None:
        if seq != self._report_seq or self._dialog is None:
            return
        self._dialog.run_panel.set_error(str(error) or tr("common.unknown_error"))

    # ── project config ────────────────────────────────────────────────────
    def preview(self, config: dict[str, Any]) -> None:
        if self._dialog is None or not self._root:
            return
        self._draft = dict(config)
        panel = self._dialog.config_panel
        panel.set_busy(True)
        self._plan_seq += 1
        seq = self._plan_seq
        root = self._root
        submit(seq, lambda: self._service.plan(root, config), self._plan_signals)

    def _on_plan_finished(self, seq: int, payload: object) -> None:
        if seq != self._plan_seq or self._dialog is None:
            return
        if not isinstance(payload, dict):
            self._on_plan_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        self._plan_id = str(payload.get("plan_id") or "") if str(payload.get("status")) == "preview" else ""
        self._digest = str(payload.get("config_digest") or "")
        self._dialog.config_panel.set_preview(payload)

    def _on_plan_failed(self, seq: int, error: object) -> None:
        if seq != self._plan_seq or self._dialog is None:
            return
        self._dialog.config_panel.set_error(str(error) or tr("common.unknown_error"))

    def apply(self) -> None:
        if self._dialog is None or not self._root or not self._plan_id:
            return
        panel = self._dialog.config_panel
        panel.set_busy(True)
        self._apply_seq += 1
        seq = self._apply_seq
        root, plan_id = self._root, self._plan_id
        submit(seq, lambda: self._service.apply(root, plan_id), self._apply_signals)

    def _on_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._apply_seq or self._dialog is None:
            return
        result = payload if isinstance(payload, dict) else {"status": "error", "errors": [tr("detail.invalid_data")]}
        self._dialog.config_panel.set_applied(result)
        if str(result.get("status") or "") == "ok":
            self.load(quiet=True)
            if self._on_applied is not None:
                self._on_applied()

    def _on_apply_failed(self, seq: int, error: object) -> None:
        if seq != self._apply_seq or self._dialog is None:
            return
        self._dialog.config_panel.set_applied({"status": "error", "errors": [str(error) or tr("common.unknown_error")]})

    def approve(self) -> None:
        if self._dialog is None or not self._root or not self._digest:
            return
        self._close_approval()
        request = {
            "request_id": "local-gate-approval",
            "operation": "approval.apply",
            "params": {
                "scope": "gate_config",
                "subject_id": "gates.yaml",
                "change_id": "gates.yaml",
                "requester": "desktop-user",
                "digest": self._digest,
            },
        }
        dialog = RequestDialog(self._parent)
        dialog.set_request(request)
        try:
            preview = self._request_service.preview_approval(self._root, request)
        except Exception as exc:  # noqa: BLE001
            preview = {"status": "blocked", "errors": [str(exc)]}
        if isinstance(preview, dict) and preview.get("status") == "ok" and isinstance(preview.get("preview"), dict):
            dialog.set_preview(preview["preview"])
        else:
            errors = preview.get("errors") if isinstance(preview, dict) else None
            error_code = str(preview.get("error_code") or "") if isinstance(preview, dict) else ""
            dialog.set_preview_error(
                "; ".join(str(e) for e in errors or [tr("common.unknown_error")]),
                error_code=error_code,
            )
        dialog.confirm_requested.connect(lambda d=dialog: self._confirm_approval(d))
        dialog.configure_approvers_requested.connect(
            lambda d=dialog: self._configure_approvers(d)
        )
        dialog.finished.connect(lambda _r, d=dialog: self._on_approval_closed(d))
        self._approval_dialog = dialog
        dialog.open()

    def _configure_approvers(self, dialog: RequestDialog) -> None:
        if self._approval_dialog is not dialog:
            return
        root = self._root
        if not root:
            return
        self._approval_dialog = None
        self._approval_config_pending = True
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass
        self.configure_approvers_requested.emit(root)

    def resume_approval(self) -> None:
        if not self._approval_config_pending:
            return
        self._approval_config_pending = False
        if self._dialog is not None and self._root:
            self.approve()

    def _confirm_approval(self, dialog: RequestDialog) -> None:
        if self._dialog is None or not self._root or not self._digest:
            return
        approver = dialog.selected_approver_id()
        if not approver:
            dialog.set_error(tr("desktop_request.no_approvers"))
            return
        dialog.set_busy(True)
        self._approve_seq += 1
        seq = self._approve_seq
        root, digest = self._root, self._digest
        submit(seq, lambda: self._service.approve_project_gate_config(root, digest=digest, approver_id=approver, requester="desktop-user"), self._approve_signals)

    def _on_approve_finished(self, seq: int, payload: object) -> None:
        if seq != self._approve_seq:
            return
        dialog = self._approval_dialog
        if isinstance(payload, dict) and str(payload.get("status") or "") == "ok":
            if dialog is not None:
                dialog.accept()
            if self._draft is not None:
                self.preview(self._draft)
            return
        message = "; ".join(str(e) for e in (payload.get("errors") if isinstance(payload, dict) else []) or [tr("common.unknown_error")])
        if dialog is not None:
            dialog.set_busy(False)
            dialog.set_error(message)

    def _on_approve_failed(self, seq: int, error: object) -> None:
        if seq != self._approve_seq:
            return
        dialog = self._approval_dialog
        if dialog is not None:
            dialog.set_busy(False)
            dialog.set_error(str(error) or tr("common.unknown_error"))

    def _on_approval_closed(self, dialog: RequestDialog) -> None:
        if self._approval_dialog is dialog:
            self._approval_dialog = None
        dialog.deleteLater()

    def _close_approval(self) -> None:
        dialog = self._approval_dialog
        if dialog is None:
            return
        self._approval_dialog = None
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass

    def explain(self, gate_id: str) -> None:
        if self._dialog is None:
            return
        try:
            info = self._service.explain(gate_id)
        except Exception as exc:  # noqa: BLE001
            self._dialog.config_panel.set_error(str(exc))
            return
        self._dialog.config_panel.status_label.setText(f"{info.get('title') or gate_id}: {info.get('description') or ''}".strip())
        self._dialog.config_panel.status_label.setVisible(True)

    # ── custom gates CRUD ─────────────────────────────────────────────────
    def _custom_add(self) -> None:
        if self._dialog is None:
            return
        panel = self._dialog.config_panel
        existing = [str(g.get("id")) for g in panel.custom_gates()]
        dialog = CustomGateDialog(self._dialog, existing_ids=existing)
        if dialog.exec() == CustomGateDialog.DialogCode.Accepted and dialog.value():
            panel.set_custom_gates(panel.custom_gates() + [dialog.value()])

    def _custom_edit(self, gate_id: str) -> None:
        if self._dialog is None:
            return
        panel = self._dialog.config_panel
        gates = panel.custom_gates()
        current = next((g for g in gates if str(g.get("id")) == gate_id), None)
        if current is None:
            return
        existing = [str(g.get("id")) for g in gates]
        dialog = CustomGateDialog(self._dialog, current, existing_ids=existing, editing=True)
        if dialog.exec() == CustomGateDialog.DialogCode.Accepted and dialog.value():
            replacement = dialog.value()
            updated = [replacement if str(g.get("id")) == gate_id else g for g in gates]
            panel.set_custom_gates(updated)

    def _custom_delete(self, gate_id: str) -> None:
        if self._dialog is None:
            return
        panel = self._dialog.config_panel
        confirm = ConfirmDialog(
            self._dialog,
            title_key="gates.custom.delete_title",
            message_key="gates.custom.delete_message",
            message_kwargs={"id": gate_id},
            confirm_key="gates.custom.delete_confirm",
            danger=True,
        )

        def _do_delete() -> None:
            confirm.accept()
            panel.set_custom_gates([g for g in panel.custom_gates() if str(g.get("id")) != gate_id])

        confirm.confirmed.connect(_do_delete)
        confirm.finished.connect(lambda _r, d=confirm: d.deleteLater())
        confirm.open()

    # ── run / reports ─────────────────────────────────────────────────────
    def run_gates(self, stage: str, tier: str, change_id: str) -> None:
        if self._dialog is None or not self._root:
            return
        if self._run_event is not None:
            return
        run_panel = self._dialog.run_panel
        event = threading.Event()
        self._run_event = event
        run_panel.set_running(True)
        self._run_seq += 1
        seq = self._run_seq
        root = self._root

        def work(report: Any) -> dict[str, Any]:
            try:
                return self._service.run(
                    root,
                    stage=stage,
                    tier=tier,
                    change_id=change_id or None,
                    on_progress=report,
                    cancel_check=event.is_set,
                )
            except Exception as exc:  # noqa: BLE001
                partial = getattr(exc, "partial", None)
                if partial is not None:
                    return {"status": "cancelled", "exit_code": 130, "error_code": "operation.cancelled", "errors": ["gate run cancelled"], **_as_dict(partial)}
                raise

        submit_progress(seq, work, self._run_signals)

    def cancel_run(self) -> None:
        if self._run_event is not None:
            self._run_event.set()
            if self._dialog is not None:
                self._dialog.run_panel.progress_label.setText(tr("gates.run.cancelling"))

    def _on_run_progress(self, seq: int, payload: object) -> None:
        if seq != self._run_seq or self._dialog is None:
            return
        self._dialog.run_panel.set_progress(payload)

    def _on_run_finished(self, seq: int, payload: object) -> None:
        if seq != self._run_seq or self._dialog is None:
            return
        self._run_event = None
        if isinstance(payload, dict):
            self._dialog.run_panel.set_result(payload)
            if str(payload.get("status") or "") != "cancelled":
                self.load_reports()
        else:
            self._dialog.run_panel.set_error(tr("detail.invalid_data"))

    def _on_run_failed(self, seq: int, error: object) -> None:
        if seq != self._run_seq or self._dialog is None:
            return
        self._run_event = None
        self._dialog.run_panel.set_error(str(error) or tr("common.unknown_error"))

    def view_report(self, report_path: str) -> None:
        if self._dialog is None or not self._root:
            return
        self._report_seq += 1
        seq = self._report_seq
        root = self._root
        submit(seq, lambda: self._service.read_report(root, report_path), self._report_view_signals)

    def _on_report_view_finished(self, seq: int, payload: object) -> None:
        if seq != self._report_seq or self._dialog is None:
            return
        if isinstance(payload, dict):
            self._dialog.run_panel.show_report(payload)
        else:
            self._dialog.run_panel.set_error(tr("detail.invalid_data"))

    def _on_report_view_failed(self, seq: int, error: object) -> None:
        if seq != self._report_seq or self._dialog is None:
            return
        self._dialog.run_panel.set_error(str(error) or tr("common.unknown_error"))


def _as_dict(value: Any) -> dict[str, Any]:
    return dict(value) if isinstance(value, dict) else {}
