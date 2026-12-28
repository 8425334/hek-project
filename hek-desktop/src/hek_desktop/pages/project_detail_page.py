"""Project detail page (pure per-project view).

Entered via ``Navigator.go(PageKey.PROJECT_DETAIL, workspace_id=..., project_path=...)``
from the workspace overview project list for both single-repo and multi-repo
workspaces. It shows repository facts and project-level HEK operations
(onboarding, upgrade, reinstall, uninstall); workspace-level requirement
lifecycle and pending requests live on the workspace overview page.
"""

from __future__ import annotations

from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.details_dialog import DetailsDialog
from ..components.maintenance import MaintenanceDialog
from ..components.info_card import InfoCard
from ..components.onboarding.wizard import OnboardingWizard
from ..components.page_header import PageHeader
from ..components.project_action_bar import ProjectActionBar
from ..components.state_views import ErrorState, LoadingState
from ..components.uninstall.dialog import UninstallDialog
from ..components.upgrade.dialog import UpgradeDialog
from ..i18n import tr
from ..navigation import Navigator, PageKey
from ..services.approval_config_service import ApprovalConfigService
from ..services.desktop_request_service import DesktopRequestService
from ..services.gates_service import GatesService
from ..services.git_service import GitService
from ..services.maintenance_service import MaintenanceService
from ..services.migration_service import MigrationService
from ..services.onboarding_service import OnboardingService
from ..services.project_service import Project
from ..services.scope_service import WorkspaceScope, WorkspaceScopeService
from ..services.uninstall_service import UninstallService
from ..services.upgrade_service import UpgradeService
from ..services.workspace_service import Workspace, WorkspaceNotFound, WorkspaceService
from ..ui.project_events import ProjectEventHub
from ..ui.style import apply_style, make_icon_button
from .base_page import Page
from .approval_config_controller import ApprovalConfigController
from .gates_controller import GatesController
from .git_commit_controller import GitCommitController
from .migration_controller import MigrationController

_STATE_INDEX = {"loading": 0, "ready": 1, "error": 2}


class _ProjectNotFound(RuntimeError):
    """The requested project is no longer a repository in the workspace directory."""


