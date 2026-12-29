from __future__ import annotations

import asyncio
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

from tests.support import git_repo, isolated_env

from hek_core.engine import desktop_requests as dr
from hek_core.engine import agent_runtime as rt


class _FakeTextBlock:
    def __init__(self, text: str) -> None:
        self.text = text


# Rename to match SDK block class names inspected by the driver by type name.
_FakeTextBlock.__name__ = "TextBlock"


class _FakeToolUseBlock:
    def __init__(self, name: str, tool_input: dict) -> None:
        self.name = name
        self.input = tool_input


_FakeToolUseBlock.__name__ = "ToolUseBlock"


class _FakeAssistantMessage:
    def __init__(self, content: list, session_id: str = "claude-session") -> None:
        self.content = content
        self.session_id = session_id


_FakeAssistantMessage.__name__ = "AssistantMessage"


class _FakeResultMessage:
    def __init__(
        self,
        result: str = "",
        *,
        is_error: bool = False,
        errors: list[str] | None = None,
        session_id: str = "claude-session",
        subtype: str = "success",
    ) -> None:
        self.result = result
        self.is_error = is_error
        self.errors = errors
        self.session_id = session_id
        self.stop_reason = subtype
        self.subtype = subtype


_FakeResultMessage.__name__ = "ResultMessage"


class _FakePermissionResultAllow:
    def __init__(self, behavior: str = "allow", **kwargs: object) -> None:
        self.behavior = behavior
        self.kwargs = kwargs


class _FakePermissionResultDeny:
    def __init__(self, behavior: str = "deny", message: str = "", **kwargs: object) -> None:
        self.behavior = behavior
        self.message = message
        self.kwargs = kwargs


class _FakeClaudeOptions:
    def __init__(self, **kwargs: object) -> None:
        self.kwargs = dict(kwargs)


def _fake_claude_sdk(*, deny: bool = False, error: bool = False):
    captured: dict[str, object] = {}

    async def query(*, prompt: str, options: object):
        captured["prompt"] = prompt
        captured["options"] = options
        decision = await options.kwargs["can_use_tool"](
            "Bash",
            {"command": "rm -rf /tmp/x"},
            SimpleNamespace(title="Run shell command", description="dangerous"),
        )
        captured["decision"] = decision
        yield _FakeAssistantMessage(
            [_FakeTextBlock("Checking repository"), _FakeToolUseBlock("Bash", {"command": "ls"})]
        )
        if error:
            yield _FakeResultMessage(
                "", is_error=True, errors=["boom"], subtype="error_during_execution"
            )
        else:
            yield _FakeResultMessage(
                "Final answer" if not deny else "Denied answer",
                subtype="completed",
            )

    sdk = SimpleNamespace(
        query=query,
        ClaudeAgentOptions=_FakeClaudeOptions,
        PermissionResultAllow=_FakePermissionResultAllow,
        PermissionResultDeny=_FakePermissionResultDeny,
    )
    return sdk, captured


