from __future__ import annotations

import io
import json
import tempfile
import unittest
from pathlib import Path

from tests.support import (
    commit_all,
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
        required = {
            "hek_environment_probe",
            "hek_skill_read",
            "hek_project_inspect",
            "hek_project_check",
            "hek_onboarding_detect",
            "hek_onboarding_check",
            "hek_onboarding_plan_preview",
            "hek_onboarding_state_show",
            "hek_onboarding_state_begin",
            "hek_onboarding_state_set",
            "hek_upgrade_plan",
            "hek_upgrade_apply",
            "hek_repair_apply",
            "hek_workspace_guard",
            "hek_gates_catalog",
            "hek_gates_status",
            "hek_gates_run",
            "hek_lifecycle_status",
            "hek_lifecycle_changes",
            "hek_lifecycle_change",
            "hek_lifecycle_evidence",
            "hek_lifecycle_check_phase",
            "hek_requirement_overview",
            "hek_requirement_propose",
            "hek_requirement_validate",
            "hek_requirement_check_phase",
            "hek_requirement_run_gates",
            "hek_requirement_archive",
            "hek_workspace_status",
            "hek_workspace_board",
            "hek_workspace_guard",
            "hek_ask_user",
            "hek_agent_reply",
            "hek_desktop_request_install",
            "hek_desktop_request_approval",
            "hek_desktop_request_status",
            "hek_desktop_request_list",
            "hek_desktop_request_cancel",
            "hek_approval_list",
            "hek_receipts_list",
            "hek_operations_list",
        }
        self.assertTrue(required.issubset(names), required - names)
        # Desktop-GUI-only write operations must never be exposed as tools.
        self.assertNotIn("hek_onboarding_apply", names)
        self.assertNotIn("hek_approval_apply", names)
        self.assertNotIn("hek_requirement_create", names)
        for tool in tools:
            self.assertEqual(tool["inputSchema"]["type"], "object")
            self.assertTrue(tool["description"])
            self.assertIsInstance(tool["inputSchema"]["properties"], dict)
        with self.assertRaises(UnknownTool):
            call_tool("hek_onboarding_apply", {})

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
        self.assertEqual(uris - {GUIDE_URI}, expected_skill_uris)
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
            self.assertEqual(data["version"], "2.2.0")
            self.assertEqual(set(data["files"]), set(engineering_skill_files()))
            self.assertIn("hek_skill_read", data["content"])
            reference = call_tool("hek_skill_read", {"path": "references/backend.md"})
            self.assertEqual(reference["status"], "ok")
            self.assertEqual(reference["data"]["path"], "references/backend.md")
            self.assertIn("Backend Profile", reference["data"]["content"])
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

    def test_plan_preview_is_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "preview-repo")
            envelope = call_tool(
                "hek_onboarding_plan_preview",
                {"path": str(root), "agent": "claude", "tier": 2},
            )
            self.assertEqual(envelope["status"], "preview")
            self.assertFalse(envelope["data"]["writes"])
            self.assertTrue(envelope["data"]["plan"]["plan_id"])
            self.assertFalse((root / ".hek").exists())
            # Desktop-only apply is not reachable through MCP.
            blocked = call_tool(
                "hek_onboarding_plan_preview",
                {"path": str(root), "mode": "mystery"},
            )
            self.assertEqual(blocked["status"], "error")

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

    def test_upgrade_plan_and_confirmed_apply(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "upgrade-repo"
            outcome = init_project(
                root,
                unit_id="upgrade-repo",
                workspace_id="ws-upgrade",
                commit=True,
            )
            self.assertEqual(outcome.get("status"), "ok")
            (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
            commit_all(root, "old version")
            planned = call_tool("hek_upgrade_plan", {"path": str(root), "mode": "upgrade"})
            self.assertEqual(planned["status"], "preview", planned.get("errors"))
            plan_id = planned["data"]["plan_id"]
            self.assertTrue(plan_id)
            denied = call_tool(
                "hek_upgrade_apply",
                {"path": str(root), "plan_id": plan_id, "mode": "upgrade", "confirm": False},
            )
            self.assertEqual(denied["status"], "blocked")
            self.assertEqual(denied["error_code"], "confirmation.required")
            self.assertEqual((root / ".hek" / "VERSION").read_text(encoding="utf-8").strip(), "2.0.0")
            applied = call_tool(
                "hek_upgrade_apply",
                {"path": str(root), "plan_id": plan_id, "mode": "upgrade", "confirm": True},
            )
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            self.assertEqual(
                (root / ".hek" / "VERSION").read_text(encoding="utf-8").strip(),
                KIT_VERSION,
            )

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
            listed = call_tool("hek_lifecycle_changes", {"path": str(root)})
            self.assertEqual(listed["status"], "ok")
            self.assertTrue(
                any(item["change_id"] == "feature-mcp" for item in listed["data"]["changes"])
            )
            phase = call_tool(
                "hek_lifecycle_check_phase",
                {"path": str(root), "change_id": "feature-mcp", "phase": "DESIGN"},
            )
            self.assertEqual(phase["status"], "ok")
            catalog = call_tool("hek_gates_catalog", {"group": "common"})
            self.assertEqual(catalog["status"], "ok")
            explain = call_tool("hek_gates_explain", {"gate_id": "common.sdd-quality"})
            self.assertEqual(explain["status"], "ok")
            status = call_tool("hek_gates_status", {"path": str(root)})
            self.assertEqual(status["status"], "ok")
            receipts = call_tool("hek_receipts_list", {"path": str(root)})
            self.assertEqual(receipts["status"], "ok")

    def test_gates_tools_accept_optional_workspace_id(self) -> None:
        tools = {item["name"]: item for item in list_tools()}
        for name in ("hek_gates_status", "hek_gates_run"):
            schema = tools[name]["inputSchema"]
            self.assertIn("workspace_id", schema["properties"])
            self.assertNotIn("workspace_id", schema.get("required", []))
        # MCP still exposes no gate configuration write tools.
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
            with_ws = call_tool("hek_gates_status", {"path": str(root), "workspace_id": "ws-mcp"})
            self.assertEqual(with_ws["status"], "ok")
            self.assertIn("workspace_config_digest", with_ws["data"])
            plain = call_tool("hek_gates_status", {"path": str(root)})
            self.assertEqual(plain["status"], "ok")
            self.assertNotIn("workspace_config_digest", plain["data"])
            run = call_tool(
                "hek_gates_run",
                {"path": str(root), "stage": "review", "tier": "fast", "workspace_id": "ws-mcp"},
            )
            self.assertIn(run["status"], ("ok", "blocked", "passed", "passed_with_warnings"))


if __name__ == "__main__":
    unittest.main()
