"""Controller for the workspace chat page and automatic HEK preflight.

Selecting a workspace navigates to :class:`WorkspaceChatPage`. Before the chat
is enabled, every project in the workspace scope is preflighted by
:class:`PreflightService`: migrations, onboarding, kit upgrades, repairs and
agent configuration normalization run automatically when needed. The chat is
only bound/enabled after the preflight succeeds.

Manual HEK maintenance/configuration dialogs were intentionally removed.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.onboarding.wizard import OnboardingWizard
from ..i18n import tr
from ..services.conversation_store import ConversationStore
from ..services.desktop_request_service import DesktopRequestService
from ..services.onboarding_service import OnboardingService
from ..services.preflight_service import PreflightService
from ..services.scope_service import WorkspaceScope, WorkspaceScopeService
from ..services.workspace_binding_service import WorkspaceBindingService
from ..services.workspace_service import WorkspaceNotFound, WorkspaceService
from ..ui.project_events import ProjectEventHub
from .request_flow import PendingRequestFlow
from .workspace_chat_controller import WorkspaceChatController
from .workspace_chat_page import WorkspaceChatPage


class ProjectHubController(QObject):
    """Loads a workspace scope, runs auto preflight and owns workspace chat."""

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
        desktop_request_service: DesktopRequestService | None = None,
        conversation_store: ConversationStore | None = None,
        preflight_service: PreflightService | None = None,
        workspace_page: WorkspaceChatPage | None = None,
    ) -> None:
        super().__init__(parent_widget)
        self._parent = parent_widget
        if workspace_page is None:
            navigator = getattr(parent_widget, "navigator", None)
            workspace_page = WorkspaceChatPage(navigator, parent_widget)  # type: ignore[arg-type]
        self._page = workspace_page
        self._page.refresh_requested.connect(self.reload)
        self._page.project_changed.connect(self._on_project_changed)
        self._page.settings_requested.connect(self.settings_requested.emit)
        self._workspace_service = workspace_service
        self._binding_service = workspace_binding_service or WorkspaceBindingService()
        self._scope_service = scope_service or WorkspaceScopeService(
            workspace_service, self._binding_service
        )
        self._onboarding_service = onboarding_service or OnboardingService()
        self._desktop_request_service = desktop_request_service or DesktopRequestService()
        self._conversation_store = conversation_store
        self._preflight_service = preflight_service or PreflightService()

        self._chat: WorkspaceChatController | None = None
        self._scope: WorkspaceScope | None = None
        self._workspace_id = ""
        self._selected_path = ""
        self._request_seq = 0
        self._wizard: OnboardingWizard | None = None
        self._last_preflight: dict[str, Any] = {}

        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_load_finished)
        self._load_signals.failed.connect(self._on_load_failed)

        self._events: ProjectEventHub | None = None
        self._request_flow: PendingRequestFlow | None = None

    # ── accessors ─────────────────────────────────────────────────────────
    @property
    def page(self) -> WorkspaceChatPage:
        return self._page

    @property
    def dialog(self) -> WorkspaceChatPage | None:
        """Compatibility alias: active page while a workspace is open."""
        return self._page if self._workspace_id else None

    @property
    def is_open(self) -> bool:
        return bool(self._workspace_id)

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
    def preflight_result(self) -> dict[str, Any]:
        return dict(self._last_preflight)

    # ── page lifecycle ────────────────────────────────────────────────────
    def open(self, workspace_id: str) -> None:
        key = str(workspace_id or "").strip()
        if not key:
            return
        if self._workspace_id == key:
            return
        self.close()
        self._workspace_id = key
        self._selected_path = ""
        page = self._page
        page.reset_state()
        self._events = ProjectEventHub(page, self._event_roots)
        self._events.subscribe(self._on_project_events)
        self._request_flow = PendingRequestFlow(
            page,
            self._desktop_request_service,
            self._request_roots,
            self._on_desktop_request_completed,
            events=self._events,
        )
        self._request_flow.onboarding_requested.connect(self._start_onboarding_from_request)
        self._chat = WorkspaceChatController(
            page,
            page,
            conversation_store=self._conversation_store,
            desktop_request_service=self._desktop_request_service,
        )
        self._load_scope()

    def close(self) -> None:
        if (
            not self._workspace_id
            and self._chat is None
            and self._request_flow is None
            and self._events is None
            and self._scope is None
        ):
            return
        page = self._page
        self._workspace_id = ""
        self._request_seq += 1
        if self._chat is not None:
            try:
                self._chat.close()
            finally:
                self._chat.setParent(None)
                self._chat.deleteLater()
                self._chat = None
        self._close_child_dialogs()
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
        self._selected_path = ""
        self._last_preflight = {}
        page.reset_state()

    def _close_child_dialogs(self) -> None:
        wizard = self._wizard
        self._wizard = None
        if wizard is not None:
            try:
                wizard.blockSignals(True)
                wizard.reject()
                wizard.blockSignals(False)
                wizard.deleteLater()
            except RuntimeError:
                pass

    # ── loading / auto preflight ──────────────────────────────────────────
    def reload(self) -> None:
        self._load_scope()

    def _load_scope(self) -> None:
        dialog = self._page
        if dialog is None or not self._workspace_id:
            return
        self._request_seq += 1
        seq = self._request_seq
        dialog.set_loading(tr("preflight.checking"))
        workspace_id = self._workspace_id

        def work() -> dict[str, Any]:
            scope = self._scope_service.load(workspace_id)
            results: dict[str, dict[str, Any]] = {}
            errors: list[str] = []
            updated = False
            for project in scope.projects:
                try:
                    outcome = self._preflight_service.run(
                        project.path,
                        workspace_id=scope.workspace.workspace_id,
                    )
                except Exception as exc:  # noqa: BLE001 - surface as preflight error
                    outcome = {
                        "status": "error",
                        "updated": False,
                        "steps": [],
                        "errors": [str(exc) or "preflight failed"],
                    }
                if not isinstance(outcome, dict):
                    outcome = {
                        "status": "error",
                        "updated": False,
                        "steps": [],
                        "errors": ["invalid preflight result"],
                    }
                results[project.path] = dict(outcome)
                status = str(outcome.get("status") or "ok")
                if status != "ok":
                    messages = outcome.get("errors")
                    detail = (
                        "; ".join(str(item) for item in messages if str(item).strip())
                        if isinstance(messages, list)
                        else ""
                    ) or str(outcome.get("error_code") or "preflight failed")
                    errors.append(f"{Path(project.path).name}: {detail}")
                updated = updated or bool(outcome.get("updated"))
            if updated and not errors:
                scope = self._scope_service.load(workspace_id)
            return {
                "scope": scope,
                "preflight": results,
                "preflight_errors": errors,
                "updated": updated,
            }

        submit(seq, work, self._load_signals)

    def _on_load_finished(self, seq: int, payload: object) -> None:
        dialog = self._page
        if dialog is None or seq != self._request_seq:
            return
        if not isinstance(payload, dict) or not isinstance(
            payload.get("scope"), WorkspaceScope
        ):
            dialog.set_error(tr("detail.invalid_data"))
            return
        scope: WorkspaceScope = payload["scope"]
        self._last_preflight = dict(payload.get("preflight") or {})
        errors = [
            str(item)
            for item in (payload.get("preflight_errors") or [])
            if str(item).strip()
        ]
        if errors:
            self._scope = None
            dialog.set_error(tr("preflight.failed", error="; ".join(errors)))
            return
        self._scope = scope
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
        self._update_selected_status()
        if self._chat is not None:
            self._chat.bind(scope, self._selected_path)
        if self._events is not None:
            self._events.start()
        if self._request_flow is not None:
            self._request_flow.start()
        if bool(payload.get("updated")):
            self.status_message.emit(tr("preflight.updated"), 6000)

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
        dialog = self._page
        if dialog is None or seq != self._request_seq:
            return
        if isinstance(error, WorkspaceNotFound):
            message = tr("error.not_found_id", id=self._workspace_id)
        else:
            message = tr("hub.error", error=str(error) or tr("common.unknown_error"))
        dialog.set_error(message)

    def _on_project_changed(self, path: str) -> None:
        self._selected_path = str(path or "")
        self._load_scope()

    def _selected_project(self):
        scope = self._scope
        if scope is None:
            return None
        path = self._selected_path
        if not path and self._page is not None:
            path = self._page.current_project_path()
        return scope.project_for_path(path)

    def _update_selected_status(self) -> None:
        dialog = self._page
        scope = self._scope
        if dialog is None or scope is None:
            return
        project = self._selected_project()
        dialog.set_project_status(
            hek_version=project.hek_version if project is not None else None,
            upgrade_available=False,
            migration_required=False,
            has_project=project is not None,
        )

    def _action_parent(self):
        return self._page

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
        if self._page is None:
            return
        if self._chat is not None:
            for event in events:
                if isinstance(event, dict) and event.get("type") == "agent.reply":
                    try:
                        self._chat.agent.handle_event(event)
                    except Exception:  # noqa: BLE001 - reply sync is best-effort
                        pass
        if self._wizard is not None:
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
