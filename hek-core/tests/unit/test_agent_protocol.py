from __future__ import annotations

import asyncio
import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.support import git_repo, isolated_env

from hek_core.engine import agent_runtime as rt
from hek_core.engine import desktop_requests as dr
from hek_core.engine.agent_runtime import acp_driver


class _FakeBridgeProcess:
    def __init__(self, on_start=None, on_message=None) -> None:
        self.stdin = _FakeStdin(self)
        self.stdout = _FakeStdout()
        self.stderr = _FakeStderr()
        self.returncode: int | None = None
        self.on_start = on_start
        self.on_message = on_message
        self.start_payload: dict | None = None
        self.messages: list[dict] = []

    def feed(self, payload: dict) -> None:
        self.stdout.feed(json.dumps(payload))

    async def wait(self) -> int:
        self.returncode = 0 if self.returncode is None else self.returncode
        return self.returncode

    def kill(self) -> None:
        self.returncode = -9


class _FakeStdin:
    def __init__(self, process: _FakeBridgeProcess) -> None:
        self._process = process
        self.closed = False

    def write(self, data: bytes) -> None:
        for line in data.decode("utf-8").splitlines():
            if not line.strip():
                continue
            message = json.loads(line)
            if message.get("type") == "start":
                self._process.start_payload = message
                if self._process.on_start is not None:
                    self._process.on_start(message)
            else:
                self._process.messages.append(message)
                if self._process.on_message is not None:
                    self._process.on_message(message)

    async def drain(self) -> None:
        return None

    def close(self) -> None:
        self.closed = True


class _FakeStdout:
    def __init__(self) -> None:
        self.queue: asyncio.Queue[bytes] = asyncio.Queue()

    def feed(self, line: str) -> None:
        self.queue.put_nowait((line + "\n").encode("utf-8"))

    async def readline(self) -> bytes:
        return await self.queue.get()


class _FakeStderr:
    async def readline(self) -> bytes:
        return b""


async def _fake_exec_factory(process, captured: dict | None = None):
    async def fake_exec(*args, **kwargs):
        if captured is not None:
            captured["args"] = args
            captured["kwargs"] = kwargs
        return process

    return fake_exec


