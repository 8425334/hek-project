"""Offscreen tests for agent selection → HEK policy/MCP/runtime wiring."""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - CI without Qt
    QApplication = None  # type: ignore[assignment]

from hek_desktop.pages.workspace_chat_controller import WorkspaceChatController
from hek_desktop.pages.workspace_chat_page import WorkspaceChatPage
from hek_desktop.services.agent_selection_service import AgentSelectionService


def _wait(predicate, timeout: float = 4.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if QApplication is not None:
            QApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.001)
    if QApplication is not None:
        QApplication.processEvents()
    return bool(predicate())


def _init_project(root: Path) -> None:
    from hek_core.engine.onboarding.service import apply_onboarding, plan_onboarding

    import subprocess

    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    planned = plan_onboarding(
        root,
        {
            "agent": "claude",
            "tier": 2,
            "unit_id": "selection-test",
            "workspace_id": "workspace",
            "primary": True,
            "unit_kind": "backend",
            "project_facts": {
                "name": "Selection Test",
                "owner": "team-test",
                "commands": {"fast_test": "true", "test": "true", "build": "true", "fitness": "hek gates run"},
                "stack": ["python"],
            },
        },
    )
    if planned.get("status") != "preview":
        raise AssertionError(planned)
    applied = apply_onboarding(root, str(planned["plan_id"]))
    if applied.get("status") != "ok":
        raise AssertionError(applied)


