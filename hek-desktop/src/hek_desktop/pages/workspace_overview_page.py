"""Workspace overview page: the single entry page for every workspace.

Entered via ``Navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=...)``.
A workspace is always rendered as a scope: the project list, requirement
lifecycle hub and pending-request flow are the same for a single-repo
workspace (one project row) and a multi-repo workspace (N rows). There is no
project-count based auto-forwarding or conditional entry point.

Composition only: widgets come from ``components/``.
"""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtWidgets import QStackedWidget, QVBoxLayout, QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.add_member_dialog import AddMemberDialog
from ..components.details_dialog import DetailsDialog
from ..components.lifecycle import LifecycleView
from ..components.onboarding.wizard import OnboardingWizard
from ..components.page_header import PageHeader
from ..components.project_list_section import ProjectListSection
from ..components.state_views import ErrorState, LoadingState
from ..components.upgrade.dialog import UpgradeDialog
from ..i18n import tr
from ..navigation import Navigator, PageKey
from ..services.approval_config_service import ApprovalConfigService
from ..services.desktop_request_service import DesktopRequestService
from ..services.board_service import BoardService
from ..services.core_i18n import localize_diagnostic
from ..services.git_service import GitService
from ..services.lifecycle_service import LifecycleService
from ..services.membership_service import MembershipService
from ..services.onboarding_service import OnboardingService
from ..services.upgrade_service import UpgradeService
from ..services.project_service import Project
from ..services.gates_service import GatesService
from ..services.scope_service import WorkspaceScope, WorkspaceScopeService
from ..services.workspace_binding_service import WorkspaceBindingService
from ..services.workspace_service import Workspace, WorkspaceNotFound, WorkspaceService
from ..services.workspace_settings_service import WorkspaceSettingsService
from ..theme import M3
from ..ui.project_events import ProjectEventHub
from ..ui.style import apply_style, make_card, make_icon_button, make_label, set_label_color
from ..ui.time_format import format_display_time
from .approval_config_controller import ApprovalConfigController
from .base_page import Page
from .board_controller import WorkspaceBoardController
from .git_commit_controller import GitCommitController
from .workspace_settings_controller import WorkspaceSettingsController
from .lifecycle_controller import LifecycleController
from .request_flow import PendingRequestFlow

_STATE_INDEX = {"loading": 0, "ready": 1, "error": 2}


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


