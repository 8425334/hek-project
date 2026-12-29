"""Offscreen tests for the V2 desktop shell, pages and boundaries."""

from __future__ import annotations

import inspect
import os
import platform
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - CI without Qt
    QApplication = None  # type: ignore[assignment]

from hek_desktop.services.environment_service import ToolInfo
from hek_desktop.services.workspace_service import (
    WorkspaceError,
    WorkspaceNotFound,
    WorkspaceService,
)


def _wait(predicate, timeout: float = 3.0) -> bool:
    """Pump the Qt event loop until predicate is true or timeout elapses."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.001)
    QApplication.processEvents()
    return bool(predicate())


class SpyService(WorkspaceService):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.calls: list[tuple] = []

    def list_workspaces(self):
        self.calls.append(("list",))
        return super().list_workspaces()

    def get_workspace(self, workspace_id: str):
        self.calls.append(("get", workspace_id))
        return super().get_workspace(workspace_id)


class FlakyListService(WorkspaceService):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.fail = True
        self.list_calls = 0

    def list_workspaces(self):
        self.list_calls += 1
        if self.fail:
            raise WorkspaceError("磁盘读取失败")
        return super().list_workspaces()


class GatedCreateService(WorkspaceService):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.gate = threading.Event()
        self.started = threading.Event()

    def create_workspace(self, name: str, path: str, *, workspace_id: str = "", owner: str = ""):
        self.started.set()
        self.gate.wait(3.0)
        return super().create_workspace(
            name, path, workspace_id=workspace_id, owner=owner
        )


class FakeOnboardingService:
    """Deterministic stand-in for the HEK Core onboarding engine."""

    def __init__(
        self,
        *,
        detect_result: dict | None = None,
        plan_status: str = "preview",
        apply_status: str = "ok",
        rollback_status: str = "ok",
    ) -> None:
        self.detect_result = detect_result
        self.plan_status = plan_status
        self.apply_status = apply_status
        self.rollback_status = rollback_status
        self.calls: list[tuple] = []
        self.params: dict | None = None
        self.checks_clean = False
        self.check_calls = 0
        self.rollback_calls = 0
        self.agent_state_result: dict = {
            "present": False,
            "valid": True,
            "state": None,
            "allowed_next": ["pending"],
            "message": "",
            "errors": [],
        }

    def list_agents(self):
        return [("claude", "Claude Code"), ("codex", "Codex")]

    def detect(self, root):
        self.calls.append(("detect", str(root)))
        if self.detect_result is not None:
            return dict(self.detect_result)
        return {
            "project_root": str(root),
            "state": "fresh",
            "status": "fresh",
            "stacks": {"detected": [{"domain": "backend", "stack": "python"}]},
            "prerequisites": {
                "git": {"available": True},
                "node": {"available": True, "version": "24.0.0"},
                "openspec": {"available": True, "version": "1.12.0"},
            },
            "recommended_actions": ["initialize"],
            "diagnostics": [],
        }

    def plan(self, root, params):
        self.calls.append(("plan", str(root), dict(params)))
        self.params = dict(params)
        if self.plan_status == "blocked":
            return {
                "status": "blocked",
                "blocked": True,
                "plan_id": "plan-blocked",
                "plan": {"actions": [], "errors": ["not a git repository"]},
                "warnings": [],
                "errors": ["not a git repository"],
                "diagnostics": [{"level": "blocked", "message": "not a git repository"}],
            }
        return {
            "status": "preview",
            "blocked": False,
            "plan_id": "plan-123",
            "plan": {
                "actions": [
                    {"kind": "create", "target": ".hek/project/identity.yaml", "reason": "installed asset"},
                    {"kind": "create", "target": ".hek/VERSION", "reason": "installed asset"},
                ],
                "warnings": [],
                "errors": [],
            },
            "warnings": [{"code": "onboarding.preserved", "message": "project facts preserved: none"}],
            "errors": [],
            "diagnostics": [],
        }

    def handoff(self, root, plan_id=None):
        self.calls.append(("handoff", str(root), plan_id))
        return {"prompt": "Fill placeholders and call hek_project_check."}

    def apply(self, root, plan_id):
        self.calls.append(("apply", str(root), plan_id))
        if self.apply_status != "ok":
            return {"status": "error", "errors": ["disk full"], "error_code": "apply.failed"}
        hek_dir = Path(root) / ".hek"
        hek_dir.mkdir(exist_ok=True)
        (hek_dir / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        return {
            "status": "ok",
            "plan_id": plan_id,
            "backup_id": "backup-1",
            "errors": [],
        }

    def rollback(self, root, backup_id):
        self.calls.append(("rollback", str(root), backup_id))
        self.rollback_calls += 1
        if self.rollback_status != "ok":
            return {
                "backup_id": backup_id,
                "results": [
                    {
                        "target": ".hek/VERSION",
                        "action": "removed",
                        "status": "error",
                        "message": "disk locked",
                    }
                ],
            }
        version = Path(root) / ".hek" / "VERSION"
        if version.exists():
            version.unlink()
        return {
            "backup_id": backup_id,
            "results": [
                {"target": ".hek/VERSION", "action": "removed", "status": "ok"}
            ],
        }

    def agent_state(self, root):
        self.calls.append(("agent_state", str(root)))
        return dict(self.agent_state_result)

    def check(self, root):
        self.calls.append(("check", str(root)))
        self.check_calls += 1
        if self.checks_clean:
            return {
                "ok": True,
                "checks": [
                    {"name": "kit-identity", "status": "passed", "message": "installed version 2.0.0"},
                    {"name": "placeholders", "status": "passed", "message": "all placeholders filled"},
                ],
                "placeholders": [],
            }
        return {
            "ok": False,
            "checks": [
                {"name": "kit-identity", "status": "passed", "message": "installed version 2.0.0"},
                {"name": "placeholders", "status": "failed", "message": "1 placeholder"},
            ],
            "placeholders": ["{{project_name}}"],
        }


class FakeAgentDriver:
    """Structured driver stand-in that waits for an explicit finish signal."""

    id = "fake-structured"

    def __init__(
        self,
        *,
        text: str = "Done.",
        finish: bool = False,
        permission_request: object | None = None,
    ) -> None:
        self.text = text
        self.requests: list[object] = []
        self.events: list[object] = []
        self.finish_event = threading.Event()
        if finish:
            self.finish_event.set()
        self.permission_request = permission_request
        self.cancelled = False

    def finish(self, text: str | None = None) -> None:
        if text is not None:
            self.text = text
        self.finish_event.set()

    async def run(self, request, *, emit, request_permission):
        import asyncio

        from hek_core.engine.agent_runtime import AgentEvent, TurnResult

        self.requests.append(request)
        emit(AgentEvent(type="message", text="working", name=request.agent_id))
        if self.permission_request is not None:
            decision = await request_permission(self.permission_request)
            emit(
                AgentEvent(
                    type="status",
                    text=f"permission={'allow' if decision.allowed else 'deny'}",
                )
            )
        while not self.finish_event.is_set():
            await asyncio.sleep(0.01)
            if self.cancelled:
                return TurnResult(stop_reason="cancelled")
        return TurnResult(text=self.text, session_id="agent-session")


class FakeDesktopRequestService:
    """Deterministic stand-in for the Desktop request queue/executor."""

    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.pending: list[dict] = []
        self.user_prompts: list[dict] = []
        self.sessions: dict[str, dict] = {}
        self._session_seq = 0
        self.execute_result: dict = {"status": "ok"}
        self.reject_result: dict = {"status": "rejected"}

    def queue(self, request: dict) -> None:
        self.pending.append(dict(request))

    def _drop(self, request_id: str) -> None:
        self.pending = [item for item in self.pending if item.get("request_id") != request_id]

    def list_pending(self, root):
        self.calls.append(("list", str(root)))
        return [
            dict(item)
            for item in self.pending
            if item.get("status", "pending") == "pending"
        ]

    def execute(self, root, request):
        self.calls.append(("execute", str(root), request.get("request_id")))
        self._drop(str(request.get("request_id") or ""))
        return dict(self.execute_result)

    def reject(self, root, request_id):
        self.calls.append(("reject", str(root), request_id))
        self._drop(str(request_id))
        return dict(self.reject_result)

    def decide(self, project_root, request_id, status, *, result=None, error=None):
        self.calls.append(
            ("decide", str(project_root), request_id, status, result, error)
        )
        self._drop(str(request_id))
        return {"status": status, "request_id": request_id}

    # ── Desktop user prompt session host APIs ─────────────────────────────
    @staticmethod
    def _norm_root(root) -> str:
        return os.path.normcase(str(Path(str(root)).resolve()))

    def create_session(self, project_root, *, kind="terminal", workspace_id=None):
        self._session_seq += 1
        session_id = f"ds-fake-{self._session_seq}"
        token = f"tok-{self._session_seq}"
        record = {
            "schema_version": 1,
            "session_id": session_id,
            "token": token,
            "project_root": str(project_root),
            "workspace_id": workspace_id,
            "kind": kind,
            "created_at": "2026-01-01T00:00:00Z",
            "env": {
                "HEK_DESKTOP_SESSION_ID": session_id,
                "HEK_DESKTOP_SESSION_TOKEN": token,
            },
        }
        self.sessions[session_id] = record
        self.calls.append(("create_session", self._norm_root(project_root), kind))
        return dict(record)

    def end_session(self, session_id):
        record = self.sessions.pop(str(session_id), None)
        if record is None:
            return False
        self.calls.append(("end_session", str(session_id)))
        for prompt in self.user_prompts:
            if (
                prompt.get("session_id") == session_id
                and prompt.get("status") == "pending"
            ):
                prompt["status"] = "cancelled"
                prompt["error"] = "desktop session ended"
        return True

    def list_user_prompts(self, project_root, *, session_id="", status="pending"):
        target = self._norm_root(project_root)
        return [
            dict(item)
            for item in self.user_prompts
            if self._norm_root(item.get("project_root") or "") == target
            and (not session_id or item.get("session_id") == session_id)
            and (status is None or item.get("status") == status)
            and item.get("operation") == "user.prompt"
        ]

    def list_agent_permissions(self, project_root, *, session_id="", status="pending"):
        target = self._norm_root(project_root)
        return [
            dict(item)
            for item in self.user_prompts
            if self._norm_root(item.get("project_root") or "") == target
            and (not session_id or item.get("session_id") == session_id)
            and (status is None or item.get("status") == status)
            and item.get("operation") == "agent.permission"
        ]

    def list_session_prompts(self, project_root, *, session_id="", status="pending"):
        return sorted(
            self.list_user_prompts(project_root, session_id=session_id, status=status)
            + self.list_agent_permissions(
                project_root, session_id=session_id, status=status
            ),
            key=lambda item: (
                str(item.get("created_at") or ""),
                str(item.get("request_id") or ""),
            ),
        )

    def answer_agent_permission(self, project_root, request_id, result):
        if isinstance(result, str):
            normalized = {"kind": "permission", "selected": [result]}
        elif isinstance(result, dict) and result.get("kind") == "permission":
            normalized = dict(result)
        elif isinstance(result, dict) and isinstance(result.get("selected"), list):
            normalized = {
                "kind": "permission",
                "selected": [str(item) for item in result["selected"]],
            }
        else:
            normalized = {"kind": "permission", "selected": []}
        prompt = self._find_prompt(str(request_id))
        if prompt is None or prompt.get("status") != "pending":
            return {
                "status": "error",
                "error_code": "request.not-pending",
                "errors": ["not pending"],
            }
        prompt["status"] = "answered"
        prompt["result"] = normalized
        prompt["decided_by"] = "desktop-gui"
        self.calls.append(
            (
                "answer_agent_permission",
                self._norm_root(project_root),
                str(request_id),
                normalized,
            )
        )
        return dict(prompt)

    def cancel_agent_permission(
        self, project_root, request_id, *, error="permission cancelled by user in HEK Desktop"
    ):
        return self.cancel_user_prompt(project_root, request_id, error=error)

    def expire_agent_permission(
        self, project_root, request_id, *, error="permission expired before user answered"
    ):
        return self.expire_user_prompt(project_root, request_id, error=error)

    def queue_user_prompt(self, request: dict) -> dict:
        entry = dict(request)
        entry.setdefault("operation", "user.prompt")
        entry.setdefault("created_at", "2026-01-01T00:00:00Z")
        entry.setdefault("status", "pending")
        entry.setdefault("project_root", "")
        entry.setdefault("decided_by", None)
        entry.setdefault("error", None)
        entry.setdefault("result", None)
        self.user_prompts.append(entry)
        return entry

    def _find_prompt(self, request_id: str) -> dict | None:
        for item in self.user_prompts:
            if item.get("request_id") == request_id:
                return item
        return None

    def answer_user_prompt(self, project_root, request_id, result):
        prompt = self._find_prompt(str(request_id))
        if prompt is None or prompt.get("status") != "pending":
            return {"status": "error", "error_code": "request.not-pending", "errors": ["not pending"]}
        prompt["status"] = "answered"
        prompt["result"] = dict(result or {})
        prompt["decided_by"] = "desktop-gui"
        self.calls.append(
            ("answer_user_prompt", self._norm_root(project_root), str(request_id), dict(result or {}))
        )
        return dict(prompt)

    def cancel_user_prompt(self, project_root, request_id, *, error="cancelled by user in HEK Desktop"):
        prompt = self._find_prompt(str(request_id))
        if prompt is None or prompt.get("status") != "pending":
            return {"status": "error", "error_code": "request.not-pending", "errors": ["not pending"]}
        prompt["status"] = "cancelled"
        prompt["error"] = error
        prompt["decided_by"] = "desktop-gui"
        self.calls.append(("cancel_user_prompt", self._norm_root(project_root), str(request_id)))
        return dict(prompt)

    def expire_user_prompt(self, project_root, request_id, *, error="prompt expired before user answered"):
        prompt = self._find_prompt(str(request_id))
        if prompt is None or prompt.get("status") != "pending":
            return {"status": "error", "error_code": "request.not-pending", "errors": ["not pending"]}
        prompt["status"] = "expired"
        prompt["error"] = error
        prompt["decided_by"] = "system"
        self.calls.append(("expire_user_prompt", self._norm_root(project_root), str(request_id)))
        return dict(prompt)


class FakePreflightService:
    def __init__(self, handler=None) -> None:
        self.calls: list[tuple[str, str]] = []
        self._handler = handler
        self.default = {
            "status": "ok",
            "updated": False,
            "steps": [],
            "errors": [],
            "diagnostics": [],
        }

    def run(self, project_root, *, workspace_id="", agent=""):
        self.calls.append((str(project_root), str(workspace_id)))
        if self._handler is not None:
            result = self._handler(str(project_root), workspace_id, agent)
        else:
            result = self.default
        return dict(result or self.default)


class FailingDeleteService(WorkspaceService):
    def __init__(self, path: Path) -> None:
        super().__init__(path)
        self.fail = True

    def delete_workspace(self, workspace_id: str, *, delete_directory: bool = False):
        if self.fail:
            raise WorkspaceError("disk locked")
        return super().delete_workspace(workspace_id, delete_directory=delete_directory)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class V2DesktopTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.services.agent_language import set_agent_language
        from hek_desktop.theme import set_theme

        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        set_theme("light")
        self.addCleanup(set_theme, "light")
        set_language("en")
        self.addCleanup(set_language, "en")
        set_agent_language("auto")
        self.addCleanup(set_agent_language, "auto")
        self.fake_tools = [
            ToolInfo("python", "Python", "3.11.8"),
            ToolInfo("node", "Node.js", "22.11.0"),
            ToolInfo("openspec", "OpenSpec", "1.12.0"),
            ToolInfo("core", "HEK Core", "2.0.0"),
            ToolInfo("claude", "Claude Code", "2.0.14"),
            ToolInfo("codex", "Codex", "0.42.0"),
        ]
        tools_patch = patch(
            "hek_desktop.components.runtime_environment_tags.probe_tools",
            side_effect=lambda: list(self.fake_tools),
        )
        tools_patch.start()
        self.addCleanup(tools_patch.stop)
        agents_patch = patch(
            "hek_desktop.components.agent_environment_tags.probe_agents",
            side_effect=lambda: [
                tool
                for tool in self.fake_tools
                if tool.key not in ("python", "node", "openspec") and tool.version
            ],
        )
        agents_patch.start()
        self.addCleanup(agents_patch.stop)
        self.tmp_path = Path(self._tmp.name)
        self.store_path = self.tmp_path / "workspaces.json"
        self.settings_path = self.tmp_path / "settings.ini"
        self.service = SpyService(self.store_path)
        self.settings = QSettings(str(self.settings_path), QSettings.Format.IniFormat)

    def _cleanup_window(self, window) -> None:
        from PySide6.QtCore import QCoreApplication, QEvent

        try:
            window.close()
            window.deleteLater()
        except RuntimeError:
            pass
        QCoreApplication.sendPostedEvents(None, int(QEvent.Type.DeferredDelete))
        QApplication.processEvents()

    def _make_window(
        self,
        service: WorkspaceService | None = None,
        settings: QSettings | None = None,
        onboarding_service: object | None = None,
        uninstall_service: object | None = None,
        upgrade_service: object | None = None,
        desktop_request_service: object | None = None,
        workspace_binding_service: object | None = None,
        membership_service: object | None = None,
        maintenance_service: object | None = None,
        git_service: object | None = None,
        board_service: object | None = None,
        migration_service: object | None = None,
        gates_service: object | None = None,
        conversation_store: object | None = None,
        preflight_service: object | None = None,
    ):
        from hek_desktop.services.conversation_store import ConversationStore
        from hek_desktop.windows.main_window import MainWindow

        if conversation_store is None:
            conversation_store = ConversationStore(self.tmp_path / "conversations")
        if preflight_service is None:
            preflight_service = FakePreflightService()
        window = MainWindow(
            workspace_service=service or self.service,
            settings=settings or self.settings,
            onboarding_service=onboarding_service,
            uninstall_service=uninstall_service,
            upgrade_service=upgrade_service,
            desktop_request_service=desktop_request_service,
            workspace_binding_service=workspace_binding_service,
            membership_service=membership_service,
            maintenance_service=maintenance_service,
            git_service=git_service,
            board_service=board_service,
            migration_service=migration_service,
            gates_service=gates_service,
            conversation_store=conversation_store,
            preflight_service=preflight_service,
        )
        window.show()
        self.addCleanup(self._cleanup_window, window)
        return window

    def _row_for(self, list_page, workspace_id: str):
        from PySide6.QtCore import Qt

        for row_index in range(list_page.list_widget.count()):
            item = list_page.list_widget.item(row_index)
            if item.data(Qt.ItemDataRole.UserRole) == workspace_id:
                return list_page.list_widget.itemWidget(item)
        raise AssertionError(f"row not found: {workspace_id}")

    # ── home (workspace page) ─────────────────────────────────────────────
    def test_home_is_workspace_page_with_settings_icon(self) -> None:
        from hek_desktop.navigation import PageKey

        window = self._make_window()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        self.assertEqual(window.stack.count(), 2)

        page = window.workspace_list_page
        # Linear glyph keeps the title-bar icons visually consistent (line style).
        self.assertEqual(page.settings_button.text(), "tune")
        self.assertEqual(page.settings_button.toolTip(), "Settings")
        self.assertEqual(page.settings_button.font().family(), "Material Icons")
        self.assertEqual(page.settings_button.font().pixelSize(), 18)
        self.assertTrue(page.settings_button.isEnabled())
        # Add and Settings icons live in the custom window title bar.
        title_bar = window._title_bar
        self.assertEqual(page.header._layout.indexOf(page.settings_button), -1)
        self.assertEqual(page.header._layout.indexOf(page.new_button), -1)
        self.assertEqual(title_bar.title_bar_actions(), [page.new_button, page.settings_button])
        self.assertIs(page.new_button.parentWidget(), title_bar)
        self.assertIs(page.settings_button.parentWidget(), title_bar)
        self.assertGreaterEqual(title_bar._actions_layout.indexOf(page.new_button), 0)
        self.assertGreaterEqual(title_bar._actions_layout.indexOf(page.settings_button), 0)
        self.assertIs(window.menuWidget(), title_bar)
        self.assertFalse(title_bar.title_label.isVisible())
        self.assertEqual(window.windowTitle(), "")
        # Window controls replace the native caption.
        self.assertEqual(title_bar.minimize_button.toolTip(), "Minimize")
        self.assertEqual(title_bar.maximize_button.toolTip(), "Maximize")
        self.assertEqual(title_bar.close_button.toolTip(), "Close")
        self.assertEqual(title_bar.close_button.property("titleBarControl"), "close")
        # Title-bar glyphs are one size smaller than page-header icons (22px) and
        # share the same linear Material Icons style.
        for button in (
            page.new_button,
            page.settings_button,
            title_bar.minimize_button,
            title_bar.maximize_button,
            title_bar.close_button,
        ):
            self.assertEqual(button.font().family(), "Material Icons")
            self.assertEqual(button.font().pixelSize(), 18)
        # Bottom status bar only carries environment tags.
        bottom_bar = page.layout().itemAt(2).layout()
        self.assertEqual(bottom_bar.indexOf(page.new_button), -1)
        self.assertEqual(bottom_bar.indexOf(page.settings_button), -1)
        self.assertEqual(page.layout().count(), 3)
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertTrue(_wait(lambda: page.runtime_tags.runtime_ready))
        self.assertEqual(self.service.calls, [("list",)])
        # Runtime environment detection now lives at the bottom-left as tags.
        runtime = page.runtime_tags
        self.assertEqual(
            runtime.tags,
            ["Python 3.11.8", "Node.js 22.11.0", "OpenSpec 1.12.0", "HEK Core 2.0.0"],
        )
        self.assertEqual(runtime.install_buttons, {})
        # Header action selects a local project directory (no environment gate).
        self.assertEqual(page.new_button.text(), "folder_open")
        self.assertEqual(page.new_button.toolTip(), "Select project")
        self.assertEqual(page.new_button.font().family(), "Material Icons")
        self.assertTrue(page.new_button.isVisible())
        self.assertTrue(page.new_button.isEnabled())
        self.assertTrue(page.empty_create_button.isEnabled())

    def test_workspace_open_runs_auto_preflight_before_enabling_chat(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "preflight-auto"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("PreflightAuto", str(root))
        preflight = FakePreflightService(
            handler=lambda path, _workspace_id, _agent: {
                "status": "ok",
                "updated": True,
                "steps": [{"action": "upgrade", "plan_id": "plan-1", "status": "ok"}],
                "errors": [],
            }
        )
        window = self._make_window(
            desktop_request_service=FakeDesktopRequestService(),
            preflight_service=preflight,
        )
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(
            _wait(
                lambda: hub.dialog is not None
                and hub.scope is not None
                and len(preflight.calls) >= 1
                and not hub.page.status_spinner.spinning
            )
        )
        dialog = hub.dialog
        assert dialog is not None
        self.assertIs(dialog, window.workspace_chat_page)
        self.assertIs(dialog, hub.page)
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_CHAT)
        self.assertEqual(len(preflight.calls), 1)
        self.assertEqual(preflight.calls[0][0], str(root.resolve()))
        self.assertEqual(preflight.calls[0][1], workspace.workspace_id)
        self.assertTrue(dialog.chat_dock.isEnabled())
        self.assertFalse(hasattr(dialog, "config_button"))
        self.assertNotIn("config", dialog.action_buttons)
        self.assertIn("back", dialog.action_buttons)
        self.assertEqual(dialog.back_button.toolTip(), "Back")
        self.assertFalse(dialog.status_spinner.spinning)
        self.assertTrue(dialog.status_spinner.isHidden())
        self.assertFalse(dialog.refresh_button.isHidden())
        dialog.back_button.click()
        self.assertTrue(
            _wait(
                lambda: hub.dialog is None
                and window.navigator.current == PageKey.WORKSPACE_LIST
            )
        )

    def test_workspace_open_shows_spinner_while_checking_hek_drift(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "preflight-spinner"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("PreflightSpinner", str(root))
        gate = threading.Event()
        started = threading.Event()

        def handler(_path, _workspace_id, _agent):
            started.set()
            gate.wait(3.0)
            return {
                "status": "ok",
                "updated": False,
                "steps": [],
                "errors": [],
                "diagnostics": [],
            }

        preflight = FakePreflightService(handler=handler)
        window = self._make_window(preflight_service=preflight)
        self.addCleanup(gate.set)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(_wait(lambda: started.is_set()))
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_CHAT)
        self.assertIn("HEK 2.0.0", hub.page.status_label.text())
        self.assertTrue(hub.page.status_spinner.spinning)
        self.assertFalse(hub.page.status_spinner.isHidden())
        self.assertTrue(hub.page.refresh_button.isHidden())
        # HEK detection runs in the background and never disables the page or
        # the chat composer while it is still waiting.
        self.assertTrue(hub.page.chat_dock.isEnabled())
        self.assertTrue(hub.page.chat_dock.input_field.isEnabled())
        self.assertTrue(hub.page.new_conversation_button.isEnabled())
        gate.set()
        self.assertTrue(_wait(lambda: hub.scope is not None))
        self.assertTrue(_wait(lambda: not hub.page.status_spinner.spinning))
        self.assertTrue(hub.page.status_spinner.isHidden())
        self.assertFalse(hub.page.refresh_button.isHidden())
        self.assertTrue(hub.page.chat_dock.isEnabled())
        self.assertIn("HEK 2.0.0", hub.page.status_label.text())
        hub.page.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_workspace_preflight_loads_once_until_manual_refresh(self) -> None:
        from hek_desktop.navigation import PageKey

        root = self.tmp_path / "preflight-cache"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("PreflightCache", str(root))
        preflight = FakePreflightService()
        window = self._make_window(preflight_service=preflight)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(
            _wait(
                lambda: hub.scope is not None
                and len(preflight.calls) == 1
                and not hub.page.status_spinner.spinning
            )
        )
        self.assertEqual(len(preflight.calls), 1)

        # Back to list and re-open the same workspace: reuse session cache.
        hub.page.back_button.click()
        self.assertTrue(
            _wait(
                lambda: hub.dialog is None
                and window.navigator.current == PageKey.WORKSPACE_LIST
                and page.state == "ready"
            )
        )
        self._row_for(page, workspace.workspace_id).enter_button.click()
        self.assertTrue(_wait(lambda: hub.scope is not None))
        self.assertTrue(_wait(lambda: not hub.page.status_spinner.spinning))
        self.assertEqual(len(preflight.calls), 1)

        # Manual refresh forces HEK environment loading again.
        hub.page.refresh_button.click()
        self.assertTrue(
            _wait(
                lambda: len(preflight.calls) == 2
                and not hub.page.status_spinner.spinning
            )
        )
        self.assertFalse(hub.page.refresh_button.isHidden())
        self.assertEqual(len(preflight.calls), 2)
        hub.page.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_workspace_manual_refresh_keeps_page_interactive(self) -> None:
        root = self.tmp_path / "preflight-refresh-bg"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("PreflightBg", str(root))
        gate = threading.Event()
        started = threading.Event()
        calls = {"count": 0}

        def handler(_path, _workspace_id, _agent):
            calls["count"] += 1
            if calls["count"] > 1:
                started.set()
                gate.wait(3.0)
            return {
                "status": "ok",
                "updated": False,
                "steps": [],
                "errors": [],
                "diagnostics": [],
            }

        preflight = FakePreflightService(handler=handler)
        window = self._make_window(preflight_service=preflight)
        self.addCleanup(gate.set)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(
            _wait(
                lambda: hub.scope is not None
                and not hub.page.status_spinner.spinning
            )
        )
        dialog = hub.page
        self.assertTrue(dialog.chat_dock.isEnabled())
        self.assertIn("HEK 2.0.0", dialog.status_label.text())

        # Refresh runs the HEK environment check in the background while the
        # workspace page, chat and selectors remain interactive.
        dialog.refresh_button.click()
        self.assertTrue(_wait(lambda: started.is_set()))
        self.assertTrue(dialog.status_spinner.spinning)
        self.assertTrue(dialog.refresh_button.isHidden())
        self.assertTrue(dialog.chat_dock.isEnabled())
        self.assertTrue(dialog.new_conversation_button.isEnabled())
        self.assertTrue(dialog.project_combo.isEnabled() or dialog.project_combo.count() == 1)
        self.assertIn("HEK 2.0.0", dialog.status_label.text())
        gate.set()
        self.assertTrue(_wait(lambda: not dialog.status_spinner.spinning))
        self.assertTrue(dialog.chat_dock.isEnabled())
        self.assertFalse(dialog.refresh_button.isHidden())
        dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_workspace_preflight_runs_projects_in_parallel_threads(self) -> None:
        root = self.tmp_path / "preflight-multi"
        for name in ("api", "web"):
            project = root / name
            (project / ".git").mkdir(parents=True)
            (project / ".hek").mkdir()
            (project / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("PreflightMulti", str(root))
        lock = threading.Lock()
        both = threading.Event()
        state = {"count": 0}
        threads: list[int] = []

        def handler(_path, _workspace_id, _agent):
            with lock:
                state["count"] += 1
                threads.append(threading.get_ident())
                if state["count"] >= 2:
                    both.set()
            both.wait(2.0)
            return {
                "status": "ok",
                "updated": False,
                "steps": [],
                "errors": [],
                "diagnostics": [],
            }

        preflight = FakePreflightService(handler=handler)
        window = self._make_window(preflight_service=preflight)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(
            _wait(
                lambda: len(preflight.calls) == 2
                and hub.scope is not None
                and not hub.page.status_spinner.spinning
            )
        )
        self.assertEqual(len(threads), 2)
        self.assertEqual(len(set(threads)), 2)
        self.assertTrue(both.is_set())
        # Page/chat remain responsive while the parallel HEK checks run.
        self.assertTrue(hub.page.chat_dock.isEnabled())
        hub.page.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_workspace_preflight_failure_blocks_chat_until_retry(self) -> None:
        root = self.tmp_path / "preflight-fail"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("PreflightFail", str(root))
        attempts = {"count": 0}

        def handler(path, _workspace_id, _agent):
            attempts["count"] += 1
            if attempts["count"] == 1:
                return {
                    "status": "error",
                    "updated": False,
                    "steps": [],
                    "errors": ["upgrade blocked"],
                }
            return {"status": "ok", "updated": False, "steps": [], "errors": []}

        preflight = FakePreflightService(handler=handler)
        window = self._make_window(preflight_service=preflight)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(_wait(lambda: hub.dialog is not None))
        dialog = hub.dialog
        assert dialog is not None
        self.assertTrue(
            _wait(lambda: dialog.status_label.text().startswith("HEK preflight failed"))
        )
        self.assertFalse(dialog.chat_dock.isEnabled())
        self.assertIsNone(hub.scope)
        dialog.refresh_button.click()
        self.assertTrue(
            _wait(
                lambda: hub.scope is not None
                and attempts["count"] == 2
                and not dialog.status_spinner.spinning
            )
        )
        self.assertTrue(dialog.chat_dock.isEnabled())
        self.assertEqual(attempts["count"], 2)
        dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_pages_package_registers_home_and_workspace_chat_pages(self) -> None:
        import ast
        import inspect

        from hek_desktop.navigation import PageKey
        from hek_desktop.pages import workspace_chat_page, workspace_list_page

        self.assertEqual(
            [key.name for key in PageKey], ["WORKSPACE_LIST", "WORKSPACE_CHAT"]
        )
        tree = ast.parse(inspect.getsource(workspace_list_page))
        classes = [node.name for node in tree.body if isinstance(node, ast.ClassDef)]
        self.assertEqual(classes, ["WorkspaceListPage"])
        base = next(
            node for node in tree.body
            if isinstance(node, ast.ClassDef) and node.name == "WorkspaceListPage"
        )
        self.assertEqual([ast.unparse(item) for item in base.bases], ["Page"])
        chat_tree = ast.parse(inspect.getsource(workspace_chat_page))
        chat_classes = [
            node.name for node in chat_tree.body if isinstance(node, ast.ClassDef)
        ]
        self.assertEqual(chat_classes, ["WorkspaceChatPage"])
        chat_base = next(
            node for node in chat_tree.body
            if isinstance(node, ast.ClassDef) and node.name == "WorkspaceChatPage"
        )
        self.assertEqual([ast.unparse(item) for item in chat_base.bases], ["Page"])
        self.assertFalse(
            (Path(__file__).resolve().parents[1] / "src" / "hek_desktop" / "pages" / "workspace_overview_page.py").exists()
        )

    def test_workspace_chat_layout_history_switch_and_new_conversation(self) -> None:
        from PySide6.QtCore import QPoint

        from hek_desktop.services.conversation_store import (
            ConversationStore,
            conversation_key,
        )

        root = self.tmp_path / "chat-layout"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("ChatLayout", str(root))
        store = ConversationStore(self.tmp_path / "chat-conversations")
        key = conversation_key(workspace.workspace_id, root)
        store.save(
            key,
            {
                "version": 1,
                "workspace_id": workspace.workspace_id,
                "active_id": "conv-two",
                "conversations": [
                    {
                        "id": "conv-one",
                        "title": "First chat",
                        "events": [
                            {"type": "user", "text": "Hello"},
                            {"type": "agent", "agent": "Claude Code", "text": "Hi there"},
                        ],
                    },
                    {
                        "id": "conv-two",
                        "title": "Second chat",
                        "events": [{"type": "user", "text": "Other topic"}],
                    },
                ],
            },
        )
        window = self._make_window(conversation_store=store)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(
            _wait(
                lambda: hub.dialog is not None
                and hub.scope is not None
                and hub._preflight_succeeded
            )
        )
        dialog = hub.dialog
        assert dialog is not None
        self.assertTrue(dialog.isVisible())

        # Layout: left history sidebar, center agent chat, top-right config bar,
        # bottom-center composer.
        self.assertEqual(dialog.conversation_list.count(), 2)
        self.assertEqual(dialog.current_conversation_id(), "conv-two")
        self.assertEqual(dialog.history_title_label.text(), "Conversation history")
        self.assertIsNotNone(dialog.chat_dock)
        self.assertTrue(dialog.chat_dock.input_field.isVisible())
        self.assertTrue(dialog.chat_dock.send_button.isVisible())
        # Agent selector lists managed agents and updates the dock header;
        # controller wires agent_changed to the HEK policy/MCP transaction.
        self.assertEqual(dialog.agent_label.text(), "Agent")
        self.assertGreaterEqual(dialog.agent_combo.count(), 1)
        changed: list[str] = []
        dialog.agent_changed.connect(changed.append)
        dialog.set_agent_options(
            [("claude", "Claude Code"), ("codex", "Codex"), ("gemini", "Gemini CLI")],
            "claude",
        )
        self.assertEqual(dialog.current_agent_id(), "claude")
        self.assertTrue(dialog.agent_combo.isEnabled())
        dialog.select_agent("codex")
        QApplication.processEvents()
        self.assertEqual(dialog.current_agent_id(), "codex")
        self.assertEqual(dialog.chat_dock.agent_name, "Codex")
        self.assertEqual(changed[-1], "codex")
        dialog.select_agent("claude")
        sidebar_right = dialog.sidebar.mapTo(dialog, QPoint(0, 0)).x() + dialog.sidebar.width()
        chat_origin = dialog.chat_dock.mapTo(dialog, QPoint(0, 0))
        settings_origin = dialog.settings_button.mapTo(dialog, QPoint(0, 0))
        dock = dialog.chat_dock
        input_origin = dock.input_field.mapTo(dialog, QPoint(0, 0))
        input_bottom = input_origin.y() + dock.input_field.height()
        send_origin = dock.send_button.mapTo(dialog, QPoint(0, 0))
        combo_origin = dock.permission_combo.mapTo(dialog, QPoint(0, 0))
        self.assertIs(dock.send_button.parent(), dock.composer_frame)
        self.assertIs(dock.permission_combo.parent(), dock.composer_frame)
        self.assertGreaterEqual(send_origin.y(), input_bottom - 1)
        self.assertGreaterEqual(combo_origin.y(), input_bottom - 1)
        self.assertEqual(dock.permission_mode, "approve-reads")
        self.assertEqual(
            [
                dock.permission_combo.itemData(index)
                for index in range(dock.permission_combo.count())
            ],
            ["approve-all", "approve-reads", "deny-all"],
        )
        status_origin = dialog.status_label.mapTo(dialog, QPoint(0, 0))
        refresh_origin = dialog.refresh_button.mapTo(dialog, QPoint(0, 0))
        self.assertGreaterEqual(chat_origin.x(), sidebar_right)
        self.assertGreaterEqual(settings_origin.x(), sidebar_right)
        self.assertLess(settings_origin.y(), chat_origin.y())
        # Refresh sits directly to the right of the HEK version/status text with
        # a compact icon size matching the status-row typography.
        self.assertGreaterEqual(
            refresh_origin.x(),
            status_origin.x() + dialog.status_label.width(),
        )
        self.assertLessEqual(
            abs(
                (refresh_origin.y() + dialog.refresh_button.height() // 2)
                - (status_origin.y() + dialog.status_label.height() // 2)
            ),
            2,
        )
        self.assertEqual(dialog.refresh_button.font().pixelSize(), 18)
        self.assertEqual(dialog.refresh_button.width(), 28)
        self.assertEqual(dialog.refresh_button.height(), 28)
        self.assertGreater(input_origin.y(), chat_origin.y() + dialog.chat_dock.height() // 2)
        self.assertEqual(
            [event.get("text") for event in dialog.chat_dock.events],
            ["Other topic"],
        )

        # Clicking a history item loads its messages and persists active_id.
        dialog.conversation_list.setCurrentRow(0)
        self.assertTrue(
            _wait(
                lambda: [e.get("text") for e in dialog.chat_dock.events]
                == ["Hello", "Hi there"]
            )
        )
        self.assertEqual(store.load(key)["active_id"], "conv-one")

        # New conversation appears in history and starts empty.
        dialog.new_conversation_button.click()
        self.assertTrue(_wait(lambda: dialog.conversation_list.count() == 3))
        active_id = dialog.current_conversation_id()
        self.assertNotIn(active_id, ("conv-one", "conv-two"))
        self.assertEqual(dialog.chat_dock.events, [])
        saved = store.load(key)
        self.assertEqual(saved["active_id"], active_id)
        self.assertEqual(len(saved["conversations"]), 3)

        dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_workspace_chat_delete_conversation_and_no_horizontal_scroll(self) -> None:
        from PySide6.QtCore import Qt

        from hek_desktop.services.conversation_store import (
            ConversationStore,
            conversation_key,
        )

        root = self.tmp_path / "chat-delete"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("ChatDelete", str(root))
        store = ConversationStore(self.tmp_path / "chat-delete-conversations")
        key = conversation_key(workspace.workspace_id, root)
        store.save(
            key,
            {
                "version": 1,
                "workspace_id": workspace.workspace_id,
                "active_id": "conv-two",
                "conversations": [
                    {
                        "id": "conv-one",
                        "title": "A" * 200,
                        "events": [{"type": "user", "text": "Hello"}],
                    },
                    {
                        "id": "conv-two",
                        "title": "Second chat",
                        "events": [{"type": "user", "text": "Other topic"}],
                    },
                ],
            },
        )
        window = self._make_window(conversation_store=store)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(_wait(lambda: hub.dialog is not None and hub.scope is not None))
        dialog = hub.dialog
        assert dialog is not None
        QApplication.processEvents()
        self.assertEqual(
            dialog.conversation_list.horizontalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
        )
        self.assertEqual(dialog.conversation_list.horizontalScrollBar().maximum(), 0)
        self.assertIsNotNone(dialog.conversation_delete_button("conv-one"))
        self.assertIsNotNone(dialog.conversation_delete_button("conv-two"))
        self.assertTrue(
            dialog.conversation_delete_button("conv-one").toolTip()
        )
        # Clicking a row widget (not the delete button) selects the conversation.
        item = dialog.conversation_list.item(0)
        row_widget = dialog.conversation_list.itemWidget(item)
        self.assertIsNotNone(row_widget)
        assert row_widget is not None
        from PySide6.QtTest import QTest

        QTest.mouseClick(row_widget, Qt.MouseButton.LeftButton)
        self.assertTrue(
            _wait(lambda: dialog.current_conversation_id() == "conv-one")
        )

        # Delete inactive conversation: persisted and remains on current one.
        dialog.conversation_delete_button("conv-one").click()
        self.assertTrue(_wait(lambda: dialog.conversation_list.count() == 1))
        saved = store.load(key)
        self.assertEqual([item["id"] for item in saved["conversations"]], ["conv-two"])
        self.assertEqual(saved["active_id"], "conv-two")

        # Delete active/last conversation: creates a fresh empty conversation.
        dialog.conversation_delete_button("conv-two").click()
        self.assertTrue(_wait(lambda: dialog.conversation_list.count() == 1))
        saved = store.load(key)
        self.assertEqual(len(saved["conversations"]), 1)
        self.assertNotEqual(saved["conversations"][0]["id"], "conv-two")
        self.assertEqual(saved["active_id"], saved["conversations"][0]["id"])
        self.assertEqual(dialog.chat_dock.events, [])
        self.assertEqual(dialog.conversation_list.horizontalScrollBar().maximum(), 0)
        dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_workspace_chat_composer_multiline_scroll_and_auxiliary_actions(self) -> None:
        from PySide6.QtCore import QPoint, Qt
        from PySide6.QtGui import QFontMetrics
        from PySide6.QtTest import QTest

        from hek_desktop.services.conversation_store import ConversationStore

        root = self.tmp_path / "chat-composer"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("ChatComposer", str(root))
        store = ConversationStore(self.tmp_path / "chat-composer-conversations")
        window = self._make_window(conversation_store=store)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(_wait(lambda: hub.dialog is not None and hub.scope is not None))
        dialog = hub.dialog
        assert dialog is not None
        dock = dialog.chat_dock

        input_field = dock.input_field
        line_height = QFontMetrics(input_field.font()).lineSpacing()
        self.assertGreaterEqual(input_field.height(), line_height * 4)
        self.assertEqual(
            input_field.verticalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAsNeeded,
        )
        self.assertEqual(
            input_field.horizontalScrollBarPolicy(),
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff,
        )
        input_field.setPlainText("\n".join(f"line {index}" for index in range(12)))
        QApplication.processEvents()
        self.assertGreater(input_field.verticalScrollBar().maximum(), 0)
        input_field.setPlainText("")

        popup = dock.auxiliary_popup
        self.assertIsNotNone(popup)
        assert popup is not None
        self.assertFalse(popup.isVisible())

        QTest.mouseClick(input_field.viewport(), Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        self.assertTrue(popup.isVisible())
        self.assertEqual(dock.auxiliary_title_label.text(), "Auxiliary actions")
        input_origin = input_field.mapTo(dock, QPoint(0, 0))
        self.assertLessEqual(popup.y() + popup.height(), input_origin.y())
        self.assertGreaterEqual(popup.x(), 0)
        self.assertLessEqual(popup.x() + popup.width(), dock.width())
        self.assertEqual(
            [
                dock.auxiliary_action_buttons[action].accessibleName()
                for action in (
                    "requirement_create",
                    "requirement_explore",
                    "code_analysis",
                )
            ],
            ["Create requirement", "Explore requirements", "Analyze code"],
        )

        QTest.mouseClick(dock.feed, Qt.MouseButton.LeftButton)
        QApplication.processEvents()
        self.assertFalse(popup.isVisible())

        for action, title in (
            ("requirement_create", "Create requirement"),
            ("requirement_explore", "Explore requirements"),
            ("code_analysis", "Analyze code"),
        ):
            QTest.mouseClick(input_field.viewport(), Qt.MouseButton.LeftButton)
            QApplication.processEvents()
            self.assertTrue(popup.isVisible())
            dock.auxiliary_action_buttons[action].click()
            QApplication.processEvents()
            self.assertFalse(popup.isVisible())
            self.assertEqual(input_field.text(), "")
            self.assertEqual(dock.auxiliary_action, action)
            self.assertTrue(dock.auxiliary_tag.isVisible())
            self.assertEqual(dock.auxiliary_tag_label.text(), title)
            self.assertTrue(dock.send_button.isEnabled())

        dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_agent_dock_permission_mode_combo_embedded_below_input(self) -> None:
        from PySide6.QtCore import QPoint, Qt

        from hek_desktop.components.lifecycle import AgentDock

        dock = AgentDock()
        dock.resize(480, 520)
        dock.show()
        QApplication.processEvents()
        QApplication.processEvents()
        combo = dock.permission_combo
        self.assertEqual(
            [combo.itemData(index) for index in range(combo.count())],
            ["approve-all", "approve-reads", "deny-all"],
        )
        self.assertEqual(combo.currentText(), "Approve reads")
        self.assertEqual(combo.itemText(0), "Approve all")
        self.assertEqual(combo.itemText(2), "Deny all")
        self.assertEqual(dock.permission_mode, "approve-reads")
        self.assertIn(
            "--approve-reads",
            str(combo.itemData(1, Qt.ItemDataRole.ToolTipRole)),
        )
        self.assertIn("acpx", combo.toolTip())
        self.assertEqual(combo.accessibleName(), "Permission mode")
        self.assertIs(dock.send_button.parent(), dock.composer_frame)
        self.assertIs(combo.parent(), dock.composer_frame)
        input_bottom = (
            dock.input_field.mapTo(dock, QPoint(0, 0)).y()
            + dock.input_field.height()
        )
        self.assertGreaterEqual(
            dock.send_button.mapTo(dock, QPoint(0, 0)).y(), input_bottom - 1
        )
        self.assertGreaterEqual(
            combo.mapTo(dock, QPoint(0, 0)).y(), input_bottom - 1
        )

        changed: list[str] = []
        dock.permission_mode_changed.connect(changed.append)
        dock.set_permission_mode("deny-all")
        QApplication.processEvents()
        self.assertEqual(dock.permission_mode, "deny-all")
        self.assertEqual(changed, ["deny-all"])
        dock.set_permission_mode("--approve-all")
        QApplication.processEvents()
        self.assertEqual(dock.permission_mode, "approve-all")
        self.assertEqual(changed, ["deny-all", "approve-all"])
        dock.close()

    def test_agent_dock_auxiliary_action_shows_tag_and_sends_prompt(self) -> None:
        from hek_desktop.components.lifecycle import AgentDock

        dock = AgentDock()
        dock.resize(420, 320)
        dock.show()
        received: list[str] = []
        dock.send_requested.connect(received.append)

        dock.set_auxiliary_action("requirement_create")
        QApplication.processEvents()
        self.assertEqual(dock.input_field.text(), "")
        self.assertEqual(dock.auxiliary_action, "requirement_create")
        self.assertTrue(dock.auxiliary_tag.isVisible())
        self.assertEqual(dock.auxiliary_tag_label.text(), "Create requirement")
        self.assertTrue(dock.send_button.isEnabled())

        dock.input_field.setPlainText("focus on scope and acceptance")
        dock.send_button.click()
        QApplication.processEvents()
        self.assertEqual(dock.input_field.text(), "")
        self.assertEqual(dock.auxiliary_action, "")
        self.assertFalse(dock.auxiliary_tag.isVisible())
        self.assertEqual(len(received), 1)
        self.assertIn("Help me create a new requirement", received[0])
        self.assertIn("focus on scope and acceptance", received[0])

        dock.set_auxiliary_action("code_analysis")
        dock.send_button.click()
        QApplication.processEvents()
        self.assertEqual(len(received), 2)
        self.assertIn("Analyze the current project code", received[1])

        dock.set_auxiliary_action("requirement_explore")
        dock.auxiliary_tag_remove.click()
        QApplication.processEvents()
        self.assertEqual(dock.auxiliary_action, "")
        self.assertFalse(dock.auxiliary_tag.isVisible())
        self.assertFalse(dock.send_button.isEnabled())
        dock.close()

    def test_workspace_chat_send_saves_conversation_and_title(self) -> None:
        from hek_desktop.services.conversation_store import (
            ConversationStore,
            conversation_key,
        )

        root = self.tmp_path / "chat-send"
        (root / ".git").mkdir(parents=True)
        (root / ".hek" / "project").mkdir(parents=True)
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        (root / ".hek" / "project" / "agent-policy.yaml").write_text(
            "schema_version: 1\nagent: claude\n", encoding="utf-8"
        )
        workspace = self.service.create_workspace("ChatSend", str(root))
        store = ConversationStore(self.tmp_path / "chat-send-conversations")
        key = conversation_key(workspace.workspace_id, root)
        driver = FakeAgentDriver(text="Project layout answer.", finish=True)
        requests = FakeDesktopRequestService()
        window = self._make_window(
            conversation_store=store,
            desktop_request_service=requests,
        )
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(_wait(lambda: hub.dialog is not None and hub.scope is not None))
        dialog = hub.dialog
        assert dialog is not None
        dock = dialog.chat_dock
        with patch(
            "hek_desktop.services.agent_runtime._driver_for",
            return_value=driver,
        ) as driver_for:
            dock.set_permission_mode("deny-all")
            dock.input_field.setText("Explain the project layout")
            dock.send_button.click()
            self.assertTrue(
                _wait(
                    lambda: any(
                        event.get("type") == "user"
                        and event.get("text") == "Explain the project layout"
                        for event in dock.events
                    )
                )
            )
            self.assertTrue(
                _wait(
                    lambda: any(
                        event.get("type") == "agent"
                        and event.get("text") == "Project layout answer."
                        for event in dock.events
                    )
                )
            )
            self.assertTrue(driver.requests)
            self.assertIn("Explain the project layout", driver.requests[0].prompt)
            self.assertEqual(driver.requests[0].permission_mode, "deny-all")
            self.assertTrue(driver_for.called)
        saved = store.load(key)
        conversation = saved["conversations"][0]
        self.assertEqual(conversation["title"], "Explain the project layout")
        self.assertTrue(
            any(
                event.get("type") == "user"
                and event.get("text") == "Explain the project layout"
                for event in conversation["events"]
            )
        )
        hub.chat_controller.agent.stop(silent=True)
        dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_workspace_chat_markdown_reader_panel_and_links(self) -> None:
        from hek_desktop.services.conversation_store import (
            ConversationStore,
            conversation_key,
        )

        root = self.tmp_path / "chat-markdown"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        (root / "README.md").write_text(
            "# Demo Project\n\nHello **workbench**.\n", encoding="utf-8"
        )
        (root / "docs").mkdir()
        (root / "docs" / "guide.md").write_text(
            "# Guide\n\nBack to [readme](../README.md).\n", encoding="utf-8"
        )
        workspace = self.service.create_workspace("ChatMarkdown", str(root))
        store = ConversationStore(self.tmp_path / "chat-markdown-conversations")
        key = conversation_key(workspace.workspace_id, root)
        store.save(
            key,
            {
                "version": 1,
                "workspace_id": workspace.workspace_id,
                "active_id": "conv-one",
                "conversations": [
                    {
                        "id": "conv-one",
                        "title": "First chat",
                        "events": [
                            {"type": "user", "text": "Hello"},
                            {"type": "agent", "agent": "Claude Code", "text": "**Hi** there"},
                        ],
                    }
                ],
            },
        )
        window = self._make_window(conversation_store=store)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(
            _wait(
                lambda: hub.dialog is not None
                and hub.scope is not None
                and hub._preflight_succeeded
            )
        )
        dialog = hub.dialog
        assert dialog is not None
        QApplication.processEvents()
        # Conversation list exposes the last-message preview.
        self.assertEqual(
            dialog.conversation_history.conversations[0]["preview"], "**Hi** there"
        )
        # Markdown reader starts hidden and opens from the top-bar docs action.
        self.assertFalse(dialog.is_markdown_panel_open())
        self.assertFalse(dialog.markdown_panel.isVisible())
        dialog.docs_button.click()
        self.assertTrue(dialog.is_markdown_panel_open())
        self.assertTrue(
            _wait(
                lambda: len(dialog.markdown_panel.files) == 2
                and dialog.current_markdown_path() == "README.md"
                and "Demo Project" in dialog.markdown_panel.view.toPlainText()
            )
        )
        self.assertIn("workbench", dialog.markdown_panel.view.toPlainText())
        # Selecting another file renders it; relative Markdown links navigate.
        dialog.markdown_panel.file_list.setCurrentRow(1)
        self.assertTrue(
            _wait(
                lambda: dialog.current_markdown_path() == "docs/guide.md"
                and "Guide" in dialog.markdown_panel.view.toPlainText()
            )
        )
        dialog.markdown_panel.view.link_clicked.emit("../README.md")
        self.assertTrue(
            _wait(
                lambda: dialog.current_markdown_path() == "README.md"
                and "Demo Project" in dialog.markdown_panel.view.toPlainText()
            )
        )
        dialog.markdown_panel.close_button.click()
        QApplication.processEvents()
        self.assertFalse(dialog.is_markdown_panel_open())
        self.assertFalse(dialog.markdown_panel.isVisible())
        dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    def test_theme_fonts_registered(self) -> None:
        from PySide6.QtGui import QFontDatabase

        window = self._make_window()
        families = QFontDatabase.families()
        self.assertIn("MiSans", families)
        self.assertIn("Material Icons", families)
        # Home page omits the software name from the window title bar.
        self.assertEqual(window.windowTitle(), "")
        self.assertEqual(window.workspace_list_page.title_label.font().family(), "MiSans")

    # ── workspace list ────────────────────────────────────────────────────
    def test_list_empty_state_and_load_request(self) -> None:
        window = self._make_window()
        page = window.workspace_list_page
        self.assertEqual(page.state, "loading")
        self.assertFalse(page.new_button.isEnabled())
        self.assertTrue(page.new_button.isVisible())
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertTrue(_wait(lambda: page.runtime_tags.runtime_ready))
        self.assertEqual(self.service.calls, [("list",)])
        self.assertTrue(page.new_button.isVisible())
        self.assertTrue(page.new_button.isEnabled())
        self.assertTrue(page.empty_create_button.isEnabled())

    def test_list_error_state_and_retry_without_modal(self) -> None:
        from hek_desktop.navigation import PageKey

        service = FlakyListService(self.store_path)
        window = self._make_window(service=service)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "error"))
        self.assertIn("磁盘读取失败", page.error_label.text())
        self.assertEqual(service.list_calls, 1)

        service.fail = False
        page.retry_button.click()
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertEqual(service.list_calls, 2)

    def test_list_ready_enter_opens_project_hub_and_double_click(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        root = self.tmp_path / "hub-demo-repo"
        (root / ".git").mkdir(parents=True)
        (root / ".hek").mkdir()
        (root / ".hek" / "VERSION").write_text("2.0.0", encoding="utf-8")
        workspace = self.service.create_workspace("Demo", str(root), owner="alice")
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self.assertTrue(_wait(lambda: page.runtime_tags.runtime_ready))
        self.assertEqual(page.list_widget.count(), 1)
        self.assertTrue(page.new_button.isVisible())
        self.assertTrue(page.new_button.isEnabled())

        row = self._row_for(page, workspace.workspace_id)
        self.assertEqual(row.owner_label.text(), "Owner: alice")
        self.assertEqual(row.id_label.text(), workspace.workspace_id)
        self.assertEqual(row.path_label.text(), workspace.path)
        self.assertEqual(row.icon_label.text(), "folder_open")
        row.enter_button.click()
        hub = window.project_hub_controller
        self.assertTrue(_wait(lambda: hub.dialog is not None and hub.scope is not None))
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_CHAT)
        self.assertEqual(self.settings.value(KEY_LAST_WORKSPACE), workspace.workspace_id)
        dialog = hub.dialog
        assert dialog is not None
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.heading_label.text(), "Demo")
        self.assertEqual(dialog.current_project_path(), str(root.resolve()))
        self.assertIn("HEK 2.0.0", dialog.status_label.text())
        self.assertEqual(dialog.conversation_list.count(), 1)
        self.assertIsNotNone(dialog.chat_dock)
        self.assertEqual(
            dialog.chat_dock.input_field.placeholderText(),
            "Message the agent…",
        )
        dialog.back_button.click()
        self.assertTrue(
            _wait(
                lambda: hub.dialog is None
                and window.navigator.current == PageKey.WORKSPACE_LIST
                and page.state == "ready"
            )
        )

        item = page.list_widget.item(0)
        page.list_widget.itemDoubleClicked.emit(item)
        self.assertTrue(_wait(lambda: hub.dialog is not None and hub.scope is not None))
        hub.dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))


    # ── create ────────────────────────────────────────────────────────────
    def test_select_project_creates_workspace_and_opens_hub(self) -> None:
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        self.service.create_workspace("Existing", str(self.tmp_path))
        service = GatedCreateService(self.store_path)
        project_dir = self.tmp_path / "团队项目"
        (project_dir / ".git").mkdir(parents=True)
        window = self._make_window(service=service)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self.assertTrue(_wait(lambda: page.runtime_tags.runtime_ready))

        page.directory_picker = lambda: str(project_dir)
        page.new_button.click()
        self.assertTrue(service.started.wait(2.0))
        _wait(lambda: False, timeout=0.05)
        self.assertFalse(page.new_button.isEnabled())
        self.assertFalse(page.list_widget.isEnabled())
        self.assertEqual(window.statusBar().currentMessage(), "Opening project…")

        service.gate.set()
        hub = window.project_hub_controller
        self.assertTrue(_wait(lambda: hub.dialog is not None and hub.scope is not None))
        dialog = hub.dialog
        assert dialog is not None
        self.assertTrue(dialog.isVisible())
        self.assertEqual(dialog.current_project_path(), str(project_dir.resolve()))
        saved = self.service.list_workspaces()
        self.assertEqual([item.name for item in saved], ["Existing", "团队项目"])
        self.assertEqual(saved[1].path, str(project_dir.resolve()))
        self.assertEqual(self.settings.value(KEY_LAST_WORKSPACE), saved[1].workspace_id)
        dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    # ── delete ────────────────────────────────────────────────────────────
    def test_delete_workspace_via_row_icon_requires_confirmation(self) -> None:
        from hek_desktop.services.workspace_service import WorkspaceNotFound

        work_dir = self.tmp_path / "proj"
        work_dir.mkdir()
        first = self.service.create_workspace("First", str(work_dir))
        second = self.service.create_workspace("Second", str(self.tmp_path))
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self.assertEqual(page.list_widget.count(), 2)

        row = self._row_for(page, first.workspace_id)
        self.assertEqual(row.delete_button.text(), "delete")
        self.assertEqual(row.delete_button.toolTip(), "Remove from recent projects")
        self.assertEqual(row.delete_button.font().family(), "Material Icons")

        # Cancel keeps the workspace.
        row.delete_button.click()
        dialog = page._delete_dialog
        self.assertIsNotNone(dialog)
        self.assertEqual(dialog.windowTitle(), "Remove recent project")
        self.assertIn("First", dialog._message_label.text())
        self.assertEqual(dialog.confirm_button.text(), "Delete")
        # Deleting the working directory is opt-in and unchecked by default.
        self.assertIsNotNone(dialog.checkbox)
        self.assertFalse(dialog.checkbox.isChecked())
        self.assertIn("delete the project directory", dialog.checkbox.text())
        dialog.cancel_button.click()
        _wait(lambda: False, timeout=0.05)
        self.assertIsNone(page._delete_dialog)
        self.assertEqual(len(self.service.list_workspaces()), 2)

        # Confirm removes only the workspace record; files stay untouched.
        row.delete_button.click()
        dialog = page._delete_dialog
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: page.state == "ready" and page.list_widget.count() == 1))
        self.assertIsNone(page._delete_dialog)
        self.assertEqual(
            [item.workspace_id for item in self.service.list_workspaces()],
            [second.workspace_id],
        )
        self.assertTrue(work_dir.is_dir())
        with self.assertRaises(WorkspaceNotFound):
            self.service.get_workspace(first.workspace_id)

    def test_delete_with_directory_checkbox_removes_files(self) -> None:
        work_dir = self.tmp_path / "remove-me"
        nested = work_dir / "sub"
        nested.mkdir(parents=True)
        (nested / "file.txt").write_text("data", encoding="utf-8")
        workspace = self.service.create_workspace("Removable", str(work_dir))
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))

        self._row_for(page, workspace.workspace_id).delete_button.click()
        dialog = page._delete_dialog
        self.assertFalse(dialog.checkbox.isChecked())
        dialog.checkbox.setChecked(True)
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertIsNone(page._delete_dialog)
        self.assertFalse(work_dir.exists())
        self.assertEqual(self.service.list_workspaces(), [])

    def test_delete_directory_refuses_protected_location(self) -> None:
        from hek_desktop.services.workspace_service import WorkspaceValidationError

        # The store lives inside tmp_path, so deleting tmp_path itself is refused.
        workspace = self.service.create_workspace("Protected", str(self.tmp_path))
        with self.assertRaises(WorkspaceValidationError):
            self.service.delete_workspace(workspace.workspace_id, delete_directory=True)
        self.assertTrue(self.tmp_path.is_dir())
        self.assertEqual(len(self.service.list_workspaces()), 1)

    def test_delete_failure_keeps_dialog_open_with_error(self) -> None:
        service = FailingDeleteService(self.store_path)
        workspace = service.create_workspace("Keep", str(self.tmp_path))
        window = self._make_window(service=service)
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))

        self._row_for(page, workspace.workspace_id).delete_button.click()
        dialog = page._delete_dialog
        self.assertIsNotNone(dialog)
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: "disk locked" in dialog.helper_label.text()))
        self.assertIs(page._delete_dialog, dialog)
        self.assertIn("Failed to remove project", dialog.helper_label.text())
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(len(service.list_workspaces()), 1)

        service.fail = False
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: page.state == "empty"))
        self.assertIsNone(page._delete_dialog)

    def test_create_workspace_stores_explicit_id_and_owner(self) -> None:
        from hek_desktop.services.workspace_service import (
            WorkspaceExistsError,
            WorkspaceService,
            WorkspaceValidationError,
            default_owner,
        )

        workspace = self.service.create_workspace(
            "Team", str(self.tmp_path), workspace_id="team-alpha", owner="alice"
        )
        self.assertEqual(workspace.workspace_id, "team-alpha")
        self.assertEqual(workspace.owner, "alice")
        reloaded = WorkspaceService(self.store_path).get_workspace("team-alpha")
        self.assertEqual(reloaded.owner, "alice")

        auto = self.service.create_workspace("Auto", str(self.tmp_path))
        self.assertRegex(auto.workspace_id, r"^ws-[0-9a-f]{10}$")
        self.assertEqual(auto.owner, default_owner())

        with self.assertRaises(WorkspaceValidationError):
            self.service.create_workspace("Bad", str(self.tmp_path), workspace_id="Bad ID")
        with self.assertRaises(WorkspaceExistsError):
            self.service.create_workspace("Dup", str(self.tmp_path), workspace_id="team-alpha")

    # ── detail ────────────────────────────────────────────────────────────



    # ── projects under workspace ──────────────────────────────────────────
    def test_scan_projects_detects_direct_git_repos_and_version(self) -> None:
        from hek_desktop.services.project_service import scan_projects

        root = self.tmp_path / "ws"
        root.mkdir()
        alpha = root / "alpha"
        (alpha / ".git").mkdir(parents=True)
        (alpha / ".hek").mkdir()
        (alpha / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        (root / "beta" / ".git").mkdir(parents=True)
        (root / "plain").mkdir()
        # Nested repositories are not listed separately (federation invariant I4).
        (alpha / "nested" / ".git").mkdir(parents=True)

        projects = scan_projects(str(root))
        self.assertEqual([p.name for p in projects], ["alpha", "beta"])
        self.assertEqual(projects[0].relative_path, "alpha")
        self.assertEqual(projects[0].hek_version, "2.0.0")
        self.assertIsNone(projects[1].hek_version)
        self.assertEqual(Path(projects[0].path).name, "alpha")
        self.assertEqual(scan_projects(str(self.tmp_path / "missing")), [])

    def test_scan_projects_supports_single_repo_workspace_root(self) -> None:
        from hek_desktop.services.project_service import scan_projects

        root = self.tmp_path / "single"
        (root / ".git").mkdir(parents=True)
        projects = scan_projects(str(root))
        self.assertEqual(len(projects), 1)
        self.assertEqual(projects[0].name, "single")
        self.assertEqual(projects[0].relative_path, ".")
        self.assertEqual(projects[0].display_path, projects[0].path)

    def test_stale_version_marker_after_uninstall_is_not_installed(self) -> None:
        import json
        import os

        from hek_desktop.services.project_service import scan_projects

        root = self.tmp_path / "stale-uninstall"
        (root / ".git").mkdir(parents=True)
        state = root / ".hek" / "state"
        state.mkdir(parents=True)
        version_file = root / ".hek" / "VERSION"
        version_file.write_text("2.0.0\n", encoding="utf-8")
        record = state / "uninstall.json"
        record.write_text(json.dumps({"status": "uninstalled"}), encoding="utf-8")
        base = time.time()
        os.utime(version_file, (base - 10, base - 10))
        os.utime(record, (base, base))
        self.assertIsNone(scan_projects(str(root))[0].hek_version)

        # Re-onboarding writes a fresh version marker newer than the record.
        os.utime(version_file, (base + 10, base + 10))
        self.assertEqual(scan_projects(str(root))[0].hek_version, "2.0.0")

        # A non-uninstalled record does not hide the marker.
        record.write_text(json.dumps({"status": "installed"}), encoding="utf-8")
        os.utime(version_file, (base - 10, base - 10))
        os.utime(record, (base, base))
        self.assertEqual(scan_projects(str(root))[0].hek_version, "2.0.0")




    # ── environment / tool versions ───────────────────────────────────────
    def test_environment_service_parses_and_probes_versions(self) -> None:
        from hek_desktop.services import environment_service as env

        self.assertEqual(env.parse_version_output("v22.11.0\n"), "22.11.0")
        self.assertEqual(env.parse_version_output("claude 2.0.14 (Claude Code)"), "2.0.14")
        self.assertEqual(env.parse_version_output("OpenSpec 1.12.0"), "1.12.0")
        self.assertIsNone(env.parse_version_output("no version here"))

        versions = {
            "node": "v22.11.0",
            "openspec": "1.12.0",
            "claude": "2.0.14",
            "codex": None,
        }

        def fake_which(command):
            return f"/usr/bin/{command}" if command in versions else None

        def fake_run(_command, _path):
            value = versions.get(_command)
            return env.parse_version_output(value) if value else None

        with (
            patch.object(env.shutil, "which", side_effect=fake_which),
            patch.object(env, "_run_version", side_effect=fake_run),
            patch.object(env, "probe_core_version", return_value="2.0.0"),
        ):
            tools = env.probe_tools()
        self.assertEqual(
            [tool.name for tool in tools],
            ["Python", "Node.js", "OpenSpec", "HEK Core", "Claude Code"],
        )
        by_key = {tool.key: tool for tool in tools}
        self.assertEqual(by_key["python"].version, platform.python_version())
        self.assertEqual(by_key["node"].version, "22.11.0")
        self.assertEqual(by_key["openspec"].version, "1.12.0")
        self.assertEqual(by_key["core"].version, "2.0.0")
        self.assertEqual(by_key["claude"].version, "2.0.14")
        self.assertNotIn("codex", by_key)

        with (
            patch.object(env.shutil, "which", return_value=None),
            patch.object(env, "probe_core_version", return_value="2.0.0"),
        ):
            bare = env.probe_tools()
        self.assertEqual(
            [tool.key for tool in bare], ["python", "node", "openspec", "core"]
        )
        self.assertIsNone(bare[1].version)
        self.assertIsNone(bare[2].version)
        self.assertEqual(bare[3].version, "2.0.0")

    def test_ring_spinner_starts_and_stops(self) -> None:
        from hek_desktop.ui.spinner import RingSpinner

        spinner = RingSpinner(18, 2.5)
        self.addCleanup(spinner.close)
        self.assertFalse(spinner.spinning)
        self.assertTrue(spinner.isHidden())
        spinner.start()
        self.assertTrue(spinner.spinning)
        self.assertFalse(spinner.isHidden())
        spinner.stop()
        self.assertFalse(spinner.spinning)
        self.assertTrue(spinner.isHidden())

    def test_runtime_detection_on_home_shows_ring_spinner_while_loading(self) -> None:
        gate = threading.Event()
        started = threading.Event()

        def gated_probe():
            started.set()
            gate.wait(3.0)
            return list(self.fake_tools)

        with patch(
            "hek_desktop.components.runtime_environment_tags.probe_tools", side_effect=gated_probe
        ):
            window = self._make_window()
            page = window.workspace_list_page
            panel = page.runtime_tags
            self.assertTrue(started.wait(2.0))
            self.assertTrue(panel.detecting)
            # While loading, env names stay visible with an inline spinner each.
            self.assertEqual(panel.tags, ["Python", "Node.js", "OpenSpec", "HEK Core"])
            self.assertTrue(panel._tags_host.isVisible())
            loading_widgets = panel.tag_widgets
            self.assertEqual(len(loading_widgets), 4)
            for widget in loading_widgets:
                self.assertTrue(widget.spinner.spinning)
                self.assertFalse(widget.spinner.isHidden())
                self.assertFalse(widget.icon_label.pixmap().isNull())
                self.assertEqual(widget.toolTip(), widget.text())
            self.assertFalse(page.empty_create_button.isEnabled())

            gate.set()
            self.assertTrue(_wait(lambda: page.state == "empty" and panel.runtime_ready))
            self.assertEqual(
                panel.tags,
                ["Python 3.11.8", "Node.js 22.11.0", "OpenSpec 1.12.0", "HEK Core 2.0.0"],
            )
            for widget in panel.tag_widgets:
                self.assertFalse(hasattr(widget, "spinner"))
            self.assertTrue(page.empty_create_button.isEnabled())

    def test_agent_tags_show_names_with_spinners_while_loading(self) -> None:
        gate = threading.Event()
        started = threading.Event()

        def gated_probe():
            started.set()
            gate.wait(3.0)
            return [tool for tool in self.fake_tools if tool.key in ("claude", "codex")]

        with patch(
            "hek_desktop.components.agent_environment_tags.probe_agents",
            side_effect=gated_probe,
        ):
            window = self._make_window()
            page = window.workspace_list_page
            tags = page.agent_tags
            self.assertTrue(started.wait(2.0))
            self.assertTrue(tags.detecting)
            self.assertEqual(
                tags.tags,
                ["Claude Code", "Codex", "OpenCode", "Cursor", "Gemini CLI"],
            )
            self.assertTrue(tags._tags_host.isVisible())
            loading_widgets = tags.tag_widgets
            self.assertEqual(len(loading_widgets), 5)
            for widget in loading_widgets:
                self.assertTrue(widget.spinner.spinning)
                self.assertFalse(widget.spinner.isHidden())

            gate.set()
            self.assertTrue(_wait(lambda: not tags.detecting))
            self.assertEqual(tags.tags, ["Claude Code 2.0.14", "Codex 0.42.0"])
            for widget, expected_name, expected_version in zip(
                tags.tag_widgets, ("Claude Code", "Codex"), ("2.0.14", "0.42.0")
            ):
                self.assertFalse(hasattr(widget, "spinner"))
                self.assertEqual(widget.text_label.text(), expected_version)
                self.assertIn(expected_name, widget.toolTip())
                self.assertFalse(widget.icon_label.pixmap().isNull())

    def test_install_tool_builds_package_manager_commands(self) -> None:
        from hek_desktop.services import environment_service as env

        fake_completed = type(
            "Completed", (), {"returncode": 0, "stdout": "", "stderr": ""}
        )()
        with (
            patch.object(
                env.shutil,
                "which",
                side_effect=lambda command: "/usr/bin/npm" if command == "npm" else None,
            ),
            patch.object(env.subprocess, "run", return_value=fake_completed) as run_mock,
            patch.object(env, "_refresh_windows_path"),
        ):
            result = env.install_tool("openspec")
        self.assertTrue(result.ok)
        args = run_mock.call_args[0][0]
        self.assertIn("install", args)
        self.assertIn("-g", args)
        self.assertIn(env.OPENSPEC_PACKAGE, args)

        with patch.object(env.shutil, "which", return_value=None):
            missing = env.install_tool("node")
        self.assertFalse(missing.ok)
        self.assertTrue(missing.message)

    def test_home_runtime_tags_do_not_block_project_selection(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.services.environment_service import InstallResult

        self.fake_tools = [
            ToolInfo("python", "Python", "3.11.8"),
            ToolInfo("node", "Node.js", "22.11.0"),
            ToolInfo("openspec", "OpenSpec", None),
            ToolInfo("core", "HEK Core", "2.0.0"),
            ToolInfo("claude", "Claude Code", "2.0.14"),
            ToolInfo("codex", "Codex", "0.42.0"),
        ]
        install_calls: list[str] = []

        def fake_install(key: str) -> InstallResult:
            install_calls.append(key)
            if len(install_calls) == 1:
                return InstallResult(False, "network down")
            self.fake_tools = [
                ToolInfo("python", "Python", "3.11.8"),
                ToolInfo("node", "Node.js", "22.11.0"),
                ToolInfo("openspec", "OpenSpec", "1.12.0"),
                ToolInfo("core", "HEK Core", "2.0.0"),
                ToolInfo("claude", "Claude Code", "2.0.14"),
                ToolInfo("codex", "Codex", "0.42.0"),
            ]
            return InstallResult(True)

        with patch(
            "hek_desktop.components.runtime_environment_tags.install_tool", side_effect=fake_install
        ):
            window = self._make_window()
            page = window.workspace_list_page
            panel = page.runtime_tags
            self.assertTrue(_wait(lambda: page.state == "empty" and not panel.detecting))
            self.assertEqual(panel.refresh_button.toolTip(), "Refresh Environment")
            self.assertEqual(
                panel.tags,
                ["Python 3.11.8", "Node.js 22.11.0", "OpenSpec Not installed", "HEK Core 2.0.0"],
            )
            self.assertNotIn("python", panel.install_buttons)
            self.assertNotIn("node", panel.install_buttons)
            install_button = panel.install_buttons["openspec"]
            self.assertEqual(install_button.toolTip(), "Install OpenSpec")

            # Missing runtime no longer blocks selecting a project.
            self.assertFalse(panel.runtime_ready)
            self.assertTrue(page.empty_create_button.isEnabled())
            self.assertTrue(page.new_button.isEnabled())
            picked: list[str] = []
            page.directory_picker = lambda: picked.append("picked") or ""
            page.empty_create_button.click()
            self.assertEqual(picked, ["picked"])
            self.assertIsNone(window.project_hub_controller.dialog)

            # First install attempt fails -> error shown, still non-blocking.
            install_button.click()
            self.assertTrue(
                _wait(lambda: not panel.installing and panel.error_label.isVisible())
            )
            self.assertIn("network down", panel.error_label.text())
            self.assertTrue(page.empty_create_button.isEnabled())
            self.assertEqual(install_calls, ["openspec"])

            # Second attempt succeeds -> auto re-detect.
            panel.install_buttons["openspec"].click()
            self.assertTrue(_wait(lambda: not panel.detecting and panel.runtime_ready))
            self.assertEqual(install_calls, ["openspec", "openspec"])
            self.assertEqual(
                panel.tags,
                ["Python 3.11.8", "Node.js 22.11.0", "OpenSpec 1.12.0", "HEK Core 2.0.0"],
            )
            self.assertNotIn("openspec", panel.install_buttons)

            # AGENT environment lives on the home page as compact tags (no label).
            agent_tags = page.agent_tags
            self.assertTrue(_wait(lambda: not agent_tags.detecting))
            self.assertEqual(agent_tags.tags, ["Claude Code 2.0.14", "Codex 0.42.0"])
            self.assertTrue(agent_tags._tags_host.isVisible())

            set_language("zh-CN")
            self.assertEqual(panel.refresh_button.toolTip(), "刷新环境")

    def test_home_status_bar_icons_are_compact_consistent_material_glyphs(self) -> None:
        from PySide6.QtCore import QSize
        from hek_desktop.components.tag import TAG_ICON_SIZE, LoadingTag, ToolTag
        from hek_desktop.components.tool_icons import tool_icon, tool_icon_path
        from hek_desktop.services.environment_service import CORE_TOOLS, OPTIONAL_AGENT_TOOLS

        for key, _name, _command in (*CORE_TOOLS, *OPTIONAL_AGENT_TOOLS):
            self.assertIsNotNone(tool_icon_path(key), key)
            self.assertFalse(tool_icon(key).isNull(), key)

        self.fake_tools = [
            ToolInfo("python", "Python", "3.11.8"),
            ToolInfo("node", "Node.js", "22.11.0"),
            ToolInfo("openspec", "OpenSpec", None),
            ToolInfo("core", "HEK Core", "2.0.0"),
        ]
        window = self._make_window()
        page = window.workspace_list_page
        panel = page.runtime_tags
        self.assertTrue(_wait(lambda: page.state == "empty" and not panel.detecting))

        # Refresh glyph: Material Icons family like the title-bar actions, one size smaller.
        refresh = panel.refresh_button
        self.assertEqual(refresh.text(), "refresh")
        self.assertEqual(refresh.font().family(), "Material Icons")
        self.assertEqual(refresh.font().pixelSize(), 18)
        self.assertEqual(refresh.size(), QSize(28, 28))

        # Detected tools show brand icons plus version only; the name lives in tooltip/accessibility.
        tool_tags = [widget for widget in panel.tag_widgets if isinstance(widget, ToolTag)]
        self.assertEqual(len(tool_tags), 3)
        for tag, expected_name, expected_version in zip(
            tool_tags,
            ("Python", "Node.js", "HEK Core"),
            ("3.11.8", "22.11.0", "2.0.0"),
        ):
            self.assertEqual(tag.text_label.text(), expected_version)
            self.assertNotIn(expected_name, tag.text_label.text())
            self.assertIn(expected_name, tag.toolTip())
            self.assertEqual(tag.accessibleName(), f"{expected_name} {expected_version}")
            self.assertFalse(tag.icon_label.pixmap().isNull())
            self.assertEqual(tag.icon_label.size(), QSize(TAG_ICON_SIZE, TAG_ICON_SIZE))
            self.assertIsNotNone(tool_icon_path(tag.tool_key))

        # Missing installable tool: brand icon + status text, name only in tooltip.
        button = panel.install_buttons["openspec"]
        self.assertEqual(button.text(), "Not installed")
        self.assertEqual(button.iconSize(), QSize(TAG_ICON_SIZE, TAG_ICON_SIZE))
        self.assertFalse(button.icon().isNull())
        self.assertIsNotNone(tool_icon_path("openspec"))

        # Agent tags and loading tags use brand icons too.
        agent_tags = page.agent_tags
        self.assertTrue(_wait(lambda: not agent_tags.detecting))
        loading = LoadingTag("gemini", "Gemini CLI")
        self.addCleanup(loading.deleteLater)
        self.addCleanup(loading.stop)
        self.assertFalse(loading.icon_label.pixmap().isNull())
        self.assertEqual(loading.text(), "Gemini CLI")
        self.assertIsNotNone(tool_icon_path("gemini"))

    def test_project_selection_not_blocked_while_runtime_missing(self) -> None:
        self.service.create_workspace("Existing", str(self.tmp_path))
        self.fake_tools = [
            ToolInfo("python", "Python", "3.11.8"),
            ToolInfo("node", "Node.js", "22.11.0"),
            ToolInfo("openspec", "OpenSpec", None),
            ToolInfo("core", "HEK Core", "2.0.0"),
        ]
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(
            _wait(lambda: page.state == "ready" and not page.runtime_tags.detecting)
        )
        self.assertTrue(_wait(lambda: not page.agent_tags.detecting))
        self.assertEqual(page.agent_tags.tags, [])
        self.assertFalse(page.agent_tags._tags_host.isVisible())
        self.assertTrue(page.new_button.isVisible())
        self.assertTrue(page.new_button.isEnabled())
        picked: list[str] = []
        page.directory_picker = lambda: picked.append("picked") or ""
        page.new_button.click()
        self.assertEqual(picked, ["picked"])
        self.assertIsNone(window.project_hub_controller.dialog)

    # ── project detail & single-project routing ───────────────────────────




    def test_startup_does_not_auto_enter_single_project_workspace(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        root = self.tmp_path / "restored_single"
        root.mkdir()
        (root / "svc" / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace("RestoredSingle", str(root))
        self.settings.setValue(KEY_LAST_WORKSPACE, workspace.workspace_id)
        self.settings.sync()

        window = self._make_window()
        list_page = window.workspace_list_page
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        self.assertTrue(_wait(lambda: list_page.state == "ready"))
        self.assertEqual(list_page.list_widget.count(), 1)

    # ── HEK onboarding guide (single-repo workspace project) ──────────────













    def _start_onboarding_running(
        self, root_name: str, fake: FakeOnboardingService, driver: FakeAgentDriver
    ):
        from hek_desktop.components.onboarding.wizard import OnboardingWizard
        from hek_desktop.services.project_service import Project

        root = self.tmp_path / root_name
        (root / ".git").mkdir(parents=True)
        workspace = self.service.create_workspace(root_name, str(root))
        project = Project(
            name=root_name,
            path=str(root.resolve()),
            relative_path=".",
            hek_version=None,
        )
        window = self._make_window(onboarding_service=fake)
        wizard = OnboardingWizard(
            window,
            workspace,
            project,
            fake,
            projects=[project],
            desktop_request_service=FakeDesktopRequestService(),
        )
        wizard.open()
        self.assertTrue(_wait(lambda: wizard.next_button.isEnabled()))
        wizard.next_button.click()
        self.assertTrue(_wait(lambda: wizard.apply_button.isEnabled()))
        with patch(
            "hek_desktop.services.agent_runtime._driver_for",
            return_value=driver,
        ):
            wizard.apply_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard.current_step == 2
                    and wizard._agent_phase == "running"
                    and len(driver.requests) == 1
                )
            )
        return root, window, None, wizard

    def _pump(self, seconds: float) -> None:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            QApplication.processEvents()
            time.sleep(0.01)

    def test_onboarding_running_waits_for_state_machine_ready(self) -> None:
        fake = FakeOnboardingService()
        fake.checks_clean = True
        driver = FakeAgentDriver()
        _root, _window, detail, wizard = self._start_onboarding_running(
            "idle-prompt-repo", fake, driver
        )
        output_panel = wizard.integrating_step.output_panel

        # The structured turn is still running; no screen/idle heuristic may
        # complete or terminate onboarding before the state machine is `ready`.
        self.assertEqual(fake.check_calls, 1)
        self.assertEqual(fake.rollback_calls, 0)
        self.assertFalse(wizard.applied)
        self.assertEqual(wizard.current_step, 2)
        self.assertEqual(wizard._agent_phase, "running")
        self.assertTrue(_wait(lambda: "working" in output_panel.text()))

        # The agent reports `ready` through the state machine -> verification.
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and wizard._agent_phase == "finishing"
            )
        )
        self.assertFalse(wizard.applied)
        driver.finish()
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 0)
        self.assertIs(wizard.complete_step.output_panel, output_panel)
        self.assertIn("working", output_panel.text())
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: not wizard.isVisible()))

    def test_onboarding_running_does_not_exit_before_ready(self) -> None:
        fake = FakeOnboardingService()
        driver = FakeAgentDriver()
        _root, _window, detail, wizard = self._start_onboarding_running(
            "idle-incomplete-repo", fake, driver
        )
        integrating = wizard.integrating_step

        self.assertEqual(fake.check_calls, 1)
        self.assertEqual(fake.rollback_calls, 0)
        self.assertFalse(wizard.applied)
        self.assertEqual(wizard.current_step, 2)
        self.assertEqual(wizard._agent_phase, "running")
        self.assertTrue(integrating.spinner.spinning)
        self.assertFalse(integrating.retry_button.isVisible())
        self.assertIn("Agent is integrating HEK automatically", integrating.status_label.text())

        # The agent finishes its work and marks the state machine ready.
        fake.checks_clean = True
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and wizard._agent_phase == "finishing"
            )
        )
        driver.finish()
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 0)
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: not wizard.isVisible()))

    def test_onboarding_verified_waits_for_agent_to_finish_turn(self) -> None:
        fake = FakeOnboardingService()
        fake.checks_clean = True
        driver = FakeAgentDriver()
        _root, _window, detail, wizard = self._start_onboarding_running(
            "finishing-turn-repo", fake, driver
        )
        integrating = wizard.integrating_step

        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        # `ready` + clean check only verifies; the agent turn is still running,
        # so the UI must wait instead of completing early.
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and wizard._agent_phase == "finishing"
            )
        )
        self.assertFalse(wizard.applied)
        self.assertEqual(wizard.current_step, 2)
        self.assertEqual(
            integrating.status_label.text(),
            "HEK integration verified. Waiting for the agent to finish…",
        )

        self._pump(0.3)
        self.assertEqual(wizard._agent_phase, "finishing")
        self.assertFalse(wizard.applied)
        self.assertTrue(wizard._monitor.turn_running)

        # The structured turn finishes: now the wizard completes.
        driver.finish("Summary: all done.")
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        self.assertEqual(fake.rollback_calls, 0)
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: not wizard.isVisible()))

    def test_onboarding_exit_without_ready_state_does_not_complete(self) -> None:
        fake = FakeOnboardingService()
        fake.checks_clean = True
        driver = FakeAgentDriver(finish=True)
        _root, _window, detail, wizard = self._start_onboarding_running(
            "exit-without-ready-repo", fake, driver
        )
        integrating = wizard.integrating_step
        self.assertTrue(
            _wait(
                lambda: fake.check_calls == 2
                and fake.rollback_calls == 1
                and wizard._agent_phase == "failure"
            )
        )
        # A clean check alone is not completion when the agent never reported
        # `ready` through the state machine.
        self.assertFalse(wizard.applied)
        self.assertEqual(wizard.current_step, 2)
        self.assertIn(
            "Agent exited before marking the onboarding state ready.",
            integrating.failure_reasons_label.text(),
        )
        self.assertTrue(integrating.retry_button.isVisible())

        # Retry: the new structured turn reports ready -> clean check -> Done.
        retry_driver = FakeAgentDriver()
        with patch(
            "hek_desktop.services.agent_runtime._driver_for",
            return_value=retry_driver,
        ):
            integrating.retry_button.click()
            self.assertTrue(
                _wait(
                    lambda: wizard._agent_phase == "running"
                    and len(retry_driver.requests) == 1
                )
            )
        fake.agent_state_result = {
            "present": True,
            "valid": True,
            "state": "ready",
            "message": "hek check passed",
            "allowed_next": ["verifying"],
        }
        wizard._on_project_events([{"type": "onboarding.state"}])
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "finishing"
            )
        )
        retry_driver.finish()
        self.assertTrue(
            _wait(
                lambda: wizard._agent_phase == "success"
                and wizard.current_step == 2
                and wizard.applied
            )
        )
        wizard.finish_button.click()
        self.assertTrue(_wait(lambda: not wizard.isVisible()))

    def test_agent_dock_keeps_scroll_when_user_scrolls_up_during_stream(self) -> None:
        from hek_desktop.components.lifecycle import AgentDock

        dock = AgentDock()
        dock.resize(360, 260)
        dock.show()
        dock.set_messages(
            [{"type": "activity", "text": f"history {index}"} for index in range(30)]
        )
        dock.start_agent_output("Claude Code")
        dock.set_agent_output("\n".join(f"stream line {index}" for index in range(60)))
        bar = dock.scroll.verticalScrollBar()
        self.assertTrue(_wait(lambda: bar.maximum() > 0))
        self.assertTrue(_wait(lambda: dock._feed_stick_bottom))
        QApplication.processEvents()
        self.assertEqual(bar.value(), bar.maximum())

        # User scrolls up while the agent is still streaming: subsequent
        # output updates must not force the viewport back to the bottom.
        scroll_up_target = max(10, bar.maximum() // 2)
        bar.setValue(scroll_up_target)
        QApplication.processEvents()
        self.assertFalse(dock._feed_stick_bottom)
        for step in range(4):
            dock.set_agent_output(
                "\n".join(
                    f"stream line {index} step {step}" for index in range(80)
                )
            )
            QApplication.processEvents()
        self.assertLess(bar.value(), bar.maximum())
        self.assertFalse(dock._feed_stick_bottom)

        # Scrolling back to the bottom re-enables streaming auto-follow.
        bar.setValue(bar.maximum())
        QApplication.processEvents()
        self.assertTrue(dock._feed_stick_bottom)
        dock.set_agent_output(
            "\n".join(f"stream line {index} final" for index in range(100))
        )
        self.assertTrue(_wait(lambda: bar.value() == bar.maximum()))
        self.assertTrue(dock._feed_stick_bottom)
        dock.close()

    def test_agent_dock_stream_output_collapses_to_one_line_and_expands(self) -> None:
        from hek_desktop.components.lifecycle import AgentDock

        dock = AgentDock()
        dock.resize(360, 300)
        dock.show()
        dock.set_messages([])
        dock.start_agent_output("Claude Code")
        dock.set_agent_output("first line\nsecond line\nthird line")
        QApplication.processEvents()
        event = dock._stream_event
        self.assertIsNotNone(event)
        assert event is not None
        self.assertTrue(event["collapsed"])
        label = dock._stream_label
        toggle = dock._stream_toggle_button
        self.assertIsNotNone(label)
        self.assertIsNotNone(toggle)
        assert label is not None and toggle is not None
        self.assertEqual(label.text(), "third line")
        self.assertNotIn("\n", label.text())
        self.assertFalse(label.wordWrap())
        self.assertEqual(toggle.text(), "expand_more")
        self.assertEqual(toggle.toolTip(), "Expand agent output")

        # Collapsed output keeps streaming as a single-line preview without a
        # manual height clamp that would clip the padded label text.
        dock.set_agent_output("first line\nsecond line\nfourth line")
        self.assertEqual(label.text(), "fourth line")
        self.assertGreater(label.maximumHeight(), 22)
        self.assertGreaterEqual(
            label.sizeHint().height(), label.fontMetrics().lineSpacing()
        )
        self.assertTrue(_wait(lambda: label.height() >= label.sizeHint().height()))

        # Expanding reveals the complete output as before.
        toggle.click()
        QApplication.processEvents()
        self.assertFalse(event["collapsed"])
        self.assertIn("first line", label.text())
        self.assertIn("second line", label.text())
        self.assertIn("fourth line", label.text())
        self.assertTrue(label.wordWrap())
        self.assertEqual(toggle.text(), "expand_less")
        self.assertEqual(toggle.toolTip(), "Collapse agent output")

        # Collapse again shows only the latest output line.
        toggle.click()
        QApplication.processEvents()
        self.assertTrue(event["collapsed"])
        self.assertEqual(label.text(), "fourth line")
        self.assertGreater(label.maximumHeight(), 22)
        dock.close()

    def test_core_check_localization_covers_skills_and_agent_state(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.services.core_i18n import (
            localize_check_message,
            localize_check_name,
            localize_diagnostic,
        )

        blocked_state = {"code": "onboarding.blocked-state", "project": "repo-a", "state": "legacy"}
        self.assertEqual(
            localize_diagnostic(blocked_state),
            "repo-a: Legacy format (migrate or uninstall it first)",
        )
        self.assertEqual(localize_check_name("skills"), "Engineering skill")
        self.assertEqual(localize_check_name("skill-copies"), "Legacy Skill copies")
        self.assertEqual(localize_check_name("platform-skills"), "OpenSpec platform Skills")
        self.assertEqual(
            localize_check_message("skills", "engineering Skill 2.1.0 hosted by HEK Core (11 files)"),
            "engineering Skill 2.1.0 hosted by HEK Core (11 files)",
        )
        self.assertEqual(
            localize_check_message("skills", "engineering Skill assets missing from Core"),
            "engineering Skill assets missing from Core",
        )
        self.assertEqual(
            localize_check_message("skill-copies", "no legacy engineering Skill copies"),
            "no legacy engineering Skill copies",
        )
        self.assertEqual(
            localize_check_message(
                "platform-skills", "OpenSpec Skills ready in .claude/skills (8 files)"
            ),
            "OpenSpec Skills ready in .claude/skills (8 files)",
        )
        self.assertEqual(
            localize_check_message(
                "agent-onboarding", "agent state ready (valid state machine transitions)"
            ),
            "agent state ready (valid state machine transitions)",
        )
        set_language("zh-CN")
        self.assertEqual(
            localize_diagnostic(blocked_state),
            "repo-a：旧版格式（需先迁移或卸载）",
        )
        self.assertEqual(localize_check_name("skills"), "工程 Skill")
        self.assertEqual(localize_check_name("skill-copies"), "遗留 Skill 副本")
        self.assertEqual(localize_check_name("agent-onboarding"), "Agent 接入状态")
        self.assertEqual(
            localize_check_message("skills", "engineering Skill 2.1.0 hosted by HEK Core (11 files)"),
            "engineering Skill 2.1.0 由 HEK Core 托管（11 个文件）",
        )
        self.assertEqual(
            localize_check_message("skill-copies", "no legacy engineering Skill copies"),
            "无遗留 engineering Skill 副本",
        )
        self.assertEqual(
            localize_check_message(
                "skill-copies", "legacy engineering Skill copies present: .claude/skills/engineering"
            ),
            "存在遗留 engineering Skill 副本：.claude/skills/engineering",
        )
        self.assertEqual(
            localize_check_message(
                "agent-onboarding", "agent state ready (valid state machine transitions)"
            ),
            "Agent 状态 ready（状态机迁移合法）",
        )



    def test_onboarding_service_uses_real_core_engine(self) -> None:
        import shutil
        import subprocess

        if shutil.which("git") is None:
            self.skipTest("git is not available")
        try:
            import hek_core  # noqa: F401
        except ImportError:
            self.skipTest("HEK Core is not available")
        from hek_desktop.services.onboarding_service import OnboardingService

        root = self.tmp_path / "core-repo"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init"], capture_output=True, check=False)
        subprocess.run(
            ["git", "-C", str(root), "config", "user.email", "tester@example.com"],
            capture_output=True,
            check=False,
        )
        subprocess.run(
            ["git", "-C", str(root), "config", "user.name", "Tester"],
            capture_output=True,
            check=False,
        )
        (root / "README.md").write_text("# Demo\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "."], capture_output=True, check=False)
        subprocess.run(
            ["git", "-C", str(root), "commit", "-m", "init"], capture_output=True, check=False
        )

        service = OnboardingService()
        detected = service.detect(root)
        self.assertEqual(detected.get("state"), "fresh")
        planned = service.plan(
            root,
            {
                "tier": 2,
                "agent": "claude",
                "workspace_id": "ws-core",
                "unit_id": "core-repo",
                "primary": True,
            },
        )
        self.assertEqual(planned.get("status"), "preview", planned.get("errors"))
        self.assertTrue(planned.get("plan_id"))
        outcome = service.apply(root, str(planned["plan_id"]))
        self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))
        self.assertTrue((root / ".hek" / "VERSION").is_file())
        # Official kit assets are served from Core instead of copied into .hek/kit.
        self.assertFalse((root / ".hek" / "kit").exists())
        check = service.check(root)
        self.assertIsInstance(check.get("checks"), list)

        # Real Core uninstall plan/apply keeps project facts by default.
        from hek_desktop.services.uninstall_service import UninstallService

        uninstall = UninstallService()
        uninstall_plan = uninstall.plan(root)
        self.assertEqual(uninstall_plan.get("status"), "preview", uninstall_plan.get("errors"))
        self.assertTrue(uninstall_plan.get("plan_id"))
        removed_targets = [item["target"] for item in uninstall_plan.get("removals", [])]
        self.assertIn(".hek/VERSION", removed_targets)
        preserved_targets = [item["target"] for item in uninstall_plan.get("preserved", [])]
        self.assertIn(".hek/project/identity.yaml", preserved_targets)
        uninstall_outcome = uninstall.apply(root, str(uninstall_plan["plan_id"]))
        self.assertEqual(uninstall_outcome.get("status"), "ok", uninstall_outcome.get("errors"))
        self.assertFalse((root / ".hek" / "VERSION").exists())
        self.assertTrue((root / ".hek" / "project" / "identity.yaml").is_file())
        self.assertTrue((root / ".hek" / "state" / "uninstall.json").is_file())

    def test_reonboarding_upgrades_leftover_legacy_identity(self) -> None:
        import subprocess

        from hek_desktop.services.onboarding_service import OnboardingService

        root = self.tmp_path / "legacy-identity-repo"
        root.mkdir()
        subprocess.run(["git", "-C", str(root), "init"], capture_output=True, check=False)
        subprocess.run(
            ["git", "-C", str(root), "config", "user.email", "tester@example.com"],
            capture_output=True,
            check=False,
        )
        subprocess.run(
            ["git", "-C", str(root), "config", "user.name", "Tester"],
            capture_output=True,
            check=False,
        )
        hek_dir = root / ".hek" / "project"
        hek_dir.mkdir(parents=True)
        (hek_dir / "identity.yaml").write_text(
            "schema_version: 1\n"
            "kind: harness-unit\n"
            "workspace_id: ws-old\n"
            "unit_id: legacy-unit\n"
            "unit_kind: library\n"
            "publishes: []\n"
            "consumes: []\n",
            encoding="utf-8",
        )
        (root / "README.md").write_text("# Legacy\n", encoding="utf-8")
        subprocess.run(["git", "-C", str(root), "add", "."], capture_output=True, check=False)
        subprocess.run(
            ["git", "-C", str(root), "commit", "-m", "init"], capture_output=True, check=False
        )

        service = OnboardingService()
        detected = service.detect(root)
        self.assertEqual(detected.get("state"), "partial")
        self.assertEqual(detected.get("legacy_files"), [".hek/project/identity.yaml"])
        planned = service.plan(
            root,
            {
                "tier": 2,
                "agent": "claude",
                "workspace_id": "ws-reonboard",
                "unit_id": "legacy-unit",
                "primary": True,
            },
        )
        self.assertEqual(planned.get("status"), "preview", planned.get("errors"))
        identity_actions = [
            action
            for action in planned.get("plan", {}).get("actions", [])
            if action.get("target") == ".hek/project/identity.yaml"
        ]
        self.assertEqual(len(identity_actions), 1)
        self.assertEqual(identity_actions[0].get("kind"), "sync")
        self.assertIn("v1 -> v2", identity_actions[0].get("reason", ""))
        outcome = service.apply(root, str(planned["plan_id"]))
        self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))
        identity = (root / ".hek" / "project" / "identity.yaml").read_text(encoding="utf-8")
        self.assertIn("schema_version: 2", identity)
        self.assertIn("ws-reonboard", identity)
        self.assertIn("unit_id: legacy-unit", identity)
        self.assertEqual(service.detect(root).get("state"), "current")





















    # ── MCP-originated Desktop confirmation requests ──────────────────────


    def test_desktop_user_prompt_dialog_confirm_single_multi_and_extension(self) -> None:
        from hek_desktop.components.desktop_requests import ChoiceDialog
        from hek_desktop.i18n import set_language

        dialog = ChoiceDialog()
        self.addCleanup(dialog.deleteLater)
        results: list[dict] = []
        dialog.answer_submitted.connect(results.append)

        dialog.set_request(
            {
                "params": {
                    "kind": "confirm",
                    "title": "Proceed with onboarding?",
                    "message": "This writes HEK-managed files.",
                }
            }
        )
        self.assertEqual(dialog.title_label.text(), "Proceed with onboarding?")
        self.assertFalse(dialog.message_label.isHidden())
        self.assertTrue(dialog.confirm_button.isEnabled())
        self.assertEqual(dialog.confirm_button.text(), "Confirm")
        dialog.confirm_button.click()
        self.assertEqual(results[-1], {"kind": "confirm", "confirmed": True})

        dialog.set_request(
            {
                "params": {
                    "kind": "single",
                    "title": "Choose repository",
                    "options": [
                        {"id": "api", "label": "api", "description": "Backend"},
                        {"id": "web", "label": "web"},
                    ],
                }
            }
        )
        self.assertEqual(len(dialog.option_controls), 2)
        self.assertFalse(dialog.option_controls[0].isChecked())
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.option_controls[1].setChecked(True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.confirm_button.click()
        self.assertEqual(results[-1], {"kind": "single", "selected": ["web"]})

        dialog.set_request(
            {
                "params": {
                    "kind": "multi",
                    "title": "Select targets",
                    "options": [
                        {"id": "a", "label": "A"},
                        {"id": "b", "label": "B"},
                        {"id": "c", "label": "C"},
                    ],
                    "min_selected": 1,
                    "max_selected": 2,
                }
            }
        )
        self.assertFalse(dialog.confirm_button.isEnabled())
        dialog.option_controls[0].setChecked(True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.option_controls[1].setChecked(True)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.option_controls[2].setChecked(True)
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("3 selected", dialog.helper_label.text())
        dialog.option_controls[1].setChecked(False)
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.confirm_button.click()
        self.assertEqual(results[-1], {"kind": "multi", "selected": ["a", "c"]})

        dialog.set_request({"params": {"kind": "future_form", "title": "Future"}})
        self.assertFalse(dialog.confirm_button.isEnabled())
        self.assertIn("Unsupported prompt type", dialog.helper_label.text())

        set_language("zh-CN")
        dialog.set_request({"params": {"kind": "confirm", "title": "继续？"}})
        self.assertEqual(dialog.confirm_button.text(), "确认")
        self.assertEqual(dialog.cancel_button.text(), "取消")
        set_language("en")

    def test_desktop_user_prompt_dialog_text_and_form_kinds(self) -> None:
        from hek_desktop.components.desktop_requests import ChoiceDialog

        dialog = ChoiceDialog()
        results: list[dict] = []
        dialog.answer_submitted.connect(results.append)

        dialog.set_request(
            {
                "params": {
                    "kind": "text",
                    "title": "Why?",
                    "placeholder": "reason",
                    "default": "initial",
                    "max_length": 20,
                }
            }
        )
        control = dialog.text_input
        self.assertIsNotNone(control)
        assert control is not None
        self.assertEqual(control.placeholderText(), "reason")
        self.assertEqual(control.text(), "initial")
        self.assertEqual(dialog.helper_label.text(), "Enter your answer, then submit.")
        control.setText("")
        QApplication.processEvents()
        self.assertFalse(dialog.confirm_button.isEnabled())
        control.setText("because")
        QApplication.processEvents()
        self.assertTrue(dialog.confirm_button.isEnabled())
        dialog.confirm_button.click()
        self.assertEqual(results[-1], {"kind": "text", "text": "because"})

        dialog.set_request(
            {
                "params": {
                    "kind": "form",
                    "title": "Details",
                    "fields": [
                        {
                            "id": "name",
                            "type": "text",
                            "label": "Name",
                            "required": True,
                            "max_length": 20,
                        },
                        {
                            "id": "target",
                            "type": "single",
                            "label": "Target",
                            "default": "dev",
                            "options": [
                                {"id": "dev", "label": "Dev"},
                                {"id": "prod", "label": "Prod"},
                            ],
                        },
                        {
                            "id": "tags",
                            "type": "multi",
                            "label": "Tags",
                            "options": [
                                {"id": "a", "label": "A", "default": True},
                                {"id": "b", "label": "B"},
                            ],
                        },
                        {
                            "id": "count",
                            "type": "integer",
                            "label": "Count",
                            "required": True,
                            "min_value": 1,
                            "max_value": 5,
                        },
                    ],
                }
            }
        )
        self.assertFalse(dialog.confirm_button.isEnabled())
        controls = dialog.field_controls
        controls["name"].setText("demo")
        controls["count"].setText("2")
        QApplication.processEvents()
        self.assertTrue(dialog.confirm_button.isEnabled())
        controls["count"].setText("9")
        QApplication.processEvents()
        self.assertFalse(dialog.confirm_button.isEnabled())
        controls["count"].setText("2")
        dialog.confirm_button.click()
        self.assertEqual(
            results[-1],
            {
                "kind": "form",
                "values": {
                    "name": "demo",
                    "target": "dev",
                    "tags": ["a"],
                    "count": 2,
                },
            },
        )
        self.assertEqual(dialog.helper_label.text(), "Fill in the required fields, then submit.")
        dialog.set_error("failed")
        self.assertEqual(dialog.helper_label.text(), "failed")
        dialog.dismiss()

    def test_desktop_user_prompt_host_answers_cancels_and_expires(self) -> None:
        from PySide6.QtWidgets import QWidget

        from hek_desktop.components.desktop_requests import PromptHost

        root = self.tmp_path / "prompt-host"
        root.mkdir()
        fake = FakeDesktopRequestService()
        session = fake.create_session(root, kind="onboarding")
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        host = PromptHost(
            parent,
            fake,
            session_id=session["session_id"],
            project_root=str(root),
        )
        host.start()

        q1 = f"req-00000001-{uuid.uuid4().hex[:4]}"
        fake.queue_user_prompt(
            {
                "request_id": q1,
                "session_id": session["session_id"],
                "project_root": str(root),
                "params": {
                    "kind": "single",
                    "title": "Choose target",
                    "options": [
                        {"id": "api", "label": "api"},
                        {"id": "web", "label": "web"},
                    ],
                },
                "expires_at": "9999-01-01T00:00:00Z",
            }
        )
        host.poll()
        self.assertTrue(_wait(lambda: host.dialog is not None))
        dialog = host.dialog
        self.assertEqual(dialog.title_label.text(), "Choose target")
        dialog.option_controls[0].setChecked(True)
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: host.dialog is None))
        self.assertTrue(
            _wait(lambda: fake._find_prompt(q1)["status"] == "answered")
        )
        self.assertEqual(fake._find_prompt(q1)["result"], {"kind": "single", "selected": ["api"]})
        self.assertTrue(
            any(call[0] == "answer_user_prompt" for call in fake.calls)
        )

        q2 = f"req-00000002-{uuid.uuid4().hex[:4]}"
        fake.queue_user_prompt(
            {
                "request_id": q2,
                "session_id": session["session_id"],
                "project_root": str(root),
                "params": {
                    "kind": "multi",
                    "title": "Select many",
                    "options": [
                        {"id": "a", "label": "A"},
                        {"id": "b", "label": "B"},
                    ],
                    "min_selected": 1,
                    "max_selected": 2,
                },
                "expires_at": "9999-01-01T00:00:00Z",
            }
        )
        host.poll()
        self.assertTrue(_wait(lambda: host.dialog is not None))
        host.dialog.cancel_button.click()
        self.assertTrue(_wait(lambda: host.dialog is None))
        self.assertTrue(_wait(lambda: fake._find_prompt(q2)["status"] == "cancelled"))
        self.assertTrue(
            any(call[0] == "cancel_user_prompt" for call in fake.calls)
        )

        q3 = f"req-00000003-{uuid.uuid4().hex[:4]}"
        fake.queue_user_prompt(
            {
                "request_id": q3,
                "session_id": session["session_id"],
                "project_root": str(root),
                "params": {"kind": "confirm", "title": "Expire me"},
                "expires_at": "2000-01-01T00:00:00Z",
            }
        )
        host.poll()
        self.assertTrue(_wait(lambda: fake._find_prompt(q3)["status"] == "expired"))
        self.assertTrue(_wait(lambda: host.dialog is None))
        host.stop()


    def test_desktop_prompt_host_answers_agent_permission_request(self) -> None:
        from PySide6.QtWidgets import QWidget

        from hek_desktop.components.desktop_requests import PromptHost

        root = self.tmp_path / "permission-host"
        root.mkdir()
        fake = FakeDesktopRequestService()
        session = fake.create_session(root, kind="workspace")
        parent = QWidget()
        self.addCleanup(parent.deleteLater)
        host = PromptHost(
            parent,
            fake,
            session_id=session["session_id"],
            project_root=str(root),
        )
        host.start()

        request_id = f"req-perm-{uuid.uuid4().hex[:6]}"
        fake.queue_user_prompt(
            {
                "request_id": request_id,
                "operation": "agent.permission",
                "session_id": session["session_id"],
                "project_root": str(root),
                "params": {
                    "title": "Allow Bash?",
                    "message": "Run ls -la",
                    "tool_name": "Bash",
                    "options": [
                        {"id": "allow_once", "label": "Allow once", "kind": "allow_once"},
                        {"id": "deny", "label": "Deny", "kind": "reject_once"},
                    ],
                },
                "expires_at": "9999-01-01T00:00:00Z",
            }
        )
        host.poll()
        self.assertTrue(_wait(lambda: host.dialog is not None))
        dialog = host.dialog
        assert dialog is not None
        self.assertEqual(dialog.title_label.text(), "Allow Bash?")
        self.assertEqual(dialog.message_label.text(), "Run ls -la")
        self.assertEqual(len(dialog.option_controls), 2)
        dialog.option_controls[0].setChecked(True)
        dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: host.dialog is None))
        self.assertTrue(
            _wait(lambda: fake._find_prompt(request_id)["status"] == "answered")
        )
        self.assertEqual(
            fake._find_prompt(request_id)["result"],
            {"kind": "permission", "selected": ["allow_once"]},
        )
        host.stop()

    def test_desktop_request_service_user_prompt_wrappers(self) -> None:
        from hek_desktop.services.desktop_request_service import DesktopRequestService

        calls: list[tuple] = []

        class FakeCore:
            def create_desktop_session(self, root, *, kind="terminal", workspace_id=None):
                calls.append(("create", str(root), kind, workspace_id))
                return {
                    "session_id": "ds-1",
                    "token": "tok",
                    "env": {
                        "HEK_DESKTOP_SESSION_ID": "ds-1",
                        "HEK_DESKTOP_SESSION_TOKEN": "tok",
                    },
                }

            def end_desktop_session(self, session_id):
                calls.append(("end", session_id))
                return True

            def list_requests(self, root, *, status=None, session_id=None):
                calls.append(("list", str(root), status, session_id))
                return [
                    {
                        "operation": "user.prompt",
                        "request_id": "req-1",
                        "session_id": session_id,
                        "status": status,
                    },
                    {"operation": "agent.normalize", "request_id": "req-2"},
                ]

            def decide_request(self, root, request_id, status, *, result=None, error=None, actor="desktop-gui"):
                calls.append(("decide", str(root), request_id, status, result, error))
                return {"status": status, "request_id": request_id, "result": result, "error": error}

        root = self.tmp_path / "service-fake"
        root.mkdir()
        service = DesktopRequestService(requests=FakeCore())
        session = service.create_session(root, kind="onboarding", workspace_id="ws-1")
        self.assertEqual(session["session_id"], "ds-1")
        self.assertTrue(service.end_session("ds-1"))
        prompts = service.list_user_prompts(root, session_id="ds-1")
        self.assertEqual([item["request_id"] for item in prompts], ["req-1"])
        self.assertEqual(
            service.answer_user_prompt(
                root, "req-1", {"kind": "confirm", "confirmed": True}
            )["status"],
            "answered",
        )
        self.assertEqual(service.cancel_user_prompt(root, "req-1")["status"], "cancelled")
        self.assertEqual(service.expire_user_prompt(root, "req-1")["status"], "expired")
        self.assertIn(("create", str(root), "onboarding", "ws-1"), calls)
        self.assertIn(("end", "ds-1"), calls)


    def test_project_event_watcher_delivers_appended_events(self) -> None:
        import os
        from unittest.mock import patch as mock_patch

        from hek_desktop.ui.project_events import ProjectEventWatcher

        root = self.tmp_path / "watcher-events"
        root.mkdir()
        received: list[dict] = []
        with mock_patch.dict(
            os.environ, {"HEK_GLOBAL_DIR": str(self.tmp_path / "watcher-global")}
        ):
            from hek_core.engine import events

            watcher = ProjectEventWatcher(None, lambda: str(root), received.extend)
            watcher.start()
            # Events existing before bind are not replayed.
            watcher.refresh_now()
            self.assertEqual(received, [])
            events.emit_event(root, "onboarding.state", {"state": "pending"})
            events.emit_event(root, "desktop_request", {"action": "created"})
            watcher.refresh_now()
            self.assertEqual(
                [item["type"] for item in received],
                ["onboarding.state", "desktop_request"],
            )
            watcher.refresh_now()
            self.assertEqual(len(received), 2)
            events.emit_event(root, "lifecycle.updated", {"action": "created"})
            watcher.refresh_now()
            self.assertEqual(received[-1]["type"], "lifecycle.updated")
            watcher.stop()
            self.assertEqual(received and watcher._root, "")

    # ── phase 4: single event hub + workspace binding sync ──────────────

    def test_workspace_binding_service_syncs_and_removes(self) -> None:
        import os
        from unittest.mock import patch as mock_patch

        try:
            from hek_core.engine.federation import identity as identity_mod
            from hek_core.engine.federation.binding import get_binding
        except ImportError:
            self.skipTest("HEK Core is not available")
        from hek_desktop.services.workspace_binding_service import (
            WorkspaceBindingService,
        )

        base = self.tmp_path / "binding-ws"
        repos = {}
        for name, primary in (("api", True), ("web", False)):
            repo = base / name
            (repo / ".git").mkdir(parents=True)
            identity_mod.write_identity(
                repo,
                {
                    "schema_version": 2,
                    "kind": "harness-unit",
                    "unit_id": name,
                    "unit_kind": "backend" if primary else "frontend",
                    "workspaces": [
                        {"workspace_id": "ws-binding", "primary": primary}
                    ],
                    "publishes": [],
                    "consumes": [],
                },
            )
            repos[name] = repo
        global_dir = self.tmp_path / "binding-global"
        with mock_patch.dict(
            os.environ,
            {
                "HEK_GLOBAL_DIR": str(global_dir),
                "HEK_WORKSPACE_BINDINGS": str(global_dir / "bindings"),
            },
        ):
            service = WorkspaceBindingService()
            # No identities yet: skipped, nothing written.
            empty = self.tmp_path / "binding-empty"
            (empty / ".git").mkdir(parents=True)
            skipped = service.sync_workspace("ws-empty", empty)
            self.assertEqual(skipped["status"], "skipped")
            self.assertIsNone(get_binding("ws-empty"))

            result = service.sync_workspace("ws-binding", base, name="Binding WS")
            self.assertEqual(result["status"], "ok", result)
            self.assertEqual(result["primary_unit_id"], "api")
            binding = get_binding("ws-binding")
            self.assertIsNotNone(binding)
            self.assertEqual(binding["name"], "Binding WS")
            self.assertEqual(binding["primary_unit_id"], "api")
            self.assertEqual(
                sorted(unit["unit_id"] for unit in binding["units"]), ["api", "web"]
            )
            unit_paths = {
                unit["unit_id"]: Path(unit["path"]).resolve()
                for unit in binding["units"]
            }
            self.assertEqual(unit_paths["api"], repos["api"].resolve())
            self.assertEqual(unit_paths["web"], repos["web"].resolve())

            self.assertTrue(service.remove_binding("ws-binding"))
            self.assertIsNone(get_binding("ws-binding"))


    # ── read-only agent output viewer ─────────────────────────────────────
    def test_output_log_view_is_read_only_and_appends(self) -> None:
        from PySide6.QtTest import QTest

        from hek_desktop.components.output_log import OutputLogPanel, OutputLogView

        view = OutputLogView()
        view.resize(480, 240)
        view.show()
        self.addCleanup(view.close)
        self.assertTrue(view.isReadOnly())
        view.append_text("first line\nsecond line")
        view.append_text("\r\nthird line")
        self.assertEqual(view.text(), "first line\nsecond line\nthird line")
        QTest.keyClicks(view, "ignored")
        QApplication.processEvents()
        self.assertEqual(view.text(), "first line\nsecond line\nthird line")
        view.clear()
        self.assertEqual(view.text(), "")
        view.set_text("reset")
        self.assertEqual(view.text(), "reset")

        panel = OutputLogPanel(title="Run", subtitle="repo")
        panel.resize(480, 280)
        panel.show()
        self.addCleanup(panel.close)
        expanded: list[bool] = []
        panel.expand_toggled.connect(expanded.append)
        self.assertEqual(panel.title_label.text(), "Run")
        self.assertEqual(panel.subtitle_label.text(), "repo")
        self.assertEqual(panel.expand_button.toolTip(), "Expand output")
        panel.expand_button.click()
        QApplication.processEvents()
        self.assertTrue(panel.expanded)
        self.assertEqual(expanded, [True])
        self.assertEqual(panel.expand_button.toolTip(), "Restore output")
        panel.expand_button.click()
        QApplication.processEvents()
        self.assertFalse(panel.expanded)
        self.assertEqual(expanded, [True, False])
        panel.set_expanded(True)
        self.assertEqual(expanded, [True, False])
        panel.append_text("log line")
        self.assertEqual(panel.text(), "log line")
        panel.clear()
        self.assertEqual(panel.text(), "")
        panel.set_header("Updated", "cwd")
        self.assertEqual(panel.title_label.text(), "Updated")
        self.assertEqual(panel.subtitle_label.text(), "cwd")
        panel.set_expand_visible(False)
        self.assertFalse(panel.expand_button.isVisible())
        panel.set_header_visible(False)
        self.assertFalse(panel.title_label.isVisible())
        self.assertFalse(panel.subtitle_label.isVisible())

    def test_upgrade_dialog_uses_read_only_output_panel(self) -> None:
        from hek_desktop.components.upgrade.dialog import UpgradeDialog
        from hek_desktop.services.project_service import Project

        class FakeUpgradeService:
            def plan(self, *_args, **_kwargs):
                return {"status": "blocked", "errors": []}

            def current_version(self):
                return "2.0.0"

        root = self.tmp_path / "upgrade-output"
        root.mkdir()
        project = Project(
            name="upgrade-output",
            path=str(root),
            relative_path=".",
            hek_version="2.0.0",
        )
        dialog = UpgradeDialog(
            None,
            project,
            FakeUpgradeService(),
            desktop_request_service=FakeDesktopRequestService(),
        )
        self.addCleanup(dialog.deleteLater)
        self.assertFalse(hasattr(dialog, "terminal_panel"))
        self.assertTrue(dialog.output_panel.view.isReadOnly())
        self.assertEqual(dialog.output_panel.title_label.text(), "")
        dialog.output_panel.set_header("Claude Code · upgrade-output", str(root))
        dialog.output_panel.append_text("verify output")
        self.assertEqual(dialog.output_panel.text(), "verify output")
        self.assertEqual(dialog.result_output_title.text(), "Agent output")
        panel = dialog.output_panel
        dialog._attach_output_to_result()
        self.assertIs(dialog.output_panel, panel)
        self.assertIs(panel.parentWidget(), dialog.result_output_host)
        self.assertFalse(dialog.result_output_host.isHidden())
        self.assertFalse(dialog.result_output_title.isHidden())
        self.assertEqual(panel.text(), "verify output")

    # ── settings window ───────────────────────────────────────────────────
    def test_settings_dialog_opens_from_home_and_closes(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.navigation import PageKey

        window = self._make_window()
        window.workspace_list_page.settings_button.click()
        controller = window.settings_dialog_controller
        self.assertTrue(_wait(lambda: controller.dialog is not None))
        dialog = controller.dialog
        assert dialog is not None
        self.assertTrue(dialog.isVisible())
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        self.assertEqual(dialog.back_button.toolTip(), "Back")
        self.assertEqual(dialog.title_label.text(), "Settings")
        self.assertEqual(dialog.windowTitle(), "Settings")

        self.assertEqual(dialog.section_list.count(), 3)
        self.assertEqual(dialog.section_list.item(2).text(), "General Gates")
        self.assertEqual(dialog.section_list.item(0).text(), "Global Settings")
        self.assertEqual(dialog.section_list.item(1).text(), "Workspace Settings")
        dialog.select_section(1)
        self.assertEqual(dialog.content_stack.currentIndex(), 1)

        # Language switch retranslates the dialog live.
        set_language("zh-CN")
        self.assertEqual(dialog.title_label.text(), "设置")
        self.assertEqual(dialog.back_button.toolTip(), "返回")
        set_language("en")

        dialog.back_button.click()
        self.assertTrue(_wait(lambda: controller.dialog is None))
        window.workspace_list_page.settings_button.click()
        self.assertTrue(_wait(lambda: controller.dialog is not None))

    # ── i18n ──────────────────────────────────────────────────────────────
    def test_theme_setting_default_light_dark_switch_and_persistence(self) -> None:
        from hek_desktop.i18n import set_language
        from hek_desktop.theme import (
            DARK_M3,
            KEY_THEME,
            LIGHT_M3,
            M3,
            current_theme,
            set_theme,
        )
        from hek_desktop.ui import style as style_mod
        from hek_desktop.navigation import PageKey

        window = self._make_window()
        self.assertEqual(current_theme(), "light")
        self.assertEqual(M3["surface"], LIGHT_M3["surface"])
        self.assertIn(LIGHT_M3["surface"], style_mod.APP_QSS)

        window.workspace_list_page.settings_button.click()
        self.assertTrue(_wait(lambda: window.settings_dialog_controller.dialog is not None))
        settings_win = window.settings_dialog_controller.dialog
        self.assertEqual(settings_win.theme_combo.currentData(), "light")
        self.assertEqual(settings_win.theme_combo.itemText(0), "Light")
        self.assertEqual(settings_win.theme_combo.itemText(1), "Dark")

        # Switch to dark live: tokens, stylesheet, palette and setting update.
        dark_index = settings_win.theme_combo.findData("dark")
        settings_win.theme_combo.setCurrentIndex(dark_index)
        self.assertEqual(current_theme(), "dark")
        self.assertEqual(self.settings.value(KEY_THEME), "dark")
        self.assertEqual(M3["surface"], DARK_M3["surface"])
        self.assertIn(DARK_M3["surface"], style_mod.APP_QSS)
        self.assertIn(
            f'QLabel[m3Color="on_surface_variant"] {{ color: {DARK_M3["on_surface_variant"]};',
            style_mod.APP_QSS,
        )
        self.assertEqual(
            self.app.palette().window().color().name(),
            DARK_M3["surface"].lower(),
        )

        # Theme labels follow language switching.
        zh_index = settings_win.language_combo.findData("zh-CN")
        settings_win.language_combo.setCurrentIndex(zh_index)
        self.assertEqual(settings_win.theme_combo.itemText(0), "浅色")
        self.assertEqual(settings_win.theme_combo.itemText(1), "深色")
        set_language("en")
        self.assertEqual(settings_win.theme_combo.itemText(0), "Light")

        # Persisted theme is restored on startup.
        window.close()
        window.deleteLater()
        QApplication.processEvents()
        set_theme("light")
        window2 = self._make_window(settings=self.settings)
        self.assertEqual(current_theme(), "dark")
        self.assertEqual(M3["surface"], DARK_M3["surface"])
        window2.workspace_list_page.settings_button.click()
        self.assertTrue(_wait(lambda: window2.settings_dialog_controller.dialog is not None))
        settings_win2 = window2.settings_dialog_controller.dialog
        self.assertEqual(settings_win2.theme_combo.currentData(), "dark")
        light_index = settings_win2.theme_combo.findData("light")
        settings_win2.theme_combo.setCurrentIndex(light_index)
        self.assertEqual(current_theme(), "light")
        self.assertEqual(self.settings.value(KEY_THEME), "light")
        self.assertEqual(M3["surface"], LIGHT_M3["surface"])

    def test_invalid_stored_theme_falls_back_to_light(self) -> None:
        from hek_desktop.theme import KEY_THEME, current_theme

        self.settings.setValue(KEY_THEME, "sepia")
        self.settings.sync()
        window = self._make_window()
        self.assertIsNotNone(window)
        self.assertEqual(current_theme(), "light")


    def test_agent_working_language_setting_and_prompt_instruction(self) -> None:
        from hek_desktop.i18n import KEY_LANGUAGE
        from hek_desktop.navigation import PageKey
        from hek_desktop.services.agent_language import (
            KEY_AGENT_LANGUAGE,
            agent_language_instruction,
            append_agent_language_instruction,
            current_agent_language,
            resolve_agent_language,
            set_agent_language,
        )
        # Default: follow the interface language.
        self.assertEqual(resolve_agent_language("en"), "en")
        self.assertIn("Communication language: English", agent_language_instruction("en"))
        self.assertEqual(resolve_agent_language("zh-CN"), "zh-CN")
        self.assertIn(
            "Communication language: Simplified Chinese (简体中文)",
            agent_language_instruction("zh-CN"),
        )
        self.assertIn(
            "Communication language: English",
            append_agent_language_instruction("Verify the upgrade."),
        )

        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "empty"))
        page.settings_button.click()
        self.assertTrue(_wait(lambda: window.settings_dialog_controller.dialog is not None))
        settings_win = window.settings_dialog_controller.dialog
        combo = settings_win.agent_language_combo
        self.assertEqual(combo.currentData(), "auto")
        self.assertEqual(combo.currentText(), "Follow interface language")
        self.assertEqual(settings_win.global_section.agent_language_label.text(), "Agent working language")
        # Global Settings combos use the "medium" combo size with a consistent
        # width so long labels are never clipped.
        for widget in (
            settings_win.language_combo,
            settings_win.agent_language_combo,
            settings_win.theme_combo,
        ):
            self.assertEqual(widget.size_name, "medium")
            self.assertEqual(widget.font().pixelSize(), 14)
            self.assertEqual(widget.width(), 260)
            self.assertGreaterEqual(
                widget.width(),
                widget.fontMetrics().horizontalAdvance(widget.currentText()) + 48,
            )
            self.assertEqual(widget.view().font().pixelSize(), 14)

        # MaterialComboBox supports large / medium / small sizes.
        from hek_desktop.ui.widgets import MaterialComboBox

        expected_sizes = {"large": 16, "medium": 14, "small": 12}
        for size_name, pixel_size in expected_sizes.items():
            box = MaterialComboBox(size=size_name)
            self.assertEqual(box.size_name, size_name)
            self.assertEqual(box.font().pixelSize(), pixel_size)
            self.assertEqual(box.view().font().pixelSize(), pixel_size)
            self.assertEqual(box.property("comboSize"), size_name)
        box.set_size("large")
        self.assertEqual(box.size_name, "large")
        self.assertEqual(box.font().pixelSize(), 16)
        box.set_size("bogus")
        self.assertEqual(box.size_name, "medium")
        settings_panel = settings_win.gates_panel
        self.assertEqual(settings_panel.preset_combo.size_name, "small")
        self.assertEqual(settings_panel.group_combo.size_name, "small")
        self.assertEqual(settings_panel.search_field.size_name, "small")
        self.assertEqual(settings_panel.search_field.font().pixelSize(), 12)

        # Line edits and search fields support large / medium / small sizes.
        from hek_desktop.ui.widgets import MaterialLineEdit, MaterialSearchField

        for size_name, pixel_size in expected_sizes.items():
            edit = MaterialLineEdit(size=size_name)
            self.assertEqual(edit.size_name, size_name)
            self.assertEqual(edit.font().pixelSize(), pixel_size)
            self.assertEqual(edit.property("inputSize"), size_name)
            search = MaterialSearchField(size=size_name, placeholder="Find")
            self.assertEqual(search.size_name, size_name)
            self.assertEqual(search.font().pixelSize(), pixel_size)
            self.assertTrue(search.property("searchField"))
            self.assertEqual(search.placeholderText(), "Find")
            self.assertFalse(search.clear_action.isVisible())
            search.setText("abc")
            self.assertTrue(search.clear_action.isVisible())
            search.clear()
            self.assertEqual(search.text(), "")
        edit.set_size("large")
        self.assertEqual(edit.size_name, "large")
        self.assertEqual(edit.font().pixelSize(), 16)
        edit.set_size("bogus")
        self.assertEqual(edit.size_name, "medium")

        # Pick an explicit agent language independent of the UI language.
        combo.setCurrentIndex(combo.findData("zh-CN"))
        QApplication.processEvents()
        self.assertEqual(current_agent_language(), "zh-CN")
        self.assertEqual(self.settings.value(KEY_AGENT_LANGUAGE), "zh-CN")
        self.assertEqual(resolve_agent_language("en"), "zh-CN")

        # Switching UI language localizes the labels but keeps the explicit choice.
        index = settings_win.language_combo.findData("zh-CN")
        settings_win.language_combo.setCurrentIndex(index)
        QApplication.processEvents()
        self.assertEqual(current_agent_language(), "zh-CN")
        self.assertEqual(settings_win.global_section.agent_language_label.text(), "Agent 工作语言")
        self.assertEqual(combo.itemText(combo.findData("auto")), "跟随界面语言")
        self.assertEqual(self.settings.value(KEY_LANGUAGE), "zh-CN")

        # Back to "auto" follows the active UI language (now Chinese).
        combo.setCurrentIndex(combo.findData("auto"))
        QApplication.processEvents()
        self.assertEqual(current_agent_language(), "auto")
        self.assertEqual(self.settings.value(KEY_AGENT_LANGUAGE), "auto")
        self.assertEqual(resolve_agent_language(), "zh-CN")

        # A new window restores the persisted preference.
        combo.setCurrentIndex(combo.findData("en"))
        QApplication.processEvents()
        set_agent_language("auto")
        window2 = self._make_window()
        self.assertEqual(current_agent_language(), "en")
        self.assertEqual(window2.workspace_list_page.title_label.text(), "选择项目")

        # Prompt fragment does not duplicate when already present.
        once = append_agent_language_instruction("Prompt")
        self.assertEqual(
            append_agent_language_instruction(once).count("Communication language:"),
            1,
        )

        # Onboarding launches the agent with the configured working language.
        self.settings.setValue(KEY_AGENT_LANGUAGE, "zh-CN")
        self.settings.sync()
        set_agent_language("zh-CN")
        fake = FakeOnboardingService()
        driver = FakeAgentDriver()
        _root, _window, detail, wizard = self._start_onboarding_running(
            "agent-working-language-repo", fake, driver
        )
        prompt = driver.requests[0].prompt
        self.assertIn(
            "Communication language: Simplified Chinese (简体中文)", prompt
        )
        wizard._dispose_output()

    def test_unknown_stored_language_falls_back_to_english(self) -> None:
        from hek_desktop.i18n import KEY_LANGUAGE, current_language

        self.settings.setValue(KEY_LANGUAGE, "fr")
        self.settings.sync()
        window = self._make_window()
        self.assertEqual(current_language(), "en")
        self.assertEqual(window.workspace_list_page.new_button.toolTip(), "Select project")

    # ── startup & close persistence ───────────────────────────────────────
    def test_startup_always_opens_workspace_list_for_user_choice(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        workspace = self.service.create_workspace("Restored", str(self.tmp_path))
        self.settings.setValue(KEY_LAST_WORKSPACE, workspace.workspace_id)
        self.settings.sync()

        window = self._make_window()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        list_page = window.workspace_list_page
        self.assertTrue(_wait(lambda: list_page.state == "ready"))
        self.assertEqual(self.service.calls, [("list",)])

    def test_startup_ignores_stale_last_workspace_id(self) -> None:
        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import KEY_LAST_WORKSPACE

        self.settings.setValue(KEY_LAST_WORKSPACE, "ws-gone")
        self.settings.sync()

        window = self._make_window()
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_LIST)
        self.assertTrue(_wait(lambda: window.workspace_list_page.state == "empty"))
        self.assertEqual(window.statusBar().currentMessage(), "")
        self.assertEqual(self.service.calls, [("list",)])

    def test_close_saves_geometry_splitters_and_last_workspace(self) -> None:
        from PySide6.QtCore import QSize

        from hek_desktop.navigation import PageKey
        from hek_desktop.windows.main_window import (
            KEY_GEOMETRY,
            KEY_LAST_WORKSPACE,
            KEY_SPLITTER_SIZES,
        )

        workspace = self.service.create_workspace("Persisted", str(self.tmp_path))
        window = self._make_window()
        page = window.workspace_list_page
        self.assertTrue(_wait(lambda: page.state == "ready"))
        self._row_for(page, workspace.workspace_id).enter_button.click()
        self.assertTrue(_wait(lambda: window.project_hub_controller.dialog is not None))
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_CHAT)
        window.resize(960, 720)
        QApplication.processEvents()
        expected_size = window.size()
        window.close()

        self.assertEqual(self.settings.value(KEY_LAST_WORKSPACE), workspace.workspace_id)
        self.assertIsNotNone(self.settings.value(KEY_GEOMETRY))
        self.assertIsNotNone(self.settings.value(KEY_SPLITTER_SIZES))
        self.assertEqual(self.settings.value(KEY_SPLITTER_SIZES), "[]")

        # New window restores geometry but still shows the workspace chooser.
        service2 = SpyService(self.store_path)
        window2 = self._make_window(service=service2)
        self.assertEqual(window2.navigator.current, PageKey.WORKSPACE_LIST)
        list_page2 = window2.workspace_list_page
        self.assertTrue(_wait(lambda: list_page2.state == "ready"))
        self.assertEqual(window2.size(), expected_size)
        self.assertEqual(list_page2.list_widget.count(), 1)

    def test_external_workspace_argument_opens_project_hub(self) -> None:
        from hek_desktop.navigation import PageKey

        workspace = self.service.create_workspace("External", str(self.tmp_path))
        window = self._make_window()
        window.handle_external_args(["--workspace", workspace.workspace_id])
        self.assertEqual(window.navigator.current, PageKey.WORKSPACE_CHAT)
        hub = window.project_hub_controller
        self.assertTrue(_wait(lambda: hub.dialog is not None and hub.scope is not None))
        assert hub.dialog is not None
        self.assertTrue(hub.dialog.isVisible())
        hub.dialog.back_button.click()
        self.assertTrue(_wait(lambda: hub.dialog is None))

    # ── single instance ───────────────────────────────────────────────────
    def test_single_instance_forwards_args_to_primary(self) -> None:
        from hek_desktop.single_instance import SingleInstanceGuard

        key = f"hek-test-{uuid.uuid4().hex}"
        primary = SingleInstanceGuard(key)
        secondary = SingleInstanceGuard(key)
        self.addCleanup(secondary.close)
        self.addCleanup(primary.close)

        self.assertTrue(primary.try_acquire(["--workspace", "ws-1"]))
        received: list[list[str]] = []
        primary.message_received.connect(received.append)

        self.assertFalse(secondary.try_acquire(["--workspace", "ws-1"]))
        self.assertTrue(_wait(lambda: received == [["--workspace", "ws-1"]]))

    def test_single_instance_reacquires_after_close(self) -> None:
        from hek_desktop.single_instance import SingleInstanceGuard

        key = f"hek-test-{uuid.uuid4().hex}"
        first = SingleInstanceGuard(key)
        self.assertTrue(first.try_acquire([]))
        first.close()
        second = SingleInstanceGuard(key)
        self.addCleanup(second.close)
        self.assertTrue(second.try_acquire([]))

    # ── structural constraints ────────────────────────────────────────────









    # ── unified workspace scope refactor invariants ───────────────────────
    # ── maintenance: diagnostics + backup restore (4.6) ───────────────────





    # ── git commit panel (5.5) ────────────────────────────────────────────





    # ── workspace board (6.5) ─────────────────────────────────────────────




    # ── one-time migration dialog (4.3/8.4) ───────────────────────────────




    # ── workspace settings (add-workspace-settings) ───────────────────────
    def test_workspace_service_update_schema_v3_and_v2_compatibility(self) -> None:
        import json

        from hek_desktop.services.workspace_service import (
            WorkspaceExistsError,
            WorkspaceNotFound,
            WorkspaceService,
            WorkspaceValidationError,
            default_owner,
        )

        store = self.tmp_path / "svc-store" / "workspaces.json"
        root_a = self.tmp_path / "svc-a"
        root_b = self.tmp_path / "svc-b"
        root_a.mkdir()
        root_b.mkdir()
        svc = WorkspaceService(store)
        ws = svc.create_workspace("Alpha", str(root_a), owner="alice")
        svc.create_workspace("Beta", str(root_b))
        payload = json.loads(store.read_text(encoding="utf-8"))
        self.assertEqual(payload["schema_version"], 3)
        self.assertEqual(payload["workspaces"][0]["agent_language"], "")

        updated = svc.update_workspace(
            ws.workspace_id,
            name="Alpha 2",
            owner="  bob  ",
            path=str(root_b),
            agent_language="zh-CN",
        )
        self.assertEqual(updated.workspace_id, ws.workspace_id)
        self.assertEqual(updated.created_at, ws.created_at)
        self.assertEqual(updated.name, "Alpha 2")
        self.assertEqual(updated.owner, "bob")
        self.assertEqual(updated.path, str(root_b.resolve()))
        self.assertEqual(updated.agent_language, "zh-CN")
        cleared = svc.update_workspace(ws.workspace_id, owner="   ")
        self.assertEqual(cleared.owner, default_owner())

        with self.assertRaises(WorkspaceExistsError):
            svc.update_workspace(ws.workspace_id, name="beta")
        self.assertEqual(svc.update_workspace(ws.workspace_id, name="Alpha 2").name, "Alpha 2")
        with self.assertRaises(WorkspaceValidationError):
            svc.update_workspace(ws.workspace_id, name="  ")
        with self.assertRaises(WorkspaceValidationError):
            svc.update_workspace(ws.workspace_id, agent_language="fr")
        with self.assertRaises(WorkspaceValidationError):
            svc.update_workspace(ws.workspace_id, path=str(self.tmp_path / "missing-dir"))
        with self.assertRaises(WorkspaceNotFound):
            svc.update_workspace("ws-nope", name="X")

        v2_store = self.tmp_path / "v2-workspaces.json"
        v2_store.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "workspaces": [
                        {
                            "workspace_id": "ws-old",
                            "name": "Old",
                            "path": str(root_a),
                            "owner": "o",
                            "created_at": "t",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        svc2 = WorkspaceService(v2_store)
        loaded = svc2.get_workspace("ws-old")
        self.assertEqual(loaded.agent_language, "")
        svc2.update_workspace("ws-old", owner="new")
        payload2 = json.loads(v2_store.read_text(encoding="utf-8"))
        self.assertEqual(payload2["schema_version"], 3)
        self.assertEqual(payload2["workspaces"][0]["agent_language"], "")
        self.assertEqual(payload2["workspaces"][0]["name"], "Old")

    def test_membership_service_set_primary_and_remove_member_wrappers(self) -> None:
        from hek_desktop.services.membership_service import MembershipService

        class FakeCore:
            def __init__(self) -> None:
                self.calls: list[tuple] = []

            def set_primary_plan(self, workspace_id, new_primary_unit_id):
                self.calls.append(("set_primary_plan", workspace_id, new_primary_unit_id))
                return {"status": "preview", "plan_id": "p-set-1"}

            def set_primary_apply(self, workspace_id, plan_id):
                self.calls.append(("set_primary_apply", workspace_id, plan_id))
                return {"status": "ok"}

            def remove_member_plan(self, workspace_id, unit_id, *, new_primary_unit_id=None):
                self.calls.append(
                    ("remove_member_plan", workspace_id, unit_id, new_primary_unit_id)
                )
                return {"status": "preview", "plan_id": "p-remove-1"}

            def apply_remove_member(self, workspace_id, plan_id):
                self.calls.append(("apply_remove_member", workspace_id, plan_id))
                return {"status": "ok"}

        fake = FakeCore()
        svc = MembershipService(core=fake)
        self.assertEqual(svc.plan_set_primary("ws-1", "web"), {"status": "preview", "plan_id": "p-set-1"})
        self.assertEqual(svc.apply_set_primary("ws-1", "p-set-1"), {"status": "ok"})
        self.assertEqual(
            svc.plan_remove_member("ws-1", "api", new_primary_unit_id="web"),
            {"status": "preview", "plan_id": "p-remove-1"},
        )
        self.assertEqual(svc.apply_remove_member("ws-1", "p-remove-1"), {"status": "ok"})
        self.assertEqual(
            fake.calls,
            [
                ("set_primary_plan", "ws-1", "web"),
                ("set_primary_apply", "ws-1", "p-set-1"),
                ("remove_member_plan", "ws-1", "api", "web"),
                ("apply_remove_member", "ws-1", "p-remove-1"),
            ],
        )

    def test_workspace_settings_service_snapshot_binding_and_relocation(self) -> None:
        from hek_desktop.services.workspace_binding_service import WorkspaceBindingService
        from hek_desktop.services.workspace_settings_service import WorkspaceSettingsService
        from hek_desktop.services.workspace_service import (
            WorkspaceService,
            WorkspaceValidationError,
        )

        root = self.tmp_path / "wss-a"
        root2 = self.tmp_path / "wss-b"
        for base in (root, root2):
            (base / "api" / ".git").mkdir(parents=True)
            (base / "web" / ".git").mkdir(parents=True)
        empty = self.tmp_path / "wss-empty"
        empty.mkdir()
        ws_service = WorkspaceService(self.tmp_path / "wss.json")
        workspace = ws_service.create_workspace("WSS", str(root))

        class FakeBinding(WorkspaceBindingService):
            def __init__(self) -> None:
                super().__init__(core={})
                self.sync_calls: list[tuple] = []
                self.name_calls: list[tuple] = []
                self.sync_result: dict = {
                    "status": "ok",
                    "primary_path": str(root / "api"),
                    "unit_ids": ["api", "web"],
                    "unit_paths": {},
                }

            def sync_workspace(self, workspace_id, workspace_path, *, name=None):
                self.sync_calls.append((workspace_id, str(workspace_path), name))
                return dict(self.sync_result)

            def update_binding_name(self, workspace_id, name):
                self.name_calls.append((workspace_id, name))
                return {"ok": True, "updated": True, "path": "binding.json", "error": None}

        binding = FakeBinding()

        def identity_reader(workspace_id):
            def read(project):
                return project.name, project.relative_path == "api"

            return read

        service = WorkspaceSettingsService(ws_service, binding, identity_reader=identity_reader)
        snap = service.load(workspace.workspace_id)
        self.assertEqual(
            [(m.name, m.unit_id, m.is_primary, m.is_initialized) for m in snap.members],
            [("api", "api", True, False), ("web", "web", False, False)],
        )
        self.assertEqual(snap.binding["status"], "ok")
        self.assertEqual(snap.effective_agent_language, "en")

        with self.assertRaises(WorkspaceValidationError):
            service.preview_path(str(self.tmp_path / "missing-dir"))
        with self.assertRaises(WorkspaceValidationError):
            service.preview_path(str(empty))
        self.assertEqual(len(service.preview_path(str(root2))), 2)

        binding.sync_result = {"status": "skipped", "reason": "no-members"}
        renamed, status = service.update_basic(
            workspace.workspace_id, name="WSS Renamed", owner="carol"
        )
        self.assertEqual(renamed.name, "WSS Renamed")
        self.assertEqual(renamed.owner, "carol")
        self.assertEqual(binding.name_calls[-1], (workspace.workspace_id, "WSS Renamed"))
        self.assertEqual(status["status"], "skipped")
        self.assertTrue(status["name_update"]["ok"])

        binding.sync_result = {"status": "error", "error": "boom"}
        relocated, status2 = service.relocate_path(workspace.workspace_id, str(root2))
        self.assertEqual(relocated.path, str(root2.resolve()))
        self.assertEqual(status2["status"], "error")
        self.assertEqual(
            ws_service.get_workspace(workspace.workspace_id).path, str(root2.resolve())
        )

        class BoomBinding(FakeBinding):
            def sync_workspace(self, *args, **kwargs):
                raise RuntimeError("network down")

        service2 = WorkspaceSettingsService(ws_service, BoomBinding(), identity_reader=identity_reader)
        boom = service2.sync_binding(workspace.workspace_id)
        self.assertEqual(boom["status"], "error")
        self.assertIn("network down", boom["error"])

        saved = service.save_agent_language(workspace.workspace_id, "zh-CN")
        self.assertEqual(saved.agent_language, "zh-CN")
        self.assertEqual(service.load(workspace.workspace_id).effective_agent_language, "zh-CN")

    def test_workspace_settings_dialog_components_emit_signals_and_retranslate(self) -> None:
        from hek_desktop.components.workspace_settings import (
            WorkspaceSettingsDialog,
            binding_status_text,
        )
        from hek_desktop.i18n import set_language
        from hek_desktop.services.project_service import Project
        from hek_desktop.services.workspace_service import Workspace
        from hek_desktop.services.workspace_settings_service import MemberInfo

        dialog = WorkspaceSettingsDialog()
        self.addCleanup(dialog.deleteLater)
        basic = dialog.basic_section
        members = dialog.members_section
        prefs = dialog.preferences_section
        ws = Workspace(
            "ws-1",
            "Demo",
            str(self.tmp_path),
            "alice",
            "2026-01-01T00:00:00+00:00",
            "",
        )
        basic.set_snapshot(ws, {"status": "skipped", "reason": "primary-missing"})
        self.assertEqual(basic.name_field.text(), "Demo")
        self.assertEqual(basic.owner_field.text(), "alice")
        self.assertEqual(basic.id_value.text(), "ws-1")
        self.assertEqual(basic.path_value.text(), str(self.tmp_path))
        self.assertIn("No primary repository found", basic.binding_label.text())

        saved: list[tuple] = []
        basic.save_requested.connect(lambda name, owner: saved.append((name, owner)))
        basic.name_field.setText("Demo 2")
        basic.owner_field.setText("bob")
        basic.save_button.click()
        self.assertEqual(saved, [("Demo 2", "bob")])

        previews: list[str] = []
        basic.path_relocate_requested.connect(previews.append)
        basic.path_field.setText(str(self.tmp_path))
        basic.relocate_button.click()
        self.assertEqual(previews, [str(self.tmp_path)])
        basic.set_error("bad path")
        self.assertIn("bad path", basic.message_label.text())
        basic.set_message("ok")
        self.assertEqual(basic.message_label.text(), "ok")

        basic._copy_id()
        self.assertEqual(QApplication.clipboard().text(), "ws-1")
        ok_text, problem = binding_status_text(
            {"status": "ok", "primary_path": "C:/ws/api", "unit_ids": ["api"]}
        )
        self.assertFalse(problem)
        self.assertIn("C:/ws/api", ok_text)
        err_text, problem2 = binding_status_text({"status": "skipped", "reason": "primary-duplicate"})
        self.assertTrue(problem2)
        self.assertIn("Multiple primary repositories", err_text)

        api = MemberInfo(
            project=Project("api", str(self.tmp_path / "api"), "api", "2.0.0"),
            unit_id="api",
            is_primary=True,
        )
        web = MemberInfo(
            project=Project("web", str(self.tmp_path / "web"), "web", None),
            unit_id="web",
            is_primary=False,
        )
        members.set_members([api, web])
        self.assertEqual(members.member_list.count(), 2)
        self.assertIn("api", members.member_list.item(0).text())
        self.assertIn("primary", members.member_list.item(0).text())
        self.assertIn("HEK 2.0.0", members.member_list.item(0).text())
        self.assertIn("Not initialized", members.member_list.item(1).text())
        members.member_list.setCurrentRow(0)
        self.assertFalse(members.replacement_combo.isHidden())
        self.assertEqual(members.replacement_combo.currentData(), "web")
        removed: list[tuple] = []
        members.remove_requested.connect(lambda unit, new_primary: removed.append((unit, new_primary)))
        members.remove_button.click()
        self.assertEqual(removed, [("api", "web")])
        members.member_list.setCurrentRow(1)
        self.assertTrue(members.replacement_combo.isHidden())
        removed.clear()
        members.remove_button.click()
        self.assertEqual(removed, [("web", "")])
        primaries: list[str] = []
        members.set_primary_requested.connect(primaries.append)
        self.assertTrue(members.primary_button.isEnabled())
        members.primary_button.click()
        self.assertEqual(primaries, ["web"])
        members.member_list.setCurrentRow(0)
        self.assertFalse(members.primary_button.isEnabled())

        prefs.set_agent_language("", "en")
        combo = prefs.agent_language_combo
        self.assertEqual(combo.count(), 4)
        self.assertEqual(combo.currentData(), "")
        self.assertIn("Follow global", combo.itemText(0))
        self.assertIn("English", combo.itemText(0))
        selected: list[str] = []
        prefs.agent_language_selected.connect(selected.append)
        combo.setCurrentIndex(combo.findData("zh-CN"))
        self.assertEqual(selected, ["zh-CN"])
        self.assertEqual(prefs.gates_panel.scope, "workspace")
        self.assertTrue(prefs.gates_panel.custom_section.isHidden())

        set_language("zh-CN")
        self.assertEqual(dialog.windowTitle(), "工作区设置")
        self.assertEqual(dialog.nav_list.item(0).text(), "基本信息")
        self.assertEqual(basic.save_button.text(), "保存")
        self.assertIn("跟随全局", combo.itemText(0))

    def test_workspace_settings_controller_basic_save_resync_path_and_language(self) -> None:
        from dataclasses import replace
        from pathlib import Path as _Path

        from hek_desktop.pages.workspace_settings_controller import (
            WorkspaceSettingsController,
        )
        from hek_desktop.services.project_service import Project
        from hek_desktop.services.workspace_service import (
            Workspace,
            WorkspaceValidationError,
        )
        from hek_desktop.services.workspace_settings_service import (
            MemberInfo,
            WorkspaceSettingsSnapshot,
        )

        class FakeGates:
            def workspace_get(self, workspace_id):
                return {
                    "status": "ok",
                    "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}},
                    "present": False,
                    "digest": "sha256:w",
                }

            def catalog(self, **kwargs):
                return {"groups": []}

            def explain(self, gate_id):
                return {"title": gate_id, "description": ""}

        root = self.tmp_path / "ctl-basic"
        root.mkdir()
        new_root = self.tmp_path / "ctl-basic-moved"
        (new_root / "api" / ".git").mkdir(parents=True)

        class FakeSettings:
            def __init__(self) -> None:
                ws = Workspace("ws-ctl", "Demo", str(root), "alice", "t0", "en")
                project = Project("api", str(root / "api"), "api", "2.0.0")
                self.snapshot = WorkspaceSettingsSnapshot(
                    workspace=ws,
                    members=(MemberInfo(project=project, unit_id="api", is_primary=True),),
                    binding={"status": "ok", "primary_path": str(root), "unit_ids": ["api"]},
                    effective_agent_language="en",
                )
                self.calls: list[tuple] = []
                self.fail_update: Exception | None = None

            def load(self, workspace_id):
                self.calls.append(("load", workspace_id))
                return self.snapshot

            def update_basic(self, workspace_id, *, name=None, owner=None):
                self.calls.append(("update_basic", workspace_id, name, owner))
                if self.fail_update is not None:
                    raise self.fail_update
                ws = self.snapshot.workspace
                updated = Workspace(
                    ws.workspace_id,
                    name if name is not None else ws.name,
                    ws.path,
                    owner if owner is not None else ws.owner,
                    ws.created_at,
                    ws.agent_language,
                )
                self.snapshot = replace(self.snapshot, workspace=updated)
                return updated, {"status": "ok"}

            def preview_path(self, path):
                self.calls.append(("preview_path", path))
                return [Project("api", str(new_root / "api"), "api", None)]

            def relocate_path(self, workspace_id, path):
                self.calls.append(("relocate_path", workspace_id, path))
                ws = self.snapshot.workspace
                updated = replace(ws, path=str(_Path(path).resolve()))
                self.snapshot = replace(self.snapshot, workspace=updated)
                return updated, {"status": "error", "error": "sync boom"}

            def save_agent_language(self, workspace_id, code):
                self.calls.append(("save_agent_language", workspace_id, code))
                ws = self.snapshot.workspace
                updated = replace(ws, agent_language=code)
                self.snapshot = replace(self.snapshot, workspace=updated)
                return updated

        window = self._make_window()
        fake = FakeSettings()
        controller = WorkspaceSettingsController(
            window, settings_service=fake, membership_service=object(), gates_service=FakeGates()
        )
        emitted: list[int] = []
        controller.workspace_changed.connect(lambda: emitted.append(1))
        controller.open("ws-ctl")
        dialog = controller.dialog
        self.assertIsNotNone(dialog)
        self.assertTrue(_wait(lambda: dialog.basic_section.name_field.text() == "Demo"))
        self.assertEqual(dialog.basic_section.id_value.text(), "ws-ctl")
        self.assertEqual(dialog.members_section.member_list.count(), 1)
        self.assertEqual(dialog.preferences_section.agent_language_combo.currentData(), "en")

        basic = dialog.basic_section
        basic.name_field.setText("Demo 2")
        basic.owner_field.setText("bob")
        basic.save_button.click()
        self.assertTrue(_wait(lambda: any(c[0] == "update_basic" for c in fake.calls)))
        self.assertTrue(_wait(lambda: "Workspace settings saved." in basic.message_label.text()))
        self.assertEqual(basic.name_field.text(), "Demo 2")
        self.assertEqual(basic.owner_field.text(), "bob")
        self.assertTrue(emitted)

        fake.fail_update = WorkspaceValidationError("Workspace name cannot be empty")
        basic.name_field.setText("   ")
        basic.save_button.click()
        self.assertTrue(_wait(lambda: "Workspace name cannot be empty" in basic.message_label.text()))
        fake.fail_update = None

        if basic.name_field.text() != "Demo 2":
            basic.name_field.setText("Demo 2")
        basic.resync_requested.emit()
        self.assertTrue(_wait(lambda: basic.message_label.text() == "Core binding resynchronized."))

        basic.path_field.setText(str(new_root))
        basic.relocate_button.click()
        self.assertTrue(_wait(lambda: controller._confirm is not None))
        confirm = controller._confirm
        confirm.confirm_button.click()
        self.assertTrue(_wait(lambda: any(c[0] == "relocate_path" for c in fake.calls)))
        self.assertTrue(_wait(lambda: "Path saved" in basic.message_label.text()))
        self.assertEqual(basic.current_path, str(new_root.resolve()))

        prefs = dialog.preferences_section
        combo = prefs.agent_language_combo
        combo.setCurrentIndex(combo.findData("zh-CN"))
        self.assertTrue(_wait(lambda: ("save_agent_language", "ws-ctl", "zh-CN") in fake.calls))
        self.assertTrue(_wait(lambda: dialog.status_label.text() == "Agent working language saved."))
        controller.close()
        self.assertTrue(_wait(lambda: controller.dialog is None))

    def test_workspace_settings_controller_members_add_remove_and_primary(self) -> None:
        from hek_desktop.components.add_member_dialog import AddMemberDialog
        from hek_desktop.pages.workspace_settings_controller import (
            WorkspaceSettingsController,
        )
        from hek_desktop.services.project_service import Project
        from hek_desktop.services.workspace_service import Workspace
        from hek_desktop.services.workspace_settings_service import (
            MemberInfo,
            WorkspaceSettingsSnapshot,
        )

        class FakeGates:
            def workspace_get(self, workspace_id):
                return {
                    "status": "ok",
                    "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}},
                    "present": False,
                    "digest": "sha256:w",
                }

            def catalog(self, **kwargs):
                return {"groups": []}

            def explain(self, gate_id):
                return {"title": gate_id, "description": ""}

        root = self.tmp_path / "ctl-members"
        root.mkdir()
        member_dir = self.tmp_path / "ctl-member-new"
        (member_dir / ".git").mkdir(parents=True)
        ws = Workspace("ws-members", "Members", str(root), "alice", "t0", "")

        class FakeSettings:
            def __init__(self) -> None:
                api = Project("api", str(root / "api"), "api", "2.0.0")
                web = Project("web", str(root / "web"), "web", None)
                self.snapshot = WorkspaceSettingsSnapshot(
                    workspace=ws,
                    members=(
                        MemberInfo(project=api, unit_id="api", is_primary=True),
                        MemberInfo(project=web, unit_id="web", is_primary=False),
                    ),
                    binding={"status": "ok", "primary_path": str(root / "api"), "unit_ids": ["api", "web"]},
                    effective_agent_language="en",
                )
                self.calls: list[tuple] = []

            def load(self, workspace_id):
                self.calls.append(("load", workspace_id))
                return self.snapshot

        class FakeMembership:
            def __init__(self) -> None:
                self.calls: list[tuple] = []
                self.remove_plan_result: dict = {"status": "preview", "plan_id": "rplan-1"}
                self.primary_plan_result: dict = {"status": "preview", "plan_id": "pplan-1"}

            def plan_add(self, workspace_id, path, **kwargs):
                self.calls.append(("plan_add", workspace_id, str(path)))
                return {"status": "preview", "plan_id": "aplan-1", "unit_id": "new", "primary": False}

            def apply_add(self, workspace_id, path, plan_id):
                self.calls.append(("apply_add", workspace_id, str(path), plan_id))
                return {"status": "ok"}

            def plan_remove_member(self, workspace_id, unit_id, *, new_primary_unit_id=None):
                self.calls.append(("plan_remove", workspace_id, unit_id, new_primary_unit_id))
                return dict(self.remove_plan_result)

            def apply_remove_member(self, workspace_id, plan_id):
                self.calls.append(("apply_remove", workspace_id, plan_id))
                return {"status": "ok"}

            def plan_set_primary(self, workspace_id, new_primary_unit_id):
                self.calls.append(("plan_primary", workspace_id, new_primary_unit_id))
                return dict(self.primary_plan_result)

            def apply_set_primary(self, workspace_id, plan_id):
                self.calls.append(("apply_primary", workspace_id, plan_id))
                return {"status": "ok"}

        window = self._make_window()
        fake_settings = FakeSettings()
        fake_membership = FakeMembership()
        controller = WorkspaceSettingsController(
            window,
            settings_service=fake_settings,
            membership_service=fake_membership,
            gates_service=FakeGates(),
        )
        emitted: list[int] = []
        controller.workspace_changed.connect(lambda: emitted.append(1))
        controller.open("ws-members")
        dialog = controller.dialog
        self.assertIsNotNone(dialog)
        section = dialog.members_section
        self.assertTrue(_wait(lambda: section.member_list.count() == 2))

        section.add_button.click()
        add_dialog = controller._add_member_dialog
        self.assertIsInstance(add_dialog, AddMemberDialog)
        add_dialog.path_field.setText(str(member_dir))
        add_dialog.confirm_button.click()
        self.assertTrue(_wait(lambda: ("plan_add", "ws-members", str(member_dir)) in fake_membership.calls))
        self.assertTrue(_wait(lambda: add_dialog.stage == "preview"))
        add_dialog.confirm_button.click()
        self.assertTrue(
            _wait(
                lambda: ("apply_add", "ws-members", str(member_dir), "aplan-1")
                in fake_membership.calls
            )
        )
        self.assertTrue(_wait(lambda: controller._add_member_dialog is None))
        self.assertTrue(_wait(lambda: section.add_button.isEnabled()))
        self.assertGreaterEqual(sum(1 for c in fake_settings.calls if c[0] == "load"), 2)

        section.member_list.setCurrentRow(0)
        self.assertFalse(section.replacement_combo.isHidden())
        self.assertEqual(section.replacement_combo.currentData(), "web")
        section.remove_button.click()
        self.assertTrue(
            _wait(lambda: ("plan_remove", "ws-members", "api", "web") in fake_membership.calls)
        )
        self.assertTrue(_wait(lambda: controller._confirm is not None))
        confirm = controller._confirm
        self.assertIsNotNone(confirm)
        confirm.confirm_button.click()
        self.assertTrue(_wait(lambda: ("apply_remove", "ws-members", "rplan-1") in fake_membership.calls))
        self.assertTrue(_wait(lambda: "Member repository removed." in section.message_label.text()))
        self.assertTrue(section.add_button.isEnabled())
        self.assertTrue(emitted)

        fake_membership.remove_plan_result = {
            "status": "blocked",
            "errors": ["cannot remove member"],
            "diagnostics": [
                {"code": "workspace.membership-invalid", "level": "blocked", "message": "cannot remove member"}
            ],
        }
        section.member_list.setCurrentRow(1)
        section.remove_button.click()
        self.assertTrue(_wait(lambda: "cannot remove member" in section.message_label.text()))
        self.assertIsNone(controller._confirm)

        section.member_list.setCurrentRow(1)
        section.primary_button.click()
        self.assertTrue(_wait(lambda: ("plan_primary", "ws-members", "web") in fake_membership.calls))
        self.assertTrue(_wait(lambda: controller._confirm is not None))
        controller._confirm.confirm_button.click()
        self.assertTrue(_wait(lambda: ("apply_primary", "ws-members", "pplan-1") in fake_membership.calls))
        self.assertTrue(_wait(lambda: "Primary repository updated." in section.message_label.text()))
        self.assertTrue(section.add_button.isEnabled())

        fake_membership.primary_plan_result = {"status": "preview", "noop": True, "plan_id": None}
        section.member_list.setCurrentRow(1)
        section.primary_button.click()
        self.assertTrue(_wait(lambda: "already the primary" in section.message_label.text()))
        controller.close()
        self.assertTrue(_wait(lambda: controller.dialog is None))

    def test_workspace_settings_controller_gates_workspace_flow(self) -> None:
        from hek_desktop.pages.workspace_settings_controller import (
            WorkspaceSettingsController,
        )
        from hek_desktop.services.project_service import Project
        from hek_desktop.services.workspace_service import Workspace
        from hek_desktop.services.workspace_settings_service import (
            MemberInfo,
            WorkspaceSettingsSnapshot,
        )

        gate_def = {
            "id": "common.sdd-quality",
            "title": "SDD quality",
            "group": "common",
            "domain": "common",
            "stacks": [],
            "category": "requirement",
            "presets": ["standard"],
            "tier_default": "normal",
            "hard_gate_default": True,
            "configurable": True,
            "parameters": [],
            "stages": ["review", "sync"],
        }

        class FakeGates:
            def __init__(self) -> None:
                self.calls: list[tuple] = []

            def workspace_get(self, workspace_id):
                self.calls.append(("get", workspace_id))
                return {
                    "status": "ok",
                    "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}},
                    "present": False,
                    "digest": "sha256:w1",
                }

            def catalog(self, **kwargs):
                return {"groups": [{"id": "common", "title": "General", "gates": [dict(gate_def)]}]}

            def explain(self, gate_id):
                return {"title": "SDD quality", "description": "desc"}

            def workspace_plan(self, workspace_id, config, **kwargs):
                self.calls.append(("plan", workspace_id, config.get("gates")))
                return {
                    "status": "preview",
                    "plan_id": "wplan-1",
                    "plan": {"actions": [{"kind": "create", "target": "gates.yaml", "reason": "update"}]},
                    "high_risk": [],
                    "config_digest": "sha256:w1",
                }

            def workspace_apply(self, workspace_id, plan_id):
                self.calls.append(("apply", workspace_id, plan_id))
                return {"status": "ok", "errors": []}

        root = self.tmp_path / "ctl-gates"
        root.mkdir()
        ws = Workspace("ws-gates", "Gates WS", str(root), "alice", "t0", "")
        project = Project("api", str(root / "api"), "api", None)

        class FakeSettings:
            def __init__(self) -> None:
                self.snapshot = WorkspaceSettingsSnapshot(
                    workspace=ws,
                    members=(MemberInfo(project=project, unit_id="api", is_primary=True),),
                    binding={"status": "ok", "unit_ids": ["api"]},
                    effective_agent_language="en",
                )

            def load(self, workspace_id):
                return self.snapshot

        window = self._make_window()
        fake_gates = FakeGates()
        controller = WorkspaceSettingsController(
            window, settings_service=FakeSettings(), membership_service=object(), gates_service=fake_gates
        )
        emitted: list[int] = []
        controller.workspace_changed.connect(lambda: emitted.append(1))
        controller.open("ws-gates")
        dialog = controller.dialog
        self.assertIsNotNone(dialog)
        panel = dialog.preferences_section.gates_panel
        self.assertEqual(panel.scope, "workspace")
        self.assertTrue(_wait(lambda: len(panel._rows) == 1))
        self.assertTrue(any(c == ("get", "ws-gates") for c in fake_gates.calls))
        row = panel._rows[gate_def["id"]]
        row.enabled_check.setChecked(False)
        self.assertEqual(row.source_tag.property("gateSourceTone"), "workspace")
        panel._emit_preview()
        self.assertTrue(_wait(lambda: any(c[0] == "plan" for c in fake_gates.calls)))
        self.assertTrue(_wait(lambda: panel.plan_id() == "wplan-1" and panel.apply_button.isEnabled()))
        panel.apply_button.click()
        self.assertTrue(_wait(lambda: ("apply", "ws-gates", "wplan-1") in fake_gates.calls))
        self.assertTrue(_wait(lambda: panel.status_label.text() == "Gate configuration applied." or emitted))
        self.assertTrue(emitted)
        controller.close()
        self.assertTrue(_wait(lambda: controller.dialog is None))

    def test_gates_service_workspace_methods_and_workspace_id_passthrough(self) -> None:
        from hek_desktop.services.gates_service import GatesService

        class FakeCore:
            def __init__(self) -> None:
                self.calls: list[tuple] = []

            def gates_overview(self, root, **kwargs):
                self.calls.append(("overview", str(root), kwargs))
                return {"status": "ok"}

            def gates_status(self, root, **kwargs):
                self.calls.append(("status", str(root), kwargs))
                return {"status": "ok"}

            def gates_run(self, root, **kwargs):
                self.calls.append(("run", str(root), kwargs))
                return {"status": "passed"}

            def workspace_gates_get(self, workspace_id):
                self.calls.append(("ws_get", workspace_id))
                return {"status": "ok", "config": {}, "present": False}

            def workspace_gates_plan(self, workspace_id, config, **kwargs):
                self.calls.append(("ws_plan", workspace_id, config, kwargs))
                return {"status": "preview", "plan_id": "p1"}

            def workspace_gates_apply(self, workspace_id, plan_id):
                self.calls.append(("ws_apply", workspace_id, plan_id))
                return {"status": "ok"}

        fake = FakeCore()
        svc = GatesService(core=fake)
        self.assertEqual(svc.overview("/tmp/a")["status"], "ok")
        svc.overview("/tmp/a", workspace_id="ws-1")
        svc.status("/tmp/a", workspace_id="ws-1")
        svc.run("/tmp/a", workspace_id="ws-1")
        self.assertEqual(svc.workspace_get("ws-1")["status"], "ok")
        self.assertEqual(svc.workspace_plan("ws-1", {"gates": {}})["plan_id"], "p1")
        self.assertEqual(svc.workspace_apply("ws-1", "p1")["status"], "ok")
        overview_calls = [c for c in fake.calls if c[0] == "overview"]
        self.assertEqual(overview_calls[0][2], {})
        self.assertEqual(overview_calls[1][2], {"workspace_id": "ws-1"})
        status_call = next(c for c in fake.calls if c[0] == "status")
        self.assertEqual(status_call[2], {"workspace_id": "ws-1"})
        run_call = next(c for c in fake.calls if c[0] == "run")
        self.assertEqual(run_call[2].get("workspace_id"), "ws-1")
        self.assertIn(("ws_get", "ws-1"), fake.calls)
        self.assertIn(("ws_apply", "ws-1", "p1"), fake.calls)


    def test_global_time_display_format(self) -> None:
        from datetime import datetime

        from hek_desktop.components.board.dialog import WorkspaceBoardDialog
        from hek_desktop.components.gates.run_panel import GatesRunPanel
        from hek_desktop.components.maintenance.backup_row import BackupRow
        from hek_desktop.components.workspace_settings.basic_section import BasicInfoSection
        from hek_desktop.services.workspace_service import Workspace
        from hek_desktop.ui.time_format import format_display_time

        raw = "2026-12-27T00:00:00Z"
        expected = (
            datetime.fromisoformat("2026-12-27T00:00:00+00:00")
            .astimezone()
            .strftime("%Y-%m-%d %H:%M")
        )
        self.assertRegex(expected, r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$")
        self.assertEqual(format_display_time(raw), expected)
        self.assertEqual(format_display_time("2026-12-27T00:00:00+00:00"), expected)
        self.assertEqual(format_display_time("2026-12-27T00:00:00"), expected)
        self.assertEqual(format_display_time(None), "-")
        self.assertEqual(format_display_time(""), "-")
        self.assertEqual(format_display_time("legacy-value"), "legacy-value")

        basic = BasicInfoSection()
        self.addCleanup(basic.deleteLater)
        basic.set_snapshot(
            Workspace("ws-1", "Demo", str(self.tmp_path), "alice", raw, ""), None
        )
        self.assertEqual(basic.created_value.text(), expected)

        backup_row = BackupRow(
            {
                "id": "b1",
                "operation": "onboarding.apply",
                "created_at": raw,
                "entries": [],
            }
        )
        self.addCleanup(backup_row.deleteLater)
        self.assertIn(expected, backup_row.meta_label.text())
        self.assertNotIn("T00:00:00", backup_row.meta_label.text())

        board = WorkspaceBoardDialog(workspace_name="Demo")
        self.addCleanup(board.deleteLater)
        board.set_data(
            {
                "name": "Demo",
                "health": "ok",
                "generated_at": raw,
                "cached": False,
                "diagnostics": [],
                "units": [],
                "contracts": [],
                "contract_edges": [],
            }
        )
        self.assertIn(expected, board.subtitle_label.text())
        self.assertNotIn("T00:00:00", board.subtitle_label.text())

        run_panel = GatesRunPanel()
        self.addCleanup(run_panel.deleteLater)
        run_panel.set_reports(
            [
                {
                    "stage": "review",
                    "status": "passed",
                    "completed_at": raw,
                    "path": "report.json",
                }
            ]
        )
        report_text = run_panel.reports_list.item(0).text()
        self.assertIn(expected, report_text)
        self.assertNotIn("T00:00:00", report_text)

    def test_application_icon_assets_and_window_icon(self) -> None:
        from PySide6.QtGui import QImage

        from hek_desktop.theme import app_icon, app_icon_path
        from hek_desktop.theme.icons import ICON_DIR

        icon = app_icon()
        self.assertFalse(icon.isNull())
        sizes = {(item.width(), item.height()) for item in icon.availableSizes()}
        for expected in ((16, 16), (32, 32), (256, 256)):
            self.assertIn(expected, sizes)
        for size in (16, 24, 32, 48, 64, 128, 256, 512, 1024):
            path = app_icon_path(size)
            self.assertTrue(path.is_file(), path)
            image = QImage(str(path))
            self.assertFalse(image.isNull())
            self.assertEqual((image.width(), image.height()), (size, size))
        master = ICON_DIR.parent / "hek.svg"
        self.assertTrue(master.is_file())
        self.assertIn("<svg", master.read_text(encoding="utf-8"))

        ico = app_icon_path()
        ico_bytes = ico.read_bytes()
        self.assertEqual(ico_bytes[:4], b"\x00\x00\x01\x00")
        self.assertGreaterEqual(int.from_bytes(ico_bytes[4:6], "little"), 6)

        icns_bytes = (ICON_DIR / "hek.icns").read_bytes()
        self.assertEqual(icns_bytes[:4], b"icns")
        self.assertEqual(int.from_bytes(icns_bytes[4:8], "big"), len(icns_bytes))
        self.assertIn(b"ic10", icns_bytes)

        window = self._make_window()
        self.assertFalse(window.windowIcon().isNull())
        window_sizes = {
            (item.width(), item.height()) for item in window.windowIcon().availableSizes()
        }
        self.assertIn((32, 32), window_sizes)
        self.assertIn((256, 256), window_sizes)

        # Windows taskbar identity: explicit AppUserModelID avoids falling back
        # to the host python.exe icon for the pip console launcher.
        from hek_desktop.platform_support import (
            APP_USER_MODEL_ID,
            set_windows_app_user_model_id,
        )

        self.assertTrue(APP_USER_MODEL_ID)
        self.assertEqual(set_windows_app_user_model_id(""), False)
        if os.name == "nt":
            self.assertTrue(set_windows_app_user_model_id())
        else:
            self.assertFalse(set_windows_app_user_model_id())
        app_source = Path(
            __import__("hek_desktop.app", fromlist=["main"]).__file__
        ).read_text(encoding="utf-8")
        self.assertIn("set_windows_app_user_model_id()", app_source)
        self.assertLess(
            app_source.index("set_windows_app_user_model_id()"),
            app_source.index("app = QApplication(args)"),
        )



if __name__ == "__main__":
    unittest.main()