class AgentSelectionServiceTests(unittest.TestCase):
    def test_select_writes_policy_and_hek_mcp_config(self) -> None:
        previous = {
            key: os.environ.get(key)
            for key in ("HEK_GLOBAL_DIR", "HEK_BACKUP_ROOT", "HEK_WORKSPACE_BINDINGS")
        }
        with tempfile.TemporaryDirectory(prefix="hek-desktop-select-") as directory:
            base = Path(directory)
            os.environ["HEK_GLOBAL_DIR"] = str(base / "global")
            os.environ["HEK_BACKUP_ROOT"] = str(base / "backups")
            os.environ["HEK_WORKSPACE_BINDINGS"] = str(base / "bindings")
            try:
                root = base / "project"
                _init_project(root)
                service = AgentSelectionService()
                self.assertEqual(service.current_agent(root), "claude")
                outcome = service.select(root, "opencode", expected_agent="claude")
                self.assertEqual(outcome["status"], "ok")
                self.assertEqual(service.current_agent(root), "opencode")
                self.assertEqual(outcome["mcp"]["path"], "opencode.json")
                policy = (root / ".hek" / "project" / "agent-policy.yaml").read_text(encoding="utf-8")
                self.assertIn('agent: "opencode"', policy)
                self.assertIn('project_name: "Selection Test"', policy)
                config = json.loads((root / "opencode.json").read_text(encoding="utf-8"))
                self.assertEqual(config["mcp"]["hek"]["command"], ["hek", "mcp"])
            finally:
                for key, value in previous.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class WorkspaceChatAgentSelectionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory(prefix="hek-chat-select-")
        self.root = Path(self.tmp.name) / "project"
        self.root.mkdir(parents=True)
        (self.root / ".hek" / "project").mkdir(parents=True)
        (self.root / ".hek" / "state").mkdir(parents=True)
        (self.root / ".hek" / "VERSION").write_text("2.0.100\n", encoding="utf-8")
        (self.root / ".hek" / "project" / "agent-policy.yaml").write_text(
            'schema_version: 1\nproject_name: "Selection Test"\nagent: "claude"\n',
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _controller(self, selection: object):
        page = WorkspaceChatPage(None)
        request_service = SimpleNamespace(
            create_session=lambda root, **kwargs: {
                "session_id": "sess-1",
                "env": {"HEK_DESKTOP_SESSION_ID": "sess-1", "HEK_DESKTOP_SESSION_TOKEN": "tok-1"},
            },
            end_session=lambda session_id: True,
        )
        controller = WorkspaceChatController(
            None, page, desktop_request_service=request_service, selection_service=selection
        )
        scope = SimpleNamespace(
            workspace=SimpleNamespace(
                workspace_id="workspace", name="Demo", path=str(self.root), agent_language=""
            ),
            projects=[SimpleNamespace(name="project", path=str(self.root))],
            core_workspace_id="workspace",
        )
        controller.bind(scope, str(self.root))
        return page, controller

    def test_selection_drives_runtime_and_hek_session_env(self) -> None:
        calls: list[dict] = []
        statuses: list[str] = []
        selected: list[str] = []

        class FakeSelection:
            def select(self, root, agent, *, expected_agent=None):
                calls.append({"root": str(root), "agent": agent, "expected": expected_agent})
                return {"status": "ok", "agent": agent, "mcp": {"path": "opencode.json"}}

        page, controller = self._controller(FakeSelection())
        controller.status_message.connect(lambda text, _duration: statuses.append(text))
        controller.agent_selected.connect(selected.append)
        self.assertEqual(controller.agent.agent_id(), "claude")
        self.assertEqual(page.current_agent_id(), "claude")

        page.select_agent("opencode")
        self.assertTrue(_wait(lambda: selected == ["opencode"]))
        self.assertEqual(calls, [{"root": str(self.root), "agent": "opencode", "expected": "claude"}])
        self.assertEqual(controller.agent.agent_id(), "opencode")
        self.assertEqual(page.chat_dock.agent_name, "OpenCode")
        self.assertTrue(any("HEK MCP" in item for item in statuses))

        sent: list[dict] = []

        class FakeTurn:
            def __init__(self, **kwargs):
                sent.append(kwargs)
                self.start_error = ""

            def start(self):
                return True

            def drain(self):
                return []

            def cancel(self):
                pass

        with patch("hek_desktop.services.agent_runtime.agent_available", return_value=True), patch(
            "hek_desktop.pages.agent_session_controller.agent_runtime.create_agent_turn",
            side_effect=lambda **kwargs: FakeTurn(**kwargs),
        ):
            controller.agent.send("hello hek")
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]["agent_id"], "opencode")
        self.assertEqual(sent[0]["session_env"]["HEK_DESKTOP_SESSION_ID"], "sess-1")
        self.assertEqual(sent[0]["session_env"]["HEK_DESKTOP_SESSION_TOKEN"], "tok-1")
        controller.close()

    def test_permission_mode_change_during_turn_updates_active_turn(self) -> None:
        page, controller = self._controller(SimpleNamespace())
        turns: list[object] = []

        class FakeTurn:
            def __init__(self, **kwargs):
                self.kwargs = kwargs
                self.permission_modes: list[str] = []
                self.start_error = ""
                turns.append(self)

            def start(self):
                return True

            def drain(self):
                return []

            def cancel(self):
                pass

            def set_permission_mode(self, mode):
                self.permission_modes.append(mode)

        with patch(
            "hek_desktop.services.agent_runtime.agent_available", return_value=True
        ), patch(
            "hek_desktop.pages.agent_session_controller.agent_runtime.create_agent_turn",
            side_effect=lambda **kwargs: FakeTurn(**kwargs),
        ):
            controller.agent.send("hello hek")
            self.assertEqual(len(turns), 1)
            turn = turns[0]
            self.assertEqual(turn.kwargs["permission_mode"], "approve-reads")
            page.chat_dock.set_permission_mode("deny-all")
            QApplication.processEvents()
            self.assertEqual(turn.permission_modes, ["deny-all"])
            self.assertTrue(
                any(
                    event.get("type") == "activity"
                    and "Deny all" in str(event.get("text") or "")
                    for event in page.chat_dock.events
                )
            )
            page.chat_dock.set_permission_mode("approve-all")
            QApplication.processEvents()
            self.assertEqual(turn.permission_modes, ["deny-all", "approve-all"])
        controller.close()

    def test_failed_selection_reverts_combo_and_reports_error(self) -> None:
        statuses: list[str] = []

        class FailingSelection:
            def select(self, root, agent, *, expected_agent=None):
                return {
                    "status": "blocked",
                    "error_code": "agent.unsupported",
                    "errors": ["agent is not supported"],
                }

        page, controller = self._controller(FailingSelection())
        controller.status_message.connect(lambda text, _duration: statuses.append(text))
        page.select_agent("codex")
        self.assertTrue(_wait(lambda: bool(statuses)))
        self.assertEqual(page.current_agent_id(), "claude")
        self.assertEqual(controller.agent.agent_id(), "claude")
        self.assertTrue(any("agent is not supported" in item for item in statuses))
        controller.close()


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class InlineQuestionResolutionTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        from hek_desktop.components.lifecycle.agent_dock import AgentDock
        from hek_desktop.pages.agent_session_controller import AgentSessionController

        self.dock = AgentDock()
        self.pending: list[dict] = []
        self.answers: list[tuple] = []
        self.prompts: list[dict] = []

        class FakeService:
            def create_session(inner_self, root, **kwargs):
                return {
                    "session_id": "sess-q",
                    "env": {
                        "HEK_DESKTOP_SESSION_ID": "sess-q",
                        "HEK_DESKTOP_SESSION_TOKEN": "tok-q",
                    },
                }

            def list_user_prompts(inner_self, root, *, session_id="", status="pending"):
                return [dict(item) for item in outer.pending] if status == "pending" else []

            def list_agent_permissions(inner_self, root, *, session_id="", status="pending"):
                return []

            def answer_user_prompt(inner_self, root, request_id, result):
                outer.answers.append((request_id, dict(result)))
                outer.pending = [
                    item for item in outer.pending if item.get("request_id") != request_id
                ]
                return {"status": "answered"}

            def end_session(inner_self, session_id):
                return True

        outer = self
        self.controller = AgentSessionController(
            self.dock,
            self.dock,
            FakeService(),
            session_kind="workspace",
            persistent_session=True,
        )
        self.controller.set_root("/tmp/fake-root")
        self.controller._create_session_env()

    def tearDown(self) -> None:
        self.controller.shutdown()
        self.dock.deleteLater()

    def test_clicking_option_closes_card_and_shows_only_selected_option(self) -> None:
        from PySide6.QtWidgets import QFrame, QLabel, QPushButton

        self.pending = [
            {
                "request_id": "req-choice-1",
                "operation": "user.prompt",
                "session_id": "sess-q",
                "params": {
                    "kind": "single",
                    "title": "Pick a framework",
                    "message": "Which one?",
                    "options": [
                        {"id": "react", "label": "React"},
                        {"id": "vue", "label": "Vue"},
                    ],
                },
            }
        ]
        self.controller.poll_prompts()
        self.assertEqual(len(self.controller.questions), 1)
        button = self.dock.findChild(QPushButton, "agentQuestionOption_vue")
        self.assertIsNotNone(button)
        assert button is not None
        button.click()
        QApplication.processEvents()

        self.assertEqual(self.answers, [("req-choice-1", {"kind": "single", "selected": ["vue"]})])
        event = next(
            item for item in self.dock.events if item.get("id") == "req-choice-1"
        )
        self.assertTrue(event.get("resolved"))
        self.assertEqual(event.get("selected"), ["Vue"])
        self.assertNotIn("options", event)
        self.assertIsNone(self.dock.findChild(QPushButton, "agentQuestionOption_react"))
        self.assertIsNone(self.dock.findChild(QPushButton, "agentQuestionOption_vue"))
        card = self.dock.findChild(QFrame, "agentQuestionCard")
        self.assertIsNotNone(card)
        assert card is not None
        self.assertEqual(card.property("resolved"), "true")
        texts = [label.text() for label in card.findChildren(QLabel)]
        self.assertIn("Pick a framework", texts)
        self.assertIn("Vue", texts)
        self.assertNotIn("React", texts)

    def test_permission_request_uses_composer_prompt_and_collapses_resolved_card(self) -> None:
        from PySide6.QtWidgets import QFrame, QLabel, QPushButton, QWidget

        self.pending = [
            {
                "request_id": "req-perm-1",
                "operation": "agent.permission",
                "session_id": "sess-q",
                "params": {
                    "title": "Allow Bash?",
                    "message": "Run ls -la",
                    "options": [
                        {"id": "allow_once", "label": "Allow once"},
                        {"id": "deny", "label": "Deny"},
                    ],
                },
            }
        ]
        self.controller.poll_prompts()
        QApplication.processEvents()
        self.assertFalse(self.dock.permission_prompt.isHidden())
        self.assertEqual(
            sorted(self.dock.permission_prompt_buttons),
            ["allow_once", "deny"],
        )
        self.assertEqual(self.dock.permission_prompt_title.text(), "Allow Bash?")
        self.assertEqual(self.dock.permission_prompt_message.text(), "Run ls -la")
        # The feed card is collapsed and does not duplicate the option buttons.
        card = self.dock.findChild(QFrame, "agentPermissionCard")
        self.assertIsNotNone(card)
        assert card is not None
        details = self.dock.findChild(QWidget, "agentPermissionDetails")
        self.assertIsNotNone(details)
        assert details is not None
        self.assertTrue(details.isHidden())
        summary_texts = [
            label.text()
            for label in card.findChildren(QLabel)
        ]
        self.assertTrue(any("Waiting for permission" in text for text in summary_texts))
        self.assertIsNone(self.dock.findChild(QPushButton, "agentQuestionOption_allow_once"))

        self.dock.permission_prompt_buttons["allow_once"].click()
        QApplication.processEvents()
        self.assertEqual(
            self.answers,
            [("req-perm-1", {"kind": "permission", "selected": ["allow_once"]})],
        )
        self.assertTrue(self.dock.permission_prompt.isHidden())
        self.assertEqual(self.dock.permission_prompt_buttons, {})
        event = next(
            item for item in self.dock.events if item.get("id") == "req-perm-1"
        )
        self.assertTrue(event.get("resolved"))
        self.assertEqual(event.get("selected"), ["Allow once"])
        card = self.dock.findChild(QFrame, "agentPermissionCard")
        self.assertIsNotNone(card)
        assert card is not None
        toggle = self.dock.findChild(QPushButton, "agentPermissionToggle")
        details = self.dock.findChild(QWidget, "agentPermissionDetails")
        self.assertIsNotNone(toggle)
        self.assertIsNotNone(details)
        assert toggle is not None and details is not None
        self.assertTrue(details.isHidden())
        summary_texts = [label.text() for label in card.findChildren(QLabel)]
        self.assertTrue(any("Allow Bash?" in text and "Allow once" in text for text in summary_texts))
        toggle.click()
        QApplication.processEvents()
        self.assertFalse(details.isHidden())
        detail_texts = [label.text() for label in details.findChildren(QLabel)]
        self.assertIn("Run ls -la", detail_texts)
        self.assertIn("Allow once", detail_texts)
        toggle.click()
        QApplication.processEvents()
        self.assertTrue(details.isHidden())

    def test_choice_dialog_answer_records_only_selected_answer(self) -> None:
        self.controller._questions["req-text-1"] = {
            "kind": "text",
            "title": "Why?",
            "params": {"kind": "text", "title": "Why?"},
            "operation": "user.prompt",
            "options": [],
        }
        self.controller._answer_choice_prompt("req-text-1", {"kind": "text", "text": "because"})
        QApplication.processEvents()
        event = next(
            item for item in self.dock.events if item.get("id") == "req-text-1"
        )
        self.assertTrue(event.get("resolved"))
        self.assertEqual(event.get("selected"), ["because"])
        self.assertEqual(self.answers, [("req-text-1", {"kind": "text", "text": "because"})])


