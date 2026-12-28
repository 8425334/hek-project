from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support import commit_all, git_repo, init_project, isolated_env

from hek_core.engine.onboarding import service as onboarding
from hek_core.engine.onboarding.agent_mcp import (
    CLAUDE_MCP_REL,
    CODEX_MCP_REL,
    CURSOR_MCP_REL,
    GEMINI_MCP_REL,
    OPENCODE_MCP_REL,
    agent_mcp_path,
    desired_agent_mcp_settings,
    inspect_agent_mcp,
)
from hek_core.engine.onboarding.service import check_installation
from hek_core.engine.repair import service as repair_service


class AgentMcpConfigTests(unittest.TestCase):
    def test_all_supported_agents_install_mcp_configuration(self) -> None:
        expected_paths = {
            "claude": CLAUDE_MCP_REL,
            "cursor": CURSOR_MCP_REL,
            "gemini": GEMINI_MCP_REL,
            "opencode": OPENCODE_MCP_REL,
            "codex": CODEX_MCP_REL,
        }
        for agent, expected_path in expected_paths.items():
            with self.subTest(agent=agent), tempfile.TemporaryDirectory() as directory, isolated_env():
                root = git_repo(Path(directory) / f"{agent}-mcp")
                outcome = init_project(root, unit_id=f"{agent}-mcp", agent=agent)
                self.assertEqual(outcome.get("status"), "ok", outcome)
                self.assertEqual(agent_mcp_path(agent), expected_path)
                target = root / expected_path
                self.assertTrue(target.is_file(), expected_path)
                info = inspect_agent_mcp(root, agent)
                self.assertTrue(info["applicable"])
                self.assertTrue(info["current"], info)
                check = check_installation(root)
                self.assertTrue(check["ok"], check["diagnostics"])
                mcp_checks = [item for item in check["checks"] if item["name"] == "agent-mcp"]
                self.assertEqual(mcp_checks[0]["status"], "passed")
                self.assertTrue(check["agent_mcp"]["current"])
                if expected_path.endswith(".toml"):
                    text = target.read_text(encoding="utf-8")
                    self.assertIn("[mcp_servers.hek]", text)
                    self.assertIn('command = "hek"', text)
                    self.assertIn('args = ["mcp"]', text)
                    self.assertEqual(text.count("# >>> hek mcp >>>"), 1)
                elif agent == "opencode":
                    payload = json.loads(target.read_text(encoding="utf-8"))
                    self.assertEqual(
                        payload["mcp"]["hek"]["command"], ["hek", "mcp"]
                    )
                    self.assertTrue(payload["mcp"]["hek"]["enabled"])
                else:
                    payload = json.loads(target.read_text(encoding="utf-8"))
                    self.assertEqual(payload["mcpServers"]["hek"]["command"], "hek")
                    self.assertEqual(payload["mcpServers"]["hek"]["args"], ["mcp"])

    def test_existing_agent_config_is_merged_and_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "merge-mcp")
            config = root / CLAUDE_MCP_REL
            config.write_text(
                json.dumps(
                    {
                        "mcpServers": {
                            "other": {"command": "other-mcp", "args": []},
                            "hek": {"command": "hek", "args": ["mcp"], "env": {"FOO": "1"}},
                        },
                        "custom": True,
                    }
                ),
                encoding="utf-8",
            )
            outcome = init_project(root, unit_id="merge-mcp", agent="claude")
            self.assertEqual(outcome.get("status"), "ok", outcome)
            payload = json.loads(config.read_text(encoding="utf-8"))
            self.assertTrue(payload["custom"])
            self.assertEqual(payload["mcpServers"]["other"]["command"], "other-mcp")
            self.assertEqual(payload["mcpServers"]["hek"]["command"], "hek")
            self.assertEqual(payload["mcpServers"]["hek"]["args"], ["mcp"])
            self.assertEqual(payload["mcpServers"]["hek"]["env"], {"FOO": "1"})

            # Codex TOML block is installed once and is idempotent on re-plan.
            codex_root = git_repo(Path(directory) / "codex-mcp")
            init_project(codex_root, unit_id="codex-mcp", agent="codex")
            first = (codex_root / CODEX_MCP_REL).read_text(encoding="utf-8")
            plan = onboarding.plan_reinstall(codex_root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            targets = [action["target"] for action in plan["plan"]["actions"]]
            self.assertNotIn(CODEX_MCP_REL, targets)
            self.assertEqual((codex_root / CODEX_MCP_REL).read_text(encoding="utf-8"), first)

    def test_invalid_agent_config_is_reported_and_preserved(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "invalid-mcp")
            config = root / CLAUDE_MCP_REL
            config.write_text("{not json", encoding="utf-8")
            plan = onboarding.plan_onboarding(
                root,
                {
                    "agent": "claude",
                    "tier": 2,
                    "unit_id": "invalid-mcp",
                    "workspace_id": "ws-mcp",
                    "project_facts": {
                        "name": "Invalid MCP",
                        "owner": "team",
                        "commands": {"test": "true"},
                        "stack": ["python"],
                    },
                },
            )
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            warning_codes = [item.get("code") for item in plan.get("warnings", [])]
            self.assertIn("onboarding.mcp-invalid", warning_codes)
            targets = [action["target"] for action in plan["plan"]["actions"]]
            self.assertNotIn(CLAUDE_MCP_REL, targets)
            outcome = onboarding.apply_onboarding(root, plan["plan_id"])
            self.assertEqual(outcome.get("status"), "ok", outcome)
            self.assertEqual(config.read_text(encoding="utf-8"), "{not json")
            check = check_installation(root)
            self.assertFalse(check["ok"])
            mcp_checks = [item for item in check["checks"] if item["name"] == "agent-mcp"]
            self.assertEqual(mcp_checks[0]["status"], "failed")
            self.assertIn("onboarding.mcp-invalid", [d["code"] for d in check["diagnostics"]])
            diag = repair_service.diagnose(root)
            self.assertIn("agent-mcp-invalid", {item["id"] for item in diag["findings"]})

    def test_repair_restores_missing_agent_mcp_configuration(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "repair-mcp")
            outcome = init_project(root, unit_id="repair-mcp", agent="claude")
            self.assertEqual(outcome.get("status"), "ok", outcome)
            (root / CLAUDE_MCP_REL).unlink()
            check = check_installation(root)
            self.assertFalse(check["ok"])
            self.assertIn("onboarding.mcp-missing", [d["code"] for d in check["diagnostics"]])
            diag = repair_service.diagnose(root)
            self.assertIn("agent-mcp-missing", {item["id"] for item in diag["findings"]})
            repaired = repair_service.apply_repair(root, diag["plan_id"])
            self.assertEqual(repaired.get("status"), "ok", repaired.get("errors"))
            self.assertTrue((root / CLAUDE_MCP_REL).is_file())
            self.assertTrue(check_installation(root)["ok"])

            # Upgrade also refreshes a stale/missing MCP entry.
            (root / CLAUDE_MCP_REL).write_text(
                json.dumps({"mcpServers": {"other": {"command": "x"}}}),
                encoding="utf-8",
            )
            commit_all(root, "stale mcp")
            plan = onboarding.plan_reinstall(root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            self.assertIn(
                CLAUDE_MCP_REL,
                [action["target"] for action in plan["plan"]["actions"]],
            )

    def test_desired_settings_reports_inapplicable_agent(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            desired = desired_agent_mcp_settings(root, "unknown")
            self.assertFalse(desired["applicable"])
            self.assertIsNone(desired["content"])
            self.assertFalse(inspect_agent_mcp(root, "unknown")["applicable"])
            self.assertIsNone(agent_mcp_path("unknown"))


if __name__ == "__main__":
    unittest.main()
