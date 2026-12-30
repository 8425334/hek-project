from __future__ import annotations

import unittest
from unittest.mock import patch

from hek_core.adapters.agents import find_agent
from hek_core.adapters.assets.manifest import asset_manifest
from hek_core.adapters.environment import hek_cli_info
from hek_core.adapters.openspec import OpenSpecAdapter
from hek_core.engine.gates import catalog, gate_count, load_catalog


class AdapterTests(unittest.TestCase):
    def test_agent_registry(self) -> None:
        self.assertEqual(find_agent("claude").root_file, "CLAUDE.md")
        self.assertEqual(find_agent("work-buddy").id, "workbuddy")
        self.assertEqual(find_agent("trae work").id, "trae-work")
        self.assertIsNone(find_agent("unknown"))

    def test_openspec_adapter_version_gates(self) -> None:
        adapter = OpenSpecAdapter()
        with patch("hek_core.adapters.openspec.adapter.which", return_value="/bin/node"), patch(
            "hek_core.adapters.openspec.adapter.tool_version", return_value="20.19.0"
        ):
            self.assertTrue(adapter.probe_node().available)
        with patch("hek_core.adapters.openspec.adapter.which", return_value="/bin/node"), patch(
            "hek_core.adapters.openspec.adapter.tool_version", return_value="18.0.0"
        ):
            node = adapter.probe_node()
            self.assertFalse(node.available)
            self.assertIn("20.19", node.reason)
        with patch("hek_core.adapters.openspec.adapter.which", return_value="/bin/openspec"), patch(
            "hek_core.adapters.openspec.adapter.tool_version", return_value="1.12.0"
        ):
            self.assertTrue(adapter.probe_openspec().available)
        with patch("hek_core.adapters.openspec.adapter.which", return_value=None):
            self.assertFalse(adapter.probe_openspec().available)

    def test_gate_catalog_filters(self) -> None:
        payload = load_catalog()
        self.assertEqual(gate_count(payload), 9 + 20 + 14 + 16 + 18)
        java = catalog(group="backend", stack="java")
        self.assertEqual(len(java["groups"]), 1)
        self.assertTrue(all("java" in gate["id"] for gate in java["groups"][0]["gates"]))
        common = catalog(group="common")
        self.assertEqual(common["total_gates"], 9)
        vue = catalog(group="frontend", stack="vue")
        self.assertTrue(all(gate["id"].startswith("frontend.vue.") for gate in vue["groups"][0]["gates"]))

    def test_asset_manifest_is_deterministic(self) -> None:
        first = asset_manifest()
        second = asset_manifest()
        self.assertEqual(first, second)
        self.assertIn("gates/common/manifest.yaml", first)
        self.assertIn("gates/presets/standard.yaml", first)
        self.assertIn("openspec/schema/harness-engineering/schema.yaml", first)
        self.assertIn("openspec/platform/skills/openspec-explore/SKILL.md", first)

    def test_hek_cli_shadow_detection(self) -> None:
        with patch("hek_core.adapters.environment.which", return_value="/legacy/hek"), patch(
            "hek_core.adapters.environment.tool_version", return_value="1.0.0"
        ):
            info = hek_cli_info()
            self.assertTrue(info["legacy_shadow"])
            self.assertEqual(info["version"], "1.0.0")
            self.assertEqual(info["path"], "/legacy/hek")
        with patch("hek_core.adapters.environment.which", return_value="/v2/hek"), patch(
            "hek_core.adapters.environment.tool_version", return_value="2.0.10"
        ):
            self.assertFalse(hek_cli_info()["legacy_shadow"])
        with patch("hek_core.adapters.environment.which", return_value=None):
            info = hek_cli_info()
            self.assertFalse(info["legacy_shadow"])
            self.assertIsNone(info["version"])


if __name__ == "__main__":
    unittest.main()