class AgentRuntimeDriverTests(unittest.TestCase):
    def test_registry_exposes_structured_runtime_info(self) -> None:
        claude = rt.driver_info("claude")
        self.assertEqual(claude["driver"], "claude-sdk")
        self.assertTrue(claude["available"])
        codex = rt.driver_info("codex")
        self.assertEqual(codex["driver"], "unsupported")
        self.assertFalse(codex["available"])
        opencode = rt.driver_info("opencode")
        self.assertEqual(opencode["driver"], "acp")
        self.assertEqual(opencode["argv"], ["opencode", "acp"])
        gemini = rt.driver_info("gemini")
        self.assertEqual(gemini["driver"], "acp")
        self.assertEqual(gemini["argv"], ["gemini", "--experimental-acp"])
        unknown = rt.driver_info("does-not-exist")
        self.assertEqual(unknown["driver"], "unsupported")
        self.assertFalse(unknown["available"])

    def test_claude_driver_maps_events_permissions_and_result(self) -> None:
        sdk, captured = _fake_claude_sdk()
        driver = rt.ClaudeSdkDriver(sdk=sdk)

        async def scenario(decision: rt.PermissionDecision):
            events: list[rt.AgentEvent] = []
            requests: list[rt.PermissionRequest] = []

            async def request_permission(request: rt.PermissionRequest):
                requests.append(request)
                return decision

            result = await driver.run(
                rt.TurnRequest(
                    root=".",
                    agent_id="claude",
                    prompt="hello",
                    session_env={"HEK_DESKTOP_SESSION_ID": "ds-1"},
                ),
                emit=events.append,
                request_permission=request_permission,
            )
            return result, events, requests

        result, events, requests = asyncio.run(
            scenario(rt.PermissionDecision(option_id="allow_once", allowed=True))
        )
        self.assertFalse(result.is_error)
        self.assertEqual(result.text, "Final answer")
        self.assertEqual(result.session_id, "claude-session")
        self.assertEqual(captured["prompt"], "hello")
        options = captured["options"]
        self.assertEqual(options.kwargs["cwd"], ".")
        self.assertEqual(options.kwargs["env"], {"HEK_DESKTOP_SESSION_ID": "ds-1"})
        self.assertEqual(options.kwargs["permission_mode"], "default")
        mcp_servers = options.kwargs["mcp_servers"]
        self.assertIn("hek", mcp_servers)
        self.assertEqual(mcp_servers["hek"]["args"], ["mcp"])
        self.assertEqual(
            mcp_servers["hek"]["env"].get("HEK_DESKTOP_SESSION_ID"), "ds-1"
        )
        self.assertEqual(options.kwargs["setting_sources"], ["user", "project", "local"])
        self.assertIsInstance(captured["decision"], _FakePermissionResultAllow)
        self.assertEqual([event.type for event in events], ["message", "tool"])
        self.assertEqual(events[0].text, "Checking repository")
        self.assertEqual(requests[0].tool_name, "Bash")
        self.assertEqual(requests[0].title, "Run shell command")
        self.assertEqual(requests[0].input, {"command": "rm -rf /tmp/x"})
        self.assertEqual(requests[0].options[0].id, "allow_once")

        denied_sdk, denied_captured = _fake_claude_sdk(deny=True)
        denied_driver = rt.ClaudeSdkDriver(sdk=denied_sdk)

        async def denied_scenario():
            events: list[rt.AgentEvent] = []

            async def request_permission(request: rt.PermissionRequest):
                return rt.PermissionDecision(
                    option_id="deny", allowed=False, message="no"
                )

            return await denied_driver.run(
                rt.TurnRequest(root=".", agent_id="claude", prompt="hello"),
                emit=events.append,
                request_permission=request_permission,
            )

        denied = asyncio.run(denied_scenario())
        self.assertFalse(denied.is_error)
        self.assertEqual(denied.text, "Denied answer")
        self.assertIsInstance(denied_captured["decision"], _FakePermissionResultDeny)
        self.assertEqual(denied_captured["decision"].message, "no")

        error_sdk, _ = _fake_claude_sdk(error=True)
        error_driver = rt.ClaudeSdkDriver(sdk=error_sdk)

        async def error_scenario():
            async def request_permission(request: rt.PermissionRequest):
                return rt.PermissionDecision(option_id="allow_once", allowed=True)

            return await error_driver.run(
                rt.TurnRequest(root=".", agent_id="claude", prompt="hello"),
                emit=lambda event: None,
                request_permission=request_permission,
            )

        failed = asyncio.run(error_scenario())
        self.assertTrue(failed.is_error)
        self.assertIn("boom", failed.error)

    def test_acp_client_maps_updates_and_permission_request(self) -> None:
        import acp.schema as schema

        from hek_core.engine.agent_runtime.acp_driver import _AcpClient

        emitted: list[rt.AgentEvent] = []
        requests: list[rt.PermissionRequest] = []

        async def request_permission(request: rt.PermissionRequest):
            requests.append(request)
            return rt.PermissionDecision(option_id="allow_once", allowed=True)

        client = _AcpClient(
            agent_id="gemini",
            emit=emitted.append,
            request_permission=request_permission,
        )

        async def scenario():
            await client.session_update(
                "sess-1",
                schema.AgentMessageChunk(
                    content=schema.TextContentBlock(text="Hello from ACP")
                ),
            )
            await client.session_update(
                "sess-1",
                schema.ToolCallStart(
                    tool_call_id="call-1",
                    title="Read file",
                    name="Read",
                    kind="read",
                    status="in_progress",
                ),
            )
            tool_call = schema.ToolCallUpdate(
                tool_call_id="call-1",
                title="Run command",
                name="Bash",
                kind="execute",
                raw_input={"command": "ls"},
            )
            options = [
                schema.PermissionOption(
                    option_id="allow_once", name="Allow", kind="allow_once"
                ),
                schema.PermissionOption(
                    option_id="reject_once", name="Deny", kind="reject_once"
                ),
            ]
            response = await client.request_permission(
                "sess-1", tool_call, options
            )
            return response

        response = asyncio.run(scenario())
        self.assertEqual(client.message_text, "Hello from ACP")
        self.assertEqual(
            [event.type for event in emitted], ["message", "tool"]
        )
        self.assertEqual(emitted[0].text, "Hello from ACP")
        self.assertEqual(requests[0].tool_name, "Bash")
        self.assertEqual(requests[0].title, "Run command")
        self.assertEqual([item.id for item in requests[0].options], ["allow_once", "reject_once"])
        self.assertEqual(response.outcome.option_id, "allow_once")

        async def deny_scenario():
            deny_client = _AcpClient(
                agent_id="gemini",
                emit=lambda event: None,
                request_permission=lambda request: _async_value(
                    rt.PermissionDecision(option_id="reject_once", allowed=False)
                ),
            )
            return await deny_client.request_permission(
                "sess-1",
                schema.ToolCallUpdate(
                    tool_call_id="call-2", title="Delete", name="Bash", kind="execute"
                ),
                [
                    schema.PermissionOption(
                        option_id="allow_once", name="Allow", kind="allow_once"
                    ),
                    schema.PermissionOption(
                        option_id="reject_once", name="Deny", kind="reject_once"
                    ),
                ],
            )

        denied_response = asyncio.run(deny_scenario())
        self.assertEqual(denied_response.outcome.option_id, "reject_once")

    def test_acp_driver_unavailable_without_command(self) -> None:
        driver = rt.AcpDriver(agent_id="gemini", argv=["definitely-missing-agent-xyz", "acp"])
        self.assertFalse(driver.available())
        self.assertEqual(
            driver.info()["driver"],
            "acp",
        )
        self.assertFalse(driver.info()["available"])