class WorkspaceOverviewPage(Page):
    def __init__(
        self,
        navigator: Navigator,
        workspace_service: WorkspaceService,
        workspace_binding_service: WorkspaceBindingService | None = None,
        lifecycle_service: LifecycleService | None = None,
        desktop_request_service: DesktopRequestService | None = None,
        onboarding_service: OnboardingService | None = None,
        terminal_session_factory: object | None = None,
        scope_service: WorkspaceScopeService | None = None,
        membership_service: MembershipService | None = None,
        git_service: GitService | None = None,
        board_service: BoardService | None = None,
        gates_service: GatesService | None = None,
        upgrade_service: UpgradeService | None = None,
        approval_config_service: ApprovalConfigService | None = None,
    ) -> None:
        super().__init__(navigator)
        self.setObjectName("page")
        self._service = workspace_service
        self._scope_service = scope_service or WorkspaceScopeService(
            workspace_service, workspace_binding_service
        )
        self._binding_service = (
            workspace_binding_service
            or getattr(self._scope_service, "_binding", None)
            or WorkspaceBindingService()
        )
        self._workspace_gates_service = gates_service or GatesService()
        self._lifecycle_service = lifecycle_service or LifecycleService()
        self._desktop_request_service = desktop_request_service or DesktopRequestService()
        self._onboarding_service = onboarding_service or OnboardingService()
        self._membership_service = membership_service or MembershipService()
        self._git_service = git_service or GitService()
        self._board_service = board_service or BoardService()
        self._upgrade_service = upgrade_service or UpgradeService()
        self._approval_config_service = (
            approval_config_service or ApprovalConfigService()
        )
        self._terminal_session_factory = terminal_session_factory
        self._request_seq = 0
        self._workspace_id = ""
        self._workspace: Workspace | None = None
        self._scope: WorkspaceScope | None = None
        self._projects: list[Project] = []
        self._startup_restore = False
        self._state = "loading"
        self._last_error: str | None = None
        self._wizard: OnboardingWizard | None = None
        self._onboard_wizard: OnboardingWizard | None = None
        self._details_dialog: DetailsDialog | None = None
        self._add_member_dialog: AddMemberDialog | None = None
        self._member_wizard: OnboardingWizard | None = None
        self._member_plan_id = ""
        self._member_plan_path = ""
        self._member_seq = 0
        self._member_apply_seq = 0
        self._upgrade_dialog: UpgradeDialog | None = None

        self._signals = AsyncTaskSignals(self)
        self._signals.finished.connect(self._on_load_finished)
        self._signals.failed.connect(self._on_load_failed)
        self._member_plan_signals = AsyncTaskSignals(self)
        self._member_plan_signals.finished.connect(self._on_member_plan_finished)
        self._member_plan_signals.failed.connect(self._on_member_plan_failed)
        self._member_apply_signals = AsyncTaskSignals(self)
        self._member_apply_signals.finished.connect(self._on_member_apply_finished)
        self._member_apply_signals.failed.connect(self._on_member_apply_failed)

        self._build_ui()
        apply_style(self)

        self._workspace_settings_controller = WorkspaceSettingsController(
            self,
            settings_service=WorkspaceSettingsService(
                self._service, self._binding_service
            ),
            membership_service=self._membership_service,
            gates_service=self._workspace_gates_service,
            onboarding_callback=self._start_member_onboarding,
        )
        self._workspace_settings_controller.workspace_changed.connect(
            self._on_workspace_settings_changed
        )
        self._workspace_settings_controller.status_message.connect(
            lambda message: self.navigator.status(message, 6000)
        )

        self._events = ProjectEventHub(self, self._event_roots)
        self._git_controller = GitCommitController(self, self._git_service)
        self._board_controller = WorkspaceBoardController(self, self._board_service)
        self._approval_config_controller = ApprovalConfigController(
            self, self._approval_config_service
        )
        self._lifecycle_controller = LifecycleController(
            self,
            self.lifecycle_view,
            self._lifecycle_service,
            lambda: self._scope,
            request_service=self._desktop_request_service,
            events=self._events,
        )
        self.lifecycle_view.open_requested.connect(self._open_requirement)
        self.lifecycle_view.create_requested.connect(self._open_requirement_create)
        self._request_flow = PendingRequestFlow(
            self,
            self._desktop_request_service,
            self._request_roots,
            self._on_desktop_request_completed,
            events=self._events,
        )
        self._request_flow.onboarding_requested.connect(
            self._start_onboarding_from_request
        )
        self._request_flow.configure_approvers_requested.connect(
            self._open_approval_config
        )
        self._approval_config_controller.closed.connect(
            self._on_approval_config_closed
        )
        self._events.subscribe(self._on_project_events)

    # ── layout (composition) ──────────────────────────────────────────────
    def _build_ui(self) -> None:
        self.board_button = make_icon_button(
            "dashboard",
            tr("board.button"),
            self._open_board,
            parent=self,
            object_name="workspaceBoardButton",
        )
        self.info_button = make_icon_button(
            "info",
            tr("detail.info_button"),
            self._open_details,
            parent=self,
            object_name="workspaceInfoButton",
        )
        self.switch_button = make_icon_button(
            "swap_horiz",
            tr("detail.switch"),
            self._switch_workspace,
            parent=self,
            object_name="workspaceSwitchButton",
        )
        self.workspace_settings_button = make_icon_button(
            "tune",
            tr("workspace_settings.button"),
            self._open_workspace_settings,
            parent=self,
            object_name="workspaceSettingsButton",
        )
        self.header = PageHeader(self, spacing=16)
        self.header.set_titles(tr("detail.title"), "")
        self.header.add_action(self.board_button)
        self.header.add_action(self.info_button)
        self.header.add_action(self.workspace_settings_button)
        self.header.add_action(self.switch_button)
        self.title_label = self.header.title_label
        self.subtitle_label = self.header.subtitle_label

        self.loading_state = LoadingState(tr("detail.loading"), self)
        self._ready_state = self._build_ready_state()
        self.error_state = ErrorState(
            tr("detail.error_title"),
            tr("common.retry"),
            self,
            retry_object_name="workspaceDetailRetryButton",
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

        self.projects_section = ProjectListSection(widget)
        self.projects_section.open_requested.connect(self._open_project)
        self.projects_section.refresh_requested.connect(self._retry)
        self.projects_section.add_requested.connect(self._open_add_member)
        self.projects_section.git_requested.connect(self._open_git_for_project)
        self.projects_section.approval_config_requested.connect(
            self._open_approval_config
        )
        self.projects_section.onboard_all_requested.connect(self._open_onboard_all)
        self.projects_section.upgrade_requested.connect(self._open_upgrade_hint)
        layout.addWidget(self.projects_section, 1)

        self.lifecycle_card = make_card(widget)
        lifecycle_layout = QVBoxLayout(self.lifecycle_card)
        lifecycle_layout.setContentsMargins(16, 14, 16, 14)
        lifecycle_layout.setSpacing(6)
        self.lifecycle_title_label = make_label(
            tr("lifecycle.title"), "title_medium", parent=self.lifecycle_card
        )
        self.lifecycle_hint_label = make_label(
            tr("lifecycle.section_hint"),
            "body_small",
            color=M3["on_surface_variant"],
            parent=self.lifecycle_card,
            wrap=True,
        )
        self.lifecycle_view = LifecycleView(self.lifecycle_card)
        lifecycle_layout.addWidget(self.lifecycle_title_label)
        lifecycle_layout.addWidget(self.lifecycle_hint_label)
        lifecycle_layout.addWidget(self.lifecycle_view, 1)
        self.lifecycle_card.setVisible(False)
        layout.addWidget(self.lifecycle_card, 1)

        # Aliases for callers/tests.
        self.projects_title = self.projects_section.header.title_label
        self.projects_summary_label = self.projects_section.summary_label
        self.refresh_projects_button = self.projects_section.refresh_button
        self.projects_stack = self.projects_section.stack
        self.project_list = self.projects_section.list_widget
        self.projects_empty_title = self.projects_section.empty_state.title_label
        self.projects_empty_hint = self.projects_section.empty_state.hint_label
        return widget

    # ── lifecycle / state accessors ───────────────────────────────────────
    @property
    def state(self) -> str:
        return self._state

    @property
    def workspace(self) -> Workspace | None:
        return self._workspace

    @property
    def workspace_id(self) -> str:
        return self._workspace_id

    @property
    def scope(self) -> WorkspaceScope | None:
        return self._scope

    @property
    def projects(self) -> list[Project]:
        return list(self._projects)

    @property
    def project_rows(self) -> list[object]:
        return self.projects_section.project_rows

    def retranslate(self, *_args: object) -> None:
        self.header.set_titles(
            self._workspace.name if self._workspace is not None else tr("detail.title"),
            tr("detail.subtitle") if self._workspace is not None else "",
        )
        self.board_button.setToolTip(tr("board.button"))
        self.board_button.setAccessibleName(tr("board.button"))
        self.info_button.setToolTip(tr("detail.info_button"))
        self.info_button.setAccessibleName(tr("detail.info_button"))
        self.switch_button.setToolTip(tr("detail.switch"))
        self.workspace_settings_button.setToolTip(tr("workspace_settings.button"))
        self.workspace_settings_button.setAccessibleName(tr("workspace_settings.button"))
        self.loading_state.set_text(tr("detail.loading"))
        self.projects_section.retranslate()
        self._refresh_details_dialog()
        self.lifecycle_title_label.setText(tr("lifecycle.title"))
        self.lifecycle_hint_label.setText(tr("lifecycle.section_hint"))
        set_label_color(self.lifecycle_hint_label, M3["on_surface_variant"])
        self.lifecycle_view.retranslate()
        self.error_state.set_retry_text(tr("common.retry"))
        if self._state == "error":
            self._show_error(self._last_error)
        else:
            self.error_state.set_message(tr("detail.error_title"))

    def on_enter(
        self,
        workspace_id: str | None = None,
        startup_restore: bool = False,
        **_kwargs: object,
    ) -> None:
        if not workspace_id:
            self.navigator.go(PageKey.WORKSPACE_LIST)
            self.navigator.status(tr("detail.no_workspace"), 5000)
            return
        self.set_workspace(str(workspace_id), startup_restore=startup_restore)

    def on_leave(self) -> None:
        self._request_seq += 1
        self._request_flow.stop()
        self._events.stop()
        self._lifecycle_controller.stop()
        self._git_controller.close()
        self._board_controller.close()
        self._approval_config_controller.close()
        self._close_add_member_dialog()
        self._workspace_settings_controller.close()

    def set_workspace(self, workspace_id: str, *, startup_restore: bool = False) -> None:
        self._workspace_id = workspace_id
        self._startup_restore = startup_restore
        self._request_seq += 1
        seq = self._request_seq
        self._clear()
        self._set_state("loading")
        submit(seq, lambda: self._load_scope(workspace_id), self._signals)

    def _load_scope(self, workspace_id: str) -> WorkspaceScope:
        return self._scope_service.load(workspace_id)

    def _clear(self) -> None:
        self._request_flow.stop()
        self._events.stop()
        self._lifecycle_controller.stop()
        self._close_details_dialog()
        self._close_add_member_dialog()
        self._git_controller.close()
        self._board_controller.close()
        self._approval_config_controller.close()
        self._scope = None
        self._workspace = None
        self._last_error = None
        self.lifecycle_card.setVisible(False)
        self.header.set_titles(tr("detail.title"), "")
        self._populate_projects([])
        self.error_state.set_message(tr("detail.error_title"))

    def _set_state(self, state: str) -> None:
        self._state = state
        self.state_stack.setCurrentIndex(_STATE_INDEX[state])

    def _populate_projects(self, projects: list[Project]) -> None:
        self._projects = list(projects)
        self.projects_section.set_projects(self._projects)
        is_root_repo = any(p.relative_path == "." for p in self._projects)
        self.projects_section.set_can_add(self._scope is not None and not is_root_repo)
        needs_onboard = bool(self._projects) and self._has_projects_to_onboard(self._projects)
        self.projects_section.set_can_onboard(needs_onboard)
        # One-click onboard and one-click update are mutually exclusive: while any
        # repository still needs onboarding, the update action stays hidden.
        outdated = [] if needs_onboard else self._upcoming_upgrades(self._projects)
        latest = ""
        if outdated:
            try:
                latest = str(self._upgrade_service.current_version() or "").strip()
            except Exception:  # noqa: BLE001 - hint is best-effort
                latest = ""
        first = outdated[0] if outdated else None
        self.projects_section.set_upgrade_hint(
            available=bool(outdated),
            latest=latest,
            installed=str(first.hek_version or "") if first is not None else latest,
            count=len(outdated),
        )

    def _upcoming_upgrades(self, projects: list[Project]) -> list[Project]:
        outdated: list[Project] = []
        for project in projects:
            if not str(project.hek_version or "").strip():
                continue
            try:
                if self._upgrade_service.upgrade_available(project):
                    outdated.append(project)
            except Exception:  # noqa: BLE001 - best-effort availability check
                continue
        return outdated

    def _has_projects_to_onboard(self, projects: list[Project]) -> bool:
        return any(not str(project.hek_version or "").strip() for project in projects)

    def _open_onboard_all(self) -> None:
        if self._scope is None or not self._projects:
            return
        if self._onboard_wizard is not None:
            self._onboard_wizard.raise_()
            self._onboard_wizard.activateWindow()
            return
        projects = list(self._scope.projects) or list(self._projects)
        if not projects:
            return
        primary_path = self._scope.primary.path if self._scope.primary is not None else ""
        primary = next(
            (project for project in projects if project.path == primary_path),
            projects[0],
        )
        wizard = OnboardingWizard(
            self,
            self._scope.workspace,
            primary,
            self._onboarding_service,
            terminal_session_factory=self._terminal_session_factory,
            projects=projects,
            desktop_request_service=self._desktop_request_service,
        )
        wizard.finished.connect(
            lambda _result, w=wizard: self._on_onboard_wizard_finished(w)
        )
        self._onboard_wizard = wizard
        wizard.open()

    def _on_onboard_wizard_finished(self, wizard: OnboardingWizard) -> None:
        if wizard is self._onboard_wizard:
            self._onboard_wizard = None
        applied = wizard.applied
        wizard.deleteLater()
        if applied:
            self.navigator.status(tr("onboarding.workspace_completed"), 6000)
            self._retry()

    def _open_upgrade_hint(self) -> None:
        if self._workspace is None:
            return
        if self._upgrade_dialog is not None:
            self._upgrade_dialog.raise_()
            self._upgrade_dialog.activateWindow()
            return
        outdated = self._upcoming_upgrades(self._projects)
        if not outdated:
            return
        project = outdated[0]
        dialog = UpgradeDialog(
            self,
            project,
            self._upgrade_service,
            mode="upgrade",
            terminal_session_factory=self._terminal_session_factory,
            workspace_language=(
                self._workspace.agent_language if self._workspace is not None else ""
            ),
            desktop_request_service=self._desktop_request_service,
            workspace_id=self._workspace.workspace_id if self._workspace is not None else "",
        )
        dialog.finished.connect(lambda _result, d=dialog: self._on_upgrade_hint_finished(d))
        self._upgrade_dialog = dialog
        dialog.open()

    def _on_upgrade_hint_finished(self, dialog: UpgradeDialog) -> None:
        if dialog is self._upgrade_dialog:
            self._upgrade_dialog = None
        applied = dialog.applied
        dialog.deleteLater()
        if applied:
            self._retry()

    def _event_roots(self) -> list[str] | None:
        if self._state != "ready" or self._scope is None:
            return None
        return list(self._scope.project_paths)

    def _request_roots(self) -> list[str]:
        if self._state != "ready" or self._scope is None:
            return []
        return list(self._scope.project_paths)

    def _open_project(self, project_path: str) -> None:
        if not self._workspace_id or not project_path:
            return
        self.navigator.go(
            PageKey.PROJECT_DETAIL,
            workspace_id=self._workspace_id,
            project_path=project_path,
        )

    def _open_requirement(self, requirement_id: str) -> None:
        if not self._workspace_id or not requirement_id:
            return
        self.navigator.go(
            PageKey.REQUIREMENT_DETAIL,
            workspace_id=self._workspace_id,
            requirement_id=requirement_id,
        )

    def _open_requirement_create(self) -> None:
        if not self._workspace_id:
            return
        self.navigator.go(
            PageKey.REQUIREMENT_CREATE, workspace_id=self._workspace_id
        )

    # ── workspace board ───────────────────────────────────────────────────
    def _open_board(self) -> None:
        if self._scope is None:
            return
        self._board_controller.open(
            self._scope.workspace_id, self._scope.workspace.name
        )

    # ── workspace settings dialog ─────────────────────────────────────────
    def _open_workspace_settings(self) -> None:
        if self._scope is None:
            return
        self._workspace_settings_controller.open(self._scope.workspace_id)

    def _on_workspace_settings_changed(self) -> None:
        if self._workspace_id:
            self._retry()

    # ── workspace details dialog ──────────────────────────────────────────
    def _details_values(self) -> dict[str, str]:
        if self._scope is None:
            return {}
        workspace = self._scope.workspace
        return {
            "detail.field_name": workspace.name,
            "detail.field_path": workspace.path or "-",
            "detail.field_owner": workspace.owner or "-",
            "detail.field_created": format_display_time(workspace.created_at),
        }

    def _open_details(self) -> None:
        if self._scope is None:
            return
        if self._details_dialog is not None:
            self._details_dialog.raise_()
            self._details_dialog.activateWindow()
            return
        dialog = DetailsDialog(
            self,
            title_key="detail.info_button",
            field_keys=[
                "detail.field_name",
                "detail.field_path",
                "detail.field_owner",
                "detail.field_created",
            ],
            object_name="workspaceDetailsDialog",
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

    def _open_git_for_project(self, project_path: str) -> None:
        if not project_path:
            return
        self._git_controller.open(project_path, Path(project_path).name)

    # ── approval configuration ────────────────────────────────────────────
    def _open_approval_config(self, project_root: str) -> None:
        if not project_root:
            return
        self._approval_config_controller.open(
            str(project_root), Path(str(project_root)).name
        )

    def _on_approval_config_closed(self) -> None:
        if self._state == "ready":
            self._request_flow.resume()

    # ── add project (member) flow ─────────────────────────────────────────
    @staticmethod
    def _member_errors(payload: object) -> str:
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
        if self._scope is None:
            return
        if any(project.relative_path == "." for project in self._scope.projects):
            return
        if self._add_member_dialog is not None:
            self._add_member_dialog.raise_()
            self._add_member_dialog.activateWindow()
            return
        dialog = AddMemberDialog(self)
        dialog.plan_requested.connect(self._plan_add_member)
        dialog.confirm_requested.connect(self._apply_add_member)
        dialog.finished.connect(lambda _result, d=dialog: self._on_add_member_closed(d))
        self._add_member_dialog = dialog
        self._member_plan_id = ""
        self._member_plan_path = ""
        dialog.open()

    def _on_add_member_closed(self, dialog: AddMemberDialog) -> None:
        if self._add_member_dialog is dialog:
            self._add_member_dialog = None
        self._member_plan_id = ""
        self._member_plan_path = ""
        self._member_seq += 1
        self._member_apply_seq += 1
        dialog.deleteLater()

    def _close_add_member_dialog(self) -> None:
        dialog = self._add_member_dialog
        self._add_member_dialog = None
        self._member_plan_id = ""
        self._member_plan_path = ""
        self._member_seq += 1
        self._member_apply_seq += 1
        if dialog is None:
            return
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass

    def _plan_add_member(self, path: str) -> None:
        dialog = self._add_member_dialog
        if dialog is None or self._scope is None:
            return
        dialog.set_busy(True)
        self._member_seq += 1
        seq = self._member_seq
        workspace_id = self._scope.workspace_id
        submit(
            seq,
            lambda: self._membership_service.plan_add(workspace_id, path),
            self._member_plan_signals,
        )

    def _on_member_plan_failed(self, seq: int, error: object) -> None:
        if seq != self._member_seq or self._add_member_dialog is None:
            return
        self._add_member_dialog.set_busy(False)
        self._add_member_dialog.set_error(str(error) or tr("common.unknown_error"))

    def _on_member_plan_finished(self, seq: int, payload: object) -> None:
        if seq != self._member_seq or self._add_member_dialog is None:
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
            self._member_plan_id = plan_id
            self._member_plan_path = path
            unit_id = str(payload.get("unit_id") or Path(path).name)
            workspace_name = self._scope.workspace.name if self._scope else ""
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
            self._start_member_onboarding(path, prefill)
            return
        dialog.set_busy(False)
        dialog.set_error(self._member_errors(payload))

    def _start_member_onboarding(self, path: str, prefill: dict) -> None:
        scope = self._scope
        if scope is None:
            return
        resolved = str(Path(path).resolve())
        project = Project(
            name=Path(resolved).name,
            path=resolved,
            relative_path=Path(resolved).name,
            hek_version=None,
        )
        wizard = OnboardingWizard(
            self,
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
        wizard.finished.connect(
            lambda _result, w=wizard: self._on_member_wizard_finished(w)
        )
        self._member_wizard = wizard
        wizard.open()

    def _on_member_wizard_finished(self, wizard: OnboardingWizard) -> None:
        if wizard is self._member_wizard:
            self._member_wizard = None
        applied = wizard.applied
        wizard.deleteLater()
        if applied:
            self.navigator.status(tr("detail.add_project_success"), 6000)
            self._retry()

    def _apply_add_member(self) -> None:
        dialog = self._add_member_dialog
        if (
            dialog is None
            or self._scope is None
            or not self._member_plan_id
            or not self._member_plan_path
        ):
            return
        dialog.set_busy(True)
        self._member_apply_seq += 1
        seq = self._member_apply_seq
        workspace_id = self._scope.workspace_id
        plan_id = self._member_plan_id
        path = self._member_plan_path
        submit(
            seq,
            lambda: self._membership_service.apply_add(workspace_id, path, plan_id),
            self._member_apply_signals,
        )

    def _on_member_apply_failed(self, seq: int, error: object) -> None:
        if seq != self._member_apply_seq or self._add_member_dialog is None:
            return
        self._add_member_dialog.set_busy(False)
        self._add_member_dialog.set_error(str(error) or tr("common.unknown_error"))

    def _on_member_apply_finished(self, seq: int, payload: object) -> None:
        if seq != self._member_apply_seq or self._add_member_dialog is None:
            return
        dialog = self._add_member_dialog
        if not isinstance(payload, dict):
            dialog.set_error(tr("detail.invalid_data"))
            return
        status = str(payload.get("status") or "")
        if status not in ("ok", "preview"):
            dialog.set_busy(False)
            dialog.set_error(self._member_errors(payload))
            self._member_plan_id = ""
            self._member_plan_path = ""
            return
        self._member_plan_id = ""
        self._member_plan_path = ""
        dialog.accept()
        self.navigator.status(tr("detail.add_project_success"), 6000)
        self._retry()

    # ── events / desktop requests / onboarding ────────────────────────────
    def _on_project_events(self, events: list[dict]) -> None:
        if self._state != "ready" or self._wizard is not None:
            return
        if self._git_controller.dialog is not None or self._board_controller.dialog is not None:
            return
        if any(
            isinstance(event, dict)
            and event.get("type") in ("project.updated", "onboarding.applied", "agent.normalized")
            for event in events
        ):
            self._retry()

    def _on_desktop_request_completed(
        self, request: dict[str, object], _result: dict[str, object]
    ) -> None:
        operation = str(request.get("operation") or "")
        if operation == "onboarding.install":
            self.navigator.status(tr("desktop_request.completed_install"), 6000)
            self._retry()
        elif operation == "agent.normalize":
            self.navigator.status(tr("desktop_request.completed_agent_normalize"), 6000)
            self._retry()
        else:
            self.navigator.status(tr("desktop_request.completed_approval"), 6000)
            self.lifecycle_view.set_result(
                tr("desktop_request.completed_approval"), error=False
            )
            self._lifecycle_controller.refresh_quiet()

    def _scope_for_request(self, workspace_id: str) -> WorkspaceScope | None:
        if self._scope is not None and (
            not workspace_id or self._scope.workspace_id == workspace_id
        ):
            return self._scope
        if workspace_id:
            return self._scope_service.load(workspace_id)
        return self._scope

    def _start_onboarding_from_request(self, request: object) -> None:
        if not isinstance(request, dict) or self._scope is None:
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
                    root or self._workspace.path,
                    request_id,
                    "failed",
                    error=f"workspace not found: {workspace_id} ({exc})",
                )
            self._request_flow.resume()
            self.navigator.status(tr("desktop_request.failed", error=str(exc)), 6000)
            return
        if scope is None:
            self._request_flow.resume()
            return
        projects = list(scope.projects)
        target = scope.project_for_path(root) if root else None
        if target is None:
            target = next(
                (p for p in projects if root and _norm(p.path) == _norm(root)),
                None,
            )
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
            self,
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
            lambda _result, w=wizard, req=dict(request): self._on_request_wizard_finished(
                w, req
            )
        )
        self._request_flow.pause()
        self._wizard = wizard
        wizard.open()

    def _on_request_wizard_finished(
        self, wizard: OnboardingWizard, request: dict[str, object]
    ) -> None:
        if wizard is self._wizard:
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
                    root,
                    request_id,
                    "rejected",
                    error="cancelled in onboarding wizard",
                )
        self._request_flow.resume()
        if applied:
            self.navigator.status(tr("desktop_request.completed_install"), 6000)
            self._retry()

    def _show_error(self, error_text: str | None) -> None:
        message = error_text or tr("common.unknown_error")
        self.error_state.set_message(tr("detail.error", error=message))

    # ── loading ───────────────────────────────────────────────────────────
    def _on_load_finished(self, seq: int, payload: object) -> None:
        if seq != self._request_seq:
            return  # stale response: a newer request superseded this one
        if not isinstance(payload, WorkspaceScope):
            self._on_load_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        scope = payload
        self._scope = scope
        self._workspace = scope.workspace
        self._last_error = None
        self.header.set_titles(scope.workspace.name, tr("detail.subtitle"))
        self._populate_projects(list(scope.projects))
        self._refresh_details_dialog()
        initialized = scope.lifecycle_root is not None
        self.lifecycle_card.setVisible(initialized)
        if initialized:
            self._lifecycle_controller.start(scope)
        else:
            self._lifecycle_controller.stop()
        self._set_state("ready")
        self._request_flow.start()
        self._events.start()

    def _on_load_failed(self, seq: int, error: object) -> None:
        if seq != self._request_seq:
            return
        if isinstance(error, WorkspaceNotFound):
            message = (
                tr("error.not_found_id", id=self._workspace_id)
                if self._workspace_id
                else tr("error.not_found")
            )
            if self._startup_restore:
                # Startup restore falls back to the workspace home silently.
                self.navigator.go(PageKey.WORKSPACE_LIST)
            else:
                self.navigator.go(PageKey.WORKSPACE_LIST)
                self.navigator.status(message, 6000)
            return
        self._last_error = str(error) or None
        self._show_error(self._last_error)
        self._set_state("error")

    def _retry(self) -> None:
        if self._workspace_id:
            self.set_workspace(self._workspace_id, startup_restore=self._startup_restore)

    def _switch_workspace(self) -> None:
        self.navigator.go(PageKey.WORKSPACE_LIST)
