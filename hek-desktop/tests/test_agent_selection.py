"""Tests for agent selection → HEK policy/MCP wiring."""

from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from hek_desktop.services.agent_selection_service import AgentSelectionService


def _init_project(root: Path) -> None:
    from hek_core.engine.onboarding.service import apply_onboarding, plan_onboarding

    import subprocess

    root.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q"], cwd=root, check=True)
    planned = plan_onboarding(
        root,
        {
            "agent": "claude",
            "tier": 2,
            "unit_id": "selection-test",
            "workspace_id": "workspace",
            "primary": True,
            "unit_kind": "backend",
            "project_facts": {
                "name": "Selection Test",
                "owner": "team-test",
                "commands": {"fast_test": "true", "test": "true", "build": "true", "fitness": "hek gates run"},
                "stack": ["python"],
            },
        },
    )
    if planned.get("status") != "preview":
        raise AssertionError(planned)
    applied = apply_onboarding(root, str(planned["plan_id"]))
    if applied.get("status") != "ok":
        raise AssertionError(applied)


class AgentSelectionServiceTests(unittest.TestCase):
    def test_select_writes_policy_and_hek_mcp_config(self) -> None:
        previous = {
            key: os.environ.get(key)
            for key in ("HEK_GLOBAL_DIR", "HEK_BACKUP_ROOT", "HEK_WORKSPACE_BINDINGS")
        }
        with tempfile.TemporaryDirectory(prefix="hek-desktop-select-") as directory:
            base = Path(directory)
            os.environ["HEK_GLOBAL_DIR"] = str(base / "global")
            os.environ["HEK_BACKUP_ROOT"] = str(base / "backups")
            os.environ["HEK_WORKSPACE_BINDINGS"] = str(base / "bindings")
            try:
                root = base / "project"
                _init_project(root)
                service = AgentSelectionService()
                self.assertEqual(service.current_agent(root), "claude")
                outcome = service.select(root, "opencode", expected_agent="claude")
                self.assertEqual(outcome["status"], "ok")
                self.assertEqual(service.current_agent(root), "opencode")
                self.assertEqual(outcome["mcp"]["path"], "opencode.json")
                policy = (root / ".hek" / "project" / "agent-policy.yaml").read_text(encoding="utf-8")
                self.assertIn('agent: "opencode"', policy)
                self.assertIn('project_name: "Selection Test"', policy)
                config = json.loads((root / "opencode.json").read_text(encoding="utf-8"))
                self.assertEqual(config["mcp"]["hek"]["command"], ["hek", "mcp"])
            finally:
                for key, value in previous.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value


if __name__ == "__main__":
    unittest.main()
