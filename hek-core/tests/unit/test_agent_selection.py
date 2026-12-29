from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support import init_project, isolated_env

from hek_core.api.server import handle_message
from hek_core.engine.agent_management import (
    apply_select,
    plan_select,
    selected_agent,
)
from hek_core.engine.events import read_events


def _api(method: str, params: dict | None = None) -> dict:
    message: dict = {"jsonrpc": "2.0", "id": 1, "method": method}
    if params is not None:
        message["params"] = params
    response = handle_message(message)
    assert response is not None
    return response


class AgentSelectionTests(unittest.TestCase):
    def test_select_updates_policy_state_and_hek_mcp_transactionally(self) -> None:
        with isolated_env() as base:
            root = base / "project"
            init_project(root, agent="claude", facts={"name": "Selection Demo", "owner": "team-sel"})
            policy = root / ".hek" / "project" / "agent-policy.yaml"
            original = policy.read_text(encoding="utf-8")
            self.assertEqual(selected_agent(root), "claude")

            planned = plan_select(root, "opencode", expected_agent="claude")
            self.assertEqual(planned["status"], "preview")
            self.assertTrue(planned["plan_id"])
            self.assertEqual(planned["agent"], "opencode")
            self.assertEqual(planned["mcp"]["path"], "opencode.json")
            targets = {item["target"] for item in planned["actions"]}
            self.assertIn(".hek/project/agent-policy.yaml", targets)
            self.assertIn(".hek/state/onboarding.json", targets)
            self.assertIn("opencode.json", targets)

            denied = apply_select(root, planned["plan_id"], confirm=False)
            self.assertEqual(denied["error_code"], "confirmation.required")
            self.assertEqual(policy.read_text(encoding="utf-8"), original)

            outcome = apply_select(root, planned["plan_id"], confirm=True)
            self.assertEqual(outcome["status"], "ok")
            self.assertEqual(outcome["agent"], "opencode")
            self.assertTrue(outcome["receipt_id"])

            updated = policy.read_text(encoding="utf-8")
            self.assertIn('agent: "opencode"', updated)
            self.assertIn('project_name: "Selection Demo"', updated)
            self.assertIn('owner: "team-sel"', updated)
            self.assertEqual(selected_agent(root), "opencode")
            onboarding = json.loads((root / ".hek" / "state" / "onboarding.json").read_text(encoding="utf-8"))
            self.assertEqual(onboarding["agent"], "opencode")
            identity = json.loads((root / ".hek" / "state" / "kit-identity.json").read_text(encoding="utf-8"))
            self.assertEqual(identity["agent"], "opencode")
            opencode = json.loads((root / "opencode.json").read_text(encoding="utf-8"))
            self.assertEqual(opencode["mcp"]["hek"]["command"], ["hek", "mcp"])
            events, _, _ = read_events(root)
            self.assertEqual(
                [event for event in events if event.get("type") == "agent.selected"][-1]["data"]["agent"],
                "opencode",
            )

            # Re-selecting the same agent is a no-op and preserves HEK MCP config.
            again = plan_select(root, "opencode")
            self.assertEqual(again["status"], "ok")
            self.assertTrue(again["up_to_date"])
            self.assertIsNone(again["plan_id"])

    def test_select_rejects_unsupported_uninitialized_and_stale_expectation(self) -> None:
        with isolated_env() as base:
            root = base / "project"
            init_project(root, agent="claude")
            unsupported = plan_select(root, "workbuddy")
            self.assertEqual(unsupported["error_code"], "agent.unsupported")
            self.assertTrue(unsupported["blocked"])

            stale = plan_select(root, "codex", expected_agent="gemini")
            self.assertEqual(stale["error_code"], "agent.drift-changed")

            empty = base / "empty"
            empty.mkdir()
            (empty / ".git").mkdir()
            missing = plan_select(empty, "codex")
            self.assertEqual(missing["error_code"], "configuration.invalid")

    def test_api_requires_desktop_channel_and_uses_transaction(self) -> None:
        with isolated_env() as base:
            root = base / "project"
            init_project(root, agent="claude")
            denied = _api("agent.select.plan", {"path": str(root), "agent": "codex"})
            self.assertEqual(denied["error"]["code"], -32001)

            planned = _api(
                "agent.select.plan",
                {"path": str(root), "agent": "codex", "channel": "desktop-gui"},
            )
            self.assertEqual(planned["result"]["data"]["status"], "preview")
            plan_id = planned["result"]["data"]["plan_id"]
            applied = _api(
                "agent.select.apply",
                {"path": str(root), "plan_id": plan_id, "confirm": True, "channel": "desktop-gui"},
            )
            self.assertEqual(applied["result"]["data"]["status"], "ok")
            self.assertEqual(selected_agent(root), "codex")
            self.assertTrue((root / ".codex" / "config.toml").is_file())
            codex = (root / ".codex" / "config.toml").read_text(encoding="utf-8")
            self.assertIn("[mcp_servers.hek]", codex)


if __name__ == "__main__":
    unittest.main()
