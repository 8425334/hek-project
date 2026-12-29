"""Tests for Core-descriptor-driven Desktop agent handling and agent.normalize requests."""

from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication, QWidget
except ImportError:  # pragma: no cover - CI without Qt
    QApplication = None  # type: ignore[assignment]
    QWidget = None  # type: ignore[assignment]

from hek_desktop.i18n import set_language, tr


def _wait(predicate, timeout: float = 3.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.001)
    QApplication.processEvents()
    return bool(predicate())


class AgentDescriptorDesktopTests(unittest.TestCase):
    def test_agent_tables_derive_from_core_descriptors(self) -> None:
        from hek_desktop.services.agent_cli import (
            AGENT_LABELS,
            AGENT_SPECS,
            agent_label,
        )
        from hek_desktop.services.agent_runtime import agent_runtime_info
        from hek_desktop.services.environment_service import OPTIONAL_AGENT_TOOLS
        from hek_desktop.services.onboarding_service import OnboardingService

        expected = ("claude", "codex", "opencode", "cursor", "gemini")
        self.assertEqual(tuple(AGENT_SPECS), expected)
        self.assertEqual(tuple(AGENT_LABELS), expected)
        self.assertEqual(tuple(item[0] for item in OPTIONAL_AGENT_TOOLS), expected)
        self.assertEqual(
            tuple(agent_id for agent_id, _label in OnboardingService().list_agents()),
            expected,
        )
        self.assertEqual(agent_label("claude"), "Claude Code")
        self.assertEqual(agent_runtime_info("claude")["driver"], "claude-sdk")
        self.assertEqual(agent_runtime_info("opencode")["driver"], "acp")
        self.assertEqual(agent_runtime_info("gemini")["driver"], "acp")
        self.assertEqual(agent_runtime_info("codex")["driver"], "unsupported")
        self.assertEqual(agent_runtime_info("workbuddy")["driver"], "unsupported")


