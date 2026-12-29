from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support import commit_all, git_repo, init_project, isolated_env

from hek_core.adapters.agents.registry import (
    AGENTS,
    MANAGED_AGENT_IDS,
    capabilities_for,
    find_agent,
    launch_argv,
    managed_agents,
)
from hek_core.api.server import handle_message
from hek_core.engine import desktop_requests as dr
from hek_core.engine.agent_management import (
    analyze_agents,
    apply_normalize,
    detect_drift,
    plan_normalize,
)
from hek_core.engine.agent_management.orchestrator import (
    DriftOrchestrator,
    dispatch_drift,
    reset_default_orchestrator,
)
from hek_core.engine.events import read_events
from hek_core.mcp import call_tool, handle_mcp_message, list_tools


def _api(method: str, params: dict | None = None) -> dict:
    message: dict = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        message["params"] = params
    response = handle_message(message)
    assert response is not None
    return response


def _init_claude(root: Path, *, name: str = "Agent Norm") -> None:
    outcome = init_project(
        root,
        unit_id="agent-norm",
        agent="claude",
        facts={
            "name": name,
            "owner": "team",
            "commands": {"test": "true"},
            "stack": ["python"],
        },
        commit=True,
    )
    if outcome.get("status") != "ok":
        raise AssertionError(outcome)


class AgentDescriptorTests(unittest.TestCase):
    def test_managed_descriptors_and_capabilities(self) -> None:
        self.assertEqual(
            MANAGED_AGENT_IDS,
            ("claude", "codex", "opencode", "cursor", "gemini"),
        )
        self.assertEqual([spec.id for spec in managed_agents()], list(MANAGED_AGENT_IDS))
        workbuddy = find_agent("work-buddy")
        self.assertIsNotNone(workbuddy)
        self.assertFalse(workbuddy.managed)
        self.assertFalse(find_agent("trae work").managed)
        claude = find_agent("claude")
        self.assertTrue(claude.managed)
        self.assertEqual(claude.mcp_path, ".mcp.json")
        self.assertEqual(capabilities_for(claude)["hooks"]["mode"], "native")
        for agent_id in ("codex", "opencode", "cursor", "gemini"):
            spec = find_agent(agent_id)
            self.assertTrue(spec.managed)
            self.assertEqual(capabilities_for(spec)["hooks"]["mode"], "unsupported")
            self.assertNotIn("path", capabilities_for(spec)["hooks"])
            self.assertIn("path", capabilities_for(spec)["mcp"])

    def test_launch_recipes_match_platforms(self) -> None:
        self.assertEqual(launch_argv("claude", "hi", "/p"), ["claude", "hi"])
        self.assertEqual(launch_argv("opencode", "hi", "/p"), ["opencode", "run", "hi"])
        self.assertEqual(launch_argv("cursor", "hi", "/p"), ["cursor", "hi"])
        self.assertEqual(launch_argv("cursor", "", "/p"), ["cursor", "/p"])
        self.assertIsNone(launch_argv("workbuddy", "hi", "/p"))
        self.assertIsNone(launch_argv("unknown", "hi", "/p"))

    def test_environment_agents_exposes_descriptors(self) -> None:
        response = _api("environment.agents")
        result = response["result"]
        self.assertEqual(result["status"], "ok")
        entries = {item["id"]: item for item in result["data"]["agents"]}
        self.assertTrue(entries["claude"]["managed"])
        self.assertFalse(entries["workbuddy"]["managed"])
        self.assertEqual(entries["claude"]["capabilities"]["hooks"]["mode"], "native")
        self.assertEqual(entries["codex"]["launch"]["mode"], "prompt")
        self.assertIn("available", entries["claude"])
        self.assertEqual(entries["claude"]["root_file"], "CLAUDE.md")


