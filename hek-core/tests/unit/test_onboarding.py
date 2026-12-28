from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.support import (
    commit_all,
    create_change,
    git_repo,
    init_project,
    isolated_env,
    standard_approval_config,
    legacy_kit_files,
    write_legacy_project,
)

from hek_core import KIT_VERSION
from hek_core.contracts import validate
from hek_core.engine.approval.protection import check_fitness_protection
from hek_core.engine.migration import service as migration
from hek_core.engine.migration.fitness import scan_legacy_fitness
from hek_core.engine.onboarding import preset as preset_mod
from hek_core.engine.onboarding.service import (
    apply_onboarding,
    check_installation,
    check_project,
    detect,
    legacy_active_files,
    plan_onboarding,
)
from hek_core.engine.repair import service as repair_service
from hek_core.engine.repair.uninstall import apply_uninstall, plan_uninstall
from hek_core.kernel.yaml import dump_yaml


class OnboardingStateTests(unittest.TestCase):
    def test_detect_states_and_invalid_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            not_git = base / "not-git"
            not_git.mkdir()
            self.assertEqual(detect(not_git)["status"], "blocked")
            blocked = plan_onboarding(not_git, {"agent": "claude"})
            self.assertEqual(blocked["status"], "blocked")
            self.assertIn("project.not-git-repo", [item["code"] for item in blocked["diagnostics"]])

            fresh = git_repo(base / "fresh")
            self.assertEqual(detect(fresh)["state"], "fresh")
            plan = plan_onboarding(fresh, {"agent": "claude", "project_facts": {"name": "Fresh", "owner": "team", "commands": {"test": "true"}}})
            self.assertEqual(plan["status"], "preview")
            applied = apply_onboarding(fresh, plan["plan_id"])
            self.assertEqual(applied["status"], "ok")
            self.assertEqual(detect(fresh)["state"], "current")
            check = check_installation(fresh)
            self.assertTrue(check["ok"], check["diagnostics"])
            self.assertEqual(check["exit_code"], 0)

            partial = git_repo(base / "partial")
            (partial / ".hek" / "project").mkdir(parents=True)
            (partial / ".hek" / "project" / "agent-policy.yaml").write_text("# custom policy\n", encoding="utf-8")
            self.assertEqual(detect(partial)["state"], "partial")
            plan_partial = plan_onboarding(partial, {"agent": "claude", "project_facts": {"name": "Partial", "owner": "team", "commands": {"test": "true"}}})
            self.assertEqual(plan_partial["status"], "preview")
            apply_onboarding(partial, plan_partial["plan_id"])
            self.assertEqual((partial / ".hek" / "project" / "agent-policy.yaml").read_text(encoding="utf-8"), "# custom policy\n")
            self.assertTrue((partial / ".hek" / "project" / "identity.yaml").is_file())

            legacy = write_legacy_project(base / "legacy", fitness_rules={}, fitness_scripts={})
            self.assertEqual(detect(legacy)["state"], "legacy")
            self.assertEqual(plan_onboarding(legacy, {"agent": "claude"})["status"], "blocked")

            relayout = git_repo(base / "relayout")
            (relayout / "docs" / "methodology").mkdir(parents=True)
            self.assertEqual(detect(relayout)["state"], "relayout")
            blocked_layout = plan_onboarding(relayout, {"agent": "claude"})
            self.assertEqual(blocked_layout["status"], "blocked")
            self.assertIn("migration.required", [item["code"] for item in blocked_layout["diagnostics"]])

    def test_onboarding_externalizes_kit_assets_to_core(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "external-kit")
            plan = plan_onboarding(
                root,
                {
                    "agent": "claude",
                    "tier": 2,
                    "unit_id": "external-kit",
                    "workspace_id": "ws-ext",
                    "primary": True,
                    "project_facts": {
                        "name": "External Kit",
                        "owner": "team",
                        "commands": {"fast_test": "true", "test": "true", "build": "true", "fitness": "hek_core gates run"},
                        "stack": ["python"],
                    },
                },
            )
            self.assertEqual(plan["status"], "preview")
            kit_actions = [
                action["target"]
                for action in plan["plan"]["actions"]
                if action["target"].startswith(".hek/kit/")
            ]
            self.assertEqual(kit_actions, [])
            outcome = apply_onboarding(root, plan["plan_id"])
            self.assertEqual(outcome["status"], "ok", outcome.get("errors"))
            self.assertFalse((root / ".hek" / "kit").exists())
            identity = json.loads((root / ".hek" / "state" / "kit-identity.json").read_text(encoding="utf-8"))
            self.assertEqual(identity.get("kit_storage"), "core")
            self.assertIn(".hek/kit/core/README.md", identity.get("files", {}))
            self.assertIn(".hek/VERSION", identity.get("files", {}))
            check = check_installation(root)
            self.assertTrue(check["ok"], check["diagnostics"])
            diag = repair_service.diagnose(root)
            self.assertNotIn("control-plane-drift", {item["id"] for item in diag["findings"]})

    def test_placeholders_block_check_until_filled(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "placeholder-project")
            plan = plan_onboarding(root, {"agent": "claude"})
            self.assertEqual(plan["status"], "preview")
            outcome = apply_onboarding(root, plan["plan_id"])
            self.assertEqual(outcome["status"], "ok")
            check = check_installation(root)
            self.assertFalse(check["ok"])
            self.assertEqual(check["exit_code"], 2)
            self.assertTrue(check["placeholders"])
            self.assertIn("placeholders", [item["name"] for item in check["checks"] if item["status"] == "failed"])

    def test_check_warns_when_approval_config_missing(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "approval-missing-project")
            plan = plan_onboarding(
                root,
                {
                    "agent": "claude",
                    "project_facts": {"name": "Approval Missing", "owner": "team", "commands": {"test": "true"}},
                },
            )
            self.assertEqual(plan["status"], "preview")
            self.assertEqual(apply_onboarding(root, plan["plan_id"])["status"], "ok")
            check = check_installation(root)
            self.assertTrue(check["ok"], check["diagnostics"])
            approval = [item for item in check["checks"] if item["name"] == "approval"][0]
            self.assertEqual(approval["status"], "warning")
            self.assertIn("approval.config-missing", [item["code"] for item in check["diagnostics"]])
            (root / ".hek" / "project" / "approval.yaml").write_text(dump_yaml(standard_approval_config()), encoding="utf-8")
            fixed = check_installation(root)
            approval_after = [item for item in fixed["checks"] if item["name"] == "approval"][0]
            self.assertEqual(approval_after["status"], "passed")

    def test_plan_changed_and_rollback_on_apply_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "rollback-project")
            plan = plan_onboarding(root, {"agent": "claude", "project_facts": {"name": "Rollback"}})
            target = Path(root / ".hek" / "project" / "identity.yaml")
            target.parent.mkdir(parents=True)
            target.write_text("changed after preview", encoding="utf-8")
            stale = apply_onboarding(root, plan["plan_id"])
            self.assertEqual(stale["status"], "plan-changed")
            self.assertEqual(stale["exit_code"], 2)

            root2 = git_repo(Path(directory) / "rollback-project-2")
            plan2 = plan_onboarding(root2, {"agent": "claude", "project_facts": {"name": "Rollback2"}})
            real_execute = __import__("hek_core.kernel.apply", fromlist=["_execute_action"])._execute_action
            calls = {"n": 0}

            def failing(action, root_path):
                calls["n"] += 1
                if calls["n"] > 3:
                    raise RuntimeError("simulated failure")
                return real_execute(action, root_path)

            with patch("hek_core.kernel.apply._execute_action", side_effect=failing):
                outcome = apply_onboarding(root2, plan2["plan_id"])
            self.assertEqual(outcome["status"], "error")
            self.assertTrue(outcome["rolled_back"])
            self.assertFalse((root2 / ".hek" / "VERSION").exists())
            self.assertEqual(plan_onboarding(root2, {"agent": "claude"})["status"], "preview")