class AcpProtocolTests(unittest.TestCase):
    def _patch_environment(self):
        return patch.multiple(
            acp_driver,
            _acpx_runtime_path=lambda: Path("C:/acpx/dist/runtime.js"),
            shutil=SimpleNamespace(
                which=lambda name: {
                    "node": "C:/node/node.exe",
                    "hek": "C:/bin/hek.exe",
                }.get(name)
            ),
        )

    def test_acp_driver_drives_acpx_bridge_with_mcp_and_session_env(self) -> None:
        captured: dict[str, object] = {}
        process_holder: dict[str, _FakeBridgeProcess] = {}

        def on_start(payload: dict) -> None:
            process = process_holder["process"]
            process.feed(
                {
                    "type": "event",
                    "event": {
                        "type": "text_delta",
                        "text": "Hello ",
                        "stream": "output",
                    },
                }
            )
            process.feed(
                {
                    "type": "event",
                    "event": {
                        "type": "text_delta",
                        "text": "from acpx",
                        "stream": "output",
                    },
                }
            )
            process.feed(
                {
                    "type": "event",
                    "event": {
                        "type": "tool_call",
                        "title": "Read file",
                        "kind": "read",
                        "status": "completed",
                        "toolCallId": "call-1",
                        "rawInput": {"path": "README.md"},
                    },
                }
            )
            process.feed(
                {
                    "type": "result",
                    "result": {"status": "completed", "stopReason": "end_turn"},
                    "sessionId": "acp-session-1",
                }
            )

        with tempfile.TemporaryDirectory() as directory:
            root = git_repo(Path(directory) / "acp-driver")
            process = _FakeBridgeProcess(on_start=on_start)
            process_holder["process"] = process
            emitted: list[rt.AgentEvent] = []

            async def scenario() -> rt.TurnResult:
                fake_exec = await _fake_exec_factory(process, captured)
                with patch("asyncio.create_subprocess_exec", fake_exec):
                    driver = rt.AcpDriver(
                        agent_id="gemini", argv=["gemini", "--experimental-acp"]
                    )
                    return await driver.run(
                        rt.TurnRequest(
                            root=str(root),
                            agent_id="gemini",
                            prompt="hello",
                            session_id="ds-1",
                            session_env={
                                "HEK_DESKTOP_SESSION_ID": "ds-1",
                                "HEK_DESKTOP_SESSION_TOKEN": "tok-1",
                            },
                            resume_session="old-session",
                            model="gemini-2.5-pro",
                            permission_mode="approve-all",
                        ),
                        emit=emitted.append,
                        request_permission=lambda req: _async_value(
                            rt.PermissionDecision(option_id="deny", allowed=False)
                        ),
                        request_user_prompt=lambda req: _async_value(
                            rt.UserPromptDecision(status="cancelled")
                        ),
                    )

            with self._patch_environment():
                result = asyncio.run(scenario())

        self.assertFalse(result.is_error, result)
        self.assertEqual(result.text, "Hello from acpx")
        self.assertEqual(result.session_id, "acp-session-1")
        self.assertEqual(result.stop_reason, "end_turn")
        self.assertEqual(
            [event.type for event in emitted], ["message", "message", "tool"]
        )
        tool_event = emitted[-1]
        self.assertEqual(tool_event.name, "Read file")
        self.assertEqual(tool_event.data["input"], {"path": "README.md"})
        args = captured["args"]
        self.assertEqual(args[0], "C:/node/node.exe")
        self.assertTrue(str(args[1]).endswith("acpx_bridge.mjs"))
        self.assertEqual(str(args[2]), str(Path("C:/acpx/dist/runtime.js")))
        payload = process.start_payload
        assert payload is not None
        self.assertEqual(payload["agent"], "gemini")
        self.assertEqual(payload["argv"], ["gemini", "--experimental-acp"])
        self.assertEqual(payload["cwd"], str(root))
        self.assertEqual(payload["prompt"], "hello")
        self.assertEqual(payload["resumeSession"], "old-session")
        self.assertEqual(payload["model"], "gemini-2.5-pro")
        self.assertEqual(payload["permissionMode"], "approve-all")
        self.assertEqual(payload["mcpServer"]["name"], "hek")
        self.assertEqual(payload["mcpServer"]["args"], ["mcp"])
        self.assertEqual(payload["sessionEnv"]["HEK_DESKTOP_SESSION_ID"], "ds-1")
        self.assertEqual(payload["sessionEnv"]["HEK_DESKTOP_SESSION_TOKEN"], "tok-1")
        self.assertEqual(payload["mcpServer"]["command"], "C:/bin/hek.exe")
        self.assertEqual(payload["mcpEnv"]["HEK_DESKTOP_SESSION_ID"], "ds-1")

    def test_acp_driver_routes_permission_and_elicitation_round_trip(self) -> None:
        permission_requests: list[rt.PermissionRequest] = []
        prompts: list[rt.UserPromptRequest] = []

        async def scenario() -> rt.TurnResult:
            holder: dict[str, _FakeBridgeProcess] = {}

            def on_start(payload: dict) -> None:
                del payload
                holder["process"].feed(
                    {
                        "type": "permission_request",
                        "id": "req-1",
                        "request": {
                            "toolCall": {
                                "toolCallId": "call-1",
                                "title": "Run command",
                                "name": "Bash",
                                "kind": "execute",
                                "rawInput": {"command": "ls"},
                            },
                            "options": [
                                {
                                    "optionId": "allow_once",
                                    "name": "Allow",
                                    "kind": "allow_once",
                                },
                                {
                                    "optionId": "deny",
                                    "name": "Deny",
                                    "kind": "reject_once",
                                },
                            ],
                        },
                    }
                )

            def on_message(message: dict) -> None:
                process = holder["process"]
                if message["type"] == "permission_response":
                    process.feed(
                        {
                            "type": "elicitation_request",
                            "id": "req-2",
                            "request": {
                                "mode": "form",
                                "message": "Allow action?",
                                "requestedSchema": {
                                    "type": "object",
                                    "title": "Approve?",
                                    "properties": {
                                        "approve": {
                                            "type": "boolean",
                                            "title": "Approve",
                                        }
                                    },
                                    "required": ["approve"],
                                },
                            },
                        }
                    )
                elif message["type"] == "elicitation_response":
                    process.feed(
                        {
                            "type": "event",
                            "event": {
                                "type": "text_delta",
                                "text": "done",
                                "stream": "output",
                            },
                        }
                    )
                    process.feed(
                        {
                            "type": "result",
                            "result": {
                                "status": "completed",
                                "stopReason": "end_turn",
                            },
                            "sessionId": "acp-session-2",
                        }
                    )

            process = _FakeBridgeProcess(on_start=on_start, on_message=on_message)
            holder["process"] = process

            async def request_permission(request: rt.PermissionRequest):
                permission_requests.append(request)
                return rt.PermissionDecision(option_id="allow_once", allowed=True)

            async def request_user_prompt(request: rt.UserPromptRequest):
                prompts.append(request)
                return rt.UserPromptDecision(
                    status="answered",
                    result={"kind": "confirm", "confirmed": True},
                )

            fake_exec = await _fake_exec_factory(process)
            with patch("asyncio.create_subprocess_exec", fake_exec):
                driver = rt.AcpDriver(agent_id="gemini", argv=["gemini"])
                result = await driver.run(
                    rt.TurnRequest(root=".", agent_id="gemini", prompt="hi"),
                    emit=lambda event: None,
                    request_permission=request_permission,
                    request_user_prompt=request_user_prompt,
                )
            self.assertEqual(process.messages[0]["type"], "permission_response")
            self.assertEqual(
                process.messages[0]["decision"],
                {"outcome": "selected", "optionId": "allow_once"},
            )
            self.assertEqual(process.messages[1]["type"], "elicitation_response")
            self.assertEqual(
                process.messages[1]["response"],
                {"action": "accept", "content": {"approve": True}},
            )
            return result

        with self._patch_environment():
            result = asyncio.run(scenario())
        self.assertFalse(result.is_error, result)
        self.assertEqual(result.text, "done")
        self.assertEqual(result.session_id, "acp-session-2")
        self.assertEqual(len(permission_requests), 1)
        request = permission_requests[0]
        self.assertEqual(request.tool_name, "Bash")
        self.assertEqual(request.title, "Run command")
        self.assertEqual(request.input, {"command": "ls"})
        self.assertEqual([item.id for item in request.options], ["allow_once", "deny"])
        self.assertEqual(len(prompts), 1)
        self.assertEqual(prompts[0].kind, "confirm")
        self.assertEqual(prompts[0].title, "Approve")

    def test_acp_driver_forwards_live_permission_mode_changes(self) -> None:
        async def scenario() -> _FakeBridgeProcess:
            started = asyncio.Event()
            holder: dict[str, _FakeBridgeProcess] = {}

            def on_start(payload: dict) -> None:
                del payload
                started.set()

            process = _FakeBridgeProcess(on_start=on_start)
            holder["process"] = process
            request = rt.TurnRequest(
                root=".",
                agent_id="gemini",
                prompt="hi",
                permission_mode="approve-reads",
            )
            fake_exec = await _fake_exec_factory(process)
            with patch("asyncio.create_subprocess_exec", fake_exec):
                driver = rt.AcpDriver(agent_id="gemini", argv=["gemini"])
                task = asyncio.create_task(
                    driver.run(
                        request,
                        emit=lambda event: None,
                        request_permission=lambda req: _async_value(
                            rt.PermissionDecision(option_id="deny")
                        ),
                    )
                )
                await started.wait()
                request.permission_mode = "deny-all"
                for _ in range(40):
                    if any(
                        message.get("type") == "set_permission_mode"
                        for message in process.messages
                    ):
                        break
                    await asyncio.sleep(0.02)
                process.feed(
                    {
                        "type": "result",
                        "result": {"status": "completed", "stopReason": "end_turn"},
                        "sessionId": "acp-session-live",
                    }
                )
                result = await task
                self.assertFalse(result.is_error, result)
            return process

        with self._patch_environment():
            process = asyncio.run(scenario())
        updates = [
            message
            for message in process.messages
            if message.get("type") == "set_permission_mode"
        ]
        self.assertEqual(updates, [{"type": "set_permission_mode", "mode": "deny-all"}])

    def test_acp_driver_cancel_sends_cancel_to_bridge(self) -> None:
        async def scenario() -> _FakeBridgeProcess:
            started = asyncio.Event()
            holder: dict[str, _FakeBridgeProcess] = {}

            def on_start(payload: dict) -> None:
                del payload
                started.set()

            process = _FakeBridgeProcess(on_start=on_start)
            holder["process"] = process
            fake_exec = await _fake_exec_factory(process)
            with patch("asyncio.create_subprocess_exec", fake_exec):
                driver = rt.AcpDriver(agent_id="gemini", argv=["gemini"])
                task = asyncio.create_task(
                    driver.run(
                        rt.TurnRequest(root=".", agent_id="gemini", prompt="hi"),
                        emit=lambda event: None,
                        request_permission=lambda req: _async_value(
                            rt.PermissionDecision(option_id="deny")
                        ),
                    )
                )
                await started.wait()
                task.cancel()
                with self.assertRaises(asyncio.CancelledError):
                    await task
                await asyncio.sleep(0)
            return process

        with self._patch_environment():
            process = asyncio.run(scenario())
        self.assertTrue(
            any(message.get("type") == "cancel" for message in process.messages)
        )

    def test_acp_driver_unavailable_without_acpx_runtime(self) -> None:
        driver = rt.AcpDriver(agent_id="gemini", argv=["gemini"])
        with self._patch_environment():
            with patch("hek_core.engine.agent_runtime.acp_driver._acpx_runtime_path", return_value=None):
                self.assertFalse(driver.available())
                with self.assertRaises(rt.DriverUnavailable):
                    asyncio.run(
                        driver.run(
                            rt.TurnRequest(root=".", agent_id="gemini", prompt="hi"),
                            emit=lambda event: None,
                            request_permission=lambda req: _async_value(
                                rt.PermissionDecision(option_id="deny")
                            ),
                        )
                    )

    def test_acp_driver_maps_failed_result_error(self) -> None:
        async def scenario() -> rt.TurnResult:
            holder: dict[str, _FakeBridgeProcess] = {}

            def on_start(payload: dict) -> None:
                del payload
                holder["process"].feed(
                    {
                        "type": "result",
                        "result": {
                            "status": "failed",
                            "error": {
                                "message": "turn failed",
                                "acp": {
                                    "code": -32603,
                                    "message": "internal",
                                    "data": {"details": "provider quota exceeded"},
                                },
                            },
                        },
                        "sessionId": "acp-session-3",
                    }
                )

            process = _FakeBridgeProcess(on_start=on_start)
            holder["process"] = process
            fake_exec = await _fake_exec_factory(process)
            with patch("asyncio.create_subprocess_exec", fake_exec):
                driver = rt.AcpDriver(agent_id="gemini", argv=["gemini"])
                return await driver.run(
                    rt.TurnRequest(root=".", agent_id="gemini", prompt="hi"),
                    emit=lambda event: None,
                    request_permission=lambda req: _async_value(
                        rt.PermissionDecision(option_id="deny")
                    ),
                )

        with self._patch_environment():
            result = asyncio.run(scenario())
        self.assertTrue(result.is_error)
        self.assertEqual(result.error, "provider quota exceeded")
        self.assertEqual(result.session_id, "acp-session-3")


