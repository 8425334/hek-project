from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support import (
    commit_all,
    coordinator_governance,
    create_change,
    init_project,
    isolated_env,
    standard_approval_config,
    standard_approvers,
)

from hek_core.contracts import validate
from hek_core.engine.approval import center
from hek_core.engine.approval import config as approval_config
from hek_core.engine.approval.protection import check_fitness_protection, legacy_env_validation, protected_digest, changed_protected_paths
from hek_core.engine.gates import service as gates_service


def _project(directory: Path) -> Path:
    root = directory / "approval-project"
    root.mkdir()
    init_project(root, unit_id="approval-project", workspace_id="ws-approval", commit=True)
    return root


class ApprovalCenterTests(unittest.TestCase):
    def test_single_approver_design_approval_and_invalidation(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            create_change(root, "add-export")
            preview = center.preview_approval(root, scope="design", subject_id="add-export", requester="agent", change_id="add-export")
            self.assertEqual([item["id"] for item in preview["candidates"]], ["alice"])
            self.assertEqual(preview["approval_mode"], "single")
            self.assertTrue(preview["digest"].startswith("sha256:"))
            with self.assertRaises(center.ApprovalError) as caught:
                center.approve_subject(root, scope="design", subject_id="add-export", approver_id="alice", requester="agent", channel="cli", change_id="add-export")
            self.assertEqual(caught.exception.code, "approval.channel-forbidden")
            result = center.approve_subject(
                root,
                scope="design",
                subject_id="add-export",
                approver_id="alice",
                requester="agent",
                channel="desktop-gui",
                change_id="add-export",
                expected_digest=preview["digest"],
            )
            record = result["record"]
            self.assertEqual(validate("approval.v2", record), [])
            self.assertEqual(len(record["approvers"]), 1)
            self.assertEqual(record["approval_mode"], "single")
            self.assertEqual(record["channel"], "desktop-gui")
            self.assertEqual(record["actors"] if False else record["actor"], "alice")
            self.assertEqual(record["attestation"]["method"], "local-confirm")
            self.assertTrue((root / "openspec/changes/add-export/approval.json").is_file())
            audit_lines = (root / ".hek/state/approvals/audit.jsonl").read_text(encoding="utf-8").strip().splitlines()
            self.assertTrue(any(json.loads(line).get("event") == "approval.created" for line in audit_lines))
            verified = center.verify_approval(root, scope="design", change_id="add-export")
            self.assertTrue(verified["ok"], verified["diagnostics"])
            # Artifact change invalidates the approval.
            (root / "openspec/changes/add-export/design.md").write_text("# changed design\n", encoding="utf-8")
            invalid = center.verify_approval(root, scope="design", change_id="add-export")
            self.assertFalse(invalid["ok"])
            self.assertIn("approval.digest-mismatch", [item["code"] for item in invalid["diagnostics"]])
            with self.assertRaises(center.ApprovalError) as caught:
                center.approve_subject(
                    root,
                    scope="design",
                    subject_id="add-export",
                    approver_id="alice",
                    requester="agent",
                    channel="desktop-gui",
                    change_id="add-export",
                    expected_digest=preview["digest"],
                )
            self.assertEqual(caught.exception.code, "approval.digest-mismatch")

    def test_self_approval_and_authorization_checks(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            create_change(root, "add-x")
            with self.assertRaises(center.ApprovalError) as caught:
                center.approve_subject(root, scope="design", subject_id="add-x", approver_id="alice", requester="alice", channel="desktop-gui", change_id="add-x")
            self.assertEqual(caught.exception.code, "approval.self-approval")
            with self.assertRaises(center.ApprovalError) as caught:
                center.approve_subject(root, scope="design", subject_id="add-x", approver_id="bob", requester="agent", channel="desktop-gui", change_id="add-x")
            self.assertEqual(caught.exception.code, "approval.approver-not-authorized")
            with self.assertRaises(center.ApprovalError) as caught:
                center.approve_subject(root, scope="design", subject_id="add-x", approver_id="ghost", requester="agent", channel="desktop-gui", change_id="add-x")
            self.assertEqual(caught.exception.code, "approval.approver-not-authorized")

    def test_disabled_approver_team_mode_and_missing_config(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "authz-project"
            root.mkdir()
            config = standard_approval_config()
            config["approvers"][0]["enabled"] = False
            init_project(root, unit_id="authz-project", workspace_id="ws-authz", approval_config=config, commit=True)
            create_change(root, "add-y")
            with self.assertRaises(center.ApprovalError) as caught:
                center.approve_subject(root, scope="design", subject_id="add-y", approver_id="alice", requester="agent", channel="desktop-gui", change_id="add-y")
            self.assertEqual(caught.exception.code, "approval.approver-not-authorized")
            # Team mode reserved
            team = standard_approval_config()
            team["approval_mode"] = "team"
            (root / ".hek/project/approval.yaml").write_text(__import__("hek_core.kernel.yaml", fromlist=["dump_yaml"]).dump_yaml(team), encoding="utf-8")
            with self.assertRaises(center.ApprovalError) as caught:
                center.approve_subject(root, scope="design", subject_id="add-y", approver_id="bob", requester="agent", channel="desktop-gui", change_id="add-y")
            self.assertEqual(caught.exception.code, "approval.invalid")
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "nocfg-project"
            init_project(root, unit_id="nocfg-project", workspace_id="ws-nocfg", approval_config=standard_approval_config(), commit=True)
            (root / ".hek/project/approval.yaml").unlink()
            create_change(root, "add-z")
            with self.assertRaises(center.ApprovalError) as caught:
                center.approve_subject(root, scope="design", subject_id="add-z", approver_id="alice", requester="agent", channel="desktop-gui", change_id="add-z")
            self.assertEqual(caught.exception.code, "approval.config-missing")

    def test_approver_config_change_invalidates_record(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            create_change(root, "add-export")
            preview = center.preview_approval(root, scope="design", subject_id="add-export", requester="agent", change_id="add-export")
            center.approve_subject(root, scope="design", subject_id="add-export", approver_id="alice", requester="agent", channel="desktop-gui", change_id="add-export", expected_digest=preview["digest"])
            self.assertTrue(center.verify_approval(root, scope="design", change_id="add-export")["ok"])
            changed = standard_approval_config()
            changed["approvers"][0]["roles"].append("reviewer")
            (root / ".hek/project/approval.yaml").write_text(__import__("hek_core.kernel.yaml", fromlist=["dump_yaml"]).dump_yaml(changed), encoding="utf-8")
            invalid = center.verify_approval(root, scope="design", change_id="add-export")
            self.assertFalse(invalid["ok"])
            self.assertIn("approval.digest-mismatch", [item["code"] for item in invalid["diagnostics"]])

    def test_coordinator_and_production_scopes(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            create_change(
                root,
                "workspace-plan",
                specs=(),
                include_design=False,
                governance=coordinator_governance("ws-approval", "approval-project", "workspace-plan"),
            )
            preview = center.preview_approval(root, scope="coordinator", subject_id="workspace-plan", requester="agent", change_id="workspace-plan")
            self.assertEqual([item["id"] for item in preview["candidates"]], ["alice"])
            record = center.approve_subject(root, scope="coordinator", subject_id="workspace-plan", approver_id="alice", requester="agent", channel="desktop-gui", change_id="workspace-plan", expected_digest=preview["digest"])
            self.assertEqual(record["record"]["subject"]["scope"], "coordinator")
            prod_preview = center.preview_approval(root, scope="production", subject_id="release-2026", requester="agent")
            self.assertEqual([item["id"] for item in prod_preview["candidates"]], ["alice", "bob"])
            prod = center.approve_subject(root, scope="production", subject_id="release-2026", approver_id="bob", requester="agent", channel="desktop-gui", expected_digest=prod_preview["digest"])
            self.assertEqual(prod["record"]["subject"]["scope"], "production")
            self.assertTrue(center.verify_approval(root, scope="production", digest=prod_preview["digest"])["ok"])


class ApprovalConfigTests(unittest.TestCase):
    def test_config_plan_apply_validation_and_protection(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            new_config = standard_approval_config()
            new_config["approvers"].append({"id": "carol", "name": "Carol", "roles": ["tech-lead"], "scopes": ["design"], "enabled": True})
            plan, diagnostics = approval_config.plan_approval_config(root, new_config, reason="add carol")
            self.assertFalse(plan.blocked)
            self.assertEqual(plan.actions[0].target, ".hek/project/approval.yaml")
            from hek_core.kernel.plan_store import apply_stored_plan, save_plan

            save_plan(root, plan, operation="approval.config.apply", extra={"config": new_config})
            outcome = apply_stored_plan(root, plan.plan_id, operation="approval.config.apply")
            self.assertEqual(outcome["status"], "ok")
            loaded = approval_config.load_approval_config(root)
            self.assertIn("carol", [item["id"] for item in loaded["approvers"]])
            self.assertTrue((root / ".hek/state/receipts").is_dir())
            self.assertTrue(outcome.get("backup_id"))
            invalid = standard_approval_config()
            invalid["approvers"][0]["scopes"] = ["unknown-scope"]
            bad_plan, bad_diags = approval_config.plan_approval_config(root, invalid)
            self.assertTrue(bad_plan.blocked)
            self.assertIn("approval.config-invalid", [item.code for item in bad_diags])
            protection = check_fitness_protection(root)
            self.assertTrue(protection["blocked"])
            self.assertFalse(any(item["code"] == "approval.legacy-env-deprecated" for item in protection["diagnostics"]))


class FitnessProtectionAndLegacyEnvTests(unittest.TestCase):
    def test_gui_fitness_approval_and_legacy_env(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            protected = root / ".hek/fitness/rules/custom-rule.md"
            protected.parent.mkdir(parents=True, exist_ok=True)
            protected.write_text("# Custom rule\n", encoding="utf-8")
            initial = check_fitness_protection(root)
            self.assertTrue(initial["blocked"])
            self.assertEqual(initial["diagnostics"][-1]["code"], "approval.fitness-invalid")
            paths = changed_protected_paths(root)
            self.assertIn(".hek/fitness/rules/custom-rule.md", paths)
            digest = protected_digest(root, paths)
            # Legacy env compatibility: complete + matching digest accepted with deprecation warning.
            env = {
                "FITNESS_CHANGE_APPROVED_BY": "alice",
                "FITNESS_CHANGE_APPROVAL_ID": "PR-9",
                "FITNESS_CHANGE_APPROVAL_SOURCE": "ci",
                "FITNESS_CHANGE_APPROVAL_DIGEST": digest,
            }
            legacy = check_fitness_protection(root, env=env)
            self.assertFalse(legacy["blocked"])
            self.assertIn("approval.legacy-env-deprecated", [item["code"] for item in legacy["diagnostics"]])
            # Missing required legacy vars rejected.
            incomplete = check_fitness_protection(root, env={"FITNESS_CHANGE_APPROVED_BY": "alice"})
            self.assertTrue(incomplete["blocked"])
            self.assertIn("approval.fitness-invalid", [item["code"] for item in incomplete["diagnostics"]])
            # Digest mismatch rejected.
            mismatch = check_fitness_protection(root, env=dict(env, FITNESS_CHANGE_APPROVAL_DIGEST="sha256:deadbeef"))
            self.assertTrue(mismatch["blocked"])
            self.assertIn("approval.digest-mismatch", [item["code"] for item in mismatch["diagnostics"]])
            # GUI approval via approval center using automatic protected digest.
            preview = center.preview_approval(root, scope="fitness_change", subject_id="protected-change", requester="agent")
            self.assertEqual(preview["digest"], digest)
            center.approve_subject(root, scope="fitness_change", subject_id="protected-change", approver_id="bob", requester="agent", channel="desktop-gui", expected_digest=preview["digest"])
            gui = check_fitness_protection(root)
            self.assertFalse(gui["blocked"], gui["diagnostics"])
            # Change content again -> approval invalid.
            protected.write_text("# Custom rule changed\n", encoding="utf-8")
            stale = check_fitness_protection(root)
            self.assertTrue(stale["blocked"])
            self.assertTrue(any(item["code"] in ("approval.digest-mismatch", "approval.fitness-invalid") for item in stale["diagnostics"]))
            info = legacy_env_validation({"FITNESS_CHANGE_APPROVED_BY": "alice", "FITNESS_CHANGE_APPROVAL_ID": "PR-1"})
            self.assertTrue(info["accepted"])
            self.assertEqual(info["diagnostics"][0]["code"], "approval.legacy-env-deprecated")


if __name__ == "__main__":
    unittest.main()