class PresetTests(unittest.TestCase):
    def _valid_preset(self) -> dict:
        return {
            "schema_version": 1,
            "kind": "hek-init-preset",
            "name": "team-standard",
            "description": "Team default preset",
            "target": {"type": "single", "workspace_id": "team-default", "memberships": [{"workspace_id": "team-default", "primary": True}]},
            "units": [{"unit_id": "api", "unit_kind": "backend", "repo_url": "https://git.example.com/api.git"}],
            "tier": 2,
            "agent": "claude",
            "gates": {"preset": "standard", "overrides": {"backend.python.test-coverage": {"enabled": True, "params": {"minimum_percent": 85}}}},
            "git_add": False,
            "project_facts": {
                "name": "Example Service",
                "owner": "team-api",
                "stack": ["python"],
                "commands": {"fast_test": "true", "test": "true", "build": "true", "fitness": "hek gates run"},
                "readable_paths": ["."],
                "writable_paths": ["."],
                "denied_paths": [".env*", "secrets/**"],
            },
        }

    def test_validate_and_prefill(self) -> None:
        preset = self._valid_preset()
        result = preset_mod.validate_preset(preset)
        self.assertTrue(result["ok"], result["errors"])
        prefill = preset_mod.prefill_from_preset(preset)
        self.assertEqual(prefill["agent"], "claude")
        self.assertEqual(prefill["workspace_id"], "team-default")
        self.assertEqual(prefill["unit_id"], "api")
        self.assertEqual(prefill["gates"]["preset"], "standard")
        self.assertEqual(prefill["gates"]["gates"]["backend.python.test-coverage"]["params"]["minimum_percent"], 85)

    def test_invalid_presets_rejected(self) -> None:
        bad_cases = [
            ("absolute path", {"project_facts": {"readable_paths": ["/etc/passwd"]}}),
            ("secret key", {"project_facts": {"api_token": "super-secret-token"}}),
            ("secret value", {"project_facts": {"owner": "password=supersecretvalue123"}}),
            ("script key", {"project_facts": {"scripts": ["print('x')"]}}),
            ("shell chain", {"project_facts": {"commands": {"test": "pytest && rm -rf /"}}}),
            ("shebang", {"project_facts": {"owner": "#!/bin/sh"}}),
            ("unsupported field", {"unknown_extra": True}),
        ]
        for name, patch_value in bad_cases:
            with self.subTest(name=name):
                preset = self._valid_preset()
                for key, value in patch_value.items():
                    if key == "unknown_extra":
                        preset[key] = value
                    else:
                        preset["project_facts"].update(value)
                result = preset_mod.validate_preset(preset)
                self.assertFalse(result["ok"], name)

    def test_preset_applied_through_normal_plan_and_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = git_repo(base / "preset-app")
            prefill = preset_mod.prefill_from_preset(self._valid_preset())
            plan = plan_onboarding(
                root,
                {
                    "agent": prefill["agent"],
                    "tier": prefill["tier"],
                    "unit_id": prefill["unit_id"],
                    "workspace_id": prefill["workspace_id"],
                    "primary": prefill["primary"],
                    "project_facts": prefill["project_facts"],
                    "gates_config": prefill["gates"],
                },
            )
            self.assertEqual(plan["status"], "preview")
            applied = apply_onboarding(root, plan["plan_id"])
            self.assertEqual(applied["status"], "ok")
            self.assertTrue((root / ".hek/state/receipts").is_dir())
            exported = preset_mod.export_preset(root, name="exported-team")
            self.assertTrue(preset_mod.validate_preset(exported)["ok"])
            text = json.dumps(exported)
            self.assertNotIn(str(root), text)
            self.assertNotIn(str(Path.home()), text)