class AcpElicitationTests(unittest.TestCase):
    def _response(self, request: dict, decisions: list[rt.UserPromptDecision]):
        prompts: list[rt.UserPromptRequest] = []
        queue = list(decisions)

        async def request_user_prompt(request_prompt: rt.UserPromptRequest):
            prompts.append(request_prompt)
            return queue.pop(0) if queue else rt.UserPromptDecision(status="failed")

        response = asyncio.run(
            acp_driver._acp_elicitation_response(
                request,
                agent_id="gemini",
                request_user_prompt=request_user_prompt,
            )
        )
        return response, prompts

    def test_confirm_and_text_and_enum_elicitation_mapping(self) -> None:
        confirm_request = {
            "mode": "form",
            "message": "Allow action?",
            "requestedSchema": {
                "type": "object",
                "title": "Approve?",
                "properties": {
                    "approve": {"type": "boolean", "title": "Approve"}
                },
                "required": ["approve"],
            },
        }
        confirm_resp, prompts = self._response(
            confirm_request,
            [
                rt.UserPromptDecision(
                    status="answered",
                    result={"kind": "confirm", "confirmed": True},
                )
            ],
        )
        self.assertEqual(confirm_resp, {"action": "accept", "content": {"approve": True}})
        self.assertEqual(prompts[-1].kind, "confirm")

        text_request = {
            "mode": "form",
            "message": "Why?",
            "requestedSchema": {
                "type": "object",
                "title": "Reason",
                "properties": {"reason": {"type": "string", "title": "Reason"}},
            },
        }
        text_resp, prompts = self._response(
            text_request,
            [
                rt.UserPromptDecision(
                    status="answered",
                    result={"kind": "text", "text": "because"},
                )
            ],
        )
        self.assertEqual(text_resp["content"], {"reason": "because"})
        self.assertEqual(prompts[-1].kind, "text")

        enum_request = {
            "mode": "form",
            "message": "Where?",
            "requestedSchema": {
                "type": "object",
                "title": "Pick one",
                "properties": {
                    "target": {
                        "type": "string",
                        "title": "Target",
                        "oneOf": [
                            {"const": "prod", "title": "Production"},
                            {"const": "dev", "title": "Development"},
                        ],
                    }
                },
            },
        }
        enum_resp, prompts = self._response(
            enum_request,
            [
                rt.UserPromptDecision(
                    status="answered",
                    result={"kind": "single", "selected": ["prod"]},
                )
            ],
        )
        self.assertEqual(enum_resp["action"], "accept")
        self.assertEqual(prompts[-1].kind, "single")
        self.assertEqual(prompts[-1].options[0].id, "prod")
        self.assertEqual(prompts[-1].options[0].label, "Production")
        self.assertEqual(enum_resp["content"], {"target": "prod"})

    def test_multi_and_form_and_cancel_decline_modes(self) -> None:
        form_request = {
            "mode": "form",
            "message": "Fill form",
            "requestedSchema": {
                "type": "object",
                "title": "Details",
                "properties": {
                    "name": {"type": "string", "title": "Name"},
                    "count": {
                        "type": "integer",
                        "title": "Count",
                        "minimum": 1,
                        "maximum": 5,
                    },
                },
                "required": ["name"],
            },
        }
        form_resp, prompts = self._response(
            form_request,
            [
                rt.UserPromptDecision(
                    status="answered",
                    result={"kind": "form", "values": {"name": "abc", "count": 2}},
                )
            ],
        )
        self.assertEqual(form_resp, {"action": "accept", "content": {"name": "abc", "count": 2}})
        self.assertEqual(prompts[-1].kind, "form")
        self.assertEqual([field.id for field in prompts[-1].fields], ["name", "count"])

        multi_request = {
            "mode": "form",
            "message": "Pick",
            "requestedSchema": {
                "type": "object",
                "title": "Pick many",
                "properties": {
                    "items": {
                        "type": "array",
                        "title": "Items",
                        "items": {"enum": ["one", "two"]},
                        "minItems": 1,
                    }
                },
            },
        }
        failed, prompts = self._response(
            multi_request,
            [
                rt.UserPromptDecision(
                    status="answered",
                    result={"kind": "single", "selected": []},
                )
            ],
        )
        self.assertEqual(failed, {"action": "decline"})
        self.assertEqual(prompts[-1].kind, "multi")
        # Empty selection is still converted; Desktop broker validation enforces min_items.
        multi_ok, _ = self._response(
            multi_request,
            [
                rt.UserPromptDecision(
                    status="answered",
                    result={"kind": "multi", "selected": ["one"]},
                )
            ],
        )
        self.assertEqual(multi_ok, {"action": "accept", "content": {"items": ["one"]}})

        cancelled, _ = self._response(
            form_request,
            [rt.UserPromptDecision(status="cancelled")],
        )
        self.assertEqual(cancelled, {"action": "cancel"})
        declined, _ = self._response(
            form_request,
            [rt.UserPromptDecision(status="failed", error="nope")],
        )
        self.assertEqual(declined, {"action": "decline"})
        url_resp, _ = self._response(
            {
                "mode": "url",
                "message": "Open url",
                "elicitationId": "el-1",
                "url": "https://example.com",
            },
            [],
        )
        self.assertEqual(url_resp, {"action": "decline"})

    def test_permission_request_mapping_and_decision_fallback(self) -> None:
        request, options = acp_driver._permission_request_from_acp(
            {
                "toolCall": {
                    "toolCallId": "call-1",
                    "title": "Delete",
                    "name": "Bash",
                    "kind": "execute",
                    "rawInput": {"command": "rm -rf tmp"},
                },
                "options": [
                    {"optionId": "allow_once", "name": "Allow", "kind": "allow_once"},
                    {"optionId": "reject_once", "name": "Deny", "kind": "reject_once"},
                ],
            },
            "gemini",
        )
        self.assertEqual(request.title, "Delete")
        self.assertEqual(request.tool_name, "Bash")
        self.assertEqual(
            acp_driver._acpx_permission_decision(
                rt.PermissionDecision(option_id="allow_once", allowed=True),
                options,
            ),
            {"outcome": "selected", "optionId": "allow_once"},
        )
        self.assertEqual(
            acp_driver._acpx_permission_decision(
                rt.PermissionDecision(option_id="deny", allowed=False),
                options,
            ),
            {"outcome": "selected", "optionId": "reject_once"},
        )
        self.assertEqual(
            acp_driver._acpx_permission_decision(
                rt.PermissionDecision(option_id="", allowed=True),
                options,
            ),
            {"outcome": "selected", "optionId": "allow_once"},
        )

        default_request, default_options = acp_driver._permission_request_from_acp(
            {"toolCall": {"title": "Run"}}, "gemini"
        )
        self.assertEqual(default_request.title, "Run")
        self.assertEqual(
            [item.id for item in default_options], ["allow_once", "deny"]
        )


