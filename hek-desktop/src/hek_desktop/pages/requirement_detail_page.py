"""Requirement detail page: the working area for one requirement.

Entered from a requirement row on the workspace overview requirement list via
``Navigator.go(PageKey.REQUIREMENT_DETAIL, workspace_id=..., requirement_id=...)``.
It owns the requirement detail view and lifecycle operations (validate, gates,
archive, approve) for that requirement; the workspace overview stays an
overview of projects and requirements.
"""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QStackedWidget, QVBoxLayout, QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.lifecycle import AgentDock, RequirementDetailView
from ..components.page_header import PageHeader
from ..components.state_views import ErrorState, LoadingState
from ..i18n import tr
from ..navigation import Navigator, PageKey
from ..services.approval_config_service import ApprovalConfigService
from ..services.desktop_request_service import DesktopRequestService
from ..services.lifecycle_service import LifecycleService
from ..services.scope_service import WorkspaceScope, WorkspaceScopeService
from ..services.workspace_service import WorkspaceNotFound, WorkspaceService
from ..ui.project_events import ProjectEventHub
from ..ui.style import apply_style, make_icon_button
from .approval_config_controller import ApprovalConfigController
from .base_page import Page
from .lifecycle_controller import RequirementDetailController

_STATE_INDEX = {"loading": 0, "ready": 1, "error": 2}