class DesktopRequestServiceAgentNormalizeTests(unittest.TestCase):
    class FakeRequests:
        def __init__(self) -> None:
            self.decided: list[tuple] = []

        def decide_request(self, root, request_id, status, *, result=None, error=None, actor="desktop-gui"):
            self.decided.append((str(root), request_id, status, result, error, actor))
            return {"status": status, "request_id": request_id, "result": result, "error": error}

    class FakeNormalize:
        def __init__(self, planned: dict, applied: dict | None = None) -> None:
            self.planned = planned
            self.applied = applied or {}
            self.calls: list[tuple] = []

        def plan_normalize(self, root, agents, *, expected_fingerprint=None):
            self.calls.append(("plan", str(root), tuple(agents or ()), expected_fingerprint))
            return dict(self.planned)

        def apply_normalize(self, root, plan_id, *, confirm=False):
            self.calls.append(("apply", str(root), plan_id, confirm))
            return dict(self.applied)

    @staticmethod
    def _request() -> dict:
        return {
            "request_id": "req-agent-1",
            "operation": "agent.normalize",
            "status": "pending",
            "requester": "mcp-orchestrator",
            "params": {
                "agents": ["claude"],
                "fingerprint": "sha256:" + "a" * 64,
                "findings": [
                    {
                        "agent": "claude",
                        "category": "mcp",
                        "code": "onboarding.mcp-missing",
                        "status": "repairable",
                        "target": ".mcp.json",
                    }
                ],
            },
        }

    def test_execute_agent_normalize_plans_applies_and_records_result(self) -> None:
        from hek_desktop.services.desktop_request_service import DesktopRequestService

        requests = self.FakeRequests()
        normalize = self.FakeNormalize(
            planned={
                "status": "preview",
                "plan_id": "plan-1",
                "up_to_date": False,
                "agents": ["claude"],
                "fingerprint": "sha256:" + "a" * 64,
                "actions": [{"kind": "create", "target": ".mcp.json", "reason": "x"}],
            },
            applied={
                "status": "ok",
                "plan_id": "plan-1",
                "receipt_id": "receipt-1",
                "agents": ["claude"],
                "fingerprint": "sha256:" + "a" * 64,
            },
        )
        root_path = str(Path("/tmp/project"))
        service = DesktopRequestService(requests=requests, normalize=normalize)
        result = service.execute("/tmp/project", self._request())
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["plan_id"], "plan-1")
        self.assertEqual(result["receipt_id"], "receipt-1")
        self.assertIn(("plan", root_path, ("claude",), "sha256:" + "a" * 64), normalize.calls)
        self.assertIn(("apply", root_path, "plan-1", True), normalize.calls)
        self.assertEqual(requests.decided[-1][2], "approved")
        self.assertEqual(requests.decided[-1][3]["plan_id"], "plan-1")
        self.assertEqual(requests.decided[-1][3]["receipt_id"], "receipt-1")

    def test_execute_agent_normalize_drift_changed_marks_failed(self) -> None:
        from hek_desktop.services.desktop_request_service import DesktopRequestService

        requests = self.FakeRequests()
        normalize = self.FakeNormalize(
            planned={
                "status": "blocked",
                "error_code": "agent.drift-changed",
                "errors": ["drift changed"],
                "diagnostics": [{"code": "agent.drift-changed", "level": "blocked", "area": "agent", "message": "drift changed"}],
                "fingerprint": "sha256:" + "b" * 64,
            }
        )
        service = DesktopRequestService(requests=requests, normalize=normalize)
        result = service.execute("/tmp/project", self._request())
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["error_code"], "agent.drift-changed")
        self.assertFalse(any(call[0] == "apply" for call in normalize.calls))
        self.assertEqual(requests.decided[-1][2], "failed")
        self.assertIn("drift changed", requests.decided[-1][4])

    def test_execute_agent_normalize_already_up_to_date(self) -> None:
        from hek_desktop.services.desktop_request_service import DesktopRequestService

        requests = self.FakeRequests()
        normalize = self.FakeNormalize(
            planned={
                "status": "ok",
                "up_to_date": True,
                "plan_id": None,
                "agents": ["claude"],
                "fingerprint": "sha256:" + "c" * 64,
            }
        )
        service = DesktopRequestService(requests=requests, normalize=normalize)
        result = service.execute("/tmp/project", self._request())
        self.assertEqual(result["status"], "ok")
        self.assertTrue(result["up_to_date"])
        self.assertEqual(requests.decided[-1][2], "approved")
        self.assertTrue(requests.decided[-1][3]["up_to_date"])


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class AgentNormalizeDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        set_language("en")

    def tearDown(self) -> None:
        set_language("en")

    @staticmethod
    def _request() -> dict:
        return {
            "request_id": "req-agent-dialog",
            "operation": "agent.normalize",
            "status": "pending",
            "requester": "mcp-orchestrator",
            "params": {
                "agents": ["claude", "codex"],
                "fingerprint": "sha256:" + "d" * 64,
                "findings": [
                    {
                        "agent": "claude",
                        "category": "mcp",
                        "code": "onboarding.mcp-missing",
                        "status": "repairable",
                        "target": ".mcp.json",
                    },
                    {
                        "agent": "codex",
                        "category": "platform_skills",
                        "code": "onboarding.skills-missing",
                        "status": "repairable",
                        "target": ".agents/skills",
                    },
                ],
            },
        }

    def test_request_dialog_renders_agent_normalize_findings_localized(self) -> None:
        from hek_desktop.components.desktop_requests import RequestDialog

        set_language("en")
        dialog = RequestDialog()
        self.addCleanup(dialog.deleteLater)
        dialog.set_request(self._request())
        self.assertEqual(dialog.windowTitle(), "Confirm HEK agent configuration normalization")
        detail = dialog.detail_label.text()
        self.assertIn("Agents: claude, codex", detail)
        self.assertIn("mcp-orchestrator", detail)
        self.assertIn(".mcp.json", detail)
        self.assertIn(".agents/skills", detail)
        self.assertEqual(dialog.decline_button.text(), "Ignore")
        self.assertIn("next HEK update", dialog.helper_label.text())
        self.assertTrue(dialog.confirm_button.isEnabled())
        set_language("zh-CN")
        self.assertEqual(dialog.windowTitle(), "确认 HEK Agent 配置归一化")
        self.assertIn("Agent：claude, codex", dialog.detail_label.text())
        self.assertEqual(dialog.decline_button.text(), "忽略")
        self.assertIn("下次 HEK 版本更新", dialog.helper_label.text())
        self.assertTrue(tr("desktop_request.completed_agent_normalize"))

    def test_desktop_session_env_exposes_desktop_version(self) -> None:
        from hek_desktop import __version__ as desktop_version
        from hek_desktop.services.desktop_request_service import DesktopRequestService

        class FakeRequests:
            def create_desktop_session(self, root, *, kind="terminal", workspace_id=None):
                return {
                    "session_id": "ds-test",
                    "env": {
                        "HEK_DESKTOP_SESSION_ID": "ds-test",
                        "HEK_DESKTOP_SESSION_TOKEN": "token",
                    },
                }

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "session"
            root.mkdir()
            session = DesktopRequestService(requests=FakeRequests()).create_session(root)
            self.assertEqual(session["env"]["HEK_DESKTOP_VERSION"], desktop_version)

    def test_request_flow_confirms_agent_normalize_request(self) -> None:
        from hek_desktop.components.desktop_requests import RequestDialog
        from hek_desktop.pages.request_flow import PendingRequestFlow

        calls: list[tuple] = []

        class FakeService:
            def list_pending(self, root):
                return []

            def execute(self, root, request):
                calls.append(("execute", str(root), request.get("request_id")))
                return {"status": "ok", "plan_id": "plan-1"}

            def reject(self, root, request_id):
                calls.append(("reject", str(root), request_id))
                return {"status": "rejected"}

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "flow"
            root.mkdir()
            parent = QWidget()
            self.addCleanup(parent.deleteLater)
            flow = PendingRequestFlow(parent, FakeService(), lambda: str(root))
            self.addCleanup(flow.stop)
            flow._open(self._request(), str(root))
            dialog = flow.dialog
            self.assertIsNotNone(dialog)
            assert isinstance(dialog, RequestDialog)
            self.assertEqual(dialog.windowTitle(), "Confirm HEK agent configuration normalization")
            dialog.confirm_button.click()
            self.assertTrue(_wait(lambda: any(call[0] == "execute" for call in calls)))
            self.assertTrue(_wait(lambda: flow.dialog is None))
            self.assertIn(("execute", str(root), "req-agent-dialog"), calls)


if __name__ == "__main__":
    unittest.main()