async def _async_value(value):
    return value


class DesktopUserPromptBrokerTests(unittest.TestCase):
    def _request(self, kind: str = "text") -> rt.UserPromptRequest:
        if kind == "text":
            return rt.UserPromptRequest(
                kind="text",
                title="Why?",
                message="Explain",
                placeholder="reason",
            )
        return rt.UserPromptRequest(
            kind="single",
            title="Pick",
            options=[
                rt.PromptOption(id="a", label="A"),
                rt.PromptOption(id="b", label="B"),
            ],
        )

    def test_broker_answers_user_prompt_via_desktop_queue(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "prompt-broker")
            session = dr.create_desktop_session(root, kind="workspace")
            broker = rt.DesktopUserPromptBroker(
                root,
                session_id=session["session_id"],
                session_token=session["token"],
                timeout_seconds=10,
                poll_interval=0.02,
            )

            def answer_later(result: dict) -> threading.Thread:
                def worker() -> None:
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        pending = dr.list_requests(
                            root,
                            status="pending",
                            session_id=session["session_id"],
                            operation="user.prompt",
                        )
                        if pending:
                            dr.decide_request(
                                root,
                                pending[0]["request_id"],
                                "answered",
                                result=result,
                            )
                            return
                        time.sleep(0.01)

                thread = threading.Thread(target=worker, daemon=True)
                thread.start()
                return thread

            thread = answer_later({"kind": "text", "text": "because"})
            decision = broker(self._request("text"))
            thread.join(timeout=5)
            self.assertEqual(decision.status, "answered", decision)
            self.assertEqual(decision.result, {"kind": "text", "text": "because"})

            record = dr.list_requests(
                root, status="pending", session_id=session["session_id"]
            )
            self.assertEqual(record, [])
            self.assertEqual(dr.list_requests(root, status="answered")[0]["params"]["kind"], "text")

    def test_broker_no_session_and_stop_event_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "prompt-broker-fail")
            missing = rt.DesktopUserPromptBroker(
                root, session_id="", session_token=""
            )
            self.assertEqual(missing(self._request()).status, "failed")

            session = dr.create_desktop_session(root, kind="workspace")
            stop = threading.Event()
            broker = rt.DesktopUserPromptBroker(
                root,
                session_id=session["session_id"],
                session_token=session["token"],
                timeout_seconds=10,
                poll_interval=0.02,
                stop_event=stop,
            )
            threading.Timer(0.1, stop.set).start()
            outcome = broker(self._request("single"))
            self.assertEqual(outcome.status, "cancelled")