async def _async_value(value):
    return value


class AgentPermissionQueueTests(unittest.TestCase):
    def test_agent_permission_request_validation_and_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "permission-queue")
            session = dr.create_desktop_session(root, kind="workspace")
            sid = session["session_id"]
            token = session["token"]
            params = {
                "title": "Allow Bash?",
                "message": "Run ls",
                "tool_name": "Bash",
                "tool_input": {"command": "ls"},
                "options": [
                    {"id": "allow_once", "label": "Allow", "kind": "allow_once"},
                    {"id": "deny", "label": "Deny", "kind": "reject_once"},
                ],
            }
            record = dr.create_request(
                root,
                "agent.permission",
                params,
                session_id=sid,
                session_token=token,
            )
            self.assertEqual(record["status"], "pending")
            self.assertEqual(record["session_id"], sid)
            self.assertTrue(record["expires_at"])
            pending = dr.list_requests(root, status="pending", session_id=sid)
            self.assertEqual([item["request_id"] for item in pending], [record["request_id"]])
            with self.assertRaises(dr.RequestError) as busy_ctx:
                dr.create_request(
                    root,
                    "agent.permission",
                    params,
                    session_id=sid,
                    session_token=token,
                )
            self.assertEqual(busy_ctx.exception.code, "desktop.permission-busy")
            with self.assertRaises(dr.RequestError) as bad_result:
                dr.decide_request(
                    root,
                    record["request_id"],
                    "answered",
                    result={"kind": "permission", "selected": ["unknown"]},
                )
            self.assertEqual(bad_result.exception.code, "request.result-invalid")
            answered = dr.decide_request(
                root,
                record["request_id"],
                "answered",
                result={"kind": "permission", "selected": ["allow_once"]},
            )
            self.assertEqual(answered["status"], "answered")
            self.assertEqual(answered["result"]["selected"], ["allow_once"])

            invalid_cases = [
                {"title": "x", "options": []},
                {"title": "x", "options": [{"id": "bad id", "label": "x"}]},
                {"title": "x", "options": [{"id": "a", "label": "x", "kind": "bogus"}]},
                {"title": "x", "options": [{"id": "a", "label": "x"}], "tool_input": "no"},
                {"title": "x", "options": [{"id": "a", "label": "x"}], "extra": 1},
                {"options": [{"id": "a", "label": "x"}]},
            ]
            for bad in invalid_cases:
                with self.subTest(params=bad):
                    with self.assertRaises(dr.RequestError) as ctx:
                        dr.create_request(
                            root,
                            "agent.permission",
                            bad,
                            session_id=sid,
                            session_token=token,
                        )
                    self.assertEqual(ctx.exception.code, "request.params-invalid")

            # Manual CLI without a valid Desktop session fails closed.
            with self.assertRaises(dr.RequestError) as ctx:
                dr.create_request(root, "agent.permission", params)
            self.assertEqual(ctx.exception.code, "desktop.channel-unavailable")

    def test_end_session_cancels_pending_permission(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "permission-session-end")
            session = dr.create_desktop_session(root, kind="workspace")
            record = dr.create_request(
                root,
                "agent.permission",
                {
                    "title": "Allow?",
                    "options": [
                        {"id": "allow_once", "label": "Allow", "kind": "allow_once"}
                    ],
                },
                session_id=session["session_id"],
                session_token=session["token"],
            )
            self.assertTrue(dr.end_desktop_session(session["session_id"]))
            updated = dr.get_request(root, record["request_id"])
            self.assertEqual(updated["status"], "cancelled")