class AgentDriftTests(unittest.TestCase):
    def test_multi_agent_shared_root_dedup_and_fingerprint(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "shared-root")
            drift = detect_drift(root, ["codex", "opencode"])
            self.assertEqual(drift["status"], "ok")
            self.assertTrue(drift["has_repairable_drift"])
            targets = [item["target"] for item in drift["actions_summary"]]
            self.assertEqual(targets.count("AGENTS.md"), 1)
            self.assertIn(".agents/skills/openspec-explore/SKILL.md", targets)
            self.assertIn(".opencode/skills/openspec-explore/SKILL.md", targets)
            self.assertIn(".codex/config.toml", targets)
            self.assertIn("opencode.json", targets)
            again = detect_drift(root, ["codex", "opencode"])
            self.assertEqual(drift["fingerprint"], again["fingerprint"])

    def test_unmarked_root_entry_preserved_and_invalid_config_manual(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "preserve")
            _init_claude(root)
            user_agents = root / "AGENTS.md"
            user_agents.write_text("# My own agent notes\n", encoding="utf-8")
            (root / ".codex").mkdir()
            (root / ".codex" / "config.toml").write_text("[mcp_servers.other]\ncommand = \"x\"\n", encoding="utf-8")
            drift = detect_drift(root)
            self.assertIn("AGENTS.md", drift["preserved"])
            self.assertNotIn("AGENTS.md", [item["target"] for item in drift["actions_summary"]])
            self.assertIn("codex", [item["id"] for item in drift["agents"]])
            (root / ".mcp.json").write_text("{not json", encoding="utf-8")
            invalid = detect_drift(root)
            mcp_findings = [
                item
                for item in invalid["findings"]
                if item["agent"] == "claude" and item["category"] == "mcp"
            ]
            self.assertEqual(len(mcp_findings), 1)
            self.assertEqual(mcp_findings[0]["status"], "manual")
            self.assertEqual(mcp_findings[0]["code"], "onboarding.mcp-invalid")
            self.assertNotIn(".mcp.json", [item["target"] for item in invalid["actions_summary"]])
            self.assertEqual((root / ".mcp.json").read_text(encoding="utf-8"), "{not json")

    def test_evidence_free_agents_not_detected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "evidence-only")
            _init_claude(root)
            drift = detect_drift(root)
            self.assertEqual([item["id"] for item in drift["agents"]], ["claude"])
            self.assertTrue(drift["up_to_date"], drift["findings"])

    def test_unsupported_agents_fail_closed_without_actions(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "unsupported")
            for agent_id in ("workbuddy", "trae-work", "unknown"):
                drift = detect_drift(root, [agent_id])
                self.assertEqual(drift["status"], "blocked", agent_id)
                self.assertEqual(drift["error_code"], "agent.unsupported")
                self.assertEqual(drift["actions_summary"], [])
                self.assertIn("agent.unsupported", [item["code"] for item in drift["findings"]])
            analysis = analyze_agents(root, ["codex"])
            self.assertFalse(any(item["category"] == "hooks" for item in analysis["findings"]))
            self.assertFalse(any(item["category"] == "hooks" for item in analysis["files"]))

    def test_legacy_skill_cleanup_and_hooks_only_for_claude(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "legacy-copy")
            legacy = root / ".claude" / "skills" / "engineering"
            legacy.mkdir(parents=True)
            (legacy / "SKILL.md").write_text("# old\n", encoding="utf-8")
            analysis = analyze_agents(root, ["claude", "codex"])
            self.assertIn(".claude/skills/engineering", analysis["legacy_dirs"])
            self.assertTrue(any(item["category"] == "hooks" for item in analysis["files"]))
            hook_targets = [item["target"] for item in analysis["files"] if item["category"] == "hooks"]
            self.assertEqual(hook_targets, [".claude/settings.json"])