class UserPromptQueueExtensionTests(unittest.TestCase):
    def test_text_and_form_prompt_validation_and_results(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "prompt-kinds")
            session = dr.create_desktop_session(root, kind="workspace")
            sid, token = session["session_id"], session["token"]

            text = dr.create_request(
                root,
                "user.prompt",
                {
                    "kind": "text",
                    "title": "Why?",
                    "placeholder": "reason",
                    "default": "default",
                    "max_length": 20,
                },
                session_id=sid,
                session_token=token,
            )
            with self.assertRaises(dr.RequestError):
                dr.decide_request(
                    root,
                    text["request_id"],
                    "answered",
                    result={"kind": "text", "text": "   "},
                )
            answered = dr.decide_request(
                root,
                text["request_id"],
                "answered",
                result={"kind": "text", "text": "because"},
            )
            self.assertEqual(answered["result"], {"kind": "text", "text": "because"})

            form = dr.create_request(
                root,
                "user.prompt",
                {
                    "kind": "form",
                    "title": "Details",
                    "fields": [
                        {"id": "name", "type": "text", "label": "Name", "required": True, "max_length": 20},
                        {
                            "id": "target",
                            "type": "single",
                            "label": "Target",
                            "options": [
                                {"id": "dev", "label": "Dev"},
                                {"id": "prod", "label": "Prod"},
                            ],
                        },
                        {
                            "id": "count",
                            "type": "integer",
                            "label": "Count",
                            "min_value": 1,
                            "max_value": 5,
                        },
                    ],
                },
                session_id=sid,
                session_token=token,
            )
            for bad in (
                {"kind": "form", "values": {"name": "x", "unknown": 1}},
                {"kind": "form", "values": {"name": "  "}},
                {"kind": "form", "values": {"name": "x", "target": "nope"}},
                {"kind": "form", "values": {"name": "x", "count": 9}},
                {"kind": "form", "values": {"name": "x", "count": True}},
            ):
                with self.subTest(bad=bad):
                    with self.assertRaises(dr.RequestError):
                        dr.decide_request(
                            root, form["request_id"], "answered", result=bad
                        )
            good = dr.decide_request(
                root,
                form["request_id"],
                "answered",
                result={
                    "kind": "form",
                    "values": {"name": "demo", "target": "dev", "count": 2},
                },
            )
            self.assertEqual(good["result"]["values"]["target"], "dev")

            invalid_params = [
                {"kind": "text", "title": "x", "unknown": 1},
                {"kind": "text", "title": "x", "max_length": 0},
                {"kind": "form", "title": "x", "fields": []},
                {
                    "kind": "form",
                    "title": "x",
                    "fields": [{"id": "bad id", "type": "text", "label": "x"}],
                },
                {
                    "kind": "form",
                    "title": "x",
                    "fields": [{"id": "a", "type": "bogus", "label": "x"}],
                },
                {
                    "kind": "form",
                    "title": "x",
                    "fields": [
                        {"id": "a", "type": "text", "label": "x"},
                        {"id": "a", "type": "text", "label": "y"},
                    ],
                },
                {
                    "kind": "form",
                    "title": "x",
                    "fields": [{"id": "a", "type": "single", "label": "x"}],
                },
            ]
            for params in invalid_params:
                with self.subTest(params=params):
                    with self.assertRaises(dr.RequestError) as ctx:
                        dr.create_request(
                            root,
                            "user.prompt",
                            params,
                            session_id=sid,
                            session_token=token,
                        )
                    self.assertEqual(ctx.exception.code, "request.params-invalid")


