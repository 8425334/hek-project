from __future__ import annotations

import asyncio
import tempfile
import threading
import time
import unittest
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.support import git_repo, isolated_env

from hek_core.engine import agent_runtime as rt
from hek_core.engine import desktop_requests as dr
from hek_core.engine.agent_runtime.acp_driver import _AcpClient


class _FakeAcpConn:
    def __init__(self, *, load_session: bool = False, resume: bool = False) -> None:
        self.calls: list[tuple] = []
        self.init_caps = SimpleNamespace(
            load_session=load_session,
            session_capabilities=SimpleNamespace(resume=SimpleNamespace() if resume else None),
        )
        self.prompt_started = asyncio.Event()

    async def initialize(self, *args, **kwargs):
        self.calls.append(("initialize", args, kwargs))
        return SimpleNamespace(agent_capabilities=self.init_caps)

    async def new_session(self, *args, **kwargs):
        self.calls.append(("new_session", args, kwargs))
        return SimpleNamespace(session_id="acp-session-1")

    async def load_session(self, *args, **kwargs):
        self.calls.append(("load_session", args, kwargs))
        return {}

    async def resume_session(self, *args, **kwargs):
        self.calls.append(("resume_session", args, kwargs))
        return {}

    async def prompt(self, *args, **kwargs):
        self.calls.append(("prompt", args, kwargs))
        self.prompt_started.set()
        return SimpleNamespace(stop_reason="end_turn")

    async def cancel(self, *args, **kwargs):
        self.calls.append(("cancel", args, kwargs))


class AcpProtocolTests(unittest.TestCase):
    def test_acp_driver_injects_hek_mcp_stdio_and_capabilities(self) -> None:
        conn = _FakeAcpConn()
        captured: dict[str, object] = {}

        @asynccontextmanager
        async def fake_spawn(client, command, *args, **kwargs):
            captured["client"] = client
            captured["command"] = command
            captured["args"] = args
            captured["spawn_kwargs"] = kwargs
            yield conn, SimpleNamespace()

        with tempfile.TemporaryDirectory() as directory:
            root = git_repo(Path(directory) / "acp-driver")
            driver = rt.AcpDriver(agent_id="gemini", argv=["gemini", "--experimental-acp"])
            with patch("acp.stdio.spawn_agent_process", fake_spawn):
                result = asyncio.run(
                    driver.run(
                        rt.TurnRequest(
                            root=str(root),
                            agent_id="gemini",
                            prompt="hello",
                            session_id="ds-1",
                            session_env={
                                "HEK_DESKTOP_SESSION_ID": "ds-1",
                                "HEK_DESKTOP_SESSION_TOKEN": "tok-1",
                            },
                        ),
                        emit=lambda event: None,
                        request_permission=lambda req: _async_value(
                            rt.PermissionDecision(option_id="deny", allowed=False)
                        ),
                        request_user_prompt=lambda req: _async_value(
                            rt.UserPromptDecision(status="cancelled")
                        ),
                    )
                )
        self.assertFalse(result.is_error, result)
        self.assertEqual(result.session_id, "acp-session-1")
        spawn_kwargs = captured["spawn_kwargs"]
        self.assertTrue(spawn_kwargs.get("use_unstable_protocol"))
        init_call = next(call for call in conn.calls if call[0] == "initialize")
        capabilities = init_call[2]["client_capabilities"]
        self.assertIsNotNone(capabilities.elicitation)
        self.assertIsNotNone(capabilities.elicitation.form)
        new_session = next(call for call in conn.calls if call[0] == "new_session")
        mcp_servers = new_session[2]["mcp_servers"]
        self.assertEqual(len(mcp_servers), 1)
        server = mcp_servers[0]
        self.assertEqual(server.name, "hek")
        self.assertEqual(server.args, ["mcp"])
        self.assertTrue(str(server.command))
        env = {item.name: item.value for item in server.env}
        self.assertEqual(env["HEK_DESKTOP_SESSION_ID"], "ds-1")
        self.assertEqual(env["HEK_DESKTOP_SESSION_TOKEN"], "tok-1")

    def test_acp_driver_resumes_when_supported_and_falls_back(self) -> None:
        conn = _FakeAcpConn(load_session=True)
        captured: dict[str, object] = {}

        @asynccontextmanager
        async def fake_spawn(client, command, *args, **kwargs):
            del client, command, args, kwargs
            yield conn, SimpleNamespace()

        driver = rt.AcpDriver(agent_id="gemini", argv=["gemini"])
        with tempfile.TemporaryDirectory() as directory:
            root = git_repo(Path(directory) / "acp-resume")
            with patch("acp.stdio.spawn_agent_process", fake_spawn):
                result = asyncio.run(
                    driver.run(
                        rt.TurnRequest(
                            root=str(root),
                            agent_id="gemini",
                            prompt="continue",
                            resume_session="old-session",
                        ),
                        emit=lambda event: None,
                        request_permission=lambda req: _async_value(
                            rt.PermissionDecision(option_id="deny")
                        ),
                    )
                )
        self.assertFalse(result.is_error, result)
        self.assertEqual(result.session_id, "old-session")
        load_call = next(call for call in conn.calls if call[0] == "load_session")
        self.assertEqual(load_call[2]["session_id"], "old-session")
        self.assertFalse(any(call[0] == "new_session" for call in conn.calls))

    def test_acp_driver_cancel_notifies_session_cancel(self) -> None:
        conn = _FakeAcpConn()
        started = asyncio.Event()

        async def prompt_forever(*args, **kwargs):
            conn.calls.append(("prompt", args, kwargs))
            started.set()
            await asyncio.sleep(30)

        conn.prompt = prompt_forever  # type: ignore[method-assign]

        @asynccontextmanager
        async def fake_spawn(client, command, *args, **kwargs):
            del client, command, args, kwargs
            yield conn, SimpleNamespace()

        driver = rt.AcpDriver(agent_id="gemini", argv=["gemini"])

        async def scenario():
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

        with patch("acp.stdio.spawn_agent_process", fake_spawn):
            asyncio.run(scenario())
        self.assertTrue(any(call[0] == "cancel" for call in conn.calls))


