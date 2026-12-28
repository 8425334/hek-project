"""Integration tests exercising the real OpenSpec CLI through Core lifecycle."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from tests.support import init_project, isolated_env

from hek_core.adapters.openspec import OpenSpecAdapter
from hek_core.engine.lifecycle import service as lifecycle_service

_PROBE = OpenSpecAdapter()
_NODE = _PROBE.probe_node()
_OPENSPEC = _PROBE.probe_openspec()
_AVAILABLE = bool(_NODE.available and _OPENSPEC.available)


@unittest.skipUnless(_AVAILABLE, "Node >= 20.19 and OpenSpec 1.12 are required for integration tests")
class RealOpenSpecLifecycleTests(unittest.TestCase):
    def test_create_and_validate_change_with_real_openspec_cli(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "real-openspec"
            outcome = init_project(
                root, unit_id="real-openspec", workspace_id="ws-real", commit=True
            )
            self.assertEqual(outcome.get("status"), "ok", outcome)
            created = lifecycle_service.create_change(root, "real-change")
            self.assertEqual(created.get("status"), "ok", created)
            change = root / "openspec" / "changes" / "real-change"
            self.assertTrue(change.is_dir())
            self.assertTrue((change / ".openspec.yaml").is_file())
            duplicate = lifecycle_service.create_change(root, "real-change")
            self.assertEqual(duplicate.get("status"), "blocked")
            self.assertEqual(duplicate.get("error_code"), "spec.exists")

            (change / "specs" / "demo").mkdir(parents=True, exist_ok=True)
            (change / "specs" / "demo" / "spec.md").write_text(
                "## ADDED Requirements\n\n"
                "### Requirement: Demo capability\n"
                "The system SHALL expose a demo capability.\n\n"
                "#### Scenario: Demo works\n"
                "- **WHEN** the demo runs\n"
                "- **THEN** it succeeds\n",
                encoding="utf-8",
            )
            (change / "proposal.md").write_text(
                "# Proposal\n\n## Why\n\nDemo.\n\n## What Changes\n\n- Demo change\n",
                encoding="utf-8",
            )
            (change / "design.md").write_text(
                "# Design\n\n## Design Summary\n\nDemo.\n", encoding="utf-8"
            )
            (change / "tasks.md").write_text("- [ ] 1.1 Demo task\n", encoding="utf-8")

            validated = lifecycle_service.validate_change(root, "real-change")
            self.assertEqual(validated.get("status"), "ok", validated.get("errors"))
            self.assertTrue(validated.get("ok"))

            # A change without delta specs fails strict validation with the CLI guidance.
            empty = lifecycle_service.create_change(root, "empty-change")
            self.assertEqual(empty.get("status"), "ok", empty)
            invalid = lifecycle_service.validate_change(root, "empty-change")
            self.assertEqual(invalid.get("status"), "blocked")
            self.assertTrue(invalid.get("errors"))

            # A change that intentionally has no spec deltas validates when
            # created with skip_specs (e.g. coordinator/pure tooling changes).
            skipped = lifecycle_service.create_change(
                root, "skip-change", skip_specs=True
            )
            self.assertEqual(skipped.get("status"), "ok", skipped)
            skipped_validation = lifecycle_service.validate_change(root, "skip-change")
            self.assertEqual(
                skipped_validation.get("status"),
                "ok",
                skipped_validation.get("errors"),
            )


if __name__ == "__main__":
    unittest.main()