class PermissionBrokerTests(unittest.TestCase):
    def _broker_for(self, root: Path) -> tuple[rt.DesktopPermissionBroker, dict]:
        session = dr.create_desktop_session(root, kind="workspace")
        broker = rt.DesktopPermissionBroker(
            root,
            session_id=session["session_id"],
            session_token=session["token"],
            timeout_seconds=10,
            poll_interval=0.02,
        )
        return broker, session

    def _request(self) -> rt.PermissionRequest:
        return rt.PermissionRequest(
            title="Allow Bash?",
            tool_name="Bash",
            input={"command": "ls"},
            options=rt.default_permission_options(),
            agent="claude",
        )

    def _answer_when_pending(
        self, root: Path, session_id: str, selected: str
    ) -> threading.Thread:
        def worker() -> None:
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                pending = dr.list_requests(
                    root,
                    status="pending",
                    session_id=session_id,
                    operation="agent.permission",
                )
                if pending:
                    request_id = pending[0]["request_id"]
                    dr.decide_request(
                        root,
                        request_id,
                        "answered",
                        result={"kind": "permission", "selected": [selected]},
                    )
                    return
                time.sleep(0.01)

        thread = threading.Thread(target=worker, daemon=True)
        thread.start()
        return thread

    def test_broker_allows_and_denies_via_desktop_queue(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "permission-broker")
            broker, session = self._broker_for(root)
            sid = session["session_id"]
            thread = self._answer_when_pending(root, sid, "allow_once")
            allow = broker(self._request())
            thread.join(timeout=5)
            self.assertTrue(allow.allowed)
            self.assertEqual(allow.option_id, "allow_once")
            self.assertEqual(dr.list_requests(root, status="pending"), [])

            thread = self._answer_when_pending(root, sid, "deny")
            deny = broker(self._request())
            thread.join(timeout=5)
            self.assertFalse(deny.allowed)
            self.assertEqual(deny.option_id, "deny")

    def test_broker_cancels_on_session_end_and_stop_event(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "permission-broker-cancel")
            broker, session = self._broker_for(root)
            stop = threading.Event()

            def end_session_later() -> None:
                deadline = time.monotonic() + 5.0
                while time.monotonic() < deadline:
                    pending = dr.list_requests(
                        root,
                        status="pending",
                        session_id=session["session_id"],
                        operation="agent.permission",
                    )
                    if pending:
                        dr.end_desktop_session(session["session_id"])
                        return
                    time.sleep(0.01)

            thread = threading.Thread(target=end_session_later, daemon=True)
            thread.start()
            denied = broker(self._request())
            thread.join(timeout=5)
            self.assertFalse(denied.allowed)
            self.assertTrue(denied.message)

            session2 = dr.create_desktop_session(root, kind="workspace")
            broker2 = rt.DesktopPermissionBroker(
                root,
                session_id=session2["session_id"],
                session_token=session2["token"],
                timeout_seconds=10,
                poll_interval=0.02,
                stop_event=stop,
            )
            threading.Timer(0.1, stop.set).start()
            stopped = broker2(self._request())
            self.assertFalse(stopped.allowed)
            self.assertEqual(stopped.message, "cancelled")


