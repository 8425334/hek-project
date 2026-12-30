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


class _FakeToolResultBlock:
    def __init__(self, tool_use_id: str, *, is_error: bool = False) -> None:
        self.tool_use_id = tool_use_id
        self.is_error = is_error


_FakeToolResultBlock.__name__ = "ToolResultBlock"


class _FakeUserMessage:
    def __init__(self, content: list, session_id: str = "claude-session") -> None:
        self.content = content
        self.session_id = session_id


_FakeUserMessage.__name__ = "UserMessage"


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


def _fake_claude_sdk(*, deny: bool = False, error: bool = False, command: str = "rm -rf /tmp/x"):
    captured: dict[str, object] = {}

    async def query(*, prompt: str, options: object):
        captured["prompt"] = prompt
        captured["options"] = options
        decision = await options.kwargs["can_use_tool"](
            "Bash",
            {"command": command},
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
                    permission_mode="approve-reads",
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
                rt.TurnRequest(
                    root=".",
                    agent_id="claude",
                    prompt="hello",
                    permission_mode="approve-reads",
                ),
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
                rt.TurnRequest(
                    root=".",
                    agent_id="claude",
                    prompt="hello",
                    permission_mode="approve-reads",
                ),
                emit=lambda event: None,
                request_permission=request_permission,
            )

        failed = asyncio.run(error_scenario())
        self.assertTrue(failed.is_error)
        self.assertIn("boom", failed.error)

    def test_claude_driver_does_not_emit_tool_results_as_tool_calls(self) -> None:
        async def query(*, prompt: str, options: object):
            del prompt, options
            yield _FakeAssistantMessage(
                [_FakeToolUseBlock("Read", {"file_path": "README.md"})]
            )
            yield _FakeUserMessage(
                [_FakeToolResultBlock("call_00e8814f000a4bafaf134478ad5d3bb6")]
            )
            yield _FakeResultMessage("done", subtype="completed")

        sdk = SimpleNamespace(
            query=query,
            ClaudeAgentOptions=_FakeClaudeOptions,
            PermissionResultAllow=_FakePermissionResultAllow,
            PermissionResultDeny=_FakePermissionResultDeny,
        )
        driver = rt.ClaudeSdkDriver(sdk=sdk)

        async def scenario():
            events: list[rt.AgentEvent] = []

            async def request_permission(request: rt.PermissionRequest):
                return rt.PermissionDecision(option_id="allow_once", allowed=True)

            result = await driver.run(
                rt.TurnRequest(root=".", agent_id="claude", prompt="hello"),
                emit=events.append,
                request_permission=request_permission,
            )
            return result, events

        result, events = asyncio.run(scenario())
        self.assertFalse(result.is_error)
        self.assertEqual([event.type for event in events], ["tool"])
        self.assertEqual(events[0].name, "Read")

    def test_claude_driver_handles_builtin_ask_user_question(self) -> None:
        captured: dict[str, object] = {}

        async def query(*, prompt: str, options: object):
            del prompt
            captured["options"] = options
            decision = await options.kwargs["can_use_tool"](
                "AskUserQuestion",
                {
                    "questions": [
                        {
                            "question": "Which environment?",
                            "header": "Environment",
                            "options": [
                                {"label": "Staging", "description": "Pre-prod"},
                                {"label": "Production", "description": "Live"},
                            ],
                            "multiSelect": False,
                        }
                    ]
                },
                SimpleNamespace(),
            )
            captured["decision"] = decision
            yield _FakeResultMessage("done", subtype="completed")

        sdk = SimpleNamespace(
            query=query,
            ClaudeAgentOptions=_FakeClaudeOptions,
            PermissionResultAllow=_FakePermissionResultAllow,
            PermissionResultDeny=_FakePermissionResultDeny,
        )
        driver = rt.ClaudeSdkDriver(sdk=sdk)

        async def request_permission(request: rt.PermissionRequest):
            return rt.PermissionDecision(option_id="allow_once", allowed=True)

        async def request_user_prompt(request: rt.UserPromptRequest):
            captured["prompt_request"] = request
            return rt.UserPromptDecision(
                status="answered",
                result={"kind": "single", "selected": ["option_2"]},
            )

        result = asyncio.run(
            driver.run(
                rt.TurnRequest(root=".", agent_id="claude", prompt="hello"),
                emit=lambda event: None,
                request_permission=request_permission,
                request_user_prompt=request_user_prompt,
            )
        )
        self.assertFalse(result.is_error)
        prompt_request = captured["prompt_request"]
        self.assertEqual(prompt_request.kind, "single")
        self.assertEqual([option.label for option in prompt_request.options], ["Staging", "Production"])
        decision = captured["decision"]
        self.assertIsInstance(decision, _FakePermissionResultAllow)
        self.assertEqual(decision.kwargs["updated_input"]["answers"], {"Which environment?": "Production"})

    def test_permission_mode_normalization_and_claude_modes(self) -> None:
        self.assertEqual(rt.normalize_permission_mode("--approve-all"), "approve-all")
        self.assertEqual(rt.normalize_permission_mode("approve_reads"), "approve-reads")
        self.assertEqual(rt.normalize_permission_mode("deny-all"), "deny-all")
        self.assertEqual(rt.normalize_permission_mode("unknown"), "approve-all")
        self.assertEqual(rt.TurnRequest(root=".", agent_id="claude", prompt="hi").permission_mode, "approve-all")

        async def scenario(mode: str):
            decisions: list[tuple[str, object]] = []

            async def query(*, prompt: str, options: object):
                del prompt
                for tool_name, tool_input in (
                    ("Read", {"file_path": "README.md"}),
                    ("Bash", {"command": "ls"}),
                ):
                    decision = await options.kwargs["can_use_tool"](
                        tool_name, tool_input, SimpleNamespace()
                    )
                    decisions.append((tool_name, decision))
                yield _FakeResultMessage("done", subtype="completed")

            sdk = SimpleNamespace(
                query=query,
                ClaudeAgentOptions=_FakeClaudeOptions,
                PermissionResultAllow=_FakePermissionResultAllow,
                PermissionResultDeny=_FakePermissionResultDeny,
            )
            driver = rt.ClaudeSdkDriver(sdk=sdk)
            permission_calls: list[rt.PermissionRequest] = []

            async def request_permission(request: rt.PermissionRequest):
                permission_calls.append(request)
                return rt.PermissionDecision(option_id="allow_once", allowed=True)

            result = await driver.run(
                rt.TurnRequest(
                    root=".",
                    agent_id="claude",
                    prompt="hello",
                    permission_mode=mode,
                ),
                emit=lambda event: None,
                request_permission=request_permission,
            )
            return result, decisions, permission_calls

        reads_result, reads_decisions, reads_calls = asyncio.run(scenario("approve-reads"))
        self.assertFalse(reads_result.is_error)
        self.assertEqual([request.tool_name for request in reads_calls], ["Bash"])
        self.assertIsInstance(reads_decisions[0][1], _FakePermissionResultAllow)
        self.assertIsInstance(reads_decisions[1][1], _FakePermissionResultAllow)

        all_result, all_decisions, all_calls = asyncio.run(scenario("approve-all"))
        self.assertFalse(all_result.is_error)
        self.assertEqual(all_calls, [])
        self.assertTrue(
            all(isinstance(decision, _FakePermissionResultAllow) for _name, decision in all_decisions)
        )

        deny_result, deny_decisions, deny_calls = asyncio.run(scenario("deny-all"))
        self.assertFalse(deny_result.is_error)
        self.assertEqual(deny_calls, [])
        self.assertTrue(
            all(isinstance(decision, _FakePermissionResultDeny) for _name, decision in deny_decisions)
        )

    def test_acp_event_and_permission_translation(self) -> None:
        from hek_core.engine.agent_runtime import acp_driver

        thought = acp_driver._agent_event_from_acpx(
            {
                "type": "text_delta",
                "text": "thinking",
                "stream": "thought",
                "tag": "agent_thought_chunk",
            },
            "gemini",
        )
        self.assertIsNotNone(thought)
        assert thought is not None
        self.assertEqual(thought.type, "status")
        self.assertEqual(thought.text, "thinking")

        message = acp_driver._agent_event_from_acpx(
            {
                "type": "text_delta",
                "text": "Hello from ACP",
                "stream": "output",
                "tag": "agent_message_chunk",
            },
            "gemini",
        )
        self.assertIsNotNone(message)
        assert message is not None
        self.assertEqual(message.type, "message")
        self.assertEqual(message.text, "Hello from ACP")

        tool = acp_driver._agent_event_from_acpx(
            {
                "type": "tool_call",
                "title": "Run command",
                "text": "Run command (in_progress)",
                "kind": "execute",
                "status": "in_progress",
                "toolCallId": "call-1",
                "rawInput": {"command": "ls"},
            },
            "gemini",
        )
        self.assertIsNotNone(tool)
        assert tool is not None
        self.assertEqual(tool.type, "tool")
        self.assertEqual(tool.name, "Run command")
        self.assertEqual(tool.data["tool_call_id"], "call-1")
        self.assertEqual(tool.data["input"], {"command": "ls"})

        status = acp_driver._agent_event_from_acpx(
            {
                "type": "status",
                "text": "available commands updated (2)",
                "tag": "available_commands_update",
                "availableCommands": [{"name": "help"}],
            },
            "gemini",
        )
        self.assertIsNotNone(status)
        assert status is not None
        self.assertEqual(status.type, "status")
        self.assertEqual(status.data["tag"], "available_commands_update")

        request, options = acp_driver._permission_request_from_acp(
            {
                "toolCall": {
                    "toolCallId": "call-2",
                    "title": "Run command",
                    "name": "Bash",
                    "kind": "execute",
                    "rawInput": {"command": "ls"},
                },
                "options": [
                    {"optionId": "allow_once", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "reject_once", "name": "Deny", "kind": "reject_once"},
                ],
            },
            "gemini",
        )
        self.assertEqual(request.tool_name, "Bash")
        self.assertEqual(request.title, "Run command")
        self.assertEqual(request.input, {"command": "ls"})
        self.assertEqual(
            [item.id for item in options], ["allow_once", "reject_once"]
        )
        self.assertEqual(
            acp_driver._acpx_permission_decision(
                rt.PermissionDecision(option_id="allow_once", allowed=True),
                options,
            ),
            {"outcome": "selected", "optionId": "allow_once"},
        )
        self.assertEqual(
            acp_driver._acpx_permission_decision(
                rt.PermissionDecision(option_id="reject_once", allowed=False),
                options,
            ),
            {"outcome": "selected", "optionId": "reject_once"},
        )

    def test_acp_driver_unavailable_without_command(self) -> None:
        driver = rt.AcpDriver(agent_id="gemini", argv=["definitely-missing-agent-xyz", "acp"])
        self.assertFalse(driver.available())
        self.assertEqual(
            driver.info()["driver"],
            "acp",
        )
        self.assertFalse(driver.info()["available"])

    def test_runner_updates_permission_mode_for_active_turn(self) -> None:
        request = rt.TurnRequest(root=".", agent_id="claude", prompt="hi")

        class Driver(rt.AgentDriver):
            async def run(
                self,
                request,
                *,
                emit,
                request_permission,
                request_user_prompt=None,
            ):
                del emit, request_permission, request_user_prompt
                return rt.TurnResult(text=request.permission_mode)

        runner = rt.AgentTurnRunner(
            Driver(),
            request,
            permission_handler=lambda req: rt.PermissionDecision(
                option_id="deny", allowed=False
            ),
        )
        self.assertEqual(runner.set_permission_mode("--deny-all"), "deny-all")
        self.assertEqual(request.permission_mode, "deny-all")
        self.assertEqual(runner.set_permission_mode("approve_all"), "approve-all")
        self.assertEqual(request.permission_mode, "approve-all")

    def test_claude_driver_reads_live_permission_mode_between_tool_calls(self) -> None:
        request = rt.TurnRequest(
            root=".", agent_id="claude", prompt="hello", permission_mode="approve-reads"
        )
        decisions: list[object] = []

        async def query(*, prompt: str, options: object):
            del prompt
            can_use = options.kwargs["can_use_tool"]
            decisions.append(
                await can_use("Bash", {"command": "ls"}, SimpleNamespace())
            )
            request.permission_mode = "deny-all"
            decisions.append(
                await can_use("Bash", {"command": "ls"}, SimpleNamespace())
            )
            request.permission_mode = "approve-all"
            decisions.append(
                await can_use("Bash", {"command": "ls"}, SimpleNamespace())
            )
            yield _FakeResultMessage("done", subtype="completed")

        sdk = SimpleNamespace(
            query=query,
            ClaudeAgentOptions=_FakeClaudeOptions,
            PermissionResultAllow=_FakePermissionResultAllow,
            PermissionResultDeny=_FakePermissionResultDeny,
        )
        driver = rt.ClaudeSdkDriver(sdk=sdk)

        async def request_permission(permission):
            return rt.PermissionDecision(option_id="allow_once", allowed=True)

        result = asyncio.run(
            driver.run(
                request,
                emit=lambda event: None,
                request_permission=request_permission,
            )
        )
        self.assertFalse(result.is_error)
        self.assertIsInstance(decisions[0], _FakePermissionResultAllow)
        self.assertIsInstance(decisions[1], _FakePermissionResultDeny)
        self.assertIsInstance(decisions[2], _FakePermissionResultAllow)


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


