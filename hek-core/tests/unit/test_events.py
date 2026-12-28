from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support import create_change, git_repo, init_project, isolated_env

from hek_core.engine import desktop_requests as dr
from hek_core.engine import events
from hek_core.engine.lifecycle import service as lifecycle_service
from hek_core.engine.onboarding.agent_state import begin, transition


class ProjectEventStreamTests(unittest.TestCase):
    def test_emit_and_read_with_offsets(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "events-offset")
            path = events.event_log_path(root)
            self.assertFalse(path.exists())
            events_, offset, exists = events.read_events(root)
            self.assertEqual(events_, [])
            self.assertEqual(offset, 0)
            self.assertFalse(exists)

            events.emit_event(root, "onboarding.state", {"state": "pending"})
            events.emit_event(root, "onboarding.state", {"state": "inspecting"})
            first, offset, exists = events.read_events(root)
            self.assertTrue(exists)
            self.assertEqual([item["data"]["state"] for item in first], ["pending", "inspecting"])
            self.assertGreater(offset, 0)
            self.assertEqual(events.read_events(root, after_offset=offset)[0], [])

            events.emit_event(root, "desktop_request", {"action": "created"})
            third, offset2, _ = events.read_events(root, after_offset=offset)
            self.assertEqual([item["type"] for item in third], ["desktop_request"])
            self.assertGreater(offset2, offset)

            # A partial trailing line is ignored until completed.
            with path.open("a", encoding="utf-8") as handle:
                handle.write('{"schema_version":1,"type":"partial"')
            self.assertEqual(events.read_events(root, after_offset=offset2)[0], [])
            with path.open("a", encoding="utf-8") as handle:
                handle.write(',"data":{}}\n')
            completed, _, _ = events.read_events(root, after_offset=offset2)
            self.assertEqual([item["type"] for item in completed], ["partial"])

            # A rotated/shrunk file restarts from byte 0.
            events.emit_event(root, "only", {})
            reset, new_offset, _ = events.read_events(root, after_offset=10_000_000)
            self.assertIn("only", [item["type"] for item in reset])
            self.assertGreater(new_offset, 0)

    def test_state_machine_and_desktop_requests_emit_events(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "events-state")
            outcome = init_project(root, unit_id="events-state", workspace_id="ws-events")
            self.assertEqual(outcome.get("status"), "ok", outcome)
            offset = events.read_events(root)[1]
            begin(root, message="start", actor="agent")
            transition(root, "inspecting", message="read", actor="agent")
            request = dr.create_request(
                root,
                "onboarding.install",
                {"agent": "claude", "workspace_id": "ws-events"},
            )
            dr.decide_request(root, request["request_id"], "rejected", error="nope")
            new_events, _, _ = events.read_events(root, after_offset=offset)
            state_events = [item for item in new_events if item["type"] == "onboarding.state"]
            self.assertEqual([item["data"]["state"] for item in state_events], ["pending", "inspecting"])
            self.assertIsNone(state_events[0]["data"]["previous"])
            self.assertEqual(state_events[1]["data"]["previous"], "pending")
            self.assertEqual(state_events[1]["data"]["actor"], "agent")
            request_events = [item for item in new_events if item["type"] == "desktop_request"]
            self.assertEqual(
                [(item["data"]["action"], item["data"]["status"]) for item in request_events],
                [("created", "pending"), ("decided", "rejected")],
            )
            self.assertEqual(request_events[0]["data"]["request_id"], request["request_id"])

    def test_lifecycle_and_apply_emit_events(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "events-life"
            outcome = init_project(root, unit_id="events-life", workspace_id="ws-life", commit=True)
            self.assertEqual(outcome.get("status"), "ok", outcome)
            initial, _ = events.read_events(root), None
            self.assertTrue(
                any(
                    item["type"] == "project.updated"
                    and item["data"].get("operation") == "onboarding.apply"
                    for item in initial[0]
                )
            )
            create_change(root, "feature-a")
            offset = events.read_events(root)[1]

            class _FakeAdapter:
                def diagnostics(self):
                    return []

                def run(self, *arguments, cwd, isolated=False, timeout=None, cancel_check=None):
                    from types import SimpleNamespace

                    root_path = Path(cwd)
                    if arguments[:1] == ("new",):
                        target = root_path / "openspec" / "changes" / arguments[2]
                        target.mkdir(parents=True, exist_ok=True)
                        (target / ".openspec.yaml").write_text("schema: harness-engineering\n", encoding="utf-8")
                    return SimpleNamespace(
                        returncode=0,
                        stdout="{}",
                        stderr="",
                        duration_ms=1,
                        timed_out=False,
                        cancelled=False,
                        truncated=False,
                        command=["openspec", *arguments],
                    )

            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=_FakeAdapter()):
                created = lifecycle_service.create_change(root, "feature-b")
            self.assertEqual(created["status"], "ok", created.get("errors"))
            with patch.object(
                lifecycle_service.gate_service,
                "gates_run",
                return_value={"status": "ok", "report_path": "evidence/gates-review.json"},
            ):
                lifecycle_service.run_gates(root, "feature-a", stage="review", tier="normal")
            with patch.object(lifecycle_service, "OpenSpecAdapter", return_value=_FakeAdapter()), patch.object(
                lifecycle_service,
                "check_phase",
                return_value={"ok": True, "phase": "ARCHIVE", "diagnostics": []},
            ):
                archived = lifecycle_service.archive_change(root, "feature-a", confirm=True)
            self.assertEqual(archived["status"], "ok", archived.get("errors"))
            new_events, _, _ = events.read_events(root, after_offset=offset)
            lifecycle_events = [
                item["data"] for item in new_events if item["type"] == "lifecycle.updated"
            ]
            actions = [(item["action"], item.get("change_id")) for item in lifecycle_events]
            self.assertIn(("created", "feature-b"), actions)
            self.assertIn(("gates", "feature-a"), actions)
            self.assertIn(("archived", "feature-a"), actions)


if __name__ == "__main__":
    unittest.main()