class RequirementDetailPage(Page):
    def __init__(
        self,
        navigator: Navigator,
        workspace_service: WorkspaceService,
        *,
        lifecycle_service: LifecycleService | None = None,
        desktop_request_service: DesktopRequestService | None = None,
        scope_service: WorkspaceScopeService | None = None,
        terminal_session_factory: object | None = None,
        approval_config_service: ApprovalConfigService | None = None,
    ) -> None:
        super().__init__(navigator)
        self.setObjectName("page")
        self._workspace_service = workspace_service
        self._scope_service = scope_service or WorkspaceScopeService(workspace_service)
        self._lifecycle_service = lifecycle_service or LifecycleService()
        self._desktop_request_service = (
            desktop_request_service or DesktopRequestService()
        )
        self._approval_config_service = (
            approval_config_service or ApprovalConfigService()
        )
        self._terminal_session_factory = terminal_session_factory
        self._request_seq = 0
        self._workspace_id = ""
        self._requirement_id = ""
        self._handoff_summary = ""
        self._scope: WorkspaceScope | None = None
        self._state = "loading"
        self._last_error: str | None = None

        self._signals = AsyncTaskSignals(self)
        self._signals.finished.connect(self._on_scope_finished)
        self._signals.failed.connect(self._on_scope_failed)

        self._build_ui()
        apply_style(self)

        self._events = ProjectEventHub(self, self._event_roots)
        self._approval_config_controller = ApprovalConfigController(
            self, self._approval_config_service
        )
        self._controller = RequirementDetailController(
            self,
            self.detail_view,
            self._lifecycle_service,
            lambda: self._scope,
            self._requirement_id,
            self._desktop_request_service,
            events=self._events,
            agent_dock=self.agent_dock,
            terminal_session_factory=self._terminal_session_factory,
        )
        self._controller.configure_approvers_requested.connect(
            self._open_approval_config
        )
        self._approval_config_controller.closed.connect(
            self._on_approval_config_closed
        )
        self._controller.loaded.connect(self._on_requirement_loaded)
        self._controller.archived.connect(self._on_requirement_archived)
        self.requirement_detail_view = self.detail_view
        self.lifecycle_view = self.detail_view
        self.lifecycle_controller = self._controller

    # ── layout (composition) ──────────────────────────────────────────────
    def _build_ui(self) -> None:
        self.back_button = make_icon_button(
            "arrow_back",
            tr("lifecycle.detail.back"),
            self._back_to_workspace,
            parent=self,
            object_name="requirementBackButton",
        )
        self.refresh_button = make_icon_button(
            "refresh",
            tr("lifecycle.detail.refresh"),
            self._refresh,
            parent=self,
            object_name="requirementRefreshButton",
        )
        self.header = PageHeader(self, spacing=8)
        self.header.set_titles(tr("lifecycle.detail.page_title"), "")
        self.header.add_action(self.back_button)
        self.header.add_action(self.refresh_button)
        self.title_label = self.header.title_label
        self.subtitle_label = self.header.subtitle_label

        self.loading_state = LoadingState(tr("lifecycle.detail.loading"), self)
        self._ready_state = self._build_ready_state()
        self.error_state = ErrorState(
            tr("lifecycle.error_title"),
            tr("common.retry"),
            self,
            retry_object_name="requirementDetailRetryButton",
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
        layout = QHBoxLayout(widget)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(12)
        self.detail_view = RequirementDetailView(widget)
        self.agent_dock = AgentDock(widget)
        layout.addWidget(self.detail_view, 3)
        layout.addWidget(self.agent_dock, 2)
        return widget

    # ── accessors ─────────────────────────────────────────────────────────
    @property
    def state(self) -> str:
        return self._state

    @property
    def workspace_id(self) -> str:
        return self._workspace_id

    @property
    def requirement_id(self) -> str:
        return self._requirement_id

    @property
    def scope(self) -> WorkspaceScope | None:
        return self._scope

    # ── lifecycle ─────────────────────────────────────────────────────────
    def on_enter(
        self,
        workspace_id: str | None = None,
        requirement_id: str | None = None,
        handoff_summary: str | None = None,
        **_kwargs: object,
    ) -> None:
        if not workspace_id:
            self.navigator.go(PageKey.WORKSPACE_LIST)
            self.navigator.status(tr("detail.no_workspace"), 5000)
            return
        if not requirement_id:
            self.navigator.go(PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace_id)
            return
        self.set_requirement(
            str(workspace_id),
            str(requirement_id),
            handoff_summary=handoff_summary,
        )

    def on_leave(self) -> None:
        self._clear()

    def set_requirement(
        self,
        workspace_id: str,
        requirement_id: str,
        *,
        handoff_summary: str | None = None,
    ) -> None:
        self._workspace_id = str(workspace_id)
        self._requirement_id = str(requirement_id)
        self._clear()
        self._requirement_id = str(requirement_id)
        self._handoff_summary = str(handoff_summary or "").strip()
        self._controller.set_handoff(self._handoff_summary)
        self._set_state("loading")
        self._request_seq += 1
        seq = self._request_seq
        submit(seq, lambda: self._load_scope(self._workspace_id), self._signals)

    def _load_scope(self, workspace_id: str) -> WorkspaceScope:
        return self._scope_service.load(workspace_id)

    def _open_approval_config(self, project_root: str, project_name: str) -> None:
        if not project_root:
            return
        self._approval_config_controller.open(project_root, project_name)

    def _on_approval_config_closed(self) -> None:
        if self._state == "ready":
            self._controller.resume_approval()

    def _clear(self) -> None:
        self._request_seq += 1
        self._controller.stop()
        self._approval_config_controller.close()
        self._events.stop()
        self._scope = None
        self._last_error = None
        self.agent_dock.clear_events()
        self.agent_dock.set_status("idle")
        self.header.set_titles(tr("lifecycle.detail.page_title"), "")
        self.error_state.set_message(tr("lifecycle.error_title"))

    def _set_state(self, state: str) -> None:
        self._state = state
        self.state_stack.setCurrentIndex(_STATE_INDEX[state])

    def _event_roots(self) -> list[str] | None:
        if self._state != "ready" or self._scope is None:
            return None
        return list(self._scope.project_paths)

    def _refresh(self) -> None:
        if self._state == "ready":
            self._controller.reload()
        elif self._workspace_id and self._requirement_id:
            self._retry()

    def _retry(self) -> None:
        if self._workspace_id and self._requirement_id:
            self.set_requirement(
                self._workspace_id,
                self._requirement_id,
                handoff_summary=self._handoff_summary,
            )

    def _back_to_workspace(self) -> None:
        if self._workspace_id:
            self.navigator.go(
                PageKey.WORKSPACE_OVERVIEW, workspace_id=self._workspace_id
            )
        else:
            self.navigator.go(PageKey.WORKSPACE_LIST)

    def _on_requirement_loaded(self, requirement_id: str) -> None:
        self.subtitle_label.setText(requirement_id)
        self.agent_dock.set_context(requirement_id)

    def _on_requirement_archived(self, requirement_id: str) -> None:
        workspace_id = self._workspace_id
        self.navigator.status(
            tr("lifecycle.result_archived", change_id=requirement_id), 5000
        )
        if workspace_id:
            self.navigator.go(
                PageKey.WORKSPACE_OVERVIEW, workspace_id=workspace_id
            )

    def _show_error(self, error_text: str | None) -> None:
        message = error_text or tr("common.unknown_error")
        self.error_state.set_message(tr("lifecycle.error", error=message))

    # ── loading ───────────────────────────────────────────────────────────
    def _on_scope_finished(self, seq: int, payload: object) -> None:
        if seq != self._request_seq:
            return
        if not isinstance(payload, WorkspaceScope):
            self._on_scope_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        self._scope = payload
        self._last_error = None
        self.header.set_titles(
            tr("lifecycle.detail.page_title"), self._requirement_id
        )
        self._controller.start(payload, self._requirement_id)
        self._set_state("ready")
        self._events.start()

    def _on_scope_failed(self, seq: int, error: object) -> None:
        if seq != self._request_seq:
            return
        if isinstance(error, WorkspaceNotFound):
            message = (
                tr("error.not_found_id", id=self._workspace_id)
                if self._workspace_id
                else tr("error.not_found")
            )
            self.navigator.go(PageKey.WORKSPACE_LIST)
            self.navigator.status(message, 6000)
            return
        self._last_error = str(error) or None
        self._show_error(self._last_error)
        self._set_state("error")

    def retranslate(self, *_args: object) -> None:
        self.header.set_titles(
            tr("lifecycle.detail.page_title"),
            self._requirement_id if self.state == "ready" else "",
        )
        self.back_button.setToolTip(tr("lifecycle.detail.back"))
        self.back_button.setAccessibleName(tr("lifecycle.detail.back"))
        self.refresh_button.setToolTip(tr("lifecycle.detail.refresh"))
        self.refresh_button.setAccessibleName(tr("lifecycle.detail.refresh"))
        self.loading_state.set_text(tr("lifecycle.detail.loading"))
        self.detail_view.retranslate()
        self.error_state.set_retry_text(tr("common.retry"))
        if self._state == "error":
            self._show_error(self._last_error)
        else:
            self.error_state.set_message(tr("lifecycle.error_title"))
