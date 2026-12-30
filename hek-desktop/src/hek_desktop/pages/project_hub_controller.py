"""Controller for the workbench page and automatic HEK preflight.

The application opens directly into the workbench with no home page. On startup
the last active workspace (or the first known workspace) is loaded, and every
project in its scope is preflighted by :class:`PreflightService`. Conversations
are global and grouped by working project; creating or selecting a conversation
activates its working project and runs preflight on demand.
"""

from __future__ import annotations

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QWidget

from ..async_task import AsyncTaskSignals, submit
from ..components.onboarding.wizard import OnboardingWizard
from ..i18n import tr
from ..services.conversation_store import ConversationStore, default_conversation_root
from ..services.desktop_request_service import DesktopRequestService
from ..services.onboarding_service import OnboardingService
from ..services.preflight_service import PreflightService
from ..services.scope_service import WorkspaceScope, WorkspaceScopeService
from ..services.workspace_binding_service import WorkspaceBindingService
from ..services.workspace_service import (
    NAME_MAX_LENGTH,
    Workspace,
    WorkspaceNotFound,
    WorkspaceService,
)
from ..ui.project_events import ProjectEventHub
from .request_flow import PendingRequestFlow
from .workspace_chat_controller import WorkspaceChatController
from .workspace_chat_page import WorkspaceChatPage


