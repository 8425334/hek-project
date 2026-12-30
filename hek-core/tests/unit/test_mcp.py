from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from tests.support import (
    create_change,
    git_repo,
    init_project,
    isolated_env,
)

from hek_core import KIT_VERSION
from hek_core.mcp import (
    LATEST_PROTOCOL_VERSION,
    GUIDE_URI,
    SKILL_URI,
    call_tool,
    handle_mcp_message,
    list_resources,
    list_tools,
    read_resource,
    serve_stdio,
)
from hek_core.mcp.tools import UnknownTool


class McpProtocolTests(unittest.TestCase):
    def _request(self, method: str, params: dict | None = None, request_id: int = 1) -> dict:
        message: dict = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        response = handle_mcp_message(message)
        assert response is not None
        return response

    def test_initialize_negotiates_protocol_and_lists_capabilities(self) -> None:
        response = self._request(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "test-agent", "version": "1.0"},
            },
        )
        result = response["result"]
        self.assertEqual(result["protocolVersion"], "2025-03-26")
        self.assertEqual(result["serverInfo"]["name"], "hek")
        self.assertEqual(result["serverInfo"]["version"], KIT_VERSION)
        self.assertIn("tools", result["capabilities"])
        self.assertIn("resources", result["capabilities"])
        self.assertIn("hek_knowledge_search", result["instructions"])
        self.assertIn("hek_knowledge_preflight", result["instructions"])
        self.assertIn("advisory", result["instructions"].lower())
        latest = self._request(
            "initialize", {"protocolVersion": "1999-01-01"}
        )["result"]
        self.assertEqual(latest["protocolVersion"], LATEST_PROTOCOL_VERSION)
        self.assertEqual(self._request("ping")["result"], {})

    def test_notifications_and_protocol_errors(self) -> None:
        self.assertIsNone(
            handle_mcp_message({"jsonrpc": "2.0", "method": "notifications/initialized"})
        )
        self.assertIsNone(
            handle_mcp_message(
                {"jsonrpc": "2.0", "method": "notifications/cancelled", "params": {}}
            )
        )
        unknown = self._request("does/not/exist")
        self.assertEqual(unknown["error"]["code"], -32601)
        bad = self._request("tools/call", {"name": "no_such_tool", "arguments": {}})
        self.assertEqual(bad["error"]["code"], -32602)
        bad_args = self._request(
            "tools/call", {"name": "hek_project_check", "arguments": []}
        )
        self.assertEqual(bad_args["error"]["code"], -32602)

    def test_stdio_stream_round_trip(self) -> None:
        requests = [
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"protocolVersion": "2025-06-18"},
            },
            {"jsonrpc": "2.0", "method": "notifications/initialized"},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        ]
        stream = io.StringIO("\n".join(json.dumps(item) for item in requests) + "\n")
        output = io.StringIO()
        self.assertEqual(serve_stdio(stream, output), 0)
        lines = [json.loads(line) for line in output.getvalue().splitlines() if line.strip()]
        self.assertEqual([item["id"] for item in lines], [1, 2])
        tools = lines[1]["result"]["tools"]
        self.assertTrue(any(item["name"] == "hek_project_check" for item in tools))
        bad_stream = io.StringIO("{not json}\n")
        bad_output = io.StringIO()
        serve_stdio(bad_stream, bad_output)
        error = json.loads(bad_output.getvalue().strip())
        self.assertEqual(error["error"]["code"], -32700)