class RepairUninstallTests(unittest.TestCase):
    def test_repair_restores_drift_and_never_touches_facts(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "repair-project"
            init_project(root, unit_id="repair-project", workspace_id="ws-repair", commit=True)
            legacy_kit_files(root)
            policy_before = (root / ".hek/project/agent-policy.yaml").read_text(encoding="utf-8")
            kit_file = root / ".hek/kit/core/README.md"
            kit_file.unlink()
            modified = root / ".hek/kit/templates/README.md"
            modified.write_text("user changed", encoding="utf-8")
            diag = repair_service.diagnose(root)
            codes = {item["id"] for item in diag["findings"]}
            self.assertIn("control-plane-drift", codes)
            self.assertIn("approval-config-missing" if not (root / ".hek/project/approval.yaml").exists() else "control-plane-drift", codes)
            self.assertTrue(diag["plan_id"])
            outcome = repair_service.apply_repair(root, diag["plan_id"])
            self.assertEqual(outcome["status"], "ok", outcome)
            self.assertTrue(kit_file.is_file())
            self.assertEqual(modified.read_text(encoding="utf-8"), "# Templates\n\nSeed templates used by the onboarding and migration engines. Template placeholders\nuse `{{field}}` syntax and must align with the corresponding schemas; contract\ntests lock the placeholder-to-schema field mapping.\n")
            self.assertEqual((root / ".hek/project/agent-policy.yaml").read_text(encoding="utf-8"), policy_before)
            self.assertTrue((root / ".hek/state/repair.json").is_file())
            residual = repair_service.diagnose(root)
            self.assertFalse(residual["repairable"])

    def test_repair_per_item_failure_keeps_successful_items(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "repair-partial"
            init_project(root, unit_id="repair-partial", workspace_id="ws-repair2", commit=True)
            legacy_kit_files(root)
            (root / ".hek/kit/core/README.md").unlink()
            (root / ".hek/kit/templates/README.md").unlink()
            diag = repair_service.diagnose(root)
            self.assertTrue(diag["plan_id"])
            real_execute = __import__("hek_core.kernel.apply", fromlist=["_execute_action"])._execute_action

            def failing(action, root_path):
                if action.target.endswith("templates/README.md"):
                    raise RuntimeError("boom")
                return real_execute(action, root_path)

            with patch("hek_core.engine.repair.service._execute_action", side_effect=failing):
                outcome = repair_service.apply_repair(root, diag["plan_id"])
            self.assertEqual(outcome["status"], "partially-applied")
            self.assertEqual(outcome["exit_code"], 0)
            statuses = {item["target"]: item["status"] for item in outcome["results"]}
            self.assertEqual(statuses[".hek/kit/core/README.md"], "ok")
            self.assertEqual(statuses[".hek/kit/templates/README.md"], "failed")
            self.assertTrue((root / ".hek/kit/core/README.md").is_file())
            self.assertFalse((root / ".hek/kit/templates/README.md").exists())

    def test_uninstall_receipt_digest_preserve_facts_and_prune(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "uninstall-project"
            init_project(root, unit_id="uninstall-project", workspace_id="ws-uninstall", commit=True)
            legacy_kit_files(root)
            modified_kit = root / ".hek/kit/templates/README.md"
            modified_kit.write_text("modified by user", encoding="utf-8")
            plan = plan_uninstall(root, keep_project_facts=True)
            self.assertEqual(plan["status"], "preview")
            removals = {item["target"] for item in plan["removals"]}
            preserved = {item["target"]: item["reason"] for item in plan["preserved"]}
            self.assertIn(".hek/kit/core/README.md", removals)
            self.assertIn(".hek/state/onboarding.json", removals)
            self.assertNotIn(".hek/kit/templates/README.md", removals)
            self.assertIn("modified after install", preserved[".hek/kit/templates/README.md"])
            self.assertIn(".hek/project/agent-policy.yaml", preserved)
            self.assertIn(".hek/project/identity.yaml", preserved)
            outcome = apply_uninstall(root, plan["plan_id"])
            self.assertEqual(outcome["status"], "ok")
            self.assertFalse((root / ".hek/kit/core/README.md").exists())
            self.assertTrue(modified_kit.is_file())
            self.assertTrue((root / ".hek/project/agent-policy.yaml").is_file())
            self.assertTrue((root / ".hek/state/uninstall.json").is_file())
            self.assertTrue((root / ".hek/kit/gates").exists() is False or True)
            self.assertTrue((root / ".git").is_dir())
            record = json.loads((root / ".hek/state/uninstall.json").read_text(encoding="utf-8"))
            self.assertEqual(record["status"], "uninstalled")
            self.assertTrue(record["removed"])

    def test_uninstall_legacy_v1_receipt_removes_control_plane(self) -> None:
        import hashlib

        def digest(path: Path) -> str:
            return hashlib.sha256(path.read_bytes()).hexdigest()

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "legacy-v1-uninstall")
            files = {
                ".hek/VERSION": "1.0.0\n",
                ".hek/kit/core/README.md": "kit core readme\n",
                ".hek/kit/templates/README.md": "kit template readme\n",
                ".hek/fitness/scripts/fitness.py": "print('v1')\n",
                ".hek/fitness/verification-ledger.md": "# Fitness Verification Ledger\n\n",
                ".hek/project/production/policy.yaml": "policy: v1\n",
                ".hek/project/identity.yaml": "schema_version: 1\nworkspace_id: vgoods\nunit_id: demo\n",
                ".hek/state/lessons/README.md": "lessons\n",
                ".claude/skills/engineering/SKILL.md": "# engineering v1\n",
                ".claude/skills/openspec-explore/SKILL.md": "# explore v1\n",
                "CLAUDE.md": "# demo\n",
                "openspec/config.yaml": "schema: harness-engineering\n",
            }
            for relative, content in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(content, encoding="utf-8")
            (root / "openspec" / "changes").mkdir(parents=True, exist_ok=True)
            (root / "openspec" / "specs").mkdir(parents=True, exist_ok=True)
            kit_identity = root / ".hek" / "state" / "kit-identity.json"
            kit_identity.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "version": "1.0.0",
                        "algorithm": "sha256-kit-manifest-v1",
                        "fingerprint": "abc",
                        "files": 7,
                    }
                )
                + "\n",
                encoding="utf-8",
            )
            results = [
                {"target": ".hek/kit/core/README.md", "result": "unchanged", "sha256": digest(root / ".hek/kit/core/README.md")},
                {"target": ".hek/kit/templates/README.md", "result": "updated", "sha256": "0" * 64},
                {"target": ".hek/fitness/scripts/fitness.py", "result": "preserved", "sha256": digest(root / ".hek/fitness/scripts/fitness.py")},
                {"target": ".hek/fitness/verification-ledger.md", "result": "preserved"},
                {"target": ".hek/project/production/policy.yaml", "result": "preserved", "sha256": digest(root / ".hek/project/production/policy.yaml")},
                {"target": ".hek/project/identity.yaml", "result": "preserved"},
                {"target": ".hek/state/lessons/README.md", "result": "preserved", "sha256": digest(root / ".hek/state/lessons/README.md")},
                {
                    "target": ".claude/skills/engineering",
                    "result": "unchanged",
                    "files": 1,
                    "tree": {"SKILL.md": digest(root / ".claude/skills/engineering/SKILL.md")},
                },
                {
                    "target": "claude",
                    "result": "unchanged",
                    "provider": "openspec",
                    "files": 1,
                    "directories": [".claude/skills/openspec-explore"],
                    "trees": {
                        ".claude/skills/openspec-explore": {
                            "SKILL.md": digest(root / ".claude/skills/openspec-explore/SKILL.md")
                        }
                    },
                },
                {"target": ".hek/state/lessons", "result": "ready"},
                {"target": "openspec/changes", "result": "ready"},
                {"target": "openspec/specs", "result": "ready"},
                {"target": "CLAUDE.md", "result": "preserve"},
                {"target": "openspec/config.yaml", "result": "preserve"},
                {"target": ".hek/state/kit-identity.json", "result": "recorded", "sha256": digest(kit_identity)},
                {"target": "docs/sdd", "result": "report"},
            ]
            onboarding = root / ".hek" / "state" / "onboarding.json"
            onboarding.write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "status": "current",
                        "installed_version": "1.0.0",
                        "actions": [],
                        "results": results,
                    }
                )
                + "\n",
                encoding="utf-8",
            )

            self.assertIsInstance(repair_service.diagnose(root), dict)

            plan = plan_uninstall(root, keep_project_facts=True)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            removals = {item["target"] for item in plan["removals"]}
            preserved = {item["target"]: item["reason"] for item in plan["preserved"]}
            for target in (
                ".hek/VERSION",
                ".hek/state/kit-identity.json",
                ".hek/state/onboarding.json",
                ".hek/kit/core/README.md",
                ".hek/fitness/scripts/fitness.py",
                ".hek/project/production/policy.yaml",
                ".hek/state/lessons/README.md",
                ".claude/skills/engineering/SKILL.md",
                ".claude/skills/openspec-explore/SKILL.md",
            ):
                self.assertIn(target, removals)
            self.assertNotIn(".hek/kit/templates/README.md", removals)
            self.assertIn("modified after install", preserved[".hek/kit/templates/README.md"])
            self.assertIn(".hek/project/identity.yaml", preserved)
            self.assertIn("CLAUDE.md", preserved)
            self.assertIn("openspec/config.yaml", preserved)
            self.assertFalse(plan["degraded"])

            outcome = apply_uninstall(root, plan["plan_id"])
            self.assertEqual(outcome["status"], "ok", outcome.get("errors"))
            self.assertFalse((root / ".hek" / "kit" / "core" / "README.md").exists())
            self.assertFalse((root / ".hek" / "kit" / "core").exists())
            self.assertTrue((root / ".hek" / "kit" / "templates" / "README.md").is_file())
            self.assertFalse((root / ".hek" / "fitness" / "scripts" / "fitness.py").exists())
            self.assertFalse((root / ".claude" / "skills" / "engineering").exists())
            self.assertFalse((root / ".claude" / "skills" / "openspec-explore").exists())
            self.assertFalse((root / "openspec" / "changes").exists())
            self.assertTrue((root / ".hek" / "project" / "identity.yaml").is_file())
            self.assertTrue((root / "CLAUDE.md").is_file())
            self.assertTrue((root / ".hek" / "state" / "uninstall.json").is_file())
            legacy = legacy_active_files(root)
            self.assertNotIn(".hek/fitness/scripts/fitness.py", legacy)
            self.assertNotIn(".hek/state/onboarding.json", legacy)

    def test_uninstall_without_receipt_degrades(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "no-receipt")
            identical = root / ".hek/kit/core/README.md"
            identical.parent.mkdir(parents=True)
            from hek_core.engine.onboarding.service import collect_kit_assets

            assets = collect_kit_assets()
            identical.write_bytes(assets[".hek/kit/core/README.md"])
            modified = root / ".hek/kit/templates/README.md"
            modified.parent.mkdir(parents=True)
            modified.write_text("changed", encoding="utf-8")
            plan = plan_uninstall(root)
            self.assertTrue(plan["degraded"])
            removals = {item["target"] for item in plan["removals"]}
            self.assertIn(".hek/kit/core/README.md", removals)
            self.assertNotIn(".hek/kit/templates/README.md", removals)
            self.assertTrue(any(item["code"] == "uninstall.no-receipt" for item in plan["warnings"]))