class ProjectHubController(QObject):
    """Loads workspace scopes, runs auto preflight and owns workbench chat."""

    status_message = Signal(str, int)
    settings_requested = Signal()
    workspace_changed = Signal(str)
    skills_changed = Signal()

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
        self._page.refresh_requested.connect(self.refresh)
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
        self._startup_workspace_id = ""
        self._selected_path = ""
        self._request_seq = 0
        self._wizard: OnboardingWizard | None = None
        self._last_preflight: dict[str, Any] = {}
        self._preflight_cache: dict[str, dict[str, Any]] = {}
        self._preflight_succeeded = False
        self._request_force_preflight = False
        self._runtime_started = False

        self._scope_signals = AsyncTaskSignals(self)
        self._scope_signals.finished.connect(self._on_scope_loaded)
        self._scope_signals.failed.connect(self._on_scope_failed)
        self._load_signals = AsyncTaskSignals(self)
        self._load_signals.finished.connect(self._on_load_finished)
        self._load_signals.failed.connect(self._on_load_failed)
        self._create_seq = 0
        self._create_signals = AsyncTaskSignals(self)
        self._create_signals.finished.connect(self._on_create_finished)
        self._create_signals.failed.connect(self._on_create_failed)

        self._events: ProjectEventHub | None = None
        self._request_flow: PendingRequestFlow | None = None

    # ── accessors ─────────────────────────────────────────────────────────
    @property
    def page(self) -> WorkspaceChatPage:
        return self._page

    @property
    def dialog(self) -> WorkspaceChatPage | None:
        """Compatibility alias: the always-visible workbench page."""
        return self._page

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
    def startup(self, initial_workspace_id: str = "") -> None:
        """Open the workbench immediately and bind the initial workspace."""
        self._startup_workspace_id = str(initial_workspace_id or "").strip()
        if self._chat is None:
            self._chat = WorkspaceChatController(
                self._page,
                self._page,
                conversation_store=self._conversation_store,
                desktop_request_service=self._desktop_request_service,
                default_workspace_provider=self.default_workspace_info,
            )
            self._chat.status_message.connect(self.status_message.emit)
            self._chat.agent_selected.connect(self._on_chat_agent_selected)
            self._chat.project_directory_selected.connect(
                self._on_chat_directory_selected
            )
            self._chat.active_project_changed.connect(self._on_active_project_changed)
            self._chat.skills_changed.connect(self.skills_changed.emit)
        self._refresh_project_options()
        self._chat.show_active()
        workspaces = self._safe_list_workspaces()
        chosen = next(
            (
                item.workspace_id
                for item in workspaces
                if item.workspace_id == str(initial_workspace_id or "").strip()
            ),
            "",
        )
        if not chosen and workspaces:
            chosen = workspaces[0].workspace_id
        if len(workspaces) == 1 and not self._chat.active_project_path():
            only = workspaces[0]
            self._chat.set_active_project(
                only.path,
                name=only.name,
                workspace_id=only.workspace_id,
                emit_change=False,
            )
        if chosen:
            self.open(chosen)
        else:
            self._update_selected_status()

    def open(self, workspace_id: str) -> None:
        key = str(workspace_id or "").strip()
        if not key or self._workspace_id == key:
            return
        self.close_scope()
        self._workspace_id = key
        self._selected_path = ""
        self._preflight_succeeded = False
        self._runtime_started = False
        page = self._page
        self._events = ProjectEventHub(page, self._event_roots)
        self._events.subscribe(self._on_project_events)
        self._request_flow = PendingRequestFlow(
            page,
            self._desktop_request_service,
            self._request_roots,
            self._on_desktop_request_completed,
            events=self._events,
        )
        self._request_flow.onboarding_requested.connect(
            self._start_onboarding_from_request
        )
        self.workspace_changed.emit(key)
        self._load_scope()

    def close_scope(self) -> None:
        """Stop workspace-scoped runtime without discarding global conversations."""
        self._workspace_id = ""
        self._request_seq += 1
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
        self._preflight_succeeded = False
        self._runtime_started = False

    def close(self) -> None:
        self.close_scope()
        self._close_child_dialogs()
        if self._chat is not None:
            try:
                self._chat.close()
            finally:
                self._chat.setParent(None)
                self._chat.deleteLater()
                self._chat = None
        self._page.reset_state()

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

    # ── project selection ─────────────────────────────────────────────────
    def _safe_list_workspaces(self) -> list[Workspace]:
        try:
            return list(self._workspace_service.list_workspaces())
        except Exception:  # noqa: BLE001 - never block the workbench on store errors
            return list(getattr(self._scope, "projects", ()) or [])

    def _all_project_options(self) -> list[dict[str, str]]:
        options: list[dict[str, str]] = []
        for item in self._safe_list_workspaces():
            options.append(
                {
                    "name": item.name,
                    "path": item.path,
                    "workspace_id": item.workspace_id,
                }
            )
        scope = self._scope
        if scope is not None:
            for project in scope.projects:
                options.append(
                    {
                        "name": project.name,
                        "path": project.path,
                        "workspace_id": scope.workspace_id,
                    }
                )
        return options

    def knowledge_target_options(self) -> list[dict[str, str]]:
        """Deduplicated project/workspace roots for workspace knowledge."""
        result: list[dict[str, str]] = []
        seen: set[str] = set()
        for item in self._all_project_options():
            path = str(item.get("path") or "").strip()
            if not path:
                continue
            key = os.path.normcase(os.path.normpath(path))
            if key in seen:
                continue
            seen.add(key)
            result.append(
                {
                    "path": path,
                    "name": str(item.get("name") or Path(path).name or path),
                    "workspace_id": str(item.get("workspace_id") or ""),
                }
            )
        return result

    def _refresh_project_options(self) -> None:
        if self._chat is not None:
            self._chat.set_projects(self._all_project_options())
            self._chat.refresh_default_workspace()

    def default_workspace_info(self) -> dict[str, str]:
        """Resolve the default workspace for conversation creation.

        Prefers the currently bound scope, then the startup/last workspace,
        then the first valid known workspace; when none exists, creates and
        registers a dedicated default workspace directory under the HEK global
        data directory so a conversation can always be created.
        """
        workspaces = self._safe_list_workspaces()
        known = {
            os.path.normcase(os.path.normpath(item.path)): item
            for item in workspaces
            if item.path
        }
        scope = self._scope
        if scope is not None and scope.workspace.path and Path(scope.workspace.path).is_dir():
            return {
                "path": scope.workspace.path,
                "name": scope.workspace.name,
                "workspace_id": scope.workspace_id,
            }
        for key in (self._workspace_id, self._startup_workspace_id):
            match = next(
                (
                    item
                    for item in workspaces
                    if item.workspace_id == key and item.path and Path(item.path).is_dir()
                ),
                None,
            )
            if match is not None:
                return {
                    "path": match.path,
                    "name": match.name,
                    "workspace_id": match.workspace_id,
                }
        for item in workspaces:
            if item.path and Path(item.path).is_dir():
                return {
                    "path": item.path,
                    "name": item.name,
                    "workspace_id": item.workspace_id,
                }
        try:
            root = default_conversation_root().parent / "default-workspace"
            root.mkdir(parents=True, exist_ok=True)
            path = str(root.resolve())
        except OSError:
            return {}
        name = tr("workspace.chat.default_workspace_name")
        key = os.path.normcase(os.path.normpath(path))
        workspace_id = ""
        if key in known:
            workspace_id = known[key].workspace_id
            name = known[key].name or name
        else:
            try:
                created = self._workspace_service.create_workspace(name, path)
                workspace_id = created.workspace_id
            except Exception:  # noqa: BLE001 - best-effort registration
                workspace_id = ""
        return {"path": path, "name": name, "workspace_id": workspace_id}

    @staticmethod
    def _normalize_path(path: str) -> str:
        try:
            return os.path.normcase(os.path.normpath(os.path.abspath(str(path))))
        except (OSError, ValueError):
            return os.path.normcase(str(path))

    def _find_workspace_for_path(self, path: str) -> Workspace | None:
        wanted = self._normalize_path(path)
        for item in self._safe_list_workspaces():
            if item.path and self._normalize_path(item.path) == wanted:
                return item
        return None

    def _unique_workspace_name(self, base: str) -> str:
        cleaned = (base or "project").strip() or "project"
        cleaned = cleaned[:NAME_MAX_LENGTH]
        existing = {
            item.name.casefold() for item in self._safe_list_workspaces()
        }
        candidate = cleaned
        suffix = 2
        while candidate.casefold() in existing:
            tail = f"-{suffix}"
            candidate = f"{cleaned[: NAME_MAX_LENGTH - len(tail)]}{tail}"
            suffix += 1
        return candidate

    def _on_chat_directory_selected(self, path: str) -> None:
        """Register a directory selected inside the new-conversation dialog."""
        self._register_directory(str(path or ""))

    def _register_directory(self, raw: str) -> None:
        """Resolve and register a working directory, then bind the active scope."""
        try:
            resolved = str(Path(raw).expanduser().resolve())
        except (OSError, ValueError):
            self.status_message.emit(
                tr("workspace.chat.project_create_failed", error=raw), 6000
            )
            return
        if not Path(resolved).is_dir():
            self.status_message.emit(
                tr("workspace.chat.project_create_failed", error=resolved), 6000
            )
            return
        target = self._find_workspace_for_path(resolved)
        if target is not None:
            self._on_chat_project_requested(target.path)
            return
        name = self._unique_workspace_name(Path(resolved).name or "project")
        self._create_seq += 1
        seq = self._create_seq
        self.status_message.emit(tr("list.creating_project"), 6000)
        submit(
            seq,
            lambda: self._workspace_service.create_workspace(name, resolved),
            self._create_signals,
        )

    def _on_create_finished(self, seq: int, payload: object) -> None:
        if seq != self._create_seq:
            return
        if not isinstance(payload, Workspace):
            return
        self._refresh_project_options()
        self._on_chat_project_requested(payload.path)

    def _on_create_failed(self, seq: int, error: object) -> None:
        if seq != self._create_seq:
            return
        self.status_message.emit(
            tr(
                "workspace.chat.project_create_failed",
                error=str(error) or tr("common.unknown_error"),
            ),
            6000,
        )

    def _on_chat_project_requested(self, path: str) -> None:
        target_path = str(path or "").strip()
        if not target_path or self._chat is None:
            return
        workspace = self._find_workspace_for_path(target_path)
        if workspace is not None:
            self.open(workspace.workspace_id)
            self.workspace_changed.emit(workspace.workspace_id)
        name = (
            workspace.name
            if workspace is not None
            else self._project_name_in_scope(target_path) or Path(target_path).name
        )
        workspace_id = (
            workspace.workspace_id
            if workspace is not None
            else (self._workspace_id or "")
        )
        self._selected_path = target_path
        self._chat.set_active_project(
            target_path, name=name, workspace_id=workspace_id
        )
        self._update_selected_status()
        self.status_message.emit(
            tr("workspace.chat.project_selected", name=name or target_path), 4000
        )

    def _project_name_in_scope(self, path: str) -> str:
        scope = self._scope
        if scope is None:
            return ""
        normalized = self._normalize_path(path)
        for project in scope.projects:
            if self._normalize_path(project.path) == normalized:
                return str(project.name or "")
        return ""

    def _on_active_project_changed(self, path: str) -> None:
        self._update_selected_status()
        if not path:
            return
        workspace = self._find_workspace_for_path(path)
        if (
            workspace is not None
            and workspace.workspace_id
            and workspace.workspace_id != self._workspace_id
        ):
            self.open(workspace.workspace_id)
            self.workspace_changed.emit(workspace.workspace_id)

    def _on_chat_agent_selected(self, _agent_id: str) -> None:
        """Refresh HEK status/preflight after an agent selection transaction."""
        self.refresh()

    # ── loading / auto preflight ──────────────────────────────────────────
    def refresh(self) -> None:
        """Manual refresh: force HEK preflight/environment loading again."""
        clear = getattr(self._preflight_service, "clear_cache", None)
        if callable(clear):
            clear()
        self._load_scope(force_preflight=True)

    def reload(self) -> None:
        """Internal reload: reuse the session preflight cache when available."""
        self._load_scope()

    def _preflight_key(self, path: str) -> str:
        return self._normalize_path(path)

    def _load_scope(self, *, force_preflight: bool = False) -> None:
        page = self._page
        if page is None or not self._workspace_id:
            return
        self._request_seq += 1
        seq = self._request_seq
        self._request_force_preflight = bool(force_preflight)
        background_refresh = self._scope is not None
        if background_refresh:
            page.set_refreshing(True)
        else:
            page.set_loading()
        workspace_id = self._workspace_id
        submit(
            seq,
            lambda: self._scope_service.load(workspace_id),
            self._scope_signals,
        )

    def _on_scope_loaded(self, seq: int, payload: object) -> None:
        page = self._page
        if page is None or seq != self._request_seq or not self._workspace_id:
            return
        if not isinstance(payload, WorkspaceScope):
            page.set_error(tr("detail.invalid_data"))
            return
        scope = payload
        self._scope = scope
        self._selected_path = (
            self._chat.active_project_path() if self._chat is not None else ""
        )
        if not self._selected_path:
            self._selected_path = (
                scope.primary.path
                if scope.primary is not None
                else (scope.projects[0].path if scope.projects else "")
            )
        self._apply_scope_to_dialog(page)
        self._refresh_project_options()
        if self._chat is not None:
            self._chat.bind(scope, "")
        self._update_selected_status()
        if not self._runtime_started:
            if self._events is not None:
                self._events.start()
            if self._request_flow is not None:
                self._request_flow.start()
            self._runtime_started = True
        self._start_preflight(
            seq,
            scope,
            force_preflight=self._request_force_preflight,
        )

    def _project_agent(self, path: str) -> str:
        chat = self._chat
        if chat is None:
            return ""
        getter = getattr(chat, "agent_for_project", None)
        if callable(getter):
            try:
                return str(getter(path) or "")
            except Exception:  # noqa: BLE001 - best-effort hint for preflight
                return ""
        return ""

    def _publish_project_readiness(self, *, allow_ready: bool = True) -> None:
        chat = self._chat
        if chat is None:
            return
        notify_ready = getattr(chat, "notify_project_ready", None)
        notify_failed = getattr(chat, "notify_project_failed", None)
        for path, outcome in self._last_preflight.items():
            status = str(outcome.get("status") or "ok") if isinstance(outcome, dict) else "error"
            if status == "ok" and allow_ready:
                if callable(notify_ready):
                    notify_ready(str(path))
            elif callable(notify_failed):
                notify_failed(str(path))

    def _on_scope_failed(self, seq: int, error: object) -> None:
        page = self._page
        if page is None or seq != self._request_seq:
            return
        if isinstance(error, WorkspaceNotFound):
            message = tr("error.not_found_id", id=self._workspace_id)
        else:
            message = tr("hub.error", error=str(error) or tr("common.unknown_error"))
        if self._scope is not None:
            page.set_refreshing(False)
            self.status_message.emit(message, 6000)
            return
        page.set_error(message)

    def _start_preflight(
        self,
        seq: int,
        scope: WorkspaceScope,
        *,
        force_preflight: bool,
    ) -> None:
        page = self._page
        if page is None or seq != self._request_seq or not self._workspace_id:
            return
        page.set_refreshing(True)
        workspace_id = self._workspace_id

        def work() -> dict[str, Any]:
            results: dict[str, dict[str, Any]] = {}
            errors: list[str] = []
            updated = False
            projects = list(scope.projects)
            agents = {
                project.path: self._project_agent(project.path)
                for project in projects
            }
            pending: list[tuple[Any, str]] = []
            for project in projects:
                cache_key = self._preflight_key(project.path)
                cached = (
                    None if force_preflight else self._preflight_cache.get(cache_key)
                )
                if cached is not None:
                    results[project.path] = dict(cached)
                else:
                    pending.append((project, cache_key))

            def run_one(item: tuple[Any, str]) -> tuple[str, dict[str, Any]]:
                project, cache_key = item
                try:
                    kwargs: dict[str, Any] = {
                        "workspace_id": scope.workspace.workspace_id
                    }
                    agent = agents.get(project.path, "")
                    if agent:
                        kwargs["agent"] = agent
                    outcome = self._preflight_service.run(project.path, **kwargs)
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
                return project.path, dict(outcome)

            fresh_results: list[tuple[str, str, dict[str, Any]]] = []
            if len(pending) <= 1:
                if pending:
                    path, outcome = run_one(pending[0])
                    fresh_results.append((path, pending[0][1], outcome))
            else:
                workers = min(4, len(pending))
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    futures = [
                        (item[1], pool.submit(run_one, item)) for item in pending
                    ]
                    for cache_key, future in futures:
                        try:
                            path, outcome = future.result()
                        except Exception as exc:  # noqa: BLE001
                            path = ""
                            outcome = {
                                "status": "error",
                                "updated": False,
                                "steps": [],
                                "errors": [str(exc) or "preflight failed"],
                            }
                        if path:
                            fresh_results.append((path, cache_key, outcome))
            for path, cache_key, outcome in fresh_results:
                results[path] = dict(outcome)
                self._preflight_cache[cache_key] = dict(outcome)
                updated = updated or bool(outcome.get("updated"))

            for project in projects:
                outcome = results.get(project.path) or {}
                status = str(outcome.get("status") or "ok")
                if status != "ok":
                    messages = outcome.get("errors")
                    detail = (
                        "; ".join(str(item) for item in messages if str(item).strip())
                        if isinstance(messages, list)
                        else ""
                    ) or str(outcome.get("error_code") or "preflight failed")
                    errors.append(f"{Path(project.path).name}: {detail}")
            new_scope = scope
            if updated and not errors:
                new_scope = self._scope_service.load(workspace_id)
            return {
                "scope": new_scope,
                "preflight": results,
                "preflight_errors": errors,
                "updated": updated,
            }

        submit(seq, work, self._load_signals)

    def _on_load_finished(self, seq: int, payload: object) -> None:
        page = self._page
        if page is None or seq != self._request_seq:
            return
        if not isinstance(payload, dict) or not isinstance(
            payload.get("scope"), WorkspaceScope
        ):
            page.set_error(tr("detail.invalid_data"))
            return
        scope: WorkspaceScope = payload["scope"]
        self._last_preflight = dict(payload.get("preflight") or {})
        errors = [
            str(item)
            for item in (payload.get("preflight_errors") or [])
            if str(item).strip()
        ]
        if errors:
            self._publish_project_readiness(allow_ready=False)
            if self._preflight_succeeded:
                page.set_refreshing(False)
                self.status_message.emit(
                    tr("preflight.failed", error="; ".join(errors)), 6000
                )
                return
            self._scope = None
            page.set_error(tr("preflight.failed", error="; ".join(errors)))
            return
        self._preflight_succeeded = True
        self._scope = scope
        self._selected_path = (
            self._chat.active_project_path() if self._chat is not None else ""
        )
        self._apply_scope_to_dialog(page)
        self._refresh_project_options()
        if self._chat is not None:
            self._chat.bind(scope, "")
        self._publish_project_readiness()
        self._update_selected_status()
        if bool(payload.get("updated")):
            self.status_message.emit(tr("preflight.updated"), 6000)

    def _apply_scope_to_dialog(self, page: Any) -> None:
        scope = self._scope
        if scope is None:
            return
        projects = [
            {"name": project.name, "path": project.path, "hek_version": project.hek_version}
            for project in scope.projects
        ]
        page.set_scope(
            workspace_name=scope.workspace.name,
            workspace_path=scope.workspace.path,
            projects=projects,
            selected_path=self._selected_path,
        )

    def _on_load_failed(self, seq: int, error: object) -> None:
        page = self._page
        if page is None or seq != self._request_seq:
            return
        if isinstance(error, WorkspaceNotFound):
            message = tr("error.not_found_id", id=self._workspace_id)
        else:
            message = tr("hub.error", error=str(error) or tr("common.unknown_error"))
        if self._scope is not None:
            page.set_refreshing(False)
            self.status_message.emit(message, 6000)
            return
        page.set_error(message)

    def _selected_project(self):
        scope = self._scope
        if scope is None:
            return None
        path = (
            self._chat.active_project_path()
            if self._chat is not None
            else self._selected_path
        )
        if not path:
            path = self._selected_path
        return scope.project_for_path(path)

    def _update_selected_status(self) -> None:
        page = self._page
        project = self._selected_project()
        path = (
            self._chat.active_project_path()
            if self._chat is not None
            else self._selected_path
        )
        page.set_project_status(
            hek_version=project.hek_version if project is not None else None,
            upgrade_available=False,
            migration_required=False,
            has_project=bool(path),
            hint="" if path else tr("workspace.chat.select_project_hint"),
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