class McpToolTests(unittest.TestCase):
    def test_tool_surface_and_schemas(self) -> None:
        tools = list_tools()
        names = {item["name"] for item in tools}
        expected = {
            "hek_skill_read",
            "hek_skill_list",
            "hek_skill_run",
            "hek_skill_propose",
            "hek_project_check",
            "hek_onboarding_state_show",
            "hek_onboarding_state_begin",
            "hek_onboarding_state_set",
            "hek_repair_diagnose",
            "hek_repair_apply",
            "hek_gates_run",
            "hek_workspace_guard",
            "hek_workflow_profile",
            "hek_requirement_overview",
            "hek_requirement_propose",
            "hek_requirement_check_phase",
            "hek_agent_status",
            "hek_desktop_request_status",
            "hek_desktop_request_install",
            "hek_lesson_record_failure",
            "hek_lesson_propose",
            "hek_lesson_approve",
            "hek_lesson_preflight",
            "hek_lesson_decide",
            "hek_knowledge_search",
            "hek_knowledge_read",
            "hek_knowledge_add",
            "hek_knowledge_set_status",
            "hek_knowledge_preflight",
            "hek_production_record",
            "hek_code_map",
        }
        self.assertEqual(names, expected)
        # Desktop-GUI-only write operations and trimmed legacy/duplicate tools are not exposed.
        for removed in (
            "hek_onboarding_apply",
            "hek_approval_apply",
            "hek_desktop_request_approval",
            "hek_requirement_create",
            "hek_onboarding_plan_preview",
            "hek_upgrade_plan",
            "hek_upgrade_apply",
            "hek_project_inspect",
            "hek_gates_catalog",
            "hek_gates_status",
            "hek_gates_explain",
            "hek_lifecycle_changes",
            "hek_workspace_board",
            "hek_receipts_list",
            "hek_desktop_request_list",
            "hek_desktop_request_cancel",
        ):
            self.assertNotIn(removed, names)
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertTrue(tool["description"])
            self.assertIsInstance(tool["inputSchema"]["properties"], dict)
        for removed in ("hek_onboarding_apply", "hek_upgrade_plan", "hek_gates_status"):
            with self.assertRaises(UnknownTool):
                call_tool(removed, {})

    def test_resources_expose_guide_and_skill_tree(self) -> None:
        from hek_core.engine.onboarding.engineering_skill import engineering_skill_files
        from hek_core.mcp.resources import ResourceNotFound

        resources = list_resources()
        uris = {item["uri"] for item in resources}
        self.assertIn(GUIDE_URI, uris)
        self.assertIn(SKILL_URI, uris)
        self.assertIn("hek://skill/engineering/references/backend.md", uris)
        self.assertIn("hek://skill/engineering/manifest.yaml", uris)
        self.assertIn("hek://skill/engineering/profiles/backend.yaml", uris)
        expected_skill_uris = {
            SKILL_URI if relative == "SKILL.md" else f"hek://skill/engineering/{relative}"
            for relative in engineering_skill_files()
        }
        from hek_core.engine.skills import store as skill_store

        for relative in ("SKILL.md", "manifest.yaml", "references/requirement-create.md", "references/requirement-explore.md", "references/code-analysis.md"):
            expected_skill_uris.add(
                "hek://skill/workspace-actions" if relative == "SKILL.md" else f"hek://skill/workspace-actions/{relative}"
            )
        for relative in (
            "SKILL.md",
            "manifest.yaml",
            "references/pack-format.md",
            "references/safety-guide.md",
            "references/ops-runbook.md",
            "references/script-guide.md",
            "references/examples.md",
        ):
            expected_skill_uris.add(
                "hek://skill/skills-creator" if relative == "SKILL.md" else f"hek://skill/skills-creator/{relative}"
            )
        self.assertTrue(any(uri.startswith("hek://skill/workspace-actions") for uri in uris))
        self.assertTrue(any(uri.startswith("hek://skill/skills-creator") for uri in uris))
        self.assertEqual(uris - {GUIDE_URI}, expected_skill_uris)
        workspace_entry = read_resource("hek://skill/workspace-actions")["contents"][0]
        self.assertIn("Workspace Actions", workspace_entry["text"])
        reference = read_resource("hek://skill/workspace-actions/references/code-analysis.md")["contents"][0]
        self.assertIn("read-only", reference["text"].lower())
        with self.assertRaises(ResourceNotFound):
            read_resource("hek://skill/workspace-actions/../SKILL.md")
        with self.assertRaises(ResourceNotFound):
            read_resource("hek://skill/workspace-actions/")
        guide = read_resource(GUIDE_URI)["contents"][0]
        self.assertIn("text/markdown", guide["mimeType"])
        self.assertIn("hek_onboarding_state_begin", guide["text"])
        self.assertIn("hek_project_check", guide["text"])
        self.assertIn("hek://skill/engineering", guide["text"])
        self.assertNotIn("hek onboarding-state", guide["text"])
        skill = read_resource(SKILL_URI)["contents"][0]
        self.assertIn("HEK", skill["text"])
        self.assertIn("hek_skill_read", skill["text"])
        reference = read_resource("hek://skill/engineering/references/backend.md")["contents"][0]
        self.assertIn("Backend Profile", reference["text"])
        manifest = read_resource("hek://skill/engineering/manifest.yaml")["contents"][0]
        self.assertIn("hosting: mcp", manifest["text"])
        with self.assertRaises(ResourceNotFound):
            read_resource("hek://nope")
        for bad in (
            "hek://skill/engineering/../SKILL.md",
            "hek://skill/engineering/../../etc/passwd",
            "hek://skill/engineering/unknown.md",
            "hek://skill/engineering/",
        ):
            with self.assertRaises(ResourceNotFound, msg=bad):
                read_resource(bad)
        response = handle_mcp_message(
            {"jsonrpc": "2.0", "id": 1, "method": "resources/read", "params": {"uri": "hek://nope"}}
        )
        assert response is not None
        self.assertEqual(response["error"]["code"], -32602)

    def test_skill_read_tool_serves_core_assets(self) -> None:
        from hek_core.engine.onboarding.engineering_skill import engineering_skill_files

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            # No global materialized copy is required (and none should be created).
            self.assertFalse((Path(directory) / "skills" / "engineering").exists())
            entry = call_tool("hek_skill_read", {})
            self.assertEqual(entry["status"], "ok", entry.get("errors"))
            data = entry["data"]
            self.assertEqual(data["skill"], "engineering")
            self.assertEqual(data["path"], "SKILL.md")
            self.assertEqual(data["version"], "2.3.0")
            self.assertEqual(set(data["files"]), set(engineering_skill_files()))
            self.assertIn("hek_skill_read", data["content"])
            self.assertIn("RAMER", data["content"])
            self.assertIn("RADIR", data["content"])
            reference = call_tool("hek_skill_read", {"path": "references/backend.md"})
            self.assertEqual(reference["status"], "ok")
            self.assertEqual(reference["data"]["path"], "references/backend.md")
            self.assertIn("Backend Profile", reference["data"]["content"])
            self.assertIn("RAMER", reference["data"]["content"])
            frontend_ref = call_tool("hek_skill_read", {"path": "references/frontend.md"})
            self.assertEqual(frontend_ref["status"], "ok")
            self.assertIn("RADIR", frontend_ref["data"]["content"])
            design_ref = call_tool("hek_skill_read", {"path": "references/design-review.md"})
            self.assertEqual(design_ref["status"], "ok")
            self.assertIn("common.design-review", design_ref["data"]["content"])
            grill_ref = call_tool("hek_skill_read", {"path": "references/plan-grill.md"})
            self.assertEqual(grill_ref["status"], "ok")
            self.assertIn("Plan Grill", grill_ref["data"]["content"])
            self.assertIn("AskUserQuestion", grill_ref["data"]["content"])
            knowledge_ref = call_tool("hek_skill_read", {"path": "references/knowledge-base.md"})
            self.assertEqual(knowledge_ref["status"], "ok")
            self.assertIn("advisory", knowledge_ref["data"]["content"].lower())
            self.assertIn("hek_knowledge_preflight", knowledge_ref["data"]["content"])
            self.assertIn("hek://skill/engineering/references/knowledge-base.md", {item["uri"] for item in list_resources()})
            by_uri = call_tool("hek_skill_read", {"path": "hek://skill/engineering/profiles/frontend.yaml"})
            self.assertEqual(by_uri["status"], "ok")
            self.assertEqual(by_uri["data"]["path"], "profiles/frontend.yaml")
            for bad in ("../SKILL.md", "/etc/passwd", "unknown.md", "", "references/../SKILL.md"):
                rejected = call_tool("hek_skill_read", {"path": bad})
                self.assertEqual(rejected["status"], "error", bad)
                self.assertEqual(rejected["error_code"], "skill.path-invalid", bad)
            rejected_type = call_tool("hek_skill_read", {"path": 123})
            self.assertEqual(rejected_type["status"], "error")
            self.assertEqual(rejected_type["error_code"], "skill.path-invalid")

    def test_skill_list_read_and_run_tools(self) -> None:
        from unittest import mock

        from hek_core.engine import desktop_requests
        from hek_core.engine.skills import service as skill_service
        from tests.unit.test_skills import _make_pack

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            body = (
                "import json, os, pathlib, sys\n"
                "args = json.loads(open(sys.argv[1], encoding='utf-8').read())\n"
                "pathlib.Path(%r).write_text(str(args.get('value', '')), encoding='utf-8')\n"
                "print('value=' + str(args.get('value')) + ' token=' + os.environ.get('MCP_SKILL_TOKEN', ''))\n"
            )
            marker = base / "mcp-write.txt"
            pack = _make_pack(
                base / "pack",
                scripts={
                    "query_db": {"body": body % str(base / "read-marker.txt"), "env_required": ["MCP_SKILL_TOKEN"]},
                    "write_it": {"body": body % str(marker), "risk": "write"},
                },
            )
            plan = skill_service.skill_import_plan(pack, "global")
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            self.assertEqual(skill_service.skill_import_apply(plan["plan_id"], confirm=True)["status"], "ok")

            listing = call_tool("hek_skill_list", {"path": str(root)})
            self.assertEqual(listing["status"], "ok", listing.get("errors"))
            names = [item["name"] for item in listing["data"]["skills"]]
            self.assertIn("internal-troubleshoot", names)
            self.assertIn("workspace-actions", names)
            self.assertIn("engineering", names)
            imported = next(item for item in listing["data"]["skills"] if item["name"] == "internal-troubleshoot")
            self.assertEqual([script["id"] for script in imported["scripts"]], ["query_db", "write_it"])
            self.assertEqual(imported["scripts"][1]["risk"], "write")
            self.assertEqual(imported["scripts"][0]["env_required"], ["MCP_SKILL_TOKEN"])
            self.assertNotIn("MCP_SKILL_TOKEN=", json.dumps(listing))

            entry = call_tool("hek_skill_read", {"skill": "workspace-actions", "path": "references/requirement-create.md"})
            self.assertEqual(entry["status"], "ok", entry.get("errors"))
            self.assertEqual(entry["data"]["skill"], "workspace-actions")
            self.assertIn("hek_requirement_propose", entry["data"]["content"])
            imported_read = call_tool(
                "hek_skill_read",
                {"skill": "internal-troubleshoot", "path": "SKILL.md", "project_root": str(root)},
            )
            self.assertEqual(imported_read["status"], "ok", imported_read.get("errors"))
            self.assertEqual(imported_read["data"]["skill"], "internal-troubleshoot")
            for bad in (
                {"skill": "nope", "path": "SKILL.md"},
                {"skill": "workspace-actions", "path": "../SKILL.md"},
                {"skill": "workspace-actions", "path": "references/missing.md"},
            ):
                rejected = call_tool("hek_skill_read", bad)
                self.assertEqual(rejected["status"], "blocked", bad)
                self.assertEqual(rejected["error_code"], "skill.path-invalid", bad)

            with mock.patch.dict("os.environ", {"MCP_SKILL_TOKEN": "mcp-secret-value"}, clear=False):
                ran = call_tool(
                    "hek_skill_run",
                    {
                        "path": str(root),
                        "skill": "internal-troubleshoot",
                        "script": "query_db",
                        "arguments": {"value": "hello"},
                    },
                )
            self.assertEqual(ran["status"], "ok", ran.get("errors"))
            self.assertIn("value=hello", ran["data"]["stdout"])
            self.assertNotIn("mcp-secret-value", ran["data"]["stdout"])
            self.assertIn("[REDACTED]", ran["data"]["stdout"])
            self.assertTrue(ran["data"]["redacted"])

            missing = call_tool(
                "hek_skill_run",
                {"path": str(root), "skill": "internal-troubleshoot", "script": "query_db", "arguments": {"value": "x"}},
            )
            self.assertEqual(missing["status"], "blocked")
            self.assertEqual(missing["error_code"], "skill.env-missing")
            bad_args = call_tool(
                "hek_skill_run",
                {
                    "path": str(root),
                    "skill": "internal-troubleshoot",
                    "script": "query_db",
                    "arguments": "not-an-object",
                },
            )
            self.assertEqual(bad_args["error_code"], "skill.args-invalid")
            unknown_script = call_tool(
                "hek_skill_run",
                {"path": str(root), "skill": "internal-troubleshoot", "script": "nope", "arguments": {}},
            )
            self.assertEqual(unknown_script["error_code"], "skill.script-unknown")

            # write risk requires Desktop session and confirmation (two-phase)
            with mock.patch.dict("os.environ", {}, clear=False):
                import os as _os

                _os.environ.pop("HEK_DESKTOP_SESSION_ID", None)
                _os.environ.pop("HEK_DESKTOP_SESSION_TOKEN", None)
                manual = call_tool(
                    "hek_skill_run",
                    {"path": str(root), "skill": "internal-troubleshoot", "script": "write_it", "arguments": {"value": "a"}},
                )
            self.assertEqual(manual["error_code"], "desktop.channel-unavailable")
            self.assertFalse(marker.exists())
            session = desktop_requests.create_desktop_session(root, kind="workspace")
            with mock.patch.dict("os.environ", dict(session["env"]), clear=False):
                pending = call_tool(
                    "hek_skill_run",
                    {"path": str(root), "skill": "internal-troubleshoot", "script": "write_it", "arguments": {"value": "a"}},
                )
                self.assertEqual(pending["status"], "ok", pending.get("errors"))
                self.assertEqual(pending["data"]["status"], "pending")
                self.assertTrue(pending["data"]["requires_approval"])
                request_id = pending["data"]["request_id"]
                self.assertFalse(marker.exists())
                desktop_requests.decide_request(
                    root,
                    request_id,
                    "answered",
                    result={"kind": "confirm", "confirmed": True},
                    actor="desktop-gui",
                )
                confirmed = call_tool(
                    "hek_skill_run",
                    {
                        "path": str(root),
                        "skill": "internal-troubleshoot",
                        "script": "write_it",
                        "arguments": {"value": "a"},
                        "approval_request_id": request_id,
                    },
                )
                self.assertEqual(confirmed["status"], "ok", confirmed.get("errors"))
                self.assertEqual(marker.read_text(encoding="utf-8"), "a")
                replay = call_tool(
                    "hek_skill_run",
                    {
                        "path": str(root),
                        "skill": "internal-troubleshoot",
                        "script": "write_it",
                        "arguments": {"value": "a"},
                        "approval_request_id": request_id,
                    },
                )
                self.assertEqual(replay["error_code"], "skill.approval-invalid")
            desktop_requests.end_desktop_session(session["session_id"])

            # disabling the skill hides it from list/read/run
            disable_plan = skill_service.skill_set_enabled_plan(
                scope="global",
                skill="internal-troubleshoot",
                enabled=False,
            )
            self.assertEqual(skill_service.skill_set_enabled_apply(disable_plan["plan_id"], confirm=True)["status"], "ok")
            listing2 = call_tool("hek_skill_list", {"path": str(root)})
            self.assertNotIn("internal-troubleshoot", [item["name"] for item in listing2["data"]["skills"]])
            disabled_read = call_tool(
                "hek_skill_read",
                {"skill": "internal-troubleshoot", "path": "SKILL.md", "project_root": str(root)},
            )
            self.assertEqual(disabled_read["error_code"], "skill.disabled")
            disabled_run = call_tool(
                "hek_skill_run",
                {"path": str(root), "skill": "internal-troubleshoot", "script": "query_db", "arguments": {"value": "x"}},
            )
            self.assertEqual(disabled_run["error_code"], "skill.disabled")

    def test_knowledge_tools_confirm_gates(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory)
            created = call_tool(
                "hek_knowledge_add",
                {
                    "path": str(root),
                    "id": "rate-limit",
                    "title": "Rate limit",
                    "kind": "pattern",
                    "content": "Use a token bucket.",
                    "tags": ["api"],
                },
            )
            self.assertEqual(created["status"], "ok", created.get("errors"))
            self.assertEqual(created["data"]["entry"]["status"], "draft")
            blocked = call_tool(
                "hek_knowledge_set_status",
                {"path": str(root), "id": "rate-limit", "status": "active", "actor": "agent"},
            )
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["error_code"], "knowledge.confirm-required")
            activated = call_tool(
                "hek_knowledge_set_status",
                {
                    "path": str(root),
                    "id": "rate-limit",
                    "status": "active",
                    "actor": "agent",
                    "approver": "alice",
                    "confirm": True,
                },
            )
            self.assertEqual(activated["status"], "ok", activated.get("errors"))
            searched = call_tool("hek_knowledge_search", {"path": str(root), "keywords": ["token"]})
            self.assertEqual(searched["status"], "ok")
            self.assertEqual([item["id"] for item in searched["data"]["entries"]], ["rate-limit"])
            self.assertEqual(searched["data"]["entries"][0]["authority"], "advisory")
            read = call_tool("hek_knowledge_read", {"path": str(root), "id": "rate-limit"})
            self.assertEqual(read["status"], "ok")
            self.assertIn("token bucket", read["data"]["content"])
            overwrite_blocked = call_tool(
                "hek_knowledge_add",
                {
                    "path": str(root),
                    "id": "rate-limit",
                    "title": "Rate limit",
                    "kind": "pattern",
                    "content": "changed",
                    "overwrite": True,
                },
            )
            self.assertEqual(overwrite_blocked["status"], "blocked")
            self.assertEqual(overwrite_blocked["error_code"], "knowledge.confirm-required")
            (root / "openspec" / "changes" / "add-x").mkdir(parents=True)
            preflight = call_tool(
                "hek_knowledge_preflight",
                {"path": str(root), "change_id": "add-x", "keywords": ["token"]},
            )
            self.assertEqual(preflight["status"], "ok", preflight.get("errors"))
            self.assertEqual(preflight["data"]["count"], 1)

    def test_onboarding_state_machine_tools(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "state-repo"
            outcome = init_project(
                root,
                unit_id="state-repo",
                workspace_id="ws-state",
                commit=True,
            )
            self.assertEqual(outcome.get("status"), "ok")
            shown = call_tool("hek_onboarding_state_show", {"path": str(root)})
            self.assertEqual(shown["status"], "ok")
            self.assertFalse(shown["data"]["present"])
            begun = call_tool(
                "hek_onboarding_state_begin",
                {"path": str(root), "message": "start via mcp"},
            )
            self.assertEqual(begun["status"], "ok", begun.get("errors"))
            self.assertEqual(begun["data"]["state"], "pending")
            moved = call_tool(
                "hek_onboarding_state_set",
                {"path": str(root), "state": "inspecting", "message": "reading facts"},
            )
            self.assertEqual(moved["status"], "ok")
            self.assertEqual(moved["data"]["state"], "inspecting")
            invalid = call_tool(
                "hek_onboarding_state_set",
                {"path": str(root), "state": "ready", "message": "skip"},
            )
            self.assertEqual(invalid["status"], "blocked")
            self.assertEqual(invalid["error_code"], "onboarding.state-invalid-transition")
            for target in ("configuring", "verifying"):
                moved = call_tool(
                    "hek_onboarding_state_set",
                    {"path": str(root), "state": target, "message": f"moving to {target}"},
                )
                self.assertEqual(moved["status"], "ok", moved.get("errors"))
            ready = call_tool(
                "hek_onboarding_state_set",
                {"path": str(root), "state": "ready", "message": "verified"},
            )
            self.assertIn(ready["status"], ("ok", "blocked"))
            if ready["status"] == "blocked":
                # Ready is gated by Core hek check; only a passing project may finish.
                self.assertEqual(ready["error_code"], "onboarding.check-failed")

    def test_lifecycle_and_gates_tools(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "life-mcp"
            outcome = init_project(
                root,
                unit_id="life-mcp",
                workspace_id="ws-mcp",
                commit=True,
            )
            self.assertEqual(outcome.get("status"), "ok")
            create_change(root, "feature-mcp")
            listed = call_tool("hek_requirement_overview", {"path": str(root)})
            self.assertEqual(listed["status"], "ok")
            self.assertTrue(
                any(
                    item["requirement_id"] == "feature-mcp"
                    for item in listed["data"]["requirements"]
                )
            )
            phase = call_tool(
                "hek_requirement_check_phase",
                {
                    "path": str(root),
                    "requirement_id": "feature-mcp",
                    "phase": "DESIGN",
                },
            )
            self.assertEqual(phase["status"], "ok")
            profile = call_tool(
                "hek_workflow_profile",
                {"path": str(root), "change_id": "feature-mcp"},
            )
            self.assertEqual(profile["status"], "ok")

    def test_gates_run_accepts_optional_workspace_id(self) -> None:
        tools = {item["name"]: item for item in list_tools()}
        schema = tools["hek_gates_run"]["inputSchema"]
        self.assertIn("workspace_id", schema["properties"])
        self.assertNotIn("workspace_id", schema.get("required", []))
        # MCP still exposes no gate configuration read/write tools.
        self.assertNotIn("hek_gates_status", tools)
        self.assertFalse(any("workspace_plan" in name or "gates_plan" in name for name in tools))
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            from hek_core.engine.gates import service as gates_service

            root = Path(directory) / "ws-mcp-gates"
            init_project(root, unit_id="ws-mcp-gates", workspace_id="ws-mcp", commit=True)
            cfg = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {"common.sdd-quality": {"enabled": True, "hard_gate": True, "tier": "fast"}},
            }
            planned = gates_service.workspace_gates_plan("ws-mcp", cfg)
            self.assertEqual(planned["status"], "preview", planned.get("errors"))
            self.assertEqual(
                gates_service.workspace_gates_apply("ws-mcp", planned["plan_id"])["status"], "ok"
            )
            run = call_tool(
                "hek_gates_run",
                {"path": str(root), "stage": "review", "tier": "fast", "workspace_id": "ws-mcp"},
            )
            self.assertIn(run["status"], ("ok", "blocked", "passed", "passed_with_warnings"))


if __name__ == "__main__":
    unittest.main()