class AgentTurnRunnerTests(unittest.TestCase):
    def test_runner_streams_events_permissions_and_result(self) -> None:
        class Driver(rt.AgentDriver):
            id = "fake"

            async def run(self, request, *, emit, request_permission):
                emit(rt.AgentEvent(type="message", text="hello"))
                decision = await request_permission(
                    rt.PermissionRequest(
                        title="Allow?",
                        tool_name="Write",
                        options=rt.default_permission_options(),
                    )
                )
                return rt.TurnResult(
                    text=f"allowed={decision.allowed}", session_id="s-1"
                )

        events: list[rt.AgentEvent] = []
        done: list[rt.TurnResult] = []
        runner = rt.AgentTurnRunner(
            Driver(),
            rt.TurnRequest(root=".", agent_id="fake", prompt="hi"),
            permission_handler=lambda request: rt.PermissionDecision(
                option_id="allow_once", allowed=True
            ),
            on_event=events.append,
            on_done=done.append,
        )
        runner.start()
        self.assertTrue(runner.wait(5))
        self.assertEqual([event.text for event in events], ["hello"])
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0].text, "allowed=True")
        self.assertEqual(done[0].session_id, "s-1")
        self.assertTrue(runner.done)

    def test_runner_cancel_returns_cancelled_result(self) -> None:
        started = threading.Event()

        class SlowDriver(rt.AgentDriver):
            id = "slow"

            async def run(self, request, *, emit, request_permission):
                started.set()
                await asyncio.sleep(30)
                return rt.TurnResult(text="never")

        done: list[rt.TurnResult] = []
        runner = rt.AgentTurnRunner(
            SlowDriver(),
            rt.TurnRequest(root=".", agent_id="slow", prompt="hi"),
            permission_handler=lambda request: rt.PermissionDecision(allowed=False),
            on_done=done.append,
        )
        runner.start()
        self.assertTrue(started.wait(5))
        runner.cancel()
        self.assertTrue(runner.wait(5))
        self.assertEqual(len(done), 1)
        self.assertEqual(done[0].stop_reason, "cancelled")


if __name__ == "__main__":
    unittest.main()