class ClaudePolicyEnforcementTests(unittest.TestCase):
    def _enable_policy(self) -> None:
        from hek_core.engine import operation_policy

        path = operation_policy.policy_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(
            "schema_version: 1\nenabled: true\nrules:\n"
            "  read: allow\n  test: allow\n  local_write: allow\n"
            "  commit: ask\n  merge: ask\n  deploy: deny\n",
            encoding="utf-8",
        )

    def _run(self, *, command: str, decision: rt.PermissionDecision) -> tuple[rt.TurnResult, list[rt.PermissionRequest], dict]:
        sdk, captured = _fake_claude_sdk(command=command)
        driver = rt.ClaudeSdkDriver(sdk=sdk)
        requests: list[rt.PermissionRequest] = []

        async def scenario() -> rt.TurnResult:
            async def request_permission(request: rt.PermissionRequest) -> rt.PermissionDecision:
                requests.append(request)
                return decision

            return await driver.run(
                rt.TurnRequest(
                    root=".",
                    agent_id="claude",
                    prompt="hello",
                    permission_mode="approve-all",
                ),
                emit=lambda _event: None,
                request_permission=request_permission,
            )

        return asyncio.run(scenario()), requests, captured

    def test_policy_denies_deploy_even_in_approve_all(self) -> None:
        with isolated_env():
            self._enable_policy()
            _result, requests, captured = self._run(
                command="git push origin main",
                decision=rt.PermissionDecision(option_id="allow_once", allowed=True),
            )
            decision = captured["decision"]
            self.assertEqual(getattr(decision, "behavior", ""), "deny")
            self.assertIn("operation policy", getattr(decision, "message", ""))
            self.assertEqual(requests, [])

    def test_policy_ask_forces_permission_request_in_approve_all(self) -> None:
        with isolated_env():
            self._enable_policy()
            _result, requests, captured = self._run(
                command="git commit -m change",
                decision=rt.PermissionDecision(option_id="allow_once", allowed=True),
            )
            self.assertEqual(len(requests), 1)
            self.assertEqual(requests[0].tool_name, "Bash")
            self.assertEqual(getattr(captured["decision"], "behavior", ""), "allow")