@unittest.skipIf(QApplication is None, "PySide6 not installed")
class ToolCallGroupingTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def _dock(self):
        from hek_desktop.components.lifecycle.agent_dock import AgentDock

        dock = AgentDock()
        self.addCleanup(dock.deleteLater)
        return dock

    def test_single_tool_call_stays_single_row(self) -> None:
        from PySide6.QtWidgets import QLabel, QPushButton

        dock = self._dock()
        dock.record_tool_call("g1", "Read")
        events = [item for item in dock.events if item.get("type") == "tool_calls"]
        self.assertEqual(len(events), 1)
        self.assertEqual(events[0]["tools"], [{"label": "Read"}])
        self.assertIsNone(dock.findChild(QPushButton, "agentToolGroupToggle"))
        labels = [label.text() for label in dock.findChildren(QLabel)]
        self.assertIn("Tool: Read", labels)

    def test_multiple_tool_calls_collapse_and_expand_on_click(self) -> None:
        from PySide6.QtWidgets import QLabel, QPushButton, QWidget

        dock = self._dock()
        dock.record_tool_call("g1", "Read")
        dock.record_tool_call("g1", "Edit")
        dock.record_tool_call("g1", "Bash")
        events = [item for item in dock.events if item.get("type") == "tool_calls"]
        self.assertEqual(len(events), 1)
        self.assertEqual(len(events[0]["tools"]), 3)
        self.assertFalse(events[0]["expanded"])

        toggle = dock.findChild(QPushButton, "agentToolGroupToggle")
        details = dock.findChild(QWidget, "agentToolGroupDetails")
        self.assertIsNotNone(toggle)
        self.assertIsNotNone(details)
        assert toggle is not None and details is not None
        self.assertTrue(details.isHidden())
        toggle_texts = [label.text() for label in toggle.findChildren(QLabel)]
        self.assertIn("3 tool calls", toggle_texts)
        self.assertIn("expand_more", toggle_texts)

        toggle.click()
        QApplication.processEvents()
        self.assertTrue(events[0]["expanded"])
        self.assertFalse(details.isHidden())
        detail_labels = [
            label.text()
            for row in details.findChildren(QWidget, "agentToolCallRow")
            for label in row.findChildren(QLabel)
        ]
        self.assertIn("Tool: Read", detail_labels)
        self.assertIn("Tool: Edit", detail_labels)
        self.assertIn("Tool: Bash", detail_labels)
        self.assertIn("expand_less", [label.text() for label in toggle.findChildren(QLabel)])

        toggle.click()
        QApplication.processEvents()
        self.assertFalse(events[0]["expanded"])
        self.assertTrue(details.isHidden())

    def test_tool_calls_are_grouped_per_turn(self) -> None:
        from unittest.mock import patch

        from hek_desktop.pages.agent_session_controller import AgentSessionController

        dock = self._dock()

        class FakeTurn:
            def __init__(self, tools):
                self._tools = list(tools)
                self._sent = False
                self.start_error = ""

            def start(self):
                return True

            def drain(self):
                if self._sent:
                    return []
                self._sent = True
                return [
                    ("event", {"type": "tool", "name": name}) for name in self._tools
                ]

            def cancel(self):
                pass

        turns = [FakeTurn(["Read", "Edit"]), FakeTurn(["Bash"])]
        controller = AgentSessionController(
            dock,
            dock,
            None,
            session_kind="workspace",
            persistent_session=True,
        )
        self.addCleanup(controller.shutdown)
        controller.set_root("/tmp/fake-root")
        with patch(
            "hek_desktop.services.agent_runtime.agent_available", return_value=True
        ), patch(
            "hek_desktop.pages.agent_session_controller.agent_runtime.create_agent_turn",
            side_effect=turns,
        ):
            controller.send("first turn")
            controller._tick()
            first = [
                item for item in dock.events if item.get("type") == "tool_calls"
            ]
            self.assertEqual(len(first), 1)
            self.assertEqual([item["label"] for item in first[0]["tools"]], ["Read", "Edit"])
            self.assertFalse(first[0]["expanded"])

            controller._handle_turn_done(
                {"text": "first answer", "is_error": False, "error": ""}
            )
            controller.send("second turn")
            controller._tick()
            groups = [
                item for item in dock.events if item.get("type") == "tool_calls"
            ]
            self.assertEqual(len(groups), 2)
            self.assertEqual([item["label"] for item in groups[1]["tools"]], ["Bash"])


if __name__ == "__main__":
    unittest.main()