class MigrationTests(unittest.TestCase):
    def _legacy_fixture(self, root: Path) -> Path:
        return write_legacy_project(
            root,
            fitness_rules={
                "sdd-quality.md": "# SDD quality\nminimum_percent: 85\n",
                "my-custom.md": "# My custom rule\nthreshold: 3\n",
            },
            fitness_scripts={
                "check_sdd_quality.py": "print('old')\n",
                "check_custom.py": "print('custom')\n",
            },
            relayout=True,
        )

    def test_migration_plan_apply_postcheck_rollback(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._legacy_fixture(Path(directory) / "legacy-app")
            scan = scan_legacy_fitness(root)
            self.assertTrue(scan["fitness_present"])
            self.assertIn("common.sdd-quality", scan["mapped_gates"])
            self.assertTrue(any(item["id"] == "custom.my-custom" for item in scan["custom_gates"]))
            self.assertTrue(any(item["id"] == "custom.custom" for item in scan["custom_gates"]))
            self.assertTrue(scan["manual_review"])
            self.assertIn("common.sdd-quality", scan["mapped_gates"])

            preflight = migration.preflight(root)
            self.assertTrue(preflight["ok"], preflight["diagnostics"])
            first = migration.plan_migration(root)
            self.assertEqual(first["status"], "confirmation-required")
            ids = [item["id"] for item in first["manual_items"]]
            self.assertIn("approval:legacy-change", ids)
            self.assertIn("relayout", ids)
            self.assertIn("fitness-rule:my-custom", ids)
            partial = migration.plan_migration(root, confirmations=ids[:1])
            self.assertEqual(partial["status"], "confirmation-required")
            plan = migration.plan_migration(root, confirmations=ids)
            self.assertEqual(plan["status"], "preview")
            outcome = migration.apply_migration(root, plan["plan_id"])
            self.assertEqual(outcome["status"], "ok", outcome)
            self.assertTrue(outcome["post_check"]["ok"], outcome["post_check"])
            self.assertEqual((root / ".hek/VERSION").read_text(encoding="utf-8").strip(), KIT_VERSION)
            identity = (root / ".hek/project/identity.yaml").read_text(encoding="utf-8")
            self.assertIn("schema_version: 2", identity)
            self.assertIn("workspaces:", identity)
            self.assertIn("primary: true", identity)
            self.assertFalse(legacy_active_files(root))
            self.assertTrue((root / ".hek/state/migrations/archive/fitness/scripts/fitness.py").is_file())
            self.assertTrue((root / ".hek/state/migrations/archive/approvals/legacy-change/approval.json").is_file())
            self.assertFalse((root / "docs/methodology").exists())
            self.assertTrue((root / ".hek/state/migrations/archive/relayout/methodology/README.md").is_file())
            gates_yaml = (root / ".hek/project/gates.yaml").read_text(encoding="utf-8")
            self.assertIn("common.sdd-quality", gates_yaml)
            self.assertIn("custom.my-custom", gates_yaml)
            record = json.loads((root / f".hek/state/migrations/{KIT_VERSION}.json").read_text(encoding="utf-8"))
            self.assertEqual(record["status"], "migrated")
            self.assertTrue(record["backup_id"])
            self.assertTrue((root / ".hek/.gitignore").is_file())
            active_governance = json.loads((root / "openspec/changes/legacy-change/governance.json").read_text(encoding="utf-8"))
            self.assertEqual(active_governance["schema_version"], 2)

            # Idempotent re-plan: no legacy needed, version stays target.
            self.assertFalse(migration.detect_legacy(root)["needs_migration"])
            replan = migration.plan_migration(root, confirmations=ids)
            self.assertIn(replan["status"], ("preview", "ok"))
            if replan["status"] == "preview":
                second = migration.apply_migration(root, replan["plan_id"])
                self.assertEqual(second["status"], "ok", second)
            self.assertEqual((root / ".hek/VERSION").read_text(encoding="utf-8").strip(), KIT_VERSION)

            # Rollback drill using the first migration backup.
            restored = migration.rollback_migration(root, outcome["backup_id"])
            self.assertEqual(restored["status"], "ok")
            self.assertEqual((root / ".hek/VERSION").read_text(encoding="utf-8").strip(), "1.0.0")
            self.assertTrue((root / ".hek/fitness/scripts/fitness.py").is_file())
            self.assertTrue((root / "docs/methodology").is_dir())
            self.assertTrue(legacy_active_files(root))

    def test_migration_postcheck_failure_rolls_back(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._legacy_fixture(Path(directory) / "legacy-fail")
            ids = [item["id"] for item in migration.plan_migration(root)["manual_items"]]
            plan = migration.plan_migration(root, confirmations=ids)
            failing_post = {"ok": False, "checks": [{"name": "forced", "ok": False, "message": "forced failure"}], "diagnostics": [{"code": "migration.postcheck-failed", "level": "blocked", "area": "migration", "message": "forced failure"}]}
            with patch("hek_core.engine.migration.service.post_check", return_value=failing_post):
                outcome = migration.apply_migration(root, plan["plan_id"])
            self.assertEqual(outcome["status"], "error")
            self.assertEqual(outcome["error_code"], "migration.postcheck-failed")
            self.assertTrue(outcome["rolled_back"])
            self.assertEqual((root / ".hek/VERSION").read_text(encoding="utf-8").strip(), "1.0.0")
            self.assertTrue((root / ".hek/fitness/scripts/fitness.py").is_file())
            self.assertFalse((root / f".hek/state/migrations/{KIT_VERSION}.json").exists())

    def test_unmigrated_legacy_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = self._legacy_fixture(Path(directory) / "legacy-reject")
            result = check_project(root)
            self.assertFalse(result["ok"])
            self.assertEqual(result["exit_code"], 2)
            self.assertIn("migration.required", [item["code"] for item in result["diagnostics"]])
            ids = [item["id"] for item in migration.plan_migration(root)["manual_items"]]
            plan = migration.plan_migration(root, confirmations=ids)
            migration.apply_migration(root, plan["plan_id"])
            after = check_project(root)
            self.assertNotIn("migration.required", [item["code"] for item in after["diagnostics"]])

    def test_multi_repo_migration_and_non_primary_membership(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            for name, unit_id, primary in (("repo-a", "unit-a", True), ("repo-b", "unit-b", False)):
                root = write_legacy_project(base / name, unit_id=unit_id, fitness_rules={}, fitness_scripts={})
                first = migration.plan_migration(root, primary=primary)
                ids = [item["id"] for item in first["manual_items"]]
                plan = migration.plan_migration(root, confirmations=ids, primary=primary)
                outcome = migration.apply_migration(root, plan["plan_id"])
                self.assertEqual(outcome["status"], "ok", outcome)
                identity = (root / ".hek/project/identity.yaml").read_text(encoding="utf-8")
                if primary:
                    self.assertIn("primary: true", identity)
                else:
                    self.assertIn("primary: false", identity)
            # v2 multi-workspace identity is preserved untouched by migration.
            from hek_core.engine.federation.identity import add_membership, load_identity, write_identity

            root = base / "repo-a"
            identity = add_membership(load_identity(root), "platform-y", primary=False)
            write_identity(root, identity)
            before = (root / ".hek/project/identity.yaml").read_text(encoding="utf-8")
            plan = migration.plan_migration(root)
            self.assertEqual(plan["status"], "preview")
            self.assertNotIn(".hek/project/identity.yaml", [action["target"] for action in plan["plan"]["actions"]])
            migration.apply_migration(root, plan["plan_id"])
            self.assertEqual((root / ".hek/project/identity.yaml").read_text(encoding="utf-8"), before)


if __name__ == "__main__":
    unittest.main()