class AgentNormalizePlanTests(unittest.TestCase):
    def test_api_status_plan_apply_transaction_and_events(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "plan-apply")
            _init_claude(root)
            (root / ".mcp.json").unlink()
            commit_all(root, "drop mcp")

            status = _api("agent.status", {"path": str(root)})["result"]
            self.assertEqual(status["status"], "ok")
            fingerprints = status["data"]["fingerprint"]
            self.assertFalse(status["data"]["up_to_date"])

            denied = _api("agent.normalize.plan", {"path": str(root)})
            self.assertEqual(denied["error"]["code"], -32001)

            stale = _api(
                "agent.normalize.plan",
                {
                    "path": str(root),
                    "expected_fingerprint": "sha256:" + "0" * 64,
                    "channel": "desktop-gui",
                },
            )["result"]
            self.assertEqual(stale["status"], "blocked")
            self.assertEqual(stale["error_code"], "agent.drift-changed")
            self.assertFalse((root / ".mcp.json").exists())

            planned = _api(
                "agent.normalize.plan",
                {
                    "path": str(root),
                    "expected_fingerprint": fingerprints,
                    "channel": "desktop-gui",
                },
            )["result"]
            self.assertEqual(planned["status"], "preview", planned.get("errors"))
            plan_id = planned["data"]["plan_id"]
            self.assertTrue(plan_id)
            self.assertFalse((root / ".mcp.json").exists())

            denied_apply = _api("agent.normalize.apply", {"path": str(root), "plan_id": plan_id})
            self.assertEqual(denied_apply["error"]["code"], -32001)
            no_confirm = _api(
                "agent.normalize.apply",
                {"path": str(root), "plan_id": plan_id, "confirm": False, "channel": "desktop-gui"},
            )["result"]
            self.assertEqual(no_confirm["status"], "blocked")
            self.assertEqual(no_confirm["error_code"], "confirmation.required")

            applied = _api(
                "agent.normalize.apply",
                {"path": str(root), "plan_id": plan_id, "confirm": True, "channel": "desktop-gui"},
            )["result"]
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            self.assertTrue((root / ".mcp.json").is_file())
            self.assertTrue(applied["data"].get("receipt_id"))
            events, _offset, _exists = read_events(root)
            normalized = [event for event in events if event.get("type") == "agent.normalized"]
            self.assertEqual(len(normalized), 1)
            self.assertEqual(normalized[0]["data"]["plan_id"], plan_id)
            self.assertIn("receipt_id", normalized[0]["data"])
            self.assertEqual(normalized[0]["data"]["agents"], ["claude"])

            current = detect_drift(root)
            self.assertTrue(current["up_to_date"], current["findings"])
            noop = plan_normalize(root)
            self.assertTrue(noop["up_to_date"])
            self.assertIsNone(noop["plan_id"])

    def test_apply_failure_rolls_back_and_reports_failed_code(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "rollback")
            _init_claude(root)
            (root / ".mcp.json").unlink()
            (root / ".claude" / "settings.json").unlink()
            commit_all(root, "drop files")
            planned = plan_normalize(root)
            self.assertEqual(planned["status"], "preview", planned.get("errors"))
            plan_id = planned["plan_id"]
            real_execute = __import__("hek_core.kernel.apply", fromlist=["_execute_action"])._execute_action

            def failing(action, root_path):
                if action.target == ".mcp.json":
                    raise RuntimeError("boom")
                return real_execute(action, root_path)

            with patch("hek_core.kernel.apply._execute_action", side_effect=failing):
                outcome = apply_normalize(root, plan_id, confirm=True)
            self.assertNotEqual(outcome["status"], "ok")
            self.assertEqual(outcome["error_code"], "agent.normalize-failed")
            self.assertTrue(outcome.get("rolled_back"))
            self.assertFalse((root / ".mcp.json").exists())
            self.assertFalse((root / ".claude" / "settings.json").exists())
            events, _offset, _exists = read_events(root)
            self.assertFalse(any(event.get("type") == "agent.normalized" for event in events))


