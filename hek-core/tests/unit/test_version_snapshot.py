from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from hek_core import KIT_VERSION
from hek_core.engine.version_snapshot import (
    UPGRADE_SNAPSHOT_REL,
    VERSION_SNAPSHOT_REL,
    build_snapshot,
    build_upgrade_snapshot,
    describe_upgrade_snapshot,
    load_snapshot,
    load_upgrade_snapshot,
    verify_snapshot_digest,
)


class VersionSnapshotTests(unittest.TestCase):
    def test_build_snapshot_is_deterministic_and_verifiable(self) -> None:
        first = build_snapshot()
        second = build_snapshot()
        self.assertEqual(first, second)
        self.assertEqual(first["core_version"], KIT_VERSION)
        self.assertEqual(first["kit_version"], KIT_VERSION)
        self.assertTrue(verify_snapshot_digest(first))
        self.assertIn(".hek/VERSION", first["kit_files"])
        self.assertIn(".hek/kit/templates/README.md", first["kit_files"])
        self.assertIn("schemas/plan.v1.json", first["contracts"])
        self.assertTrue(first["snapshot_digest"].startswith("sha256:"))
        self.assertEqual(first["kit_storage"], "core")
        self.assertTrue(first["kit_files_are_logical"])
        self.assertEqual(first["engineering_skill"]["resource"], "hek://skill/engineering")
        self.assertEqual(first["engineering_skill"]["tool"], "hek_skill_read")
        self.assertFalse(first["engineering_skill"]["materialized_in_project"])

    def test_upgrade_snapshot_diffs_project_kit_identity_manifest(self) -> None:
        target = build_snapshot()
        old_files = dict(target["kit_files"])
        old_files[".hek/kit/core/README.md"] = "sha256:" + "0" * 64
        old_files.pop(".hek/kit/templates/README.md", None)
        old_files[".hek/kit/legacy/removed.md"] = "sha256:" + "1" * 64
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            identity = root / ".hek/state/kit-identity.json"
            identity.parent.mkdir(parents=True, exist_ok=True)
            identity.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "kit_version": "2.0.0",
                        "kit_storage": "core",
                        "source_fingerprint": "old-fingerprint",
                        "files": old_files,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            upgrade = build_upgrade_snapshot(root, "2.0.0", KIT_VERSION, mode="upgrade")
            self.assertEqual(upgrade["kind"], "hek-upgrade-snapshot")
            self.assertEqual(upgrade["from_version"], "2.0.0")
            self.assertEqual(upgrade["to_version"], KIT_VERSION)
            self.assertTrue(upgrade["baseline_available"])
            self.assertEqual(upgrade["baseline_source"], "project-kit-identity")
            kit_changes = upgrade["changes"]["kit_files"]
            self.assertIn(".hek/kit/core/README.md", kit_changes["modified"])
            self.assertIn(".hek/kit/templates/README.md", kit_changes["added"])
            self.assertIn(".hek/kit/legacy/removed.md", kit_changes["removed"])
            self.assertFalse(upgrade["changes"]["contracts"]["available"])
            self.assertTrue(upgrade["to_snapshot"]["kit_files_are_logical"])
            self.assertTrue(any("not files materialized" in note for note in upgrade["agent_notes"]))
            self.assertTrue(any("hek_skill_read" in note for note in upgrade["agent_notes"]))
            summary = describe_upgrade_snapshot(upgrade)
            self.assertIn(f"2.0.0 -> {KIT_VERSION}", summary)
            self.assertIn("kit files: +", summary)

    def test_upgrade_snapshot_without_baseline_reports_unavailable(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            upgrade = build_upgrade_snapshot(Path(directory), "2.0.0", KIT_VERSION)
            self.assertFalse(upgrade["baseline_available"])
            self.assertEqual(upgrade["baseline_source"], "unavailable")
            self.assertIn("old manifest unavailable", describe_upgrade_snapshot(upgrade))

    def test_bundled_snapshot_lookup_and_unknown_version(self) -> None:
        self.assertIsNotNone(load_snapshot(KIT_VERSION))
        self.assertIsNone(load_snapshot("0.0.0"))
        self.assertIsNone(load_upgrade_snapshot(Path(tempfile.gettempdir()) / "missing-hek-project"))

    def test_snapshot_constants_are_project_state_paths(self) -> None:
        self.assertEqual(VERSION_SNAPSHOT_REL, ".hek/state/version-snapshot.json")
        self.assertEqual(UPGRADE_SNAPSHOT_REL, ".hek/state/upgrade-snapshot.json")
        self.assertTrue(verify_snapshot_digest(build_snapshot()))


if __name__ == "__main__":
    unittest.main()
