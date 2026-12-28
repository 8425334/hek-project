from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support import git_repo, init_project, isolated_env

from hek_core import KIT_VERSION
from hek_core.engine.onboarding.agent_state import begin, inspect_state, transition
from hek_core.engine.version_snapshot import (
    UPGRADE_SNAPSHOT_REL,
    VERSION_SNAPSHOT_REL,
    build_snapshot,
    verify_snapshot_digest,
)
from hek_core.engine.onboarding.service import (
    apply_reinstall,
    apply_upgrade,
    check_installation,
    detect,
    handoff,
    plan_reinstall,
    plan_upgrade,
)


class UpgradeTests(unittest.TestCase):
    def _make_old_install(self, root: Path) -> Path:
        facts = {
            "name": "Upgrade Demo",
            "owner": "team",
            "commands": {
                "fast_test": "true",
                "test": "true",
                "build": "true",
                "fitness": "hek gates run",
            },
            "stack": ["python"],
        }
        outcome = init_project(root, unit_id="upgrade-demo", facts=facts)
        self.assertEqual(outcome.get("status"), "ok", outcome)
        (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
        kit_path = root / ".hek" / "state" / "kit-identity.json"
        kit = json.loads(kit_path.read_text(encoding="utf-8"))
        kit["kit_version"] = "2.0.0"
        kit["source_fingerprint"] = "old-fingerprint"
        kit_path.write_text(json.dumps(kit, indent=2) + "\n", encoding="utf-8")
        onboarding_path = root / ".hek" / "state" / "onboarding.json"
        onboarding = json.loads(onboarding_path.read_text(encoding="utf-8"))
        onboarding["kit_version"] = "2.0.0"
        onboarding["files"] = [".hek/VERSION"]
        onboarding_path.write_text(json.dumps(onboarding, indent=2) + "\n", encoding="utf-8")
        entry = root / "CLAUDE.md"
        if entry.is_file():
            entry.write_text(
                entry.read_text(encoding="utf-8").replace(
                    "Before non-trivial code changes", "Old template line.\nBefore non-trivial code changes"
                ),
                encoding="utf-8",
            )
        policy = root / ".hek" / "project" / "agent-policy.yaml"
        policy.write_text(policy.read_text(encoding="utf-8") + "\n# custom fact preserved\n", encoding="utf-8")
        return policy

    def test_upgrade_refreshes_hek_state_and_preserves_project_facts(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "upgrade-project")
            policy = self._make_old_install(root)
            self.assertEqual(detect(root)["state"], "upgrade")

            plan = plan_upgrade(root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            self.assertEqual(plan["mode"], "upgrade")
            self.assertEqual(plan["installed_version"], "2.0.0")
            self.assertEqual(plan["kit_version"], KIT_VERSION)
            targets = {
                action["target"]: action
                for action in plan["plan"]["actions"]
            }
            self.assertIn(".hek/VERSION", targets)
            self.assertIn(".hek/state/kit-identity.json", targets)
            self.assertIn(".hek/state/onboarding.json", targets)
            if (root / "CLAUDE.md").is_file():
                self.assertIn("CLAUDE.md", targets)
                self.assertEqual(targets["CLAUDE.md"]["kind"], "sync")
            self.assertNotIn(".hek/project/agent-policy.yaml", targets)

            outcome = apply_upgrade(root, str(plan["plan_id"]))
            self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))
            self.assertEqual(
                (root / ".hek" / "VERSION").read_text(encoding="utf-8").strip(),
                KIT_VERSION,
            )
            self.assertEqual(detect(root)["state"], "current")
            kit = json.loads(
                (root / ".hek" / "state" / "kit-identity.json").read_text(encoding="utf-8")
            )
            self.assertEqual(kit["kit_version"], KIT_VERSION)
            self.assertNotEqual(kit["source_fingerprint"], "old-fingerprint")
            onboarding = json.loads(
                (root / ".hek" / "state" / "onboarding.json").read_text(encoding="utf-8")
            )
            self.assertEqual(onboarding["kit_version"], KIT_VERSION)
            self.assertFalse((root / ".hek" / "kit").exists())
            self.assertIn("# custom fact preserved", policy.read_text(encoding="utf-8"))
            if (root / "CLAUDE.md").is_file():
                entry_text = (root / "CLAUDE.md").read_text(encoding="utf-8")
                self.assertIn("engineering Skill", entry_text)
                self.assertIn("hek://skill/engineering", entry_text)
                self.assertIn("hek_skill_read", entry_text)
            check = check_installation(root)
            self.assertTrue(check["ok"], check.get("diagnostics"))

    def test_upgrade_handoff_guides_agent_and_resets_ready_state(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "guide-upgrade")
            self.assertEqual(init_project(root, unit_id="guide-upgrade").get("status"), "ok")
            begin(root, message="start")
            transition(root, "inspecting")
            transition(root, "configuring")
            transition(root, "verifying")
            transition(root, "ready", message="done")
            self.assertEqual(inspect_state(root)["state"], "ready")

            (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
            plan = plan_upgrade(root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            self.assertEqual(plan["agent"], "claude")
            outcome = apply_upgrade(root, str(plan["plan_id"]))
            self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))
            # A ready state is moved back to verifying so the agent re-checks.
            self.assertEqual(inspect_state(root)["state"], "verifying")

            guidance = handoff(
                root,
                str(plan["plan_id"]),
                mode="upgrade",
                previous_version="2.0.0",
                reasons=["Placeholders: 1 placeholder"],
            )
            self.assertEqual(guidance["mode"], "upgrade")
            self.assertEqual(guidance["previous_version"], "2.0.0")
            prompt = guidance["prompt"]
            self.assertIn("HEK was upgraded from 2.0.0", prompt)
            self.assertIn("Version snapshot pushed from Core", prompt)
            self.assertIn(UPGRADE_SNAPSHOT_REL, prompt)
            self.assertIn("logical Core-hosted asset paths, not project files", prompt)
            self.assertIn("never try to read `.hek/kit/**`", prompt)
            self.assertNotIn(".hek/kit/engineering/SKILL.md", prompt)
            self.assertEqual(guidance["version_snapshot_file"], UPGRADE_SNAPSHOT_REL)
            self.assertEqual(guidance["version_snapshot"]["from_version"], "2.0.0")
            self.assertEqual(guidance["version_snapshot"]["to_version"], KIT_VERSION)
            self.assertIn(f"2.0.0 -> {KIT_VERSION}", prompt)
            self.assertIn("hek_project_check", prompt)
            self.assertIn("engineering Skill", prompt)
            self.assertIn("hek://skill/engineering", prompt)
            self.assertIn("hek_skill_read", prompt)
            self.assertNotIn("~/.hek-desktop/skills/engineering", prompt)
            self.assertIn("hek_onboarding_state_set", prompt)
            self.assertNotIn("hek onboarding-state", prompt)
            self.assertIn("Placeholders: 1 placeholder", prompt)
            self.assertIn("verifying -> ready", prompt)
            self.assertTrue(Path(guidance["guide"]).is_file())
            self.assertEqual(guidance["engineering_skill_resource"], "hek://skill/engineering")
            self.assertNotIn("engineering_skill", guidance)
            self.assertIn("hek_skill_read", guidance["mcp"]["tools"])
            # Agent can complete the state machine after re-running check.
            finished = transition(root, "ready", message="upgrade verified")
            self.assertEqual(finished["state"], "ready")

    def test_upgrade_writes_version_snapshots_and_pushes_diff_to_agent(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "snapshot-upgrade")
            self.assertEqual(init_project(root, unit_id="snapshot-upgrade").get("status"), "ok")
            installed_snapshot_path = root / VERSION_SNAPSHOT_REL
            self.assertTrue(installed_snapshot_path.is_file())
            installed_snapshot = json.loads(installed_snapshot_path.read_text(encoding="utf-8"))
            self.assertEqual(installed_snapshot["core_version"], KIT_VERSION)
            self.assertTrue(verify_snapshot_digest(installed_snapshot))
            self.assertEqual(installed_snapshot["snapshot_digest"], build_snapshot()["snapshot_digest"])

            # Simulate an older installed version with a drifted/partial manifest.
            (root / ".hek" / "VERSION").write_text("2.0.0\n", encoding="utf-8")
            kit_path = root / ".hek" / "state" / "kit-identity.json"
            kit = json.loads(kit_path.read_text(encoding="utf-8"))
            kit["kit_version"] = "2.0.0"
            kit["source_fingerprint"] = "old-fingerprint"
            kit["files"][".hek/kit/core/README.md"] = "sha256:" + "0" * 64
            kit["files"][".hek/kit/legacy/removed.md"] = "sha256:" + "1" * 64
            kit["files"].pop(".hek/kit/templates/README.md", None)
            kit_path.write_text(json.dumps(kit, indent=2) + "\n", encoding="utf-8")
            # Remove the old target snapshot so the upgrade plan recreates it.
            installed_snapshot_path.unlink()

            plan = plan_upgrade(root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            target = {action["target"] for action in plan["plan"]["actions"]}
            self.assertIn(VERSION_SNAPSHOT_REL, target)
            self.assertIn(UPGRADE_SNAPSHOT_REL, target)
            outcome = apply_upgrade(root, str(plan["plan_id"]))
            self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))

            snapshot_file = root / UPGRADE_SNAPSHOT_REL
            self.assertTrue(snapshot_file.is_file())
            upgrade_snapshot = json.loads(snapshot_file.read_text(encoding="utf-8"))
            self.assertEqual(upgrade_snapshot["from_version"], "2.0.0")
            self.assertEqual(upgrade_snapshot["to_version"], KIT_VERSION)
            self.assertTrue(upgrade_snapshot["baseline_available"])
            self.assertEqual(upgrade_snapshot["baseline_source"], "project-kit-identity")
            changes = upgrade_snapshot["changes"]["kit_files"]
            self.assertIn(".hek/kit/core/README.md", changes["modified"])
            self.assertIn(".hek/kit/templates/README.md", changes["added"])
            self.assertIn(".hek/kit/legacy/removed.md", changes["removed"])
            self.assertFalse(upgrade_snapshot["changes"]["contracts"]["available"])

            refreshed = json.loads((root / VERSION_SNAPSHOT_REL).read_text(encoding="utf-8"))
            self.assertEqual(refreshed["core_version"], KIT_VERSION)
            self.assertTrue(verify_snapshot_digest(refreshed))

            guidance = handoff(
                root,
                str(plan["plan_id"]),
                mode="upgrade",
                previous_version="2.0.0",
            )
            self.assertEqual(guidance["version_snapshot"], upgrade_snapshot)
            self.assertEqual(guidance["version_snapshot_file"], UPGRADE_SNAPSHOT_REL)
            self.assertIn("kit files: +1 ~1 -1", guidance["prompt"])
            self.assertIn("contracts: baseline unavailable", guidance["prompt"])

    def test_upgrade_not_required_when_current(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "current-project")
            self.assertEqual(init_project(root, unit_id="current-project").get("status"), "ok")
            plan = plan_upgrade(root)
            self.assertEqual(plan["status"], "blocked")
            self.assertIn("upgrade.not-required", [item["code"] for item in plan["diagnostics"]])

    def test_reinstall_restores_hek_owned_files_and_keeps_facts(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "reinstall-project")
            self.assertEqual(init_project(root, unit_id="reinstall-project").get("status"), "ok")
            policy = root / ".hek" / "project" / "agent-policy.yaml"
            policy.write_text(policy.read_text(encoding="utf-8") + "\n# keep me\n", encoding="utf-8")
            context = root / ".hek" / "context" / "AI.md"
            context.unlink()
            kit = root / ".hek" / "state" / "kit-identity.json"
            kit.unlink()

            plan = plan_reinstall(root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            self.assertEqual(plan["mode"], "reinstall")
            targets = {action["target"] for action in plan["plan"]["actions"]}
            self.assertIn(".hek/context/AI.md", targets)
            self.assertIn(".hek/state/kit-identity.json", targets)
            self.assertNotIn(".hek/project/agent-policy.yaml", targets)

            outcome = apply_reinstall(root, str(plan["plan_id"]))
            self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))
            self.assertTrue(context.is_file())
            self.assertTrue(kit.is_file())
            self.assertIn("# keep me", policy.read_text(encoding="utf-8"))
            self.assertEqual(
                (root / ".hek" / "VERSION").read_text(encoding="utf-8").strip(),
                KIT_VERSION,
            )
            self.assertTrue(check_installation(root)["ok"])

    def test_reinstall_requires_installed_project(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "not-installed")
            plan = plan_reinstall(root)
            self.assertEqual(plan["status"], "blocked")
            self.assertIn("upgrade.not-installed", [item["code"] for item in plan["diagnostics"]])


if __name__ == "__main__":
    unittest.main()
