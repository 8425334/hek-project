from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
                ("requirement.draft", {}, "request.params-invalid"),
                ("requirement.draft", {"change_id": "Bad", "description": "d", "summary": "s"}, "request.params-invalid"),
                ("requirement.draft", {"change_id": "ok-id", "description": "d"}, "request.params-invalid"),
                ("requirement.draft", {"change_id": "ok-id", "description": "d", "summary": "s", "profile": "x"}, "request.params-invalid"),
                ("requirement.draft", {"change_id": "ok-id", "description": "d", "summary": "s", "unknown": 1}, "request.params-invalid"),
                ("requirement.draft", {"change_id": "ok-id", "description": "d", "summary": "x" * 4001}, "request.params-invalid"),
                ("requirement.draft", {"change_id": "ok-id", "description": "d", "summary": "s", "member_paths": "no"}, "request.params-invalid"),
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

    def test_user_prompt_sessions_kinds_lifecycle_and_expiry(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "request-prompt")
            # Manual CLI without a Desktop session is rejected by default.
            with self.assertRaises(dr.RequestError) as ctx:
                dr.create_request(
                    root,
                    "user.prompt",
                    {"kind": "confirm", "title": "Proceed?"},
                )
            self.assertEqual(ctx.exception.code, "desktop.channel-unavailable")

            session = dr.create_desktop_session(root, kind="onboarding")
            session_id = session["session_id"]
            token = session["token"]
            self.assertTrue((dr.sessions_dir() / f"{session_id}.json").is_file())
            self.assertEqual(session["env"]["HEK_DESKTOP_SESSION_ID"], session_id)

            # Parameter validation cases fail closed without writing records.
            base = {"kind": "confirm", "title": "Proceed?"}
            invalid_cases = [
                ({}, "request.params-invalid"),
                ({**base, "kind": "unknown"}, "request.params-invalid"),
                ({**base, "title": ""}, "request.params-invalid"),
                ({**base, "title": "x" * 201}, "request.params-invalid"),
                ({**base, "timeout_seconds": 9}, "request.params-invalid"),
                ({**base, "options": [{"id": "a", "label": "A"}]}, "request.params-invalid"),
                (
                    {
                        "kind": "single",
                        "title": "Pick",
                        "options": [],
                    },
                    "request.params-invalid",
                ),
                (
                    {
                        "kind": "single",
                        "title": "Pick",
                        "options": [
                            {"id": "a", "label": "A", "default": True},
                            {"id": "b", "label": "B", "default": True},
                        ],
                    },
                    "request.params-invalid",
                ),
                (
                    {
                        "kind": "single",
                        "title": "Pick",
                        "options": [
                            {"id": "a", "label": "A"},
                            {"id": "a", "label": "Dup"},
                        ],
                    },
                    "request.params-invalid",
                ),
                (
                    {
                        "kind": "multi",
                        "title": "Pick",
                        "options": [{"id": "a", "label": "A"}, {"id": "b", "label": "B"}],
                        "min_selected": 2,
                        "max_selected": 1,
                    },
                    "request.params-invalid",
                ),
                (
                    {
                        "kind": "single",
                        "title": "Pick",
                        "options": [{"id": "../bad", "label": "Bad"}],
                    },
                    "request.params-invalid",
                ),
            ]
            for params, code in invalid_cases:
                with self.subTest(params=params):
                    with self.assertRaises(dr.RequestError) as ctx:
                        dr.create_request(
                            root,
                            "user.prompt",
                            params,
                            session_id=session_id,
                            session_token=token,
                        )
                    self.assertEqual(ctx.exception.code, code)

            confirm = dr.create_request(
                root,
                "user.prompt",
                base,
                session_id=session_id,
                session_token=token,
            )
            self.assertEqual(confirm["status"], "pending")
            self.assertEqual(confirm["session_id"], session_id)
            self.assertTrue(confirm["expires_at"])
            busy = dr.RequestError("request.error", "")
            with self.assertRaises(dr.RequestError) as ctx:
                dr.create_request(
                    root,
                    "user.prompt",
                    {
                        "kind": "single",
                        "title": "Pick",
                        "options": [{"id": "a", "label": "A"}],
                    },
                    session_id=session_id,
                    session_token=token,
                )
            self.assertEqual(ctx.exception.code, "desktop.prompt-busy")

            with self.assertRaises(dr.RequestError) as ctx:
                dr.decide_request(root, confirm["request_id"], "approved")
            self.assertEqual(ctx.exception.code, "request.status-invalid")
            with self.assertRaises(dr.RequestError) as ctx:
                dr.decide_request(root, confirm["request_id"], "answered", result={"kind": "confirm"})
            self.assertEqual(ctx.exception.code, "request.result-invalid")
            answered = dr.decide_request(
                root,
                confirm["request_id"],
                "answered",
                result={"kind": "confirm", "confirmed": True},
            )
            self.assertEqual(answered["status"], "answered")
            self.assertEqual(answered["result"]["confirmed"], True)
            self.assertEqual(dr.list_requests(root, status="answered", session_id=session_id), [answered])

            single = dr.create_request(
                root,
                "user.prompt",
                {
                    "kind": "single",
                    "title": "Pick one",
                    "options": [
                        {"id": "a", "label": "A", "description": "Alpha"},
                        {"id": "b", "label": "B", "default": True},
                    ],
                },
                session_id=session_id,
                session_token=token,
            )
            with self.assertRaises(dr.RequestError) as ctx:
                dr.decide_request(
                    root,
                    single["request_id"],
                    "answered",
                    result={"kind": "single", "selected": ["unknown"]},
                )
            self.assertEqual(ctx.exception.code, "request.result-invalid")
            single_done = dr.decide_request(
                root,
                single["request_id"],
                "answered",
                result={"kind": "single", "selected": ["a"]},
            )
            self.assertEqual(single_done["result"]["selected"], ["a"])

            multi = dr.create_request(
                root,
                "user.prompt",
                {
                    "kind": "multi",
                    "title": "Pick many",
                    "options": [
                        {"id": "a", "label": "A"},
                        {"id": "b", "label": "B"},
                        {"id": "c", "label": "C"},
                    ],
                    "min_selected": 1,
                    "max_selected": 2,
                },
                session_id=session_id,
                session_token=token,
            )
            with self.assertRaises(dr.RequestError) as ctx:
                dr.decide_request(
                    root,
                    multi["request_id"],
                    "answered",
                    result={"kind": "multi", "selected": []},
                )
            self.assertEqual(ctx.exception.code, "request.result-invalid")
            multi_done = dr.decide_request(
                root,
                multi["request_id"],
                "answered",
                result={"kind": "multi", "selected": ["a", "c"]},
            )
            self.assertEqual(multi_done["result"]["selected"], ["a", "c"])

            # Expired prompt transitions to expired when read, never auto-selects.
            expiring = dr.create_request(
                root,
                "user.prompt",
                {
                    "kind": "single",
                    "title": "Expire me",
                    "options": [{"id": "a", "label": "A"}],
                },
                session_id=session_id,
                session_token=token,
            )
            path = dr.requests_dir(root) / f"{expiring['request_id']}.json"
            payload = json.loads(path.read_text(encoding="utf-8"))
            payload["expires_at"] = "2000-01-01T00:00:00Z"
            path.write_text(json.dumps(payload), encoding="utf-8")
            expired = dr.get_request(root, expiring["request_id"])
            self.assertEqual(expired["status"], "expired")
            with self.assertRaises(dr.RequestError) as ctx:
                dr.decide_request(
                    root,
                    expiring["request_id"],
                    "answered",
                    result={"kind": "single", "selected": ["a"]},
                )
            self.assertEqual(ctx.exception.code, "request.expired")

            # Ending the session removes it and cancels pending session prompts.
            pending = dr.create_request(
                root,
                "user.prompt",
                {"kind": "confirm", "title": "Still pending?"},
                session_id=session_id,
                session_token=token,
            )
            self.assertTrue(dr.end_desktop_session(session_id))
            cancelled = dr.get_request(root, pending["request_id"])
            self.assertEqual(cancelled["status"], "cancelled")
            self.assertFalse((dr.sessions_dir() / f"{session_id}.json").exists())
            with self.assertRaises(dr.RequestError) as ctx:
                dr.create_request(
                    root,
                    "user.prompt",
                    {"kind": "confirm", "title": "After end"},
                    session_id=session_id,
                    session_token=token,
                )
            self.assertEqual(ctx.exception.code, "desktop.channel-unavailable")

    def test_requirement_draft_queue_session_and_decisions(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "request-draft")
            params = {
                "change_id": "draft-queue",
                "description": "draft description",
                "summary": "draft summary",
                "profile": "standard",
            }
            with self.assertRaises(dr.RequestError) as ctx:
                dr.create_request(root, "requirement.draft", params)
            self.assertEqual(ctx.exception.code, "desktop.channel-unavailable")

            session = dr.create_desktop_session(root, kind="requirement-draft")
            sid = session["session_id"]
            token = session["token"]
            record = dr.create_request(
                root,
                "requirement.draft",
                params,
                session_id=sid,
                session_token=token,
            )
            self.assertEqual(record["status"], "pending")
            self.assertEqual(record["session_id"], sid)
            self.assertEqual(record["params"]["change_id"], "draft-queue")
            self.assertNotIn("expires_at", record)
            self.assertFalse((root / ".hek").exists())

            with self.assertRaises(dr.RequestError) as ctx:
                dr.create_request(
                    root,
                    "requirement.draft",
                    params,
                    session_id=sid,
                    session_token=token,
                )
            self.assertEqual(ctx.exception.code, "desktop.draft-busy")

            with self.assertRaises(dr.RequestError) as ctx:
                dr.decide_request(root, record["request_id"], "approved", result={})
            self.assertEqual(ctx.exception.code, "request.result-invalid")
            with self.assertRaises(dr.RequestError) as ctx:
                dr.decide_request(root, record["request_id"], "answered", result={})
            self.assertEqual(ctx.exception.code, "request.status-invalid")

            decided = dr.decide_request(
                root,
                record["request_id"],
                "rejected",
                actor="desktop-gui",
            )
            self.assertEqual(decided["status"], "rejected")
            self.assertEqual(decided["decided_by"], "desktop-gui")

            # Ending the session cancels a pending requirement draft.
            second = dr.create_request(
                root,
                "requirement.draft",
                params,
                session_id=sid,
                session_token=token,
            )
            self.assertTrue(dr.end_desktop_session(sid))
            cancelled = dr.get_request(root, second["request_id"])
            self.assertEqual(cancelled["status"], "cancelled")
            self.assertEqual(cancelled["decided_by"], "desktop-session")

    def test_agent_reply_mcp_tool_env_gating(self) -> None:
        from hek_core.engine import events as events_mod

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "agent-reply-mcp")
            args = {"path": str(root), "text": "Final answer from MCP"}
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HEK_DESKTOP_SESSION_ID", None)
                os.environ.pop("HEK_DESKTOP_SESSION_TOKEN", None)
                blocked = call_tool("hek_agent_reply", args)
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["error_code"], "desktop.channel-unavailable")

            session = dr.create_desktop_session(root, kind="requirement")
            env = {
                "HEK_DESKTOP_SESSION_ID": session["session_id"],
                "HEK_DESKTOP_SESSION_TOKEN": session["token"],
            }
            with patch.dict(os.environ, env, clear=False):
                empty = call_tool("hek_agent_reply", {"path": str(root), "text": "  "})
                self.assertEqual(empty["status"], "blocked")
                self.assertEqual(empty["error_code"], "request.params-invalid")
                published = call_tool("hek_agent_reply", args)
                self.assertEqual(published["status"], "ok", published.get("errors"))
                record = published["data"]
                self.assertEqual(record["session_id"], session["session_id"])
                self.assertTrue(str(record["reply_id"]).startswith("reply-"))
                self.assertIn("next", record)
                # The default path resolves from the current working directory.
                with patch("os.getcwd", return_value=str(root)):
                    cwd_published = call_tool("hek_agent_reply", {"text": "cwd answer"})
                self.assertEqual(cwd_published["status"], "ok", cwd_published.get("errors"))

            items, _offset, exists = events_mod.read_events(root)
            self.assertTrue(exists)
            replies = [item for item in items if item.get("type") == "agent.reply"]
            self.assertEqual(len(replies), 2)
            self.assertEqual(replies[0]["data"]["session_id"], session["session_id"])
            self.assertEqual(replies[0]["data"]["text"], "Final answer from MCP")
            self.assertEqual(replies[1]["data"]["text"], "cwd answer")

    def test_ask_user_mcp_tool_env_gating(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "request-mcp-prompt")
            args = {
                "path": str(root),
                "kind": "single",
                "title": "Choose environment",
                "message": "Pick one target",
                "options": [
                    {"id": "dev", "label": "Development"},
                    {"id": "prod", "label": "Production"},
                ],
            }
            with patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HEK_DESKTOP_SESSION_ID", None)
                os.environ.pop("HEK_DESKTOP_SESSION_TOKEN", None)
                blocked = call_tool("hek_ask_user", args)
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["error_code"], "desktop.channel-unavailable")

            session = dr.create_desktop_session(root)
            env = {
                "HEK_DESKTOP_SESSION_ID": session["session_id"],
                "HEK_DESKTOP_SESSION_TOKEN": session["token"],
            }
            with patch.dict(os.environ, env, clear=False):
                created = call_tool("hek_ask_user", args)
                self.assertEqual(created["status"], "ok", created.get("errors"))
                record = created["data"]
                self.assertEqual(record["operation"], "user.prompt")
                self.assertEqual(record["params"]["kind"], "single")
                self.assertIn("hek_desktop_request_status", record["next"])
                status = call_tool(
                    "hek_desktop_request_status",
                    {"path": str(root), "request_id": record["request_id"]},
                )
                self.assertEqual(status["data"]["status"], "pending")
                answered = dr.decide_request(
                    root,
                    record["request_id"],
                    "answered",
                    result={"kind": "single", "selected": ["dev"]},
                )
                self.assertEqual(answered["status"], "answered")
                status = call_tool(
                    "hek_desktop_request_status",
                    {"path": str(root), "request_id": record["request_id"]},
                )
                self.assertEqual(status["data"]["result"]["selected"], ["dev"])
                cancelled = call_tool(
                    "hek_desktop_request_cancel",
                    {"path": str(root), "request_id": "req-does-not-exist"},
                )
                self.assertEqual(cancelled["status"], "blocked")


if __name__ == "__main__":
    unittest.main()
