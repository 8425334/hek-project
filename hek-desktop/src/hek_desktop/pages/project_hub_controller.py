"""Controller for the project operations hub dialog.

Selecting a project on the home page opens :class:`ProjectHubDialog`.  Every
project and workspace action is executed through its own dialog; this
controller owns the async loading and dialog orchestration.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.details_dialog import DetailsDialog
from ..components.maintenance import MaintenanceDialog
from ..components.onboarding.wizard import OnboardingWizard
from ..components.project_hub_dialog import ProjectHubDialog
from ..components.uninstall.dialog import UninstallDialog
from ..components.upgrade.dialog import UpgradeDialog
from ..components.workspace_chat_dialog import WorkspaceChatDialog
from ..i18n import tr
from ..services.board_service import BoardService
from ..services.conversation_store import ConversationStore
from ..services.desktop_request_service import DesktopRequestService
from ..services.gates_service import GatesService
from ..services.git_service import GitService
from ..services.maintenance_service import MaintenanceService
from ..services.membership_service import MembershipService
from ..services.migration_service import MigrationService
from ..services.onboarding_service import OnboardingService
from ..services.project_service import Project
from ..services.scope_service import WorkspaceScope, WorkspaceScopeService
from ..services.uninstall_service import UninstallService
from ..services.upgrade_service import UpgradeService
from ..services.workspace_binding_service import WorkspaceBindingService
from ..services.workspace_service import WorkspaceNotFound, WorkspaceService
from ..services.workspace_settings_service import WorkspaceSettingsService
from ..ui.project_events import ProjectEventHub
from .board_controller import WorkspaceBoardController
from .gates_controller import GatesController
from .git_commit_controller import GitCommitController
from .migration_controller import MigrationController
from .request_flow import PendingRequestFlow
from .workspace_chat_controller import WorkspaceChatController
from .workspace_settings_controller import WorkspaceSettingsController


class ProjectHubController(QObject):
    """Loads a workspace scope and routes hub actions to dedicated dialogs."""

    status_message = Signal(str, int)
    settings_requested = Signal()
    workspace_changed = Signal()

    def __init__(
        self,
        parent_widget: QWidget,
        *,
        workspace_service: WorkspaceService,
        workspace_binding_service: WorkspaceBindingService | None = None,
        scope_service: WorkspaceScopeService | None = None,
        onboarding_service: OnboardingService | None = None,
        uninstall_service: UninstallService | None = None,
        upgrade_service: UpgradeService | None = None,
        maintenance_service: MaintenanceService | None = None,
        git_service: GitService | None = None,
        migration_service: MigrationService | None = None,
        gates_service: GatesService | None = None,
        desktop_request_service: DesktopRequestService | None = None,
        board_service: BoardService | None = None,
        membership_service: MembershipService | None = None,
        terminal_session_factory: object | None = None,
        conversation_store: ConversationStore | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        self._workspace_service = workspace_service
        self._binding_service = workspace_binding_service or WorkspaceBindingService()
        self._scope_service = scope_service or WorkspaceScopeService(
            workspace_service, self._binding_service
        )
        self._onboarding_service = onboarding_service or OnboardingService()
        self._uninstall_service = uninstall_service or UninstallService()
        self._upgrade_service = upgrade_service or UpgradeService()
        self._maintenance_service = maintenance_service or MaintenanceService()
        self._git_service = git_service or GitService()
        self._migration_service = migration_service or MigrationService()
        self._gates_service = gates_service or GatesService()
        self._desktop_request_service = desktop_request_service or DesktopRequestService()
        self._board_service = board_service or BoardService()
        self._membership_service = membership_service or MembershipService()
        self._terminal_session_factory = terminal_session_factory
        self._conversation_store = conversation_store

        self._dialog: WorkspaceChatDialog | None = None
        self._config_dialog: ProjectHubDialog | None = None
        self._chat: WorkspaceChatController | None = None
        self._scope: WorkspaceScope | None = None
        self._workspace_id = ""
        self._selected_path = ""
        self._migration_flags: dict[str, bool] = {}
        self._request_seq = 0
        self._maintenance_seq = 0
        self._restore_seq = 0
        self._pending_restored = ""
        self._wizard: OnboardingWizard | None = None
        self._member_wizard: OnboardingWizard | None = None
        self._upgrade_dialog: UpgradeDialog | None = None
        self._uninstall_dialog: UninstallDialog | None = None
        self._details_dialog: DetailsDialog | None = None
        self._maintenance_dialog: MaintenanceDialog | None = None

        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_load_finished)
        self._load_signals.failed.connect(self._on_load_failed)
        self._maintenance_signals = AsyncTaskSignals(self)
        self._maintenance_signals.finished.connect(self._on_maintenance_finished)
        self._maintenance_signals.failed.connect(self._on_maintenance_failed)
        self._restore_signals = AsyncTaskSignals(self)
        self._restore_signals.finished.connect(self._on_restore_finished)
        self._restore_signals.failed.connect(self._on_restore_failed)

        # Sub-controllers are created per dialog in ``open``.
        self._events: ProjectEventHub | None = None
        self._gates_controller: GatesController | None = None
        self._git_controller: GitCommitController | None = None
        self._migration_controller: MigrationController | None = None
        self._board_controller: WorkspaceBoardController | None = None
        self._workspace_settings_controller: WorkspaceSettingsController | None = None
        self._request_flow: PendingRequestFlow | None = None

    # ── accessors ─────────────────────────────────────────────────────────
    @property
    def dialog(self) -> WorkspaceChatDialog | None:
        return self._dialog

    @property
    def config_dialog(self) -> ProjectHubDialog | None:
        return self._config_dialog

    @property
    def chat_controller(self) -> WorkspaceChatController | None:
        return self._chat

    @property
    def scope(self) -> WorkspaceScope | None:
        return self._scope

    @property
    def workspace_id(self) -> str:
        return self._workspace_id

    @property
    def wizard(self) -> OnboardingWizard | None:
        return self._wizard

    @property
    def gates_controller(self) -> GatesController | None:
        return self._gates_controller

    @property
    def git_controller(self) -> GitCommitController | None:
        return self._git_controller

    @property
    def migration_controller(self) -> MigrationController | None:
        return self._migration_controller

    @property
    def board_controller(self) -> WorkspaceBoardController | None:
        return self._board_controller

    @property
    def workspace_settings_controller(self) -> WorkspaceSettingsController | None:
        return self._workspace_settings_controller

    @property
    def details_dialog(self) -> DetailsDialog | None:
        return self._details_dialog

    @property
    def maintenance_dialog(self) -> MaintenanceDialog | None:
        return self._maintenance_dialog

    # ── dialog lifecycle ──────────────────────────────────────────────────
    def open(self, workspace_id: str) -> None:
        key = str(workspace_id or "").strip()
        if not key:
            return
        if self._dialog is not None and self._workspace_id == key:
            self._dialog.raise_()
            self._dialog.activateWindow()
            return
        self.close()
        self._workspace_id = key
        self._selected_path = ""
        dialog = WorkspaceChatDialog(self._parent)
        self._dialog = dialog
        dialog.refresh_requested.connect(self.reload)
        dialog.project_changed.connect(self._on_project_changed)
        dialog.config_requested.connect(self._open_config_dialog)
        dialog.settings_requested.connect(self.settings_requested.emit)
        self._events = ProjectEventHub(dialog, self._event_roots)
        self._events.subscribe(self._on_project_events)
        self._gates_controller = GatesController(
            dialog, self._gates_service, on_applied=self.reload
        )
        self._git_controller = GitCommitController(dialog, self._git_service)
        self._migration_controller = MigrationController(dialog, self._migration_service)
        self._migration_controller.migrated.connect(self.reload)
        self._board_controller = WorkspaceBoardController(dialog, self._board_service)
        self._workspace_settings_controller = WorkspaceSettingsController(
            dialog,
            settings_service=WorkspaceSettingsService(
                self._workspace_service, self._binding_service
            ),
            membership_service=self._membership_service,
            gates_service=self._gates_service,
            onboarding_callback=self._start_member_onboarding,
        )
        self._workspace_settings_controller.workspace_changed.connect(
            self._on_workspace_settings_changed
        )
        self._workspace_settings_controller.status_message.connect(
            lambda message: self.status_message.emit(message, 6000)
        )
        self._request_flow = PendingRequestFlow(
            dialog,
            self._desktop_request_service,
            self._request_roots,
            self._on_desktop_request_completed,
            events=self._events,
        )
        self._request_flow.onboarding_requested.connect(self._start_onboarding_from_request)
        self._chat = WorkspaceChatController(
            dialog,
            dialog,
            conversation_store=self._conversation_store,
            desktop_request_service=self._desktop_request_service,
            terminal_session_factory=self._terminal_session_factory,
        )
        dialog.finished.connect(lambda _result, d=dialog: self._on_dialog_finished(d))
        dialog.open()
        self._load_scope()

    def close(self) -> None:
        dialog = self._dialog
        if dialog is None:
            return
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
        except RuntimeError:
            pass
        self._on_dialog_finished(dialog)

    def _on_dialog_finished(self, dialog: WorkspaceChatDialog) -> None:
        if self._dialog is not dialog:
            return
        self._dialog = None
        self._request_seq += 1
        self._maintenance_seq += 1
        self._restore_seq += 1
        config = self._config_dialog
        self._config_dialog = None
        if config is not None:
            try:
                config.blockSignals(True)
                config.reject()
                config.blockSignals(False)
                config.deleteLater()
            except RuntimeError:
                pass
        if self._chat is not None:
            self._chat.close()
            self._chat.setParent(None)
            self._chat.deleteLater()
            self._chat = None
        self._close_child_dialogs()
        for controller in (
            self._gates_controller,
            self._git_controller,
            self._migration_controller,
            self._board_controller,
            self._workspace_settings_controller,
        ):
            if controller is not None:
                try:
                    controller.close()
                except Exception:  # noqa: BLE001 - cleanup is best-effort
                    pass
                controller.setParent(None)
                controller.deleteLater()
        self._gates_controller = None
        self._git_controller = None
        self._migration_controller = None
        self._board_controller = None
        self._workspace_settings_controller = None
        if self._request_flow is not None:
            self._request_flow.stop()
            self._request_flow.setParent(None)
            self._request_flow.deleteLater()
            self._request_flow = None
        if self._events is not None:
            self._events.stop()
            self._events.deleteLater()
            self._events = None
        self._scope = None
        self._workspace_id = ""
        self._selected_path = ""
        self._migration_flags = {}
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _open_config_dialog(self) -> None:
        dialog = self._workspace_dialog_parent()
        if dialog is None:
            return
        if self._config_dialog is not None:
            self._config_dialog.raise_()
            self._config_dialog.activateWindow()
            return
        config = ProjectHubDialog(dialog)
        self._config_dialog = config
        config.refresh_requested.connect(self.reload)
        config.action_requested.connect(self._on_action)
        config.project_changed.connect(self._on_config_project_changed)
        config.finished.connect(lambda _result, d=config: self._on_config_dialog_finished(d))
        if self._scope is not None:
            self._apply_scope_to_dialog(config)
            self._update_selected_status()
        else:
            config.set_loading(tr("hub.loading"))
        config.open()

    def _on_config_dialog_finished(self, dialog: ProjectHubDialog) -> None:
        if self._config_dialog is dialog:
            self._config_dialog = None
        try:
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _workspace_dialog_parent(self):
        return self._dialog if self._dialog is not None else self._parent

    def _on_config_project_changed(self, path: str) -> None:
        self._selected_path = str(path or "")
        if self._dialog is not None:
            self._dialog.select_project_path(self._selected_path)
        self._update_selected_status()

    def _close_child_dialogs(self) -> None:
        for attr in (
            "_wizard",
            "_member_wizard",
            "_upgrade_dialog",
            "_uninstall_dialog",
            "_details_dialog",
            "_maintenance_dialog",
        ):
            child = getattr(self, attr, None)
            setattr(self, attr, None)
            if child is None:
                continue
            try:
                child.blockSignals(True)
                child.reject()
                child.blockSignals(False)
                child.deleteLater()
            except RuntimeError:
                pass

    # ── loading ───────────────────────────────────────────────────────────
    def reload(self) -> None:
        self._load_scope()

    def _load_scope(self) -> None:
        dialog = self._dialog
        if dialog is None or not self._workspace_id:
            return
        self._request_seq += 1
        seq = self._request_seq
        dialog.set_loading(tr("hub.loading"))
        if self._config_dialog is not None:
            self._config_dialog.set_loading(tr("hub.loading"))
        workspace_id = self._workspace_id

        def work() -> dict[str, Any]:
            scope = self._scope_service.load(workspace_id)
            migrations: dict[str, bool] = {}
            for project in scope.projects:
                try:
                    migrations[project.path] = bool(
                        self._migration_service.needs_migration(project.path)
                    )
                except Exception:  # noqa: BLE001 - best-effort metadata
                    migrations[project.path] = False
            return {"scope": scope, "migrations": migrations}

        submit(seq, work, self._load_signals)

    def _on_load_finished(self, seq: int, payload: object) -> None:
        dialog = self._dialog
        if dialog is None or seq != self._request_seq:
            return
        if not isinstance(payload, dict) or not isinstance(payload.get("scope"), WorkspaceScope):
            dialog.set_error(tr("detail.invalid_data"))
            return
        scope: WorkspaceScope = payload["scope"]
        self._scope = scope
        self._migration_flags = dict(payload.get("migrations") or {})
        previous_path = self._selected_path or dialog.current_project_path()
        if previous_path and scope.project_for_path(previous_path) is not None:
            self._selected_path = previous_path
        elif scope.primary is not None:
            self._selected_path = scope.primary.path
        elif scope.projects:
            self._selected_path = scope.projects[0].path
        else:
            self._selected_path = ""
        self._apply_scope_to_dialog(dialog)
        if self._config_dialog is not None:
            self._apply_scope_to_dialog(self._config_dialog)
        self._update_selected_status()
        if self._chat is not None:
            self._chat.bind(scope, self._selected_path)
        if self._events is not None:
            self._events.start()
        if self._request_flow is not None:
            self._request_flow.start()

    def _apply_scope_to_dialog(self, dialog: Any) -> None:
        scope = self._scope
        if scope is None:
            return
        projects = [
            {"name": project.name, "path": project.path, "hek_version": project.hek_version}
            for project in scope.projects
        ]
        dialog.set_scope(
            workspace_name=scope.workspace.name,
            workspace_path=scope.workspace.path,
            projects=projects,
            selected_path=self._selected_path,
        )

    def _on_load_failed(self, seq: int, error: object) -> None:
        dialog = self._dialog
        if dialog is None or seq != self._request_seq:
            return
        if isinstance(error, WorkspaceNotFound):
            message = tr("error.not_found_id", id=self._workspace_id)
        else:
            message = tr("hub.error", error=str(error) or tr("common.unknown_error"))
        dialog.set_error(message)
        if self._config_dialog is not None:
            self._config_dialog.set_error(message)

    def _on_project_changed(self, path: str) -> None:
        self._selected_path = str(path or "")
        if self._config_dialog is not None:
            self._config_dialog.project_combo.blockSignals(True)
            index = self._config_dialog.project_combo.findData(self._selected_path)
            if index >= 0:
                self._config_dialog.project_combo.setCurrentIndex(index)
            self._config_dialog.project_combo.blockSignals(False)
            self._config_dialog._selected_path = self._selected_path
        if self._chat is not None:
            self._chat.set_selected_project(self._selected_path)
        self._update_selected_status()

    def _selected_project(self) -> Project | None:
        scope = self._scope
        if scope is None:
            return None
        path = self._selected_path
        if not path and self._dialog is not None:
            path = self._dialog.current_project_path()
        return scope.project_for_path(path)

    def _update_selected_status(self) -> None:
        dialog = self._dialog
        scope = self._scope
        if dialog is None or scope is None:
            return
        project = self._selected_project()
        migration_required = bool(
            project is not None and self._migration_flags.get(project.path, False)
        )
        upgrade_available = bool(
            project is not None
            and project.hek_version
            and self._upgrade_service.upgrade_available(project)
        )
        for target in (dialog, self._config_dialog):
            if target is None:
                continue
            target.set_project_status(
                hek_version=project.hek_version if project is not None else None,
                upgrade_available=upgrade_available,
                migration_required=migration_required,
                has_project=project is not None,
            )

    # ── action routing ────────────────────────────────────────────────────
    def _on_action(self, action: str) -> None:
        if action == "details":
            self._open_details()
        elif action == "init":
            self._open_onboarding()
        elif action == "upgrade":
            self._open_upgrade("upgrade")
        elif action == "reinstall":
            self._open_upgrade("reinstall")
        elif action == "uninstall":
            self._open_uninstall()
        elif action == "gates":
            self._open_gates()
        elif action == "git":
            self._open_git()
        elif action == "maintenance":
            self._open_maintenance()
        elif action == "migrate":
            self._open_migration()
        elif action == "board":
            self._open_board()
        elif action == "workspace_settings":
            self._open_workspace_settings()
        elif action == "global_settings":
            self.settings_requested.emit()

    # ── details ───────────────────────────────────────────────────────────
    def _details_values(self) -> dict[str, str]:
        scope = self._scope
        project = self._selected_project()
        workspace = scope.workspace if scope is not None else None
        values: dict[str, str] = {}
        if workspace is not None:
            values["detail.field_name"] = workspace.name
            values["detail.field_owner"] = workspace.owner or "-"
            values["detail.field_path"] = workspace.path or "-"
            values["project.field_workspace"] = workspace.name
        if project is not None:
            values["project.field_path"] = project.path
            values["project.field_hek"] = (
                project.hek_version or tr("hub.status_not_initialized")
            )
        else:
            values["project.field_path"] = "-"
            values["project.field_hek"] = "-"
        return values

    def _action_parent(self):
        return self._config_dialog or self._dialog

    def _open_details(self) -> None:
        dialog = self._action_parent()
        if dialog is None or self._scope is None:
            return
        if self._details_dialog is not None:
            self._details_dialog.raise_()
            self._details_dialog.activateWindow()
            return
        details = DetailsDialog(
            dialog,
            title_key="project.info_button",
            field_keys=[
                "detail.field_name",
                "detail.field_path",
                "detail.field_owner",
                "project.field_workspace",
                "project.field_path",
                "project.field_hek",
            ],
            object_name="projectHubDetailsDialog",
        )
        details.set_values(self._details_values())
        details.finished.connect(lambda _result, d=details: self._on_details_closed(d))
        self._details_dialog = details
        details.open()

    def _on_details_closed(self, dialog: DetailsDialog) -> None:
        if self._details_dialog is dialog:
            self._details_dialog = None
        dialog.deleteLater()

    # ── onboarding / upgrade / uninstall ──────────────────────────────────
    def _open_onboarding(self) -> None:
        dialog = self._action_parent()
        scope = self._scope
        project = self._selected_project()
        if dialog is None or scope is None or project is None:
            return
        if self._wizard is not None:
            self._wizard.raise_()
            self._wizard.activateWindow()
            return
        projects = list(scope.projects) or [project]
        wizard = OnboardingWizard(
            dialog,
            scope.workspace,
            project,
            self._onboarding_service,
            terminal_session_factory=self._terminal_session_factory,
            projects=projects,
            desktop_request_service=self._desktop_request_service,
        )
        wizard.finished.connect(lambda _result, w=wizard: self._on_wizard_finished(w))
        self._wizard = wizard
        wizard.open()

    def _on_wizard_finished(self, wizard: OnboardingWizard) -> None:
        if self._wizard is wizard:
            self._wizard = None
        applied = wizard.applied
        wizard.deleteLater()
        if applied:
            self.status_message.emit(tr("onboarding.workspace_completed"), 6000)
            self.reload()

    def _open_upgrade(self, mode: str) -> None:
        dialog = self._action_parent()
        scope = self._scope
        project = self._selected_project()
        if dialog is None or scope is None or project is None or not project.hek_version:
            return
        if self._upgrade_dialog is not None:
            self._upgrade_dialog.raise_()
            self._upgrade_dialog.activateWindow()
            return
        upgrade = UpgradeDialog(
            dialog,
            project,
            self._upgrade_service,
            mode=mode,
            terminal_session_factory=self._terminal_session_factory,
            workspace_language=scope.workspace.agent_language,
            desktop_request_service=self._desktop_request_service,
            workspace_id=scope.workspace_id,
        )
        upgrade.finished.connect(lambda _result, d=upgrade: self._on_upgrade_finished(d))
        self._upgrade_dialog = upgrade
        upgrade.open()

    def _on_upgrade_finished(self, dialog: UpgradeDialog) -> None:
        if self._upgrade_dialog is dialog:
            self._upgrade_dialog = None
        applied = dialog.applied
        dialog.deleteLater()
        if applied:
            self.reload()

    def _open_uninstall(self) -> None:
        dialog = self._action_parent()
        project = self._selected_project()
        if dialog is None or project is None or not project.hek_version:
            return
        if self._uninstall_dialog is not None:
            self._uninstall_dialog.raise_()
            self._uninstall_dialog.activateWindow()
            return
        uninstall = UninstallDialog(dialog, project, self._uninstall_service)
        uninstall.finished.connect(
            lambda _result, d=uninstall: self._on_uninstall_finished(d)
        )
        self._uninstall_dialog = uninstall
        uninstall.open()

    def _on_uninstall_finished(self, dialog: UninstallDialog) -> None:
        if self._uninstall_dialog is dialog:
            self._uninstall_dialog = None
        applied = dialog.applied
        dialog.deleteLater()
        if applied:
            self.reload()

    # ── gates / git / migration ───────────────────────────────────────────
    def _open_gates(self) -> None:
        project = self._selected_project()
        if project is None or not project.hek_version or self._gates_controller is None:
            return
        self._gates_controller.open(project.path, project.name)

    def _open_git(self) -> None:
        project = self._selected_project()
        if project is None or self._git_controller is None:
            return
        self._git_controller.open(project.path, project.name)

    def _open_migration(self) -> None:
        project = self._selected_project()
        if project is None or self._migration_controller is None:
            return
        self._migration_controller.open(project.path, project.name)

    # ── maintenance ───────────────────────────────────────────────────────
    def _open_maintenance(self) -> None:
        dialog = self._action_parent()
        project = self._selected_project()
        if dialog is None or project is None:
            return
        if self._maintenance_dialog is not None:
            self._maintenance_dialog.raise_()
            self._maintenance_dialog.activateWindow()
            return
        maintenance = MaintenanceDialog(dialog)
        maintenance.refresh_requested.connect(self._refresh_maintenance)
        maintenance.restore_requested.connect(self._restore_backup)
        maintenance.cancel_requested.connect(self._cancel_maintenance)
        maintenance.finished.connect(
            lambda _result, d=maintenance: self._on_maintenance_closed(d)
        )
        self._maintenance_dialog = maintenance
        maintenance.open()
        self._refresh_maintenance()

    def _maintenance_payload(self, root: str) -> dict[str, Any]:
        return {
            "diagnostics": self._maintenance_service.diagnose(root),
            "backups": self._maintenance_service.list_backups(root),
        }

    def _refresh_maintenance(self) -> None:
        dialog = self._maintenance_dialog
        project = self._selected_project()
        if dialog is None or project is None:
            return
        dialog.set_busy(True, "maintenance.diagnosing")
        self._maintenance_seq += 1
        seq = self._maintenance_seq
        root = project.path
        submit(seq, lambda: self._maintenance_payload(root), self._maintenance_signals)

    def _on_maintenance_finished(self, seq: int, payload: object) -> None:
        dialog = self._maintenance_dialog
        if dialog is None or seq != self._maintenance_seq:
            return
        if not isinstance(payload, dict):
            dialog.set_error(tr("detail.invalid_data"))
            return
        diagnostics = payload.get("diagnostics")
        findings = (
            diagnostics.get("findings")
            if isinstance(diagnostics, dict) and isinstance(diagnostics.get("findings"), list)
            else []
        )
        backups = payload.get("backups") if isinstance(payload.get("backups"), list) else []
        dialog.set_data(
            [item for item in findings if isinstance(item, dict)],
            [item for item in backups if isinstance(item, dict)],
        )
        if self._pending_restored:
            backup_id = self._pending_restored
            self._pending_restored = ""
            dialog.set_status(tr("maintenance.restored", backup_id=backup_id), error=False)

    def _on_maintenance_failed(self, seq: int, error: object) -> None:
        dialog = self._maintenance_dialog
        if dialog is None or seq != self._maintenance_seq:
            return
        dialog.set_error(str(error) or tr("common.unknown_error"))

    def _cancel_maintenance(self) -> None:
        if self._maintenance_dialog is None:
            return
        self._maintenance_seq += 1
        self._restore_seq += 1
        self._pending_restored = ""
        self._maintenance_dialog.set_cancelled()

    def _restore_backup(self, backup_id: str) -> None:
        dialog = self._maintenance_dialog
        project = self._selected_project()
        if dialog is None or project is None:
            return
        dialog.set_busy(True, "maintenance.restoring")
        self._restore_seq += 1
        seq = self._restore_seq
        root = project.path
        submit(
            seq,
            lambda: self._maintenance_service.restore_backup(root, backup_id),
            self._restore_signals,
        )

    def _on_restore_finished(self, seq: int, payload: object) -> None:
        dialog = self._maintenance_dialog
        if dialog is None or seq != self._restore_seq:
            return
        if not isinstance(payload, dict):
            dialog.set_error(tr("detail.invalid_data"))
            return
        results = payload.get("results") if isinstance(payload.get("results"), list) else []
        failures = [
            item
            for item in results
            if isinstance(item, dict) and item.get("status") != "ok"
        ]
        if failures:
            message = "; ".join(
                f"{item.get('target') or ''}: {item.get('message') or 'failed'}"
                for item in failures
            )
            dialog.set_error(message)
            return
        self._pending_restored = str(payload.get("backup_id") or "")
        self._refresh_maintenance()
        self.reload()

    def _on_restore_failed(self, seq: int, error: object) -> None:
        dialog = self._maintenance_dialog
        if dialog is None or seq != self._restore_seq:
            return
        dialog.set_error(str(error) or tr("common.unknown_error"))

    def _on_maintenance_closed(self, dialog: MaintenanceDialog) -> None:
        if self._maintenance_dialog is dialog:
            self._maintenance_dialog = None
        self._maintenance_seq += 1
        self._restore_seq += 1
        self._pending_restored = ""
        dialog.deleteLater()

    # ── board / settings ──────────────────────────────────────────────────
    def _open_board(self) -> None:
        scope = self._scope
        if scope is None or self._board_controller is None:
            return
        self._board_controller.open(scope.workspace_id, scope.workspace.name)

    def _open_workspace_settings(self) -> None:
        scope = self._scope
        if scope is None or self._workspace_settings_controller is None:
            return
        self._workspace_settings_controller.open(scope.workspace_id)

    def _on_workspace_settings_changed(self) -> None:
        self.workspace_changed.emit()
        self.reload()

    def _start_member_onboarding(self, path: str, prefill: dict[str, Any]) -> None:
        scope = self._scope
        dialog = self._action_parent()
        if scope is None or dialog is None:
            return
        resolved = str(Path(path).resolve())
        project = Project(
            name=Path(resolved).name,
            path=resolved,
            relative_path=Path(resolved).name,
            hek_version=None,
        )
        wizard = OnboardingWizard(
            dialog,
            scope.workspace,
            project,
            self._onboarding_service,
            terminal_session_factory=self._terminal_session_factory,
            projects=[project],
            initial_primary=bool(prefill.get("primary", False)),
            initial_unit_id=str(prefill.get("unit_id") or "") or None,
            initial_tier=int(prefill.get("tier", 2) or 2),
            desktop_request_service=self._desktop_request_service,
        )
        wizard.finished.connect(lambda _result, w=wizard: self._on_member_wizard_finished(w))
        self._member_wizard = wizard
        wizard.open()

    def _on_member_wizard_finished(self, wizard: OnboardingWizard) -> None:
        if self._member_wizard is wizard:
            self._member_wizard = None
        applied = wizard.applied
        wizard.deleteLater()
        if applied:
            self.status_message.emit(tr("detail.add_project_success"), 6000)
            self.reload()

    # ── project events / desktop requests ─────────────────────────────────
    def _event_roots(self) -> list[str]:
        scope = self._scope
        if scope is None:
            return []
        roots = list(scope.project_paths)
        if not roots and scope.workspace.path:
            roots = [scope.workspace.path]
        return roots

    def _request_roots(self) -> list[str]:
        return self._event_roots()

    def _on_project_events(self, events: list[dict[str, Any]]) -> None:
        if self._dialog is None:
            return
        if self._gates_controller is not None:
            self._gates_controller.on_events(events)
        if self._chat is not None:
            for event in events:
                if isinstance(event, dict) and event.get("type") == "agent.reply":
                    try:
                        self._chat.agent.handle_event(event)
                    except Exception:  # noqa: BLE001 - reply sync is best-effort
                        pass
        if self._wizard is not None or self._member_wizard is not None:
            return
        if any(
            isinstance(event, dict)
            and event.get("type") in ("project.updated", "onboarding.applied", "agent.normalized")
            for event in events
        ):
            self.reload()

    def _on_desktop_request_completed(
        self, request: dict[str, object], _result: dict[str, object]
    ) -> None:
        operation = str(request.get("operation") or "")
        if operation == "onboarding.install":
            self.status_message.emit(tr("desktop_request.completed_install"), 6000)
            self.reload()
        elif operation == "agent.normalize":
            self.status_message.emit(tr("desktop_request.completed_agent_normalize"), 6000)
            self.reload()

    def _scope_for_request(self, workspace_id: str) -> WorkspaceScope | None:
        if self._scope is not None and (
            not workspace_id or self._scope.workspace_id == workspace_id
        ):
            return self._scope
        if workspace_id:
            return self._scope_service.load(workspace_id)
        return None

    def _start_onboarding_from_request(self, request: object) -> None:
        dialog = self._action_parent()
        if (
            not isinstance(request, dict)
            or self._scope is None
            or dialog is None
            or self._request_flow is None
        ):
            if self._request_flow is not None:
                self._request_flow.resume()
            return
        params = request.get("params") if isinstance(request.get("params"), dict) else {}
        request_id = str(request.get("request_id") or "")
        root = str(request.get("project_root") or "")
        workspace_id = str(params.get("workspace_id") or "")
        try:
            scope = self._scope_for_request(workspace_id)
        except Exception as exc:  # noqa: BLE001
            scope = None
            if request_id:
                self._desktop_request_service.decide(
                    root or self._scope.workspace.path,
                    request_id,
                    "failed",
                    error=f"workspace not found: {workspace_id} ({exc})",
                )
            self._request_flow.resume()
            self.status_message.emit(tr("desktop_request.failed", error=str(exc)), 6000)
            return
        if scope is None:
            self._request_flow.resume()
            return
        projects = list(scope.projects)
        target = scope.project_for_path(root) if root else None
        if target is None:
            target = scope.primary or (projects[0] if projects else None)
        if target is None:
            self._request_flow.resume()
            if request_id:
                self._desktop_request_service.decide(
                    root or scope.workspace.path,
                    request_id,
                    "failed",
                    error="no project found in workspace",
                )
            return
        if not projects:
            projects = [target]
        try:
            tier = int(params.get("tier", 2))
        except (TypeError, ValueError):
            tier = 2
        agent = str(params.get("agent") or "")
        wizard = OnboardingWizard(
            dialog,
            scope.workspace,
            target,
            self._onboarding_service,
            terminal_session_factory=self._terminal_session_factory,
            projects=projects,
            initial_agent=agent or None,
            initial_tier=tier,
            desktop_request_service=self._desktop_request_service,
        )
        wizard.finished.connect(
            lambda _result, w=wizard, req=dict(request): self._on_request_wizard_finished(w, req)
        )
        self._request_flow.pause()
        self._wizard = wizard
        wizard.open()

    def _on_request_wizard_finished(
        self, wizard: OnboardingWizard, request: dict[str, object]
    ) -> None:
        if self._wizard is wizard:
            self._wizard = None
        applied = wizard.applied
        plan_id = str((wizard._plan_data or {}).get("plan_id") or "")
        wizard.deleteLater()
        request_id = str(request.get("request_id") or "")
        root = str(request.get("project_root") or "")
        if not root and self._scope is not None and self._scope.primary is not None:
            root = self._scope.primary.path
        if request_id:
            if applied:
                self._desktop_request_service.decide(
                    root,
                    request_id,
                    "approved",
                    result={"status": "ok", "plan_id": plan_id, "applied": True},
                )
            else:
                self._desktop_request_service.decide(
                    root, request_id, "rejected", error="cancelled in onboarding wizard"
                )
        if self._request_flow is not None:
            self._request_flow.resume()
        if applied:
            self.status_message.emit(tr("desktop_request.completed_install"), 6000)
            self.reload()


__all__ = ["ProjectHubController"]
