"""Home page: choose a local project directory or reopen a recent project.

Selecting a project opens the project operations hub dialog; the home page no
longer blocks on environment installation. Environment tags remain visible as
non-blocking status information.
"""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QStackedWidget,
    QVBoxLayout,
)

from ..async_task import AsyncTaskSignals, submit
from ..components.agent_environment_tags import AgentEnvironmentTags
from ..components.confirm_dialog import ConfirmDialog
from ..components.page_header import PageHeader
from ..components.runtime_environment_tags import RuntimeEnvironmentTags
from ..components.state_views import EmptyState, ErrorState, LoadingState
from ..components.window_title_bar import TITLE_BAR_ICON_SIZE
from ..components.workspace_row import WorkspaceRow
from ..i18n import tr
from ..navigation import Navigator
from ..services.workspace_binding_service import WorkspaceBindingService
from ..services.workspace_service import (
    NAME_MAX_LENGTH,
    Workspace,
    WorkspaceService,
)
from ..ui.style import apply_style, make_icon_button
from ..ui.widgets import FitListWidget
from .base_page import Page

_STATE_INDEX = {"loading": 0, "empty": 1, "error": 2, "ready": 3}


class WorkspaceListPage(Page):
    project_requested = Signal(str)

    def __init__(
        self,
        navigator: Navigator,
        workspace_service: WorkspaceService,
        workspace_binding_service: WorkspaceBindingService | None = None,
        *,
        directory_picker: Callable[[], str] | None = None,
    ) -> None:
        super().__init__(navigator)
        self.setObjectName("page")
        self._service = workspace_service
        self._binding_service = workspace_binding_service or WorkspaceBindingService()
        self.directory_picker = directory_picker
        self._last_directory = ""
        self._request_seq = 0
        self._create_seq = 0
        self._state = "loading"
        self._workspaces: list[Workspace] = []
        self._submitting_create = False
        self._pending_project_open = ""
        self._delete_dialog: ConfirmDialog | None = None
        self._pending_delete_id = ""
        self._delete_seq = 0
        self._deleting = False
        self._last_error: str | None = None

        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_load_finished)
        self._load_signals.failed.connect(self._on_load_failed)
        self._create_signals = AsyncTaskSignals(self)
        self._create_signals.finished.connect(self._on_create_finished)
        self._create_signals.failed.connect(self._on_create_failed)
        self._delete_signals = AsyncTaskSignals(self)
        self._delete_signals.finished.connect(self._on_delete_finished)
        self._delete_signals.failed.connect(self._on_delete_failed)

        self._build_ui()
        self.runtime_tags.state_changed.connect(self._update_actions)
        apply_style(self)

    # ── layout (composition) ──────────────────────────────────────────────
    def _build_ui(self) -> None:
        self.select_project_button = make_icon_button(
            "folder_open",
            tr("list.new"),
            self._choose_project,
            parent=self,
            object_name="projectSelectButton",
            icon_size=TITLE_BAR_ICON_SIZE,
        )
        self.select_project_button.setAccessibleName(tr("list.new"))
        self.new_button = self.select_project_button
        self.settings_button = make_icon_button(
            "tune",
            tr("settings.title"),
            self.navigator.open_settings,
            parent=self,
            object_name="settingsButton",
            icon_size=TITLE_BAR_ICON_SIZE,
        )
        self.header = PageHeader(self, spacing=12)
        self.header.set_titles(tr("list.title"), tr("list.subtitle"))
        self.title_label = self.header.title_label
        self.subtitle_label = self.header.subtitle_label

        self.loading_state = LoadingState(tr("list.loading"), self)
        self.empty_state = EmptyState(
            tr("list.empty_title"),
            tr("list.empty_hint"),
            action_text=tr("list.new"),
            action_object_name="workspaceEmptyCreateButton",
            parent=self,
        )
        self.empty_state.action_requested.connect(self._choose_project)
        self.error_state = ErrorState(
            tr("list.error_title"),
            tr("common.retry"),
            self,
            retry_object_name="workspaceListRetryButton",
        )
        self.error_state.retry_requested.connect(self.refresh)

        self.list_widget = FitListWidget(self)
        self.list_widget.setObjectName("workspaceList")
        self.list_widget.setSpacing(6)
        self.list_widget.setFrameShape(QFrame.Shape.NoFrame)
        self.list_widget.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list_widget.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.list_widget.itemDoubleClicked.connect(self._on_item_double_clicked)

        self.state_stack = QStackedWidget(self)
        self.state_stack.addWidget(self.loading_state)
        self.state_stack.addWidget(self.empty_state)
        self.state_stack.addWidget(self.error_state)
        self.state_stack.addWidget(self.list_widget)

        self.runtime_tags = RuntimeEnvironmentTags(self)
        self.runtime_tags.setObjectName("runtimeEnvironmentTags")
        self.agent_tags = AgentEnvironmentTags(self)
        self.agent_tags.setObjectName("agentEnvironmentTags")
        bottom_bar = QHBoxLayout()
        bottom_bar.setContentsMargins(0, 0, 0, 0)
        bottom_bar.setSpacing(12)
        bottom_bar.addWidget(self.runtime_tags, 0, Qt.AlignmentFlag.AlignBottom)
        bottom_bar.addStretch(1)
        bottom_bar.addWidget(self.agent_tags, 0, Qt.AlignmentFlag.AlignBottom)

        root = QVBoxLayout(self)
        root.setContentsMargins(24, 24, 24, 24)
        root.setSpacing(16)
        root.addWidget(self.header)
        root.addWidget(self.state_stack, 1)
        root.addLayout(bottom_bar)

        # Aliases for callers/tests.
        self.loading_label = self.loading_state.label
        self.empty_title_label = self.empty_state.title_label
        self.empty_hint_label = self.empty_state.hint_label
        self.empty_create_button = self.empty_state.action_button
        self.error_label = self.error_state.message_label
        self.retry_button = self.error_state.retry_button
        self._update_actions()

    def title_bar_actions(self) -> list[QWidget]:
        """Actions hosted in the window title bar next to window controls."""
        return [self.new_button, self.settings_button]

    # ── lifecycle ─────────────────────────────────────────────────────────
    @property
    def state(self) -> str:
        return self._state

    @property
    def workspaces(self) -> list[Workspace]:
        return list(self._workspaces)

    def on_enter(self, **_kwargs: object) -> None:
        self.refresh()

    def on_leave(self) -> None:
        self._request_seq += 1
        self._dismiss_delete_dialog()

    def retranslate(self, *_args: object) -> None:
        self.header.set_titles(tr("list.title"), tr("list.subtitle"))
        self.new_button.setToolTip(tr("list.new"))
        self.new_button.setAccessibleName(tr("list.new"))
        self.settings_button.setToolTip(tr("settings.title"))
        self.loading_state.set_text(tr("list.loading"))
        self.empty_state.set_title(tr("list.empty_title"))
        self.empty_state.set_hint(tr("list.empty_hint"))
        self.empty_state.set_action_text(tr("list.new"))
        self.error_state.set_retry_text(tr("common.retry"))
        if self._state == "error":
            self._show_error(self._last_error)
        else:
            self.error_state.set_message(tr("list.error_title"))
        for index in range(self.list_widget.count()):
            row = self.list_widget.itemWidget(self.list_widget.item(index))
            if row is not None and hasattr(row, "retranslate"):
                row.retranslate()

    def _show_error(self, error_text: str | None) -> None:
        message = error_text or tr("common.unknown_error")
        self.error_state.set_message(tr("list.error", error=message))

    def refresh(self) -> None:
        self._request_seq += 1
        seq = self._request_seq
        self._last_error = None
        self._set_state("loading")
        submit(seq, self._service.list_workspaces, self._load_signals)

    def _set_state(self, state: str) -> None:
        self._state = state
        self.state_stack.setCurrentIndex(_STATE_INDEX[state])
        self._update_actions()

    def _update_actions(self) -> None:
        ready = self._state in ("ready", "empty")
        self.new_button.setEnabled(ready and not self._submitting_create)
        self.empty_create_button.setEnabled(
            self._state == "empty" and not self._submitting_create
        )
        self.list_widget.setEnabled(self._state != "loading" and not self._submitting_create)

    # ── loading ───────────────────────────────────────────────────────────
    def _on_load_finished(self, seq: int, payload: object) -> None:
        if seq != self._request_seq:
            return  # stale response
        self._workspaces = list(payload) if isinstance(payload, list) else []
        self._populate(self._workspaces)
        self._set_state("ready" if self._workspaces else "empty")

    def _on_load_failed(self, seq: int, error: object) -> None:
        if seq != self._request_seq:
            return
        self._last_error = str(error) or None
        self._show_error(self._last_error)
        self._set_state("error")

    def _populate(self, workspaces: list[Workspace]) -> None:
        self.list_widget.clear()
        for workspace in workspaces:
            item = QListWidgetItem()
            item.setData(Qt.ItemDataRole.UserRole, workspace.workspace_id)
            item.setSizeHint(QSize(0, 80))
            self.list_widget.addItem(item)
            row = WorkspaceRow(workspace, self.list_widget)
            row.enter_requested.connect(lambda wid=workspace.workspace_id: self._enter(wid))
            row.delete_requested.connect(
                lambda wid=workspace.workspace_id, name=workspace.name: self._open_delete_dialog(wid, name)
            )
            self.list_widget.setItemWidget(item, row)
        self.list_widget.fit_items()

    def _on_item_double_clicked(self, item: QListWidgetItem) -> None:
        workspace_id = item.data(Qt.ItemDataRole.UserRole)
        if workspace_id:
            self._enter(str(workspace_id))

    def _enter(self, workspace_id: str) -> None:
        if not workspace_id or self._state == "loading":
            return
        self.project_requested.emit(workspace_id)

    # ── project selection ─────────────────────────────────────────────────
    def _pick_directory(self) -> str:
        if self.directory_picker is not None:
            return str(self.directory_picker() or "")
        initial = self._last_directory
        if not initial and self._workspaces:
            initial = self._workspaces[0].path
        return QFileDialog.getExistingDirectory(
            self, tr("list.select_title"), initial or str(Path.home())
        )

    def _choose_project(self) -> None:
        if self._state == "loading" or self._submitting_create:
            return
        raw = self._pick_directory()
        if not raw:
            return
        try:
            resolved = str(Path(raw).expanduser().resolve())
        except (OSError, ValueError):
            self.navigator.status(tr("list.create_failed", error=raw), 6000)
            return
        if not Path(resolved).is_dir():
            self.navigator.status(tr("list.create_failed", error=resolved), 6000)
            return
        self._last_directory = resolved
        normalized = os.path.normcase(os.path.normpath(resolved))
        for workspace in self._workspaces:
            try:
                candidate = os.path.normcase(os.path.normpath(workspace.path))
            except (TypeError, ValueError):
                continue
            if candidate == normalized:
                self.project_requested.emit(workspace.workspace_id)
                return
        name = self._unique_workspace_name(Path(resolved).name or "project")
        self._submitting_create = True
        self._update_actions()
        self.navigator.status(tr("list.creating_project"), 6000)
        self._create_seq += 1
        seq = self._create_seq
        submit(
            seq,
            lambda: self._service.create_workspace(name, resolved),
            self._create_signals,
        )

    def _unique_workspace_name(self, base: str) -> str:
        cleaned = (base or "project").strip() or "project"
        cleaned = cleaned[:NAME_MAX_LENGTH]
        existing = {workspace.name.casefold() for workspace in self._workspaces}
        candidate = cleaned
        suffix = 2
        while candidate.casefold() in existing:
            tail = f"-{suffix}"
            candidate = f"{cleaned[: NAME_MAX_LENGTH - len(tail)]}{tail}"
            suffix += 1
        return candidate

    def _on_create_finished(self, seq: int, payload: object) -> None:
        if seq != self._create_seq:
            return
        self._submitting_create = False
        if not isinstance(payload, Workspace):
            self._update_actions()
            return
        self._pending_project_open = payload.workspace_id
        self.refresh()
        self.project_requested.emit(payload.workspace_id)

    def _on_create_failed(self, seq: int, error: object) -> None:
        if seq != self._create_seq:
            return
        self._submitting_create = False
        self._update_actions()
        self.navigator.status(
            tr("list.create_failed", error=str(error) or tr("common.unknown_error")),
            6000,
        )

    # ── delete ────────────────────────────────────────────────────────────
    def _open_delete_dialog(self, workspace_id: str, name: str) -> None:
        if not workspace_id or self._state == "loading":
            return
        if self._delete_dialog is not None:
            self._delete_dialog.raise_()
            self._delete_dialog.activateWindow()
            return
        dialog = ConfirmDialog(
            self,
            title_key="delete.title",
            message_key="delete.message",
            message_kwargs={"name": name},
            confirm_key="common.delete",
            busy_key="common.deleting",
            checkbox_key="delete.remove_directory",
        )
        self._delete_dialog = dialog
        self._pending_delete_id = workspace_id
        dialog.confirmed.connect(self._confirm_delete)
        dialog.finished.connect(self._on_delete_dialog_finished)
        dialog.open()

    def _confirm_delete(self) -> None:
        if self._delete_dialog is None or self._deleting or not self._pending_delete_id:
            return
        self._deleting = True
        self._delete_seq += 1
        seq = self._delete_seq
        workspace_id = self._pending_delete_id
        delete_directory = self._delete_dialog.is_checked
        self._delete_dialog.set_submitting(True)
        submit(
            seq,
            lambda: self._service.delete_workspace(
                workspace_id, delete_directory=delete_directory
            ),
            self._delete_signals,
        )

    def _on_delete_finished(self, seq: int, _payload: object) -> None:
        if seq != self._delete_seq or self._delete_dialog is None:
            return
        self._deleting = False
        deleted_id = self._pending_delete_id
        dialog = self._delete_dialog
        dialog.set_submitting(False)
        dialog.accept()
        if deleted_id:
            try:
                self._binding_service.remove_binding(deleted_id)
            except Exception:  # noqa: BLE001 - best-effort cleanup
                pass
        self.refresh()

    def _on_delete_failed(self, seq: int, error: object) -> None:
        if seq != self._delete_seq or self._delete_dialog is None:
            return
        self._deleting = False
        self._delete_dialog.set_submitting(False)
        message = str(error) or tr("common.unknown_error")
        self._delete_dialog.set_error(tr("delete.failed", error=message))

    def _on_delete_dialog_finished(self, _result: int) -> None:
        dialog = self._delete_dialog
        self._delete_dialog = None
        self._pending_delete_id = ""
        self._deleting = False
        self._delete_seq += 1
        if dialog is not None:
            dialog.deleteLater()

    def _dismiss_delete_dialog(self) -> None:
        dialog = self._delete_dialog
        if dialog is None:
            return
        self._delete_seq += 1
        self._deleting = False
        dialog.reject()