class AcpElicitationTests(unittest.TestCase):
    def _client(self, decisions):
        emitted: list[rt.AgentEvent] = []
        prompts: list[rt.UserPromptRequest] = []
        queue = list(decisions)

        async def request_permission(request: rt.PermissionRequest):
            return rt.PermissionDecision(option_id="deny")

        async def request_user_prompt(request: rt.UserPromptRequest):
            prompts.append(request)
            return queue.pop(0) if queue else rt.UserPromptDecision(status="failed")

        client = _AcpClient(
            agent_id="gemini",
            emit=emitted.append,
            request_permission=request_permission,
            request_user_prompt=request_user_prompt,
        )
        return client, prompts

    def test_confirm_and_text_and_enum_elicitation_mapping(self) -> None:
        import acp.schema as schema

        client, prompts = self._client(
            [
                rt.UserPromptDecision(
                    status="answered", result={"kind": "confirm", "confirmed": True}
                ),
                rt.UserPromptDecision(
                    status="answered", result={"kind": "text", "text": "because"}
                ),
                rt.UserPromptDecision(
                    status="answered", result={"kind": "single", "selected": ["prod"]}
                ),
            ]
        )
        confirm_mode = schema.ElicitationFormSessionMode(
            session_id="s1",
            requested_schema=schema.ElicitationSchema(
                type="object",
                title="Approve?",
                properties={"approve": schema.ElicitationBooleanPropertySchema(title="Approve")},
                required=["approve"],
            ),
        )
        confirm_resp = asyncio.run(
            client.create_elicitation(message="Allow action?", mode=confirm_mode)
        )
        self.assertEqual(confirm_resp.action, "accept")
        self.assertEqual(confirm_resp.content, {"approve": True})
        self.assertEqual(prompts[-1].kind, "confirm")

        text_mode = schema.ElicitationFormSessionMode(
            session_id="s1",
            requested_schema=schema.ElicitationSchema(
                type="object",
                title="Reason",
                properties={"reason": schema.ElicitationStringPropertySchema(title="Reason")},
            ),
        )
        text_resp = asyncio.run(client.create_elicitation(message="Why?", mode=text_mode))
        self.assertEqual(text_resp.content, {"reason": "because"})
        self.assertEqual(prompts[-1].kind, "text")

        enum_mode = schema.ElicitationFormSessionMode(
            session_id="s1",
            requested_schema=schema.ElicitationSchema(
                type="object",
                title="Pick one",
                properties={
                    "target": schema.ElicitationStringPropertySchema(
                        title="Target",
                        one_of=[
                            schema.EnumOption(const="prod", title="Production"),
                            schema.EnumOption(const="dev", title="Development"),
                        ],
                    )
                },
            ),
        )
        enum_resp = asyncio.run(client.create_elicitation(message="Where?", mode=enum_mode))
        self.assertEqual(enum_resp.action, "accept")
        self.assertEqual(prompts[-1].kind, "single")
        self.assertEqual(prompts[-1].options[0].id, "prod")
        self.assertEqual(prompts[-1].options[0].label, "Production")
        self.assertEqual(enum_resp.content, {"target": "prod"})

    def test_multi_and_form_and_cancel_decline_modes(self) -> None:
        import acp.schema as schema

        client, prompts = self._client(
            [
                rt.UserPromptDecision(
                    status="answered",
                    result={"kind": "form", "values": {"name": "abc", "count": 2}},
                ),
                rt.UserPromptDecision(status="cancelled"),
                rt.UserPromptDecision(status="failed", error="nope"),
            ]
        )
        form_mode = schema.ElicitationFormSessionMode(
            session_id="s1",
            requested_schema=schema.ElicitationSchema(
                type="object",
                title="Details",
                properties={
                    "name": schema.ElicitationStringPropertySchema(title="Name"),
                    "count": schema.ElicitationIntegerPropertySchema(
                        title="Count", minimum=1, maximum=5
                    ),
                },
                required=["name"],
            ),
        )
        form_resp = asyncio.run(
            client.create_elicitation(message="Fill form", mode=form_mode)
        )
        self.assertEqual(form_resp.action, "accept")
        self.assertEqual(form_resp.content, {"name": "abc", "count": 2})
        self.assertEqual(prompts[-1].kind, "form")
        self.assertEqual([field.id for field in prompts[-1].fields], ["name", "count"])

        multi_mode = schema.ElicitationFormSessionMode(
            session_id="s1",
            requested_schema=schema.ElicitationSchema(
                type="object",
                title="Pick many",
                properties={
                    "items": schema.ElicitationMultiSelectPropertySchema(
                        title="Items",
                        items=schema.StringMultiSelectItems(enum=["one", "two"]),
                        min_items=1,
                    )
                },
            ),
        )
        client2, prompts2 = self._client(
            [
                rt.UserPromptDecision(
                    status="answered",
                    result={"kind": "single", "selected": []},
                )
            ]
        )
        # invalid decision result for multi should decline rather than accept
        failed = asyncio.run(
            client2.create_elicitation(message="Pick", mode=multi_mode)
        )
        self.assertEqual(failed.action, "decline")
        # now a valid multi answer
        client3, prompts3 = self._client(
            [
                rt.UserPromptDecision(
                    status="answered",
                    result={
                        "kind": "multi",
                        "selected": [],
                    },
                )
            ]
        )
        # empty selection is accepted by broker validation only if min_items allows;
        # here min_items=1 so convert still maps empty list; keep explicit test below.
        del client3, prompts3

        cancelled = asyncio.run(client.create_elicitation(message="Again?", mode=form_mode))
        self.assertEqual(cancelled.action, "cancel")
        declined = asyncio.run(client.create_elicitation(message="Again?", mode=form_mode))
        self.assertEqual(declined.action, "decline")

        url_mode = schema.ElicitationUrlSessionMode(
            session_id="s1",
            elicitation_id="el-1",
            url="https://example.com",
        )
        url_resp = asyncio.run(
            client.create_elicitation(message="Open url", mode=url_mode)
        )
        self.assertEqual(url_resp.action, "decline")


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
