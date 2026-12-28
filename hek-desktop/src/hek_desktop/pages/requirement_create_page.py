"""Requirement creation page: pre-creation discussion and draft confirmation."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from ..async_task import AsyncTaskSignals, submit
from ..components.confirm_dialog import ConfirmDialog
from ..components.lifecycle import (
    AgentDock,
    RequirementDraftForm,
    RequirementDraftProposalCard,
)
from ..components.page_header import PageHeader
from ..components.state_views import ErrorState, LoadingState
from ..i18n import tr
from ..navigation import Navigator, PageKey
from ..services.desktop_request_service import DesktopRequestService
from ..services.lifecycle_service import LifecycleService
from ..services.requirement_draft_store import RequirementDraftStore
from ..services.scope_service import WorkspaceScope, WorkspaceScopeService
from ..services.workspace_service import WorkspaceNotFound, WorkspaceService
from ..theme import M3
from ..ui.style import apply_style, make_button, make_icon_button, make_label, set_label_color
from .base_page import Page
from .requirement_create_controller import RequirementCreateController

_STATE_INDEX = {"loading": 0, "ready": 1, "error": 2}


class RequirementCreatePage(Page):
    def __init__(
        self,
        navigator: Navigator,
        workspace_service: WorkspaceService,
        *,
        lifecycle_service: LifecycleService | None = None,
        desktop_request_service: DesktopRequestService | None = None,
        scope_service: WorkspaceScopeService | None = None,
        terminal_session_factory: object | None = None,
        draft_store: RequirementDraftStore | None = None,
    ) -> None:
        super().__init__(navigator)
        self.setObjectName("page")
        self._workspace_service = workspace_service
        self._scope_service = scope_service or WorkspaceScopeService(workspace_service)
        self._lifecycle_service = lifecycle_service or LifecycleService()
        self._desktop_request_service = (
            desktop_request_service or DesktopRequestService()
        )
        self._terminal_session_factory = terminal_session_factory
        self._draft_store = draft_store
        self._workspace_id = ""
        self._workspace_name = ""
        self._scope: WorkspaceScope | None = None
        self._state = "loading"
        self._last_error: str | None = None
        self._preview: dict | None = None
        self._request_seq = 0
        self._discard_dialog: ConfirmDialog | None = None

        self._signals = AsyncTaskSignals(self)
        self._signals.finished.connect(self._on_scope_finished)
        self._signals.failed.connect(self._on_scope_failed)

        self._build_ui()
        apply_style(self)
        self._controller = RequirementCreateController(
            self,
            self.draft_form,
            self.agent_dock,
            self.proposal_card,
            self._lifecycle_service,
            self._desktop_request_service,
            self._terminal_session_factory,
            draft_store=self._draft_store,
        )
        self.create_controller = self._controller
        self.lifecycle_controller = self._controller

        self.create_button.clicked.connect(self._controller.create)
        self.draft_form.changed.connect(self._on_form_changed)
        self._controller.busy_changed.connect(self._on_busy_changed)
        self._controller.message.connect(self._on_message)
        self._controller.preview_changed.connect(self._on_preview)
        self._controller.created.connect(self._on_created)
        self._controller.discarded.connect(self._on_discarded)

    # ── layout ────────────────────────────────────────────────────────────
    def _build_ui(self) -> None:
        self.back_button = make_icon_button(
            "arrow_back",
            tr("lifecycle.discuss.back"),
            self._back_to_workspace,
            parent=self,
            object_name="requirementCreateBackButton",
        )
        self.header = PageHeader(self, spacing=8)
        self.header.set_titles(tr("lifecycle.discuss.page_title"), "")
        self.header.add_action(self.back_button)
        self.title_label = self.header.title_label
        self.subtitle_label = self.header.subtitle_label

        self.loading_state = LoadingState(tr("lifecycle.discuss.loading"), self)
        self._ready_state = self._build_ready_state()
        self.error_state = ErrorState(
            tr("lifecycle.error_title"),
            tr("common.retry"),
            self,
            retry_object_name="requirementCreateRetryButton",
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

        scroll = QScrollArea(widget)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        left = QWidget(scroll)
        left_layout = QVBoxLayout(left)
        left_layout.setContentsMargins(0, 0, 8, 0)
        left_layout.setSpacing(10)

        self.draft_form = RequirementDraftForm(left)
        self.proposal_card = RequirementDraftProposalCard(left)
        self.preview_label = make_label(
            "", "body_small", color=M3["on_surface_variant"], parent=left, wrap=True
        )
        self.preview_label.setVisible(False)
        self.result_label = make_label("", "body_medium", parent=left, wrap=True)
        self.result_label.setVisible(False)
        actions = QHBoxLayout()
        actions.setContentsMargins(0, 0, 0, 0)
        actions.setSpacing(8)
        self.discard_button = make_button(
            "",
            "outlined",
            self._confirm_discard,
            parent=left,
            object_name="requirementDraftDiscardButton",
        )
        self.create_button = make_button(
            "",
            "primary",
            None,
            parent=left,
            object_name="requirementDraftCreateButton",
        )
        actions.addStretch(1)
        actions.addWidget(self.discard_button)
        actions.addWidget(self.create_button)

        left_layout.addWidget(self.draft_form)
        left_layout.addWidget(self.proposal_card)
        left_layout.addWidget(self.preview_label)
        left_layout.addWidget(self.result_label)
        left_layout.addLayout(actions)
        left_layout.addStretch(1)
        scroll.setWidget(left)

        self.agent_dock = AgentDock(widget)
        layout.addWidget(scroll, 3)
        layout.addWidget(self.agent_dock, 2)
        return widget

    # ── accessors ─────────────────────────────────────────────────────────
    @property
    def state(self) -> str:
        return self._state

    @property
    def workspace_id(self) -> str:
        return self._workspace_id

    # ── lifecycle ─────────────────────────────────────────────────────────
    def on_enter(self, workspace_id: str | None = None, **_kwargs: object) -> None:
        if not workspace_id:
            self.navigator.go(PageKey.WORKSPACE_LIST)
            self.navigator.status(tr("detail.no_workspace"), 5000)
            return
        self.set_workspace(str(workspace_id))

    def on_leave(self) -> None:
        self._close_discard_dialog()
        self._request_seq += 1
        self._controller.stop(save=True)

    def set_workspace(self, workspace_id: str) -> None:
        self._workspace_id = str(workspace_id)
        self._request_seq += 1
        seq = self._request_seq
        self._state = "loading"
        self._set_state("loading")
        self._request_seq = seq
        submit(seq, lambda: self._scope_service.load(self._workspace_id), self._signals)

    def _load_scope(self, workspace_id: str) -> WorkspaceScope:
        return self._scope_service.load(workspace_id)

    def _set_state(self, state: str) -> None:
        self._state = state
        self.state_stack.setCurrentIndex(_STATE_INDEX[state])
        self._sync_buttons()

    def _on_scope_finished(self, seq: int, payload: object) -> None:
        if seq != self._request_seq:
            return
        if not isinstance(payload, WorkspaceScope):
            self._on_scope_failed(seq, RuntimeError(tr("detail.invalid_data")))
            return
        self._scope = payload
        self._last_error = None
        self._workspace_name = payload.workspace.name
        self.header.set_titles(tr("lifecycle.discuss.page_title"), self._workspace_name)
        self._controller.start(payload)
        self._on_preview(None)
        self._on_message(tr("lifecycle.draft.local_only"), False)
        self._set_state("ready")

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

    def _retry(self) -> None:
        if self._workspace_id:
            self.set_workspace(self._workspace_id)

    def _back_to_workspace(self) -> None:
        if self._workspace_id:
            self.navigator.go(
                PageKey.WORKSPACE_OVERVIEW, workspace_id=self._workspace_id
            )
        else:
            self.navigator.go(PageKey.WORKSPACE_LIST)

    # ── interactions ──────────────────────────────────────────────────────
    def _on_form_changed(self) -> None:
        self._sync_buttons()

    def _on_busy_changed(self, _busy: bool) -> None:
        self._sync_buttons()

    def _sync_buttons(self) -> None:
        ready = self._state == "ready" and self._controller is not None
        busy = bool(self._controller.busy) if ready else False
        self.create_button.setEnabled(
            ready and not busy and self.draft_form.is_valid()
        )
        self.discard_button.setEnabled(ready and not busy)
        self.draft_form.set_busy(busy)
        self.create_button.setText(
            tr("lifecycle.draft.creating") if busy else tr("lifecycle.draft.create")
        )

    def _on_message(self, text: str, error: bool) -> None:
        message = str(text or "")
        self.result_label.setText(message)
        self.result_label.setVisible(bool(message))
        set_label_color(self.result_label, M3["error"] if error else M3["on_surface_variant"])

    def _on_preview(self, preview: object) -> None:
        if not isinstance(preview, dict) or preview.get("status") != "ok":
            self._preview = None
            self.preview_label.setVisible(False)
            self.preview_label.setText("")
            return
        self._preview = dict(preview)
        self._render_preview()

    def _render_preview(self) -> None:
        preview = self._preview
        if not preview:
            self.preview_label.setVisible(False)
            return
        lines = [tr("lifecycle.draft.preview_title")]
        mode = str(preview.get("mode") or "single")
        schema = str(preview.get("effective_schema") or "")
        if mode == "multi":
            members = preview.get("member_changes")
            members = members if isinstance(members, list) else []
            lines.append(
                tr(
                    "lifecycle.draft.preview_multi",
                    count=len(members),
                    schema=schema,
                )
            )
            for item in members:
                if isinstance(item, dict):
                    lines.append(
                        tr(
                            "lifecycle.draft.preview_member",
                            unit_id=str(item.get("unit_id") or ""),
                            change_id=str(item.get("change_id") or ""),
                        )
                    )
        else:
            lines.append(tr("lifecycle.draft.preview_single", schema=schema))
        self.preview_label.setText("\n".join(lines))
        self.preview_label.setVisible(True)

    def _confirm_discard(self) -> None:
        if self._controller.busy:
            return
        self._close_discard_dialog()
        dialog = ConfirmDialog(
            self,
            title_key="lifecycle.draft.discard_confirm_title",
            message_key="lifecycle.draft.discard_confirm_message",
            confirm_key="lifecycle.draft.discard",
            busy_key="lifecycle.draft.discard",
            danger=True,
        )
        dialog.confirmed.connect(self._controller.discard)
        dialog.finished.connect(lambda _result, d=dialog: self._on_discard_dialog_closed(d))
        self._discard_dialog = dialog
        dialog.open()

    def _on_discard_dialog_closed(self, dialog: ConfirmDialog) -> None:
        if self._discard_dialog is dialog:
            self._discard_dialog = None
        dialog.deleteLater()

    def _close_discard_dialog(self) -> None:
        dialog = self._discard_dialog
        if dialog is None:
            return
        try:
            dialog.blockSignals(True)
            dialog.reject()
            dialog.blockSignals(False)
            dialog.deleteLater()
        except RuntimeError:
            pass
        self._discard_dialog = None

    def _on_created(self, requirement_id: str, handoff_summary: str) -> None:
        self._set_state("ready")
        self._sync_buttons()
        self.navigator.status(
            tr("lifecycle.result_created", change_id=requirement_id), 5000
        )
        self.navigator.go(
            PageKey.REQUIREMENT_DETAIL,
            workspace_id=self._workspace_id,
            requirement_id=requirement_id,
            handoff_summary=handoff_summary,
        )

    def _on_discarded(self) -> None:
        self._on_preview(None)
        self._sync_buttons()
        self.navigator.go(
            PageKey.WORKSPACE_OVERVIEW, workspace_id=self._workspace_id
        )

    # ── i18n / errors ─────────────────────────────────────────────────────
    def _show_error(self, error_text: str | None) -> None:
        message = error_text or tr("common.unknown_error")
        self.error_state.set_message(tr("lifecycle.error", error=message))

    def retranslate(self, *_args: object) -> None:
        self.header.set_titles(
            tr("lifecycle.discuss.page_title"),
            self._workspace_name if self.state == "ready" else "",
        )
        self.back_button.setToolTip(tr("lifecycle.discuss.back"))
        self.back_button.setAccessibleName(tr("lifecycle.discuss.back"))
        self.loading_state.set_text(tr("lifecycle.discuss.loading"))
        self.draft_form.retranslate()
        self.agent_dock.retranslate()
        self.proposal_card.retranslate()
        self.discard_button.setText(tr("lifecycle.draft.discard"))
        self.create_button.setText(
            tr("lifecycle.draft.creating")
            if self._controller.busy
            else tr("lifecycle.draft.create")
        )
        self.error_state.set_retry_text(tr("common.retry"))
        self._render_preview()
        if self._state == "error":
            self._show_error(self._last_error)
        else:
            self.error_state.set_message(tr("lifecycle.error_title"))


__all__ = ["RequirementCreatePage"]