class ProjectDetailPage(Page):
    def __init__(
        self,
        navigator: Navigator,
        workspace_service: WorkspaceService,
        onboarding_service: OnboardingService | None = None,
        uninstall_service: UninstallService | None = None,
        terminal_session_factory: object | None = None,
        upgrade_service: UpgradeService | None = None,
        scope_service: WorkspaceScopeService | None = None,
        maintenance_service: MaintenanceService | None = None,
        git_service: GitService | None = None,
        approval_config_service: ApprovalConfigService | None = None,
        migration_service: MigrationService | None = None,
        gates_service: GatesService | None = None,
        desktop_request_service: DesktopRequestService | None = None,
    ) -> None:
        super().__init__(navigator)
        self.setObjectName("page")
        self._service = workspace_service
        self._scope_service = scope_service or WorkspaceScopeService(workspace_service)
        self._onboarding_service = onboarding_service or OnboardingService()
        self._desktop_request_service = (
            desktop_request_service or DesktopRequestService()
        )
        self._uninstall_service = uninstall_service or UninstallService()
        self._upgrade_service = upgrade_service or UpgradeService()
        self._maintenance_service = maintenance_service or MaintenanceService()
        self._git_service = git_service or GitService()
        self._approval_config_service = (
            approval_config_service or ApprovalConfigService()
        )
        self._migration_service = migration_service or MigrationService()
        self._gates_service = gates_service or GatesService()
        self._terminal_session_factory = terminal_session_factory
        self._request_seq = 0
        self._workspace_id = ""
        self._project_path = ""
        self._startup_restore = False
        self._scope: WorkspaceScope | None = None
        self._workspace: Workspace | None = None
        self._project: Project | None = None
        self._wizard: OnboardingWizard | None = None
        self._uninstall_dialog: UninstallDialog | None = None
        self._upgrade_dialog: UpgradeDialog | None = None
        self._state = "loading"
        self._last_error: str | None = None
        self._details_dialog: DetailsDialog | None = None
        self._maintenance_dialog: MaintenanceDialog | None = None
        self._pending_restored = ""
        self._maintenance_seq = 0
        self._restore_seq = 0

        self._signals = AsyncTaskSignals(self)
        self._signals.finished.connect(self._on_load_finished)
        self._signals.failed.connect(self._on_load_failed)
        self._maintenance_signals = AsyncTaskSignals(self)
        self._maintenance_signals.finished.connect(self._on_maintenance_finished)
        self._maintenance_signals.failed.connect(self._on_maintenance_failed)
        self._restore_signals = AsyncTaskSignals(self)
        self._restore_signals.finished.connect(self._on_restore_finished)
        self._restore_signals.failed.connect(self._on_restore_failed)

        self._build_ui()
        apply_style(self)
        self._git_controller = GitCommitController(self, self._git_service)
        self._approval_config_controller = ApprovalConfigController(
            self, self._approval_config_service
        )
        self._migration_controller = MigrationController(self, self._migration_service)
        self._migration_controller.migrated.connect(self._on_migration_applied)
        self._gates_controller = GatesController(self, self._gates_service, on_applied=self._on_gates_applied)
        self._gates_controller.configure_approvers_requested.connect(
            self._open_approval_config_for_root
        )
        self._approval_config_controller.closed.connect(
            self._gates_controller.resume_approval
        )
        self._events = ProjectEventHub(self, self._event_root)
        self._events.subscribe(self._on_project_events)

    # ── layout (composition) ──────────────────────────────────────────────
    def _build_ui(self) -> None:
        self.back_button = make_icon_button(
            "arrow_back",
            tr("project.back_to_workspace"),
            self._back_to_workspace,
            parent=self,
            object_name="projectBackButton",
        )
        self.info_button = make_icon_button(
            "info",
            tr("project.info_button"),
            self._open_details,
            parent=self,
            object_name="projectInfoButton",
        )
        self.maintenance_button = make_icon_button(
            "build",
            tr("maintenance.button"),
            self._open_maintenance,
            parent=self,
            object_name="projectMaintenanceButton",
        )
        self.git_button = make_icon_button(
            "commit",
            tr("git.button"),
            self._open_git,
            parent=self,
            object_name="projectGitButton",
        )
        self.approval_config_button = make_icon_button(
            "verified_user",
            tr("approval_config.button"),
            self._open_approval_config,
            parent=self,
            object_name="projectApprovalConfigButton",
        )
        self.gates_button = make_icon_button(
            "rule",
            tr("gates.button"),
            self._open_gates,
            parent=self,
            object_name="projectGatesButton",
        )
        self.gates_button.setVisible(False)
        self.migrate_button = make_icon_button(
            "upgrade",
            tr("migration_ui.button"),
            self._open_migration,
            parent=self,
            object_name="projectMigrateButton",
        )
        self.migrate_button.setVisible(False)
        self.switch_button = make_icon_button(
            "swap_horiz",
            tr("detail.switch"),
            self._switch_workspace,
            parent=self,
            object_name="projectSwitchButton",
        )
        self.header = PageHeader(self, spacing=8)
        self.header.set_titles(tr("project.title"), "")
        self.header.add_action(self.back_button)
        self.header.add_action(self.info_button)
        self.header.add_action(self.maintenance_button)
        self.header.add_action(self.git_button)
        self.header.add_action(self.approval_config_button)
        self.header.add_action(self.gates_button)
        self.header.add_action(self.migrate_button)
        self.header.add_action(self.switch_button)
        self.title_label = self.header.title_label
        self.subtitle_label = self.header.subtitle_label

        self.loading_state = LoadingState(tr("detail.loading"), self)
        self._ready_state = self._build_ready_state()
        self.error_state = ErrorState(
            tr("project.error_title"),
            tr("common.retry"),
            self,
            retry_object_name="projectDetailRetryButton",
        )
        self.error_state.retry_requested.connect(self._retry)

        self.state_stack = QStackedWidget(self)
        self.state_stack.addWidget(self.loading_state)
        self.state_stack.addWidget(self._ready_state)
        self.state_stack.addWidget(self.error_state)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 20, 24, 24)
        root.setSpacing(14)
        root.addWidget(self.header)
        root.addWidget(self.state_stack, 1)

        self.loading_label = self.loading_state.label
        self.error_label = self.error_state.message_label
        self.retry_button = self.error_state.retry_button

    def _build_ready_state(self) -> QWidget:
        widget = QWidget(self)
        layout = QVBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)

        self.info_card = InfoCard(widget, spacing=24)
        self.info_card.add_field("hek", "project.field_hek", "label_medium", stretch=0)
        hek_field = self.info_card.field("hek")
        hek_field.set_tag("")
        self.action_bar = ProjectActionBar(widget)
        self.action_bar.onboarding_requested.connect(self._open_onboarding)
        self.action_bar.upgrade_requested.connect(lambda: self._open_upgrade("upgrade"))
        self.action_bar.reinstall_requested.connect(lambda: self._open_upgrade("reinstall"))
        self.action_bar.uninstall_requested.connect(self._open_uninstall)
        self.info_card.add_trailing(self.action_bar)
        layout.addWidget(self.info_card)
        layout.addStretch(1)

        self.hek_value = hek_field.value
        self.hek_tag = hek_field.tag
        return widget

    # ── accessors ─────────────────────────────────────────────────────────
    @property
    def state(self) -> str:
        return self._state

    @property
    def workspace(self) -> Workspace | None:
        return self._workspace

    @property
    def project(self) -> Project | None:
        return self._project

    @property
    def project_path(self) -> str:
        return self._project_path

    @property
    def scope(self) -> WorkspaceScope | None:
        return self._scope

    def retranslate(self, *_args: object) -> None:
        self.header.set_titles(
            self._project.name if self._project is not None else tr("project.title"),
            self._workspace.name if self._workspace is not None else "",
        )
        self.back_button.setToolTip(tr("project.back_to_workspace"))
        self.back_button.setAccessibleName(tr("project.back_to_workspace"))
        self.info_button.setToolTip(tr("project.info_button"))
        self.info_button.setAccessibleName(tr("project.info_button"))
        self.maintenance_button.setToolTip(tr("maintenance.button"))
        self.maintenance_button.setAccessibleName(tr("maintenance.button"))
        self.git_button.setToolTip(tr("git.button"))
        self.git_button.setAccessibleName(tr("git.button"))
        self.approval_config_button.setToolTip(tr("approval_config.button"))
        self.approval_config_button.setAccessibleName(tr("approval_config.button"))
        self.gates_button.setToolTip(tr("gates.button"))
        self.gates_button.setAccessibleName(tr("gates.button"))
        self.migrate_button.setToolTip(tr("migration_ui.button"))
        self.migrate_button.setAccessibleName(tr("migration_ui.button"))
        self.switch_button.setToolTip(tr("detail.switch"))
        self.loading_state.set_text(tr("detail.loading"))
        self.info_card.retranslate()
        self.action_bar.retranslate()
        self.error_state.set_retry_text(tr("common.retry"))
        if self._project is not None:
            self._update_hek_label()
        self._refresh_details_dialog()
        if self._state == "error":
            self._show_error(self._last_error)
        else:
            self.error_state.set_message(tr("project.error_title"))

    def on_enter(
        self,
        workspace_id: str | None = None,
        project_path: str | None = None,
        startup_restore: bool = False,
        **_kwargs: object,
    ) -> None:
        if not workspace_id or not project_path:
            self.navigator.go(PageKey.WORKSPACE_LIST)
            self.navigator.status(tr("project.no_project"), 5000)
            return
        self.set_project(
            str(workspace_id),
            str(project_path),
            startup_restore=startup_restore,
        )

    def on_leave(self) -> None:
        # Equivalent to cancelling any in-flight request.
        self._request_seq += 1
        self._events.stop()
        self._close_maintenance_dialog()
        self._git_controller.close()
        self._approval_config_controller.close()
        self._migration_controller.close()
        self._gates_controller.close()

    def set_project(
        self,
        workspace_id: str,
        project_path: str,
        *,
        startup_restore: bool = False,
    ) -> None:
        self._workspace_id = workspace_id
        self._project_path = project_path
        self._startup_restore = startup_restore
        self._request_seq += 1
        seq = self._request_seq
        self._clear()
        self._set_state("loading")
        submit(seq, lambda: self._load_project(workspace_id, project_path), self._signals)

    def _load_project(self, workspace_id: str, project_path: str) -> WorkspaceScope:
        scope = self._scope_service.load(workspace_id)
        if scope.project_for_path(project_path) is None:
            raise _ProjectNotFound(project_path)
        return scope

    def _clear(self) -> None:
        self._events.stop()
        self._gates_controller.close()
        self._close_details_dialog()
        self._scope = None
        self._workspace = None
        self._project = None
        self._last_error = None
        self.header.set_titles(tr("project.title"), "")
        self.info_card.reset()
        self.action_bar.reset()
        self.migrate_button.setVisible(False)
        self.gates_button.setVisible(False)
        self.error_state.set_message(tr("project.error_title"))

    def _event_root(self) -> str | None:
        if self._state != "ready" or self._project is None:
            return None
        return self._project.path

    def _on_project_events(self, events: list[dict]) -> None:
        if self._state != "ready":
            return
        self._gates_controller.on_events(events)
        if (
            self._wizard is not None
            or self._upgrade_dialog is not None
            or self._uninstall_dialog is not None
            or self._git_controller.dialog is not None
            or self._approval_config_controller.dialog is not None
            or self._migration_controller.dialog is not None
            or self._gates_controller.dialog is not None
        ):
            return
        if any(
            isinstance(event, dict)
            and event.get("type") in ("project.updated", "onboarding.applied")
            for event in events
        ):
            self._retry()

    def _update_action_cards(self) -> bool:
        """Update the compact action bar next to HEK status."""
        has_project = self._workspace is not None and self._project is not None
        initialized = has_project and bool(self._project.hek_version)
        onboarding = has_project and not initialized
        upgrade = bool(
            initialized
            and self._project is not None
            and self._upgrade_service.upgrade_available(self._project)
        )
        self.action_bar.update_state(
            onboarding=onboarding,
            initialized=initialized,
            upgrade_available=upgrade,
            installed=(self._project.hek_version or "") if self._project is not None else "",
            latest=self._upgrade_service.current_version(),
        )
        return onboarding

    # ── onboarding / upgrade / uninstall ──────────────────────────────────
    def _open_onboarding(self) -> None:
        if self._workspace is None or self._project is None:
            return
        if not self._update_action_cards():
            return
        if self._wizard is not None:
            self._wizard.raise_()
            self._wizard.activateWindow()
            return
        projects = list(self._scope.projects) if self._scope is not None else [self._project]
        if self._project not in projects:
            projects.insert(0, self._project)
        wizard = OnboardingWizard(
            self,
            self._workspace,
            self._project,
            self._onboarding_service,
            terminal_session_factory=self._terminal_session_factory,
            projects=projects,
            desktop_request_service=self._desktop_request_service,
        )
        wizard.finished.connect(lambda _result, w=wizard: self._on_wizard_finished(w))
        self._wizard = wizard
        wizard.open()

    def _on_wizard_finished(self, wizard: OnboardingWizard) -> None:
        if wizard is self._wizard:
            self._wizard = None
        applied = wizard.applied
        wizard.deleteLater()
        if applied:
            self._retry()

    def _open_uninstall(self) -> None:
        if self._workspace is None or self._project is None:
            return
        if not self._project.hek_version:
            return
        if self._uninstall_dialog is not None:
            self._uninstall_dialog.raise_()
            self._uninstall_dialog.activateWindow()
            return
        dialog = UninstallDialog(self, self._project, self._uninstall_service)
        dialog.finished.connect(lambda _result, d=dialog: self._on_uninstall_finished(d))
        self._uninstall_dialog = dialog
        dialog.open()

    def _on_uninstall_finished(self, dialog: UninstallDialog) -> None:
        if dialog is self._uninstall_dialog:
            self._uninstall_dialog = None
        applied = dialog.applied
        dialog.deleteLater()
        if applied:
            self._retry()

    def _open_upgrade(self, mode: str) -> None:
        if self._workspace is None or self._project is None:
            return
        if not self._project.hek_version:
            return
        if self._upgrade_dialog is not None:
            self._upgrade_dialog.raise_()
            self._upgrade_dialog.activateWindow()
            return
        dialog = UpgradeDialog(
            self,
            self._project,
            self._upgrade_service,
            mode=mode,
            terminal_session_factory=self._terminal_session_factory,
            workspace_language=(
                self._workspace.agent_language if self._workspace is not None else ""
            ),
            desktop_request_service=self._desktop_request_service,
            workspace_id=self._workspace.workspace_id if self._workspace is not None else "",
        )
        dialog.finished.connect(lambda _result, d=dialog: self._on_upgrade_finished(d))
        self._upgrade_dialog = dialog
        dialog.open()

    def _on_upgrade_finished(self, dialog: UpgradeDialog) -> None:
        if dialog is self._upgrade_dialog:
            self._upgrade_dialog = None
        applied = dialog.applied
        dialog.deleteLater()
        if applied:
            self._retry()

    # ── one-time forced migration ─────────────────────────────────────────
    def _open_migration(self) -> None:
        if self._project is None:
            return
        self._migration_controller.open(self._project.path, self._project.name)

    def _on_migration_applied(self) -> None:
        self._retry()

    # ── approval configuration ────────────────────────────────────────────
    def _open_gates(self) -> None:
        if self._project is None or not self._project.hek_version:
            return
        self._gates_controller.open(self._project.path, self._project.name)

    def _on_gates_applied(self) -> None:
        pass

    def _open_approval_config(self) -> None:
        if self._project is None:
            return
        self._approval_config_controller.open(
            self._project.path, self._project.name
        )

    def _open_approval_config_for_root(self, project_root: str) -> None:
        if not project_root:
            return
        name = (
            self._project.name
            if self._project is not None
            and str(self._project.path) == str(project_root)
            else ""
        )
        self._approval_config_controller.open(str(project_root), name)

    # ── git commit ────────────────────────────────────────────────────────
    def _open_git(self) -> None:
        if self._project is None:
            return
        self._git_controller.open(self._project.path, self._project.name)

    # ── maintenance: diagnostics and backup restore ───────────────────────
    def _open_maintenance(self) -> None:
        if self._project is None:
            return
        if self._maintenance_dialog is not None:
            self._maintenance_dialog.raise_()
            self._maintenance_dialog.activateWindow()
            return
        dialog = MaintenanceDialog(self)
        dialog.refresh_requested.connect(self._refresh_maintenance)
        dialog.restore_requested.connect(self._restore_backup)
        dialog.cancel_requested.connect(self._cancel_maintenance)
        dialog.finished.connect(
            lambda _result, d=dialog: self._on_maintenance_closed(d)
        )
        self._maintenance_dialog = dialog
        dialog.open()
        self._refresh_maintenance()

    def _maintenance_payload(self, root: str) -> dict:
        return {
            "diagnostics": self._maintenance_service.diagnose(root),
            "backups": self._maintenance_service.list_backups(root),
        }

    def _refresh_maintenance(self) -> None:
        dialog = self._maintenance_dialog
        if dialog is None or self._project is None:
            return
        dialog.set_busy(True, "maintenance.diagnosing")
        self._maintenance_seq += 1
        seq = self._maintenance_seq
        root = self._project.path
        submit(seq, lambda: self._maintenance_payload(root), self._maintenance_signals)

    def _on_maintenance_finished(self, seq: int, payload: object) -> None:
        if seq != self._maintenance_seq or self._maintenance_dialog is None:
            return
        dialog = self._maintenance_dialog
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
            dialog.set_status(
                tr("maintenance.restored", backup_id=backup_id), error=False
            )

    def _on_maintenance_failed(self, seq: int, error: object) -> None:
        if seq != self._maintenance_seq or self._maintenance_dialog is None:
            return
        self._maintenance_dialog.set_error(str(error) or tr("common.unknown_error"))

    def _cancel_maintenance(self) -> None:
        if self._maintenance_dialog is None:
            return
        self._maintenance_seq += 1
        self._restore_seq += 1
        self._pending_restored = ""
        self._maintenance_dialog.set_cancelled()

    def _restore_backup(self, backup_id: str) -> None:
        dialog = self._maintenance_dialog
        if dialog is None or self._project is None:
            return
        root = self._project.path
        dialog.set_busy(True, "maintenance.restoring")
        self._restore_seq += 1
        seq = self._restore_seq
        submit(
            seq,
            lambda: self._maintenance_service.restore_backup(root, backup_id),
            self._restore_signals,
        )

    def _on_restore_finished(self, seq: int, payload: object) -> None:
        if seq != self._restore_seq or self._maintenance_dialog is None:
            return
        dialog = self._maintenance_dialog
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
        self._retry()

    def _on_restore_failed(self, seq: int, error: object) -> None:
        if seq != self._restore_seq or self._maintenance_dialog is None:
            return
        self._maintenance_dialog.set_error(str(error) or tr("common.unknown_error"))

    def _on_maintenance_closed(self, dialog: MaintenanceDialog) -> None:
        if self._maintenance_dialog is dialog:
            self._maintenance_dialog = None
        self._pending_restored = ""
        self._maintenance_seq += 1
        self._restore_seq += 1
        dialog.deleteLater()

    def _close_maintenance_dialog(self) -> None:
        dialog = self._maintenance_dialog
        self._maintenance_dialog = None
        self._pending_restored = ""
        self._maintenance_seq += 1
        self._restore_seq += 1
        if dialog is None:
            return
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass

    # ── project details dialog ────────────────────────────────────────────
    def _details_values(self) -> dict[str, str]:
        if self._project is None or self._workspace is None:
            return {}
        return {
            "detail.field_path": self._project.path,
            "project.field_workspace": self._workspace.name,
            "project.field_hek": self.hek_value.text(),
        }

    def _open_details(self) -> None:
        if self._project is None or self._workspace is None:
            return
        if self._details_dialog is not None:
            self._details_dialog.raise_()
            self._details_dialog.activateWindow()
            return
        dialog = DetailsDialog(
            self,
            title_key="project.info_button",
            field_keys=[
                "detail.field_path",
                "project.field_workspace",
                "project.field_hek",
            ],
            object_name="projectDetailsDialog",
        )
        dialog.set_values(self._details_values())
        dialog.finished.connect(lambda _result, d=dialog: self._on_details_closed(d))
        self._details_dialog = dialog
        dialog.open()

    def _on_details_closed(self, dialog: DetailsDialog) -> None:
        if self._details_dialog is dialog:
            self._details_dialog = None
        dialog.deleteLater()

    def _refresh_details_dialog(self) -> None:
        if self._details_dialog is not None:
            self._details_dialog.set_values(self._details_values())

    def _close_details_dialog(self) -> None:
        dialog = self._details_dialog
        self._details_dialog = None
        if dialog is None:
            return
        try:
            dialog.close()
            dialog.deleteLater()
        except RuntimeError:
            pass

    # ── state ─────────────────────────────────────────────────────────────
    def _set_state(self, state: str) -> None:
        self._state = state
        self.state_stack.setCurrentIndex(_STATE_INDEX[state])

    def _update_hek_label(self) -> None:
        if self._project is None:
            return
        field = self.info_card.field("hek")
        field.clear_chip()
        installed = self._project.hek_version
        if installed:
            field.set_value(tr("detail.project_hek_version", version=installed))
            try:
                upgrade = bool(self._upgrade_service.upgrade_available(self._project))
                latest = str(self._upgrade_service.current_version() or "")
            except Exception:  # noqa: BLE001 - status tag is best-effort
                upgrade, latest = False, ""
            if upgrade and latest:
                field.set_tag(
                    tr("detail.hek_update_available", latest=latest),
                    "warning",
                    tooltip=f"{tr('detail.project_hek_version', version=installed)} -> {latest}",
                )
            else:
                field.set_tag(
                    tr("detail.hek_up_to_date"),
                    "success",
                    tooltip=tr("detail.hek_up_to_date_tooltip", version=installed),
                )
        else:
            field.set_value(tr("detail.project_not_initialized"))
            field.clear_tag()

    def _show_error(self, error_text: str | None) -> None:
        message = error_text or tr("common.unknown_error")
        self.error_state.set_message(tr("project.error", error=message))

    # ── loading ───────────────────────────────────────────────────────────
    def _on_load_finished(self, seq: int, payload: object) -> None:
        if seq != self._request_seq:
            return  # stale response: a newer request superseded this one
        if not isinstance(payload, WorkspaceScope):
            self._on_load_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        scope = payload
        project = scope.project_for_path(self._project_path)
        if project is None:
            self._on_load_failed(seq, _ProjectNotFound(self._project_path))
            return
        self._scope = scope
        self._workspace = scope.workspace
        self._project = project
        self._last_error = None
        self.header.set_titles(project.name, scope.workspace.name)
        self._update_hek_label()
        self._update_action_cards()
        try:
            needs_migration = bool(self._migration_service.needs_migration(project.path))
        except Exception:  # noqa: BLE001 - legacy detection is best-effort
            needs_migration = False
        self.migrate_button.setVisible(needs_migration)
        self.gates_button.setVisible(bool(project.hek_version))
        self._refresh_details_dialog()
        self._set_state("ready")
        self._events.start()

    def _on_load_failed(self, seq: int, error: object) -> None:
        if seq != self._request_seq:
            return
        if isinstance(error, WorkspaceNotFound):
            if self._startup_restore:
                self.navigator.go(PageKey.WORKSPACE_LIST)
            else:
                message = (
                    tr("error.not_found_id", id=self._workspace_id)
                    if self._workspace_id
                    else tr("error.not_found")
                )
                self.navigator.go(PageKey.WORKSPACE_LIST)
                self.navigator.status(message, 6000)
            return
        if isinstance(error, _ProjectNotFound):
            self.navigator.go(PageKey.WORKSPACE_LIST)
            if not self._startup_restore:
                self.navigator.status(
                    tr("project.not_found", path=self._project_path), 6000
                )
            return
        self._last_error = str(error) or None
        self._show_error(self._last_error)
        self._set_state("error")

    def _retry(self) -> None:
        if self._workspace_id and self._project_path:
            self.set_project(
                self._workspace_id,
                self._project_path,
                startup_restore=self._startup_restore,
            )

    def _back_to_workspace(self) -> None:
        if self._workspace_id:
            self.navigator.go(
                PageKey.WORKSPACE_OVERVIEW,
                workspace_id=self._workspace_id,
            )

    def _switch_workspace(self) -> None:
        self.navigator.go(PageKey.WORKSPACE_LIST)