class AgentOrchestratorTests(unittest.TestCase):
    def test_orchestrator_dedupes_supersedes_and_suppresses(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "orchestrate")
            _init_claude(root)
            (root / ".mcp.json").unlink()
            now = [1000.0]
            orchestrator = DriftOrchestrator(interval=300.0, clock=lambda: now[0])
            first = orchestrator.maybe_dispatch(root)
            self.assertIsNotNone(first)
            self.assertEqual(first["operation"], "agent.normalize")
            self.assertEqual(first["requester"], "mcp-orchestrator")
            self.assertNotIn("session_id", first)
            params = first["params"]
            self.assertEqual(params["agents"], ["claude"])
            self.assertTrue(params["fingerprint"].startswith("sha256:"))
            self.assertTrue(params["findings"])
            self.assertNotIn("content", json.dumps(params))
            # Same fingerprint while pending -> no duplicate.
            now[0] += 400
            self.assertIsNone(orchestrator.maybe_dispatch(root))
            self.assertEqual(len(dr.find_operator_requests(root, "agent.normalize")), 1)
            # Changed drift supersedes the pending request.
            (root / ".claude" / "skills" / "openspec-explore" / "SKILL.md").unlink()
            now[0] += 400
            second = orchestrator.maybe_dispatch(root)
            self.assertIsNotNone(second)
            old = dr.get_request(root, first["request_id"])
            self.assertEqual(old["status"], "cancelled")
            self.assertNotEqual(second["params"]["fingerprint"], params["fingerprint"])
            pending = dr.find_operator_requests(root, "agent.normalize", status="pending")
            self.assertEqual([item["request_id"] for item in pending], [second["request_id"]])
            # Throttled call does not create anything.
            now[0] += 1
            self.assertIsNone(orchestrator.maybe_dispatch(root))
            # Terminal same-fingerprint request suppresses regeneration.
            dr.decide_request(root, second["request_id"], "rejected", error="no", actor="desktop-gui")
            now[0] += 400
            self.assertIsNone(orchestrator.maybe_dispatch(root))
            self.assertEqual(len(dr.find_operator_requests(root, "agent.normalize")), 2)
            # New drift creates a new request.
            (root / ".claude" / "settings.json").unlink()
            now[0] += 400
            third = orchestrator.maybe_dispatch(root)
            self.assertIsNotNone(third)
            self.assertNotEqual(third["request_id"], second["request_id"])

    def test_ignored_drift_reprompts_after_hek_version_update(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "reprompt")
            _init_claude(root)
            (root / ".mcp.json").unlink()
            first = dispatch_drift(root)
            self.assertIsNotNone(first)
            self.assertIn("hek_version", first["params"])
            dr.decide_request(root, first["request_id"], "rejected", error="ignored", actor="desktop-gui")
            self.assertIsNone(dispatch_drift(root))

            # Core version update must re-prompt even for unchanged drift.
            with patch("hek_core.engine.agent_management.orchestrator.KIT_VERSION", "2.0.999"):
                second = dispatch_drift(root)
            self.assertIsNotNone(second)
            self.assertEqual(second["params"]["fingerprint"], first["params"]["fingerprint"])
            self.assertNotEqual(second["params"]["hek_version"], first["params"]["hek_version"])
            dr.decide_request(root, second["request_id"], "rejected", error="ignored", actor="desktop-gui")

            # Desktop-only version update (Core unchanged) must also re-prompt.
            with patch.dict("os.environ", {"HEK_DESKTOP_VERSION": "2.0.999"}):
                third = dispatch_drift(root)
            self.assertIsNotNone(third)
            self.assertNotEqual(third["params"]["hek_version"], second["params"]["hek_version"])
            dr.decide_request(root, third["request_id"], "rejected", error="ignored", actor="desktop-gui")

            # Project version upgrade must also re-prompt.
            (root / ".hek" / "VERSION").write_text("2.0.99\n", encoding="utf-8")
            fourth = dispatch_drift(root)
            self.assertIsNotNone(fourth)
            self.assertNotEqual(fourth["params"]["hek_version"], third["params"]["hek_version"])

    def test_uninstalled_and_clean_projects_create_no_request(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            fresh = git_repo(Path(directory) / "fresh")
            orchestrator = DriftOrchestrator()
            self.assertIsNone(orchestrator.maybe_dispatch(fresh))
            self.assertEqual(dr.find_operator_requests(fresh, "agent.normalize"), [])
            clean = git_repo(Path(directory) / "clean")
            _init_claude(clean)
            self.assertIsNone(orchestrator.maybe_dispatch(clean))
            self.assertEqual(dr.find_operator_requests(clean, "agent.normalize"), [])

    def test_request_validation_and_decision_summary(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "validation")
            fingerprint = "sha256:" + "a" * 64
            base = {
                "agents": ["claude"],
                "fingerprint": fingerprint,
                "findings": [
                    {
                        "agent": "claude",
                        "category": "mcp",
                        "code": "onboarding.mcp-missing",
                        "status": "repairable",
                        "target": ".mcp.json",
                    }
                ],
            }
            record = dr.create_request(root, "agent.normalize", base, requester="mcp-orchestrator")
            self.assertEqual(record["status"], "pending")
            bad_cases = [
                {**base, "agents": ["workbuddy"]},
                {**base, "agents": []},
                {**base, "fingerprint": "md5:abc"},
                {**base, "findings": [{**base["findings"][0], "message": "raw secret content"}]},
                {**base, "findings": [{**base["findings"][0], "category": "../bad"}]},
                {**base, "findings": [{**base["findings"][0], "status": "ok"}]},
                {**base, "hek_version": "bad version!"},
                {**base, "extra": 1},
            ]
            for params in bad_cases:
                with self.subTest(params=params):
                    with self.assertRaises(dr.RequestError):
                        dr.create_request(root, "agent.normalize", params)
            with self.assertRaises(dr.RequestError):
                dr.decide_request(root, record["request_id"], "approved", result={})
            approved = dr.decide_request(
                root,
                record["request_id"],
                "approved",
                result={"plan_id": "plan-1", "receipt_id": "receipt-1", "agents": ["claude"]},
                actor="desktop-gui",
            )
            self.assertEqual(approved["status"], "approved")


class AgentMcpSurfaceTests(unittest.TestCase):
    def test_agent_status_tool_is_read_only_and_no_write_tools(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "mcp-status")
            _init_claude(root)
            names = {item["name"] for item in list_tools()}
            self.assertIn("hek_agent_status", names)
            self.assertFalse(any("agent_normalize" in name and "status" not in name for name in names))
            plans_dir = root / ".hek" / "state" / "plans"
            before_plans = set(plans_dir.glob("*")) if plans_dir.is_dir() else set()
            status = call_tool("hek_agent_status", {"path": str(root)})
            self.assertEqual(status["status"], "ok", status.get("errors"))
            self.assertTrue(status["data"]["up_to_date"])
            self.assertIn("pending_requests", status["data"])
            after_plans = set(plans_dir.glob("*")) if plans_dir.is_dir() else set()
            self.assertEqual(before_plans, after_plans)
            unsupported = call_tool("hek_agent_status", {"path": str(root), "agents": ["workbuddy"]})
            self.assertEqual(unsupported["status"], "blocked")
            self.assertEqual(unsupported["error_code"], "agent.unsupported")

    def test_mcp_server_auto_dispatch_and_forced_redetect(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "auto-dispatch")
            _init_claude(root)
            (root / ".mcp.json").unlink()
            commit_all(root, "drift")
            reset_default_orchestrator()
            response = handle_mcp_message(
                {
                    "jsonrpc": "2.0",
                    "id": 7,
                    "method": "tools/call",
                    "params": {"name": "hek_agent_status", "arguments": {"path": str(root)}},
                }
            )
            assert response is not None
            self.assertNotIn("error", response)
            pending = dr.find_operator_requests(root, "agent.normalize", status="pending")
            self.assertEqual(len(pending), 1)
            self.assertEqual(pending[0]["requester"], "mcp-orchestrator")
            # Subsequent call with same drift is deduplicated.
            handle_mcp_message(
                {
                    "jsonrpc": "2.0",
                    "id": 8,
                    "method": "tools/call",
                    "params": {"name": "hek_agent_status", "arguments": {"path": str(root)}},
                }
            )
            self.assertEqual(
                len(dr.find_operator_requests(root, "agent.normalize")), 1
            )
            # Non-relevant tool without path does not touch anything.
            handle_mcp_message(
                {
                    "jsonrpc": "2.0",
                    "id": 9,
                    "method": "tools/call",
                    "params": {"name": "hek_skill_read", "arguments": {}},
                }
            )
            self.assertEqual(
                len(dr.find_operator_requests(root, "agent.normalize")), 1
            )


if __name__ == "__main__":
    unittest.main()