class RunnerUserPromptTests(unittest.TestCase):
    def test_runner_passes_user_prompt_callback_and_maps_decision(self) -> None:
        class Driver(rt.AgentDriver):
            id = "fake-prompt"

            async def run(
                self,
                request,
                *,
                emit,
                request_permission,
                request_user_prompt=None,
            ):
                self.assertion_prompt = request_user_prompt
                decision = await request_user_prompt(
                    rt.UserPromptRequest(kind="text", title="Why?")
                )
                return rt.TurnResult(
                    text=f"{decision.status}:{decision.result.get('text', '')}"
                )

        driver = Driver()
        done: list[rt.TurnResult] = []
        prompts: list[rt.UserPromptRequest] = []

        def handler(request: rt.UserPromptRequest) -> rt.UserPromptDecision:
            prompts.append(request)
            return rt.UserPromptDecision(
                status="answered", result={"kind": "text", "text": "because"}
            )

        runner = rt.AgentTurnRunner(
            driver,
            rt.TurnRequest(root=".", agent_id="fake-prompt", prompt="hi"),
            permission_handler=lambda request: rt.PermissionDecision(option_id="deny"),
            user_prompt_handler=handler,
            on_done=done.append,
        )
        runner.start()
        self.assertTrue(runner.wait(5))
        self.assertEqual(len(prompts), 1)
        self.assertEqual(done[0].text, "answered:because")
        self.assertEqual(driver.assertion_prompt is not None, True)


if __name__ == "__main__":
    unittest.main()