class AcpHarnessHardeningTests(unittest.TestCase):
    def test_acp_driver_reports_actionable_unavailable_reason(self) -> None:
        from unittest import mock

        from hek_core.engine.agent_runtime import acp_driver

        with mock.patch.object(acp_driver, "_acpx_runtime_path", return_value=None):
            info = acp_driver.AcpDriver(agent_id="opencode", argv=["opencode", "acp"]).info()
        self.assertFalse(info["available"])
        self.assertIn("acpx", info["reason"])
        self.assertIn("npm install -g acpx", info["remedy"])

    def test_terminate_process_tree_kills_process(self) -> None:
        import os
        import subprocess
        import sys

        from hek_core.engine.agent_runtime import acp_driver

        async def scenario() -> None:
            kwargs: dict = {}
            if os.name == "nt":
                kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            else:
                kwargs["start_new_session"] = True
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                "import time; time.sleep(30)",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
                **kwargs,
            )
            await asyncio.sleep(0.1)
            self.assertIsNone(proc.returncode)
            await acp_driver._terminate_process_tree(proc)
            self.assertIsNotNone(proc.returncode)

        asyncio.run(scenario())

    def test_bridge_limits_are_bounded(self) -> None:
        from hek_core.engine.agent_runtime import acp_driver

        self.assertGreater(acp_driver.MAX_BRIDGE_LINE_BYTES, 0)
        self.assertLessEqual(acp_driver.MAX_BRIDGE_MESSAGE_CHARS, 2_000_000)
        self.assertLessEqual(acp_driver.MAX_BRIDGE_STDERR_BYTES, 1_000_000)


if __name__ == "__main__":
    unittest.main()
