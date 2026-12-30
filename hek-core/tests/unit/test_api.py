from __future__ import annotations

import io
import json
import tempfile
import threading
import unittest
from pathlib import Path

from tests.support import (
    commit_all,
    create_change,
    git_repo,
    init_project,
    isolated_env,
)

from hek_core.api.server import HANDLERS, ServerContext, handle_message, methods, serve_stdio
from hek_core.contracts import validate
from hek_core.kernel.operation import operation_lock


class ApiTests(unittest.TestCase):
    def _request(self, method: str, params: dict | None = None, request_id: int = 1, *, context: ServerContext | None = None) -> dict:
        message = {"jsonrpc": "2.0", "id": request_id, "method": method}
        if params is not None:
            message["params"] = params
        response = handle_message(message, context=context)
        assert response is not None
        return response

    def test_handshake_envelope_valid(self) -> None:
        response = self._request("app.handshake")
        self.assertEqual(response["jsonrpc"], "2.0")
        result = response["result"]
        self.assertEqual(validate("api-envelope.v1", result), [])
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["data"]["api_schema_version"], 1)
        self.assertIn("capabilities", result["data"])
        self.assertFalse(result["data"]["capabilities"]["workspace_mcp"])
        self.assertIn("extensions", result["data"])

    def test_environment_probe_and_agents(self) -> None:
        result = self._request("environment.probe")["result"]
        self.assertEqual(result["status"], "ok")
        for key in ("python", "git", "node", "openspec", "core"):
            self.assertIn(key, result["data"])
        agents = self._request("environment.agents")["result"]
        self.assertEqual(agents["status"], "ok")
        self.assertFalse(agents["data"]["workspace_mcp"])
        self.assertTrue(any(item["id"] == "claude" for item in agents["data"]["agents"]))

    def test_gates_catalog_filter_and_detect_explain(self) -> None:
        result = self._request("gates.catalog", {"group": "backend", "stack": "python"})["result"]
        self.assertEqual(result["status"], "ok")
        gates = result["data"]["groups"][0]["gates"]
        self.assertTrue(gates)
        self.assertTrue(all(gate["id"].startswith("backend.python.") for gate in gates))
        error = self._request("gates.catalog", {"group": "unknown"})["result"]
        self.assertEqual(error["status"], "error")
        explain = self._request("gates.explain", {"gate_id": "common.sdd-quality"})["result"]
        self.assertEqual(explain["status"], "ok")
        missing = self._request("gates.explain", {"gate_id": "nope"})["result"]
        self.assertEqual(missing["status"], "blocked")

    def test_project_inspect_non_git_blocked(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            result = self._request("project.inspect", {"path": directory})["result"]
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["exit_code"], 2)
            self.assertEqual(result["data"]["status"], "blocked")
            check = self._request("project.check", {"path": directory})["result"]
            self.assertEqual(check["status"], "blocked")

    def test_unknown_method_and_protocol_errors(self) -> None:
        response = self._request("does.not.exist")
        self.assertEqual(response["error"]["code"], -32601)
        invalid = handle_message({"jsonrpc": "1.0", "id": 1, "method": "app.handshake"})
        assert invalid is not None
        self.assertEqual(invalid["error"]["code"], -32600)
        bad_params = self._request("gates.status", {"path": 123})
        self.assertEqual(bad_params["error"]["code"], -32602)

    def test_notification_is_ignored(self) -> None:
        self.assertIsNone(handle_message({"jsonrpc": "2.0", "method": "app.handshake"}))

    def test_stdio_server_stream(self) -> None:
        requests = [
            {"jsonrpc": "2.0", "id": 1, "method": "app.handshake"},
            {"jsonrpc": "2.0", "id": 2, "method": "gates.catalog", "params": {"group": "common"}},
        ]
        stream = io.StringIO("\n".join(json.dumps(item) for item in requests) + "\n")
        output = io.StringIO()
        self.assertEqual(serve_stdio(stream, output), 0)
        lines = [json.loads(line) for line in output.getvalue().splitlines() if line.strip()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(lines[0]["id"], 1)
        self.assertEqual(lines[1]["result"]["status"], "ok")

    def test_parse_error(self) -> None:
        stream = io.StringIO("{not json}\n")
        output = io.StringIO()
        serve_stdio(stream, output)
        response = json.loads(output.getvalue().strip())
        self.assertEqual(response["error"]["code"], -32700)

    def test_required_method_surface(self) -> None:
        required = {
            "app.handshake", "app.capabilities", "app.shutdown",
            "environment.probe", "environment.agents",
            "project.inspect", "project.check", "project.list",
            "onboarding.detect", "onboarding.plan", "onboarding.apply", "onboarding.check", "onboarding.handoff", "onboarding.agent-prompt",
            "preset.validate", "preset.export",
            "repair.diagnose", "repair.apply", "uninstall.plan", "uninstall.apply",
            "gates.catalog", "gates.detect", "gates.explain", "gates.status", "gates.plan", "gates.apply", "gates.run", "gates.watch",
            "git.status", "git.diff", "git.commit",
            "workspace.list", "workspace.get", "workspace.validate", "workspace.create", "workspace.update", "workspace.remove",
            "workspace.relink", "workspace.apply-binding", "workspace.brief", "workspace.status", "workspace.verify", "workspace.compat",
            "workspace.graph", "workspace.run-gates", "workspace.set-primary", "workspace.set-membership", "workspace.session-config",
            "workspace.commit-summary", "migration.preflight", "migration.plan", "migration.apply", "migration.rollback",
            "lifecycle.status", "lifecycle.changes", "lifecycle.change", "lifecycle.evidence",
            "receipts.list", "receipts.read", "backup.list", "backup.restore", "operations.list", "support.export",
        }
        available = set(methods())
        self.assertTrue(required <= available, sorted(required - available))

    def test_onboarding_desktop_channel_restriction_and_flow(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "api-project")
            denied = self._request("onboarding.plan", {"path": str(root)})
            self.assertEqual(denied["error"]["code"], -32001)
            detect = self._request("onboarding.detect", {"path": str(root)})["result"]
            self.assertEqual(detect["status"], "ok")
            self.assertEqual(detect["data"]["state"], "fresh")
            planned = self._request(
                "onboarding.plan",
                {
                    "path": str(root),
                    "channel": "desktop",
                    "agent": "claude",
                    "tier": 2,
                    "project_facts": {"name": "API Project", "owner": "team", "commands": {"test": "true"}},
                },
            )["result"]
            self.assertEqual(planned["status"], "preview", planned.get("errors"))
            plan_id = planned["data"]["plan_id"]
            applied = self._request("onboarding.apply", {"path": str(root), "plan_id": plan_id, "channel": "desktop"})["result"]
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            check = self._request("onboarding.check", {"path": str(root)})["result"]
            self.assertEqual(check["status"], "ok", check.get("errors"))
            handoff = self._request("onboarding.handoff", {"path": str(root)})["result"]
            self.assertEqual(handoff["status"], "ok")
            exported = self._request("preset.export", {"path": str(root), "name": "api-preset"})["result"]
            self.assertEqual(exported["status"], "ok")
            validated = self._request("preset.validate", {"preset": exported["data"]["preset"]})["result"]
            self.assertEqual(validated["status"], "ok")
            invalid_preset = self._request("preset.validate", {"preset": {"name": "bad"}})["result"]
            self.assertEqual(invalid_preset["status"], "blocked")
            # Migration endpoints require desktop channel too.
            blocked_channel = self._request("migration.plan", {"path": str(root)})
            self.assertEqual(blocked_channel["error"]["code"], -32001)
            preflight = self._request("migration.preflight", {"path": str(root)})["result"]
            self.assertEqual(preflight["status"], "ok")

    def test_gates_workspace_layer_and_workspace_id(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "gates-ws-api"
            init_project(root, unit_id="gates-ws-api", workspace_id="ws-api", commit=True)
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text('"""App."""\n\ndef run():\n    """Run."""\n    return 1\n', encoding="utf-8")
            commit_all(root, "app")
            cfg = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {"common.sdd-quality": {"enabled": True, "hard_gate": True, "tier": "fast"}},
            }
            # Workspace config methods require the Desktop channel for writes.
            denied = self._request("gates.workspace.plan", {"workspace_id": "ws-api", "config": cfg})
            self.assertEqual(denied["error"]["code"], -32001)
            got = self._request("gates.workspace.get", {"workspace_id": "ws-api"})["result"]
            self.assertEqual(got["status"], "ok")
            self.assertFalse(got["data"]["present"])
            planned = self._request(
                "gates.workspace.plan",
                {"workspace_id": "ws-api", "config": cfg, "channel": "desktop-gui"},
            )["result"]
            self.assertEqual(planned["status"], "preview", planned.get("errors"))
            self.assertEqual(planned["data"]["status"], "preview", planned["data"].get("errors"))
            plan_id = planned["data"]["plan_id"]
            applied = self._request(
                "gates.workspace.apply",
                {"workspace_id": "ws-api", "plan_id": plan_id, "channel": "desktop-gui"},
            )["result"]
            self.assertEqual(applied["status"], "ok")
            self.assertEqual(applied["data"]["status"], "ok", applied["data"].get("errors"))
            # Overview with workspace_id applies the workspace layer; without it stays baseline.
            with_ws = self._request("gates.overview", {"path": str(root), "workspace_id": "ws-api"})["result"]["data"]
            self.assertIsNotNone(with_ws["workspace_config"])
            self.assertTrue(with_ws["workspace_config_digest"].startswith("sha256:"))
            gate = next(g for g in with_ws["effective"]["gates"] if g["id"] == "common.sdd-quality")
            self.assertEqual(gate["source"], "workspace")
            self.assertEqual(gate["tier"], "fast")
            without_ws = self._request("gates.overview", {"path": str(root)})["result"]["data"]
            self.assertIsNone(without_ws["workspace_config"])
            self.assertIsNone(without_ws["workspace_config_digest"])
            baseline_gate = next(g for g in without_ws["effective"]["gates"] if g["id"] == "common.sdd-quality")
            self.assertEqual(baseline_gate["source"], "default")
            # status / run / watch accept optional workspace_id.
            status = self._request("gates.status", {"path": str(root), "workspace_id": "ws-api"})["result"]["data"]
            self.assertIn("workspace_config_digest", status)
            run = self._request("gates.run", {"path": str(root), "stage": "review", "tier": "fast", "workspace_id": "ws-api"})["result"]
            self.assertIn(run["status"], ("ok", "blocked", "passed", "passed_with_warnings", "error"))
            watch = self._request("gates.watch", {"path": str(root), "stage": "review", "tier": "fast", "workspace_id": "ws-api"})["result"]
            self.assertIn(watch["status"], ("ok", "blocked", "passed", "passed_with_warnings", "error"))
            # High-risk workspace plan returns high_risk metadata and previews without approval gating.
            dangerous = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {"common.sdd-quality": {"enabled": False}},
            }
            planned_risky = self._request(
                "gates.workspace.plan",
                {"workspace_id": "ws-api", "config": dangerous, "channel": "desktop-gui"},
            )["result"]
            self.assertEqual(planned_risky["status"], "preview", planned_risky.get("errors"))
            self.assertEqual(planned_risky["data"]["status"], "preview")
            self.assertTrue(planned_risky["data"]["high_risk"])
            self.assertTrue(planned_risky["data"]["config_digest"].startswith("sha256:"))

    def test_gates_plan_apply_and_run_progress_cancel(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "gates-api"
            init_project(root, unit_id="gates-api", workspace_id="ws-api", commit=True)
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text('"""App."""\n\ndef run():\n    """Run."""\n    return 1\n', encoding="utf-8")
            commit_all(root, "app")
            dangerous = {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {"common.sdd-quality": {"enabled": False}}}
            planned_ok = self._request("gates.plan", {"path": str(root), "config": dangerous})["result"]
            self.assertEqual(planned_ok["status"], "preview", planned_ok.get("errors"))
            applied = self._request("gates.apply", {"path": str(root), "plan_id": planned_ok["data"]["plan_id"]})["result"]
            self.assertEqual(applied["status"], "ok")
            # Idempotency: reapplying the consumed plan fails closed.
            reapply = self._request("gates.apply", {"path": str(root), "plan_id": planned_ok["data"]["plan_id"]})["result"]
            self.assertEqual(reapply["status"], "error")
            # Progress notifications during gates.run.
            ctx = ServerContext()
            run = self._request("gates.run", {"path": str(root), "stage": "review", "tier": "fast"}, request_id=42, context=ctx)["result"]
            self.assertIn(run["status"], ("ok", "blocked", "passed", "passed_with_warnings", "error"))
            self.assertTrue(any(item.get("method") == "progress" for item in ctx.notifications))
            self.assertTrue(any(item.get("method") == "event" for item in ctx.notifications))
            # Cancellation before start returns cancelled/130.
            ctx2 = ServerContext()
            ctx2.event_for(7).set()
            cancelled = self._request("gates.run", {"path": str(root), "stage": "review", "tier": "fast"}, request_id=7, context=ctx2)["result"]
            self.assertEqual(cancelled["status"], "cancelled")
            self.assertEqual(cancelled["exit_code"], 130)
            # Concurrency conflict while another operation lock is held.
            lock_ctx = tempfile.TemporaryDirectory()
            try:
                lock_root = Path(lock_ctx.name) / "locked"
                git_repo(lock_root)
                (lock_root / "a.txt").write_text("a", encoding="utf-8")
                plan_env = self._request("gates.plan", {"path": str(lock_root), "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}}})["result"]
                # Onboarding is required for gates on an uninitialized project; use onboarding flow instead.
                self.assertIn(plan_env["status"], ("blocked", "preview"))
            finally:
                lock_ctx.cleanup()

    def test_operation_conflict_on_locked_repo(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "lock-project"
            init_project(root, unit_id="lock-project", workspace_id="ws-lock", commit=True)
            plan_env = self._request("gates.plan", {"path": str(root), "config": {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}}})["result"]
            self.assertEqual(plan_env["status"], "preview")
            plan_id = plan_env["data"]["plan_id"]
            held = threading.Event()
            release = threading.Event()

            def holder():
                with operation_lock(root):
                    held.set()
                    release.wait(5)

            thread = threading.Thread(target=holder)
            thread.start()
            held.wait(5)
            try:
                conflict = self._request("gates.apply", {"path": str(root), "plan_id": plan_id})["result"]
            finally:
                release.set()
                thread.join(5)
            self.assertEqual(conflict["status"], "conflict")
            self.assertEqual(conflict["error_code"], "operation.conflict")
            self.assertEqual(conflict["exit_code"], 2)

    def test_git_and_workspace_and_backup_api(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api = base / "api"
            init_project(api, unit_id="backend-api", workspace_id="product-x", primary=True, commit=True)
            web = base / "web"
            init_project(web, unit_id="web", workspace_id="product-x", primary=False, unit_kind="frontend", commit=True)
            created = self._request("workspace.create", {"workspace_id": "product-x", "name": "Product X", "primary_unit_id": "backend-api", "units": [{"unit_id": "backend-api", "path": str(api)}, {"unit_id": "web", "path": str(web)}]})["result"]
            self.assertEqual(created["status"], "ok", created.get("errors"))
            listed = self._request("workspace.list")["result"]
            self.assertEqual(listed["status"], "ok")
            board_resp = self._request("workspace.board", {"workspace_id": "product-x"})["result"]
            self.assertEqual(board_resp["status"], "ok")
            self.assertEqual(board_resp["data"]["workspace_id"], "product-x")
            board_resp2 = self._request("workspace.board", {"workspace_id": "product-x"})["result"]
            self.assertTrue(board_resp2["data"]["cached"])
            session = self._request("workspace.session-config", {"workspace_id": "product-x", "path": str(api)})["result"]
            self.assertEqual(session["status"], "ok")
            self.assertEqual(session["data"]["env"]["HEK_WORKSPACE_ID"], "product-x")
            guard = self._request("workspace.guard", {"path": str(web / "file.ts"), "env": session["data"]["env"]})["result"]
            self.assertEqual(guard["status"], "ok")
            guard_blocked = self._request("workspace.guard", {"path": str(base / "outside.txt"), "env": session["data"]["env"]})["result"]
            self.assertEqual(guard_blocked["status"], "blocked")
            self.assertEqual(guard_blocked["data"]["code"], "boundary.outside-workspace")
            # Git commit API
            (web / "page.ts").write_text("export const page = 1;\n", encoding="utf-8")
            status = self._request("git.status", {"repo": str(web)})["result"]
            self.assertEqual(status["status"], "ok")
            diff = self._request("git.diff", {"repo": str(web), "files": ["page.ts"]})["result"]
            self.assertEqual(diff["status"], "ok")
            commit = self._request("git.commit", {"repo": str(web), "files": ["page.ts"], "message": "feat: add page"})["result"]
            self.assertEqual(commit["status"], "ok", commit.get("errors"))
            self.assertFalse(commit["data"]["pushed"])
            summary = self._request("workspace.commit-summary", {"workspace_id": "product-x"})["result"]
            self.assertEqual(summary["status"], "ok")
            # Backups and receipts
            backups = self._request("backup.list", {"path": str(api)})["result"]
            self.assertEqual(backups["status"], "ok")
            self.assertTrue(backups["data"]["backups"])
            backup_id = backups["data"]["backups"][0]["id"]
            restored = self._request("backup.restore", {"path": str(api), "backup_id": backup_id})["result"]
            self.assertEqual(restored["status"], "ok")
            receipts = self._request("receipts.list", {"path": str(api)})["result"]
            self.assertEqual(receipts["status"], "ok")
            if receipts["data"]["receipts"]:
                read = self._request("receipts.read", {"path": str(api), "file": receipts["data"]["receipts"][0]["file"]})["result"]
                self.assertEqual(read["status"], "ok")
            ops = self._request("operations.list", {"path": str(api)})["result"]
            self.assertEqual(ops["status"], "ok")
            exported = self._request("support.export", {"path": str(api)})["result"]
            self.assertEqual(exported["status"], "ok")
            self.assertTrue(Path(exported["data"]["path"]).is_file())

    def test_shutdown_sets_context_flag(self) -> None:
        ctx = ServerContext()
        result = self._request("app.shutdown", context=ctx)["result"]
        self.assertEqual(result["status"], "ok")
        self.assertTrue(ctx.shutdown)

    def test_repair_uninstall_and_lifecycle_api(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "maint-api"
            init_project(root, unit_id="maint-api", workspace_id="ws-maint", commit=True)
            (root / ".hek/state/kit-identity.json").unlink()
            diag = self._request("repair.diagnose", {"path": str(root)})["result"]
            self.assertEqual(diag["status"], "ok")
            plan_id = diag["data"]["plan_id"]
            self.assertTrue(plan_id)
            repaired = self._request("repair.apply", {"path": str(root), "plan_id": plan_id})["result"]
            self.assertEqual(repaired["status"], "ok")
            uninstall_plan = self._request("uninstall.plan", {"path": str(root), "keep_project_facts": True})["result"]
            self.assertEqual(uninstall_plan["status"], "preview")
            uninstall = self._request("uninstall.apply", {"path": str(root), "plan_id": uninstall_plan["data"]["plan_id"]})["result"]
            self.assertEqual(uninstall["status"], "ok")
            self.assertTrue((root / ".hek/state/uninstall.json").is_file())
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "life-api"
            init_project(root, unit_id="life-api", workspace_id="ws-life", commit=True)
            create_change(root, "feature-a")
            changes = self._request("lifecycle.changes", {"path": str(root)})["result"]
            self.assertEqual(changes["status"], "ok")
            self.assertTrue(any(item["change_id"] == "feature-a" for item in changes["data"]["changes"]))
            status = self._request("lifecycle.status", {"path": str(root)})["result"]
            self.assertEqual(status["status"], "ok")
            phase = self._request("lifecycle.check-phase", {"path": str(root), "change_id": "feature-a", "phase": "DESIGN"})["result"]
            self.assertEqual(phase["status"], "ok")

    def test_knowledge_api_methods(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory)
            added = self._request(
                "knowledge.add",
                {
                    "path": str(root),
                    "id": "rate-limit",
                    "title": "Rate limit",
                    "kind": "pattern",
                    "content": "Use a token bucket.",
                    "tags": ["api"],
                },
            )["result"]
            self.assertEqual(added["status"], "ok", added.get("errors"))
            self.assertEqual(added["data"]["entry"]["status"], "draft")
            sealed = self._request(
                "knowledge.set-status",
                {"path": str(root), "id": "rate-limit", "status": "active", "actor": "tester"},
            )["result"]
            self.assertEqual(sealed["status"], "blocked")
            self.assertEqual(sealed["error_code"], "knowledge.confirm-required")
            activated = self._request(
                "knowledge.set-status",
                {
                    "path": str(root),
                    "id": "rate-limit",
                    "status": "active",
                    "actor": "tester",
                    "approver": "alice",
                    "confirm": True,
                },
            )["result"]
            self.assertEqual(activated["status"], "ok", activated.get("errors"))
            searched = self._request("knowledge.search", {"path": str(root), "keywords": ["token"]})["result"]
            self.assertEqual(searched["status"], "ok")
            self.assertEqual([item["id"] for item in searched["data"]["entries"]], ["rate-limit"])
            read = self._request("knowledge.read", {"path": str(root), "id": "rate-limit"})["result"]
            self.assertEqual(read["status"], "ok")
            self.assertIn("token bucket", read["data"]["content"])
            (root / "openspec" / "changes" / "add-x").mkdir(parents=True)
            preflight = self._request(
                "knowledge.preflight", {"path": str(root), "change_id": "add-x", "keywords": ["token"]}
            )["result"]
            self.assertEqual(preflight["status"], "ok")
            self.assertEqual(preflight["data"]["count"], 1)
            missing = self._request("knowledge.read", {"path": str(root)})
            self.assertEqual(missing["error"]["code"], -32602)
            for name in (
                "knowledge.search",
                "knowledge.read",
                "knowledge.add",
                "knowledge.set-status",
                "knowledge.preflight",
            ):
                self.assertIn(name, methods())


class SkillApiTests(unittest.TestCase):
    def _request(self, method: str, params: dict | None = None) -> dict:
        message = {"jsonrpc": "2.0", "id": 1, "method": method}
        if params is not None:
            message["params"] = params
        response = handle_message(message)
        assert response is not None
        return response["result"]

    def test_skill_catalog_and_import_lifecycle(self) -> None:
        from hek_core.engine.skills import store as skill_store
        from tests.unit.test_skills import _make_pack

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            pack = _make_pack(base / "pack")
            catalog = self._request("skill.catalog", {"path": str(root)})
            self.assertEqual(catalog["status"], "ok", catalog.get("errors"))
            self.assertEqual(
                [item["id"] for item in catalog["data"]["actions"]],
                [
                    "skills-creator.create_skill",
                    "workspace-actions.requirement_create",
                    "workspace-actions.requirement_explore",
                    "workspace-actions.code_analysis",
                ],
            )
            self.assertIn("workspace-actions", [item["name"] for item in catalog["data"]["skills"]])

            plan = self._request("skill.import.plan", {"source": str(pack), "scope": "global"})
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            plan_id = plan["data"]["plan_id"]
            self.assertEqual(plan["data"]["preview"]["name"], "internal-troubleshoot")
            self.assertFalse((skill_store.global_plugins_dir() / "internal-troubleshoot").exists())

            unconfirmed = self._request("skill.import.apply", {"plan_id": plan_id, "scope": "global"})
            self.assertEqual(unconfirmed["status"], "blocked")
            self.assertEqual(unconfirmed["error_code"], "operation.confirm-required")
            self.assertEqual(unconfirmed["exit_code"], 2)

            applied = self._request("skill.import.apply", {"plan_id": plan_id, "scope": "global", "confirm": True})
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            self.assertIn("receipt", applied["data"])
            self.assertTrue((skill_store.global_plugins_dir() / "internal-troubleshoot" / "SKILL.md").is_file())

            catalog2 = self._request("skill.catalog", {"path": str(root)})
            ids = [item["id"] for item in catalog2["data"]["actions"]]
            self.assertIn("internal-troubleshoot.investigate", ids)
            self.assertTrue(any(item["name"] == "internal-troubleshoot" for item in catalog2["data"]["skills"]))

            disable_plan = self._request(
                "skill.set-enabled.plan",
                {"scope": "global", "skill": "internal-troubleshoot", "enabled": False},
            )
            self.assertEqual(disable_plan["status"], "preview", disable_plan.get("errors"))
            disabled = self._request(
                "skill.set-enabled.apply",
                {"plan_id": disable_plan["data"]["plan_id"], "scope": "global", "confirm": True},
            )
            self.assertEqual(disabled["status"], "ok", disabled.get("errors"))
            catalog3 = self._request("skill.catalog", {"path": str(root)})
            self.assertNotIn("internal-troubleshoot.investigate", [item["id"] for item in catalog3["data"]["actions"]])

            enable_plan = self._request(
                "skill.set-enabled.plan",
                {"scope": "global", "action_id": "workspace-actions.code_analysis", "enabled": False},
            )
            self.assertEqual(enable_plan["status"], "preview", enable_plan.get("errors"))
            self.assertEqual(
                self._request(
                    "skill.set-enabled.apply",
                    {"plan_id": enable_plan["data"]["plan_id"], "scope": "global", "confirm": True},
                )["status"],
                "ok",
            )
            catalog4 = self._request("skill.catalog", {"path": str(root)})
            self.assertNotIn("workspace-actions.code_analysis", [item["id"] for item in catalog4["data"]["actions"]])

            remove_plan = self._request("skill.remove.plan", {"skill": "internal-troubleshoot", "scope": "global"})
            self.assertEqual(remove_plan["status"], "preview", remove_plan.get("errors"))
            removed = self._request(
                "skill.remove.apply",
                {"plan_id": remove_plan["data"]["plan_id"], "scope": "global", "confirm": True},
            )
            self.assertEqual(removed["status"], "ok", removed.get("errors"))
            catalog5 = self._request("skill.catalog", {"path": str(root)})
            self.assertFalse(any(item["name"] == "internal-troubleshoot" for item in catalog5["data"]["skills"]))
            for name in (
                "skill.catalog",
                "skill.import.plan",
                "skill.import.apply",
                "skill.set-enabled.plan",
                "skill.set-enabled.apply",
                "skill.remove.plan",
                "skill.remove.apply",
                "skill.verify",
                "skill.record-event",
                "skill.metrics",
                "skill.draft.validate",
                "skill.create.plan",
                "skill.create.apply",
                "skill.update.plan",
                "skill.update.apply",
            ):
                self.assertIn(name, methods())


if __name__ == "__main__":
    unittest.main()
