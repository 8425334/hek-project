from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.support import git_repo, isolated_env

from hek_core.engine import desktop_requests as dr
from hek_core.mcp import call_tool


class DesktopRequestQueueTests(unittest.TestCase):
    def test_onboarding_install_request_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "request-install")
            self.assertFalse((root / ".hek").exists())
            record = dr.create_request(
                root,
                "onboarding.install",
                {
                    "agent": "claude",
                    "tier": 2,
                    "unit_id": "request-install",
                    "workspace_id": "ws-request",
                    "project_facts": {"name": "Request Install", "owner": "team"},
                },
            )
            self.assertEqual(record["status"], "pending")
            self.assertEqual(record["operation"], "onboarding.install")
            self.assertEqual(record["params"]["agent"], "claude")
            self.assertEqual(record["params"]["workspace_id"], "ws-request")
            self.assertRegex(record["request_id"], r"^req-")
            # Requests live in the global HEK dir, not in an uninitialized project.
            self.assertFalse((root / ".hek").exists())
            self.assertTrue(dr.requests_dir(root).is_dir())

            pending = dr.list_requests(root, status="pending")
            self.assertEqual([item["request_id"] for item in pending], [record["request_id"]])
            fetched = dr.get_request(root, record["request_id"])
            self.assertEqual(fetched["request_id"], record["request_id"])

            decided = dr.decide_request(
                root,
                record["request_id"],
                "approved",
                result={"status": "ok", "plan_id": "plan-1"},
            )
            self.assertEqual(decided["status"], "approved")
            self.assertEqual(decided["decided_by"], "desktop-gui")
            self.assertEqual(decided["result"]["plan_id"], "plan-1")
            self.assertEqual(dr.list_requests(root, status="pending"), [])
            with self.assertRaises(dr.RequestError) as ctx:
                dr.decide_request(root, record["request_id"], "rejected")
            self.assertEqual(ctx.exception.code, "request.not-pending")

            # A second pending request can be cancelled by the requester.
            second = dr.create_request(
                root,
                "onboarding.install",
                {"agent": "codex", "workspace_id": "ws-request"},
            )
            self.assertEqual(second["params"]["unit_id"], "request-install")
            cancelled = dr.cancel_request(root, second["request_id"])
            self.assertEqual(cancelled["status"], "cancelled")
            with self.assertRaises(dr.RequestError):
                dr.cancel_request(root, second["request_id"])

            # Requests are isolated per project root.
            other = git_repo(Path(directory) / "request-other")
            self.assertEqual(dr.list_requests(other), [])

    def test_request_validation_rejects_bad_params(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "request-invalid")
            base = {"agent": "claude", "workspace_id": "ws-valid"}
            cases = [
                ("onboarding.install", {**base, "agent": "unknown-agent"}, "request.params-invalid"),
                ("onboarding.install", {"workspace_id": "ws-valid"}, "request.params-invalid"),
                ("onboarding.install", {"agent": "claude"}, "request.params-invalid"),
                ("onboarding.install", {**base, "workspace_id": "Bad ID"}, "request.params-invalid"),
                ("onboarding.install", {**base, "tier": 3}, "request.params-invalid"),
                ("onboarding.install", {**base, "tier": True}, "request.params-invalid"),
                ("onboarding.install", {**base, "unit_id": "../escape"}, "request.params-invalid"),
                ("onboarding.install", {**base, "extra": 1}, "request.params-invalid"),
                ("onboarding.install", {**base, "project_facts": {"blob": "x" * 9000}}, "request.params-invalid"),
                ("onboarding.install", {**base, "project_facts": ["not", "object"]}, "request.params-invalid"),
                ("approval.apply", {"scope": "design"}, "request.params-invalid"),
                ("approval.apply", {"scope": "unknown", "change_id": "feat-a"}, "request.params-invalid"),
                ("approval.apply", {"scope": "design", "change_id": "../bad"}, "request.params-invalid"),
                ("approval.apply", {"scope": "gate_config", "subject_id": "g", "reason": "x" * 600}, "request.params-invalid"),
                ("unknown.operation", {}, "request.operation-invalid"),
            ]
            for operation, params, code in cases:
                with self.subTest(operation=operation, params=params):
                    with self.assertRaises(dr.RequestError) as ctx:
                        dr.create_request(root, operation, params)
                    self.assertEqual(ctx.exception.code, code)
            with self.assertRaises(dr.RequestError) as ctx:
                dr.create_request(Path(directory) / "missing", "approval.apply", {"scope": "gate_config", "subject_id": "g"})
            self.assertEqual(ctx.exception.code, "project.root-missing")

    def test_approval_request_and_mcp_tools(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "request-approval")
            envelope = call_tool(
                "hek_desktop_request_approval",
                {
                    "path": str(root),
                    "scope": "design",
                    "change_id": "feature-a",
                    "requester": "alice-agent",
                    "reason": "design ready",
                },
            )
            self.assertEqual(envelope["status"], "ok", envelope.get("errors"))
            record = envelope["data"]
            self.assertEqual(record["status"], "pending")
            self.assertEqual(record["operation"], "approval.apply")
            self.assertEqual(record["params"]["subject_id"], "feature-a")
            self.assertEqual(record["params"]["requester"], "alice-agent")
            self.assertEqual(record["params"]["reason"], "design ready")
            self.assertIn("Desktop", record["next"])
            request_id = record["request_id"]

            status = call_tool(
                "hek_desktop_request_status",
                {"path": str(root), "request_id": request_id},
            )
            self.assertEqual(status["status"], "ok")
            self.assertEqual(status["data"]["status"], "pending")
            listed = call_tool(
                "hek_desktop_request_list",
                {"path": str(root), "status": "pending"},
            )
            self.assertEqual(listed["status"], "ok")
            self.assertEqual(listed["data"]["count"], 1)
            cancelled = call_tool(
                "hek_desktop_request_cancel",
                {"path": str(root), "request_id": request_id},
            )
            self.assertEqual(cancelled["status"], "ok")
            self.assertEqual(cancelled["data"]["status"], "cancelled")

            install = call_tool(
                "hek_desktop_request_install",
                {
                    "path": str(root),
                    "agent": "claude",
                    "workspace_id": "ws-req",
                    "unit_id": "req-unit",
                },
            )
            self.assertEqual(install["status"], "ok", install.get("errors"))
            self.assertEqual(install["data"]["operation"], "onboarding.install")
            self.assertEqual(install["data"]["params"]["unit_id"], "req-unit")
            invalid = call_tool(
                "hek_desktop_request_install",
                {"path": str(root), "agent": "nope", "workspace_id": "ws-req"},
            )
            self.assertEqual(invalid["status"], "blocked")
            self.assertEqual(invalid["error_code"], "request.params-invalid")
            missing = call_tool(
                "hek_desktop_request_status",
                {"path": str(root), "request_id": "req-does-not-exist"},
            )
            self.assertEqual(missing["status"], "blocked")
            self.assertEqual(missing["error_code"], "request.not-found")


if __name__ == "__main__":
    unittest.main()
