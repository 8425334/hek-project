from __future__ import annotations

import contextlib
import io
import json
import os
import tempfile
import unittest
from pathlib import Path

from tests.support import git_repo, init_project, isolated_env

from hek_core import KIT_VERSION
from hek_core.cli.main import main as cli_main
from hek_core.engine.onboarding.agent_state import (
    AGENT_STATE_REL,
    AgentStateError,
    begin,
    inspect_state,
    show,
    state_path,
    transition,
)
from hek_core.engine.onboarding.engineering_skill import (
    ENGINEERING_SKILL_URI,
    engineering_skill_files,
    inspect_engineering_skill,
)
from hek_core.engine.onboarding.guide import ensure_guide, guide_path
from hek_core.engine.onboarding.service import (
    apply_onboarding,
    apply_reinstall,
    check_installation,
    handoff,
    plan_onboarding,
    plan_reinstall,
)
from hek_core.engine.onboarding.platform_skills import (
    OPENSPEC_SKILL_NAMES,
    legacy_engineering_skill_dirs,
    platform_skill_files,
)
from hek_core.engine.repair import service as repair_service
from hek_core.engine.repair.uninstall import apply_uninstall, plan_uninstall
from hek_core.kernel.backup import restore_backup


class AgentStateTests(unittest.TestCase):
    def test_guide_is_materialized_and_core_hosts_skill_via_mcp(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "guide-project")
            init_project(root, unit_id="guide-project")
            global_dir = Path(os.environ["HEK_GLOBAL_DIR"])
            legacy_global = global_dir / "skills" / "engineering"
            legacy_global.mkdir(parents=True)
            (legacy_global / "SKILL.md").write_text("stale copy", encoding="utf-8")
            sibling = global_dir / "skills" / "user-skill"
            sibling.mkdir(parents=True)
            result = handoff(root)
            expected = global_dir / "guides" / "agent-onboarding.md"
            self.assertTrue(expected.is_file())
            self.assertEqual(Path(result["guide"]), expected)
            self.assertEqual(Path(show(root)["guide"]), expected)
            # Legacy global Skill copy is removed; unrelated skills are kept.
            self.assertFalse(legacy_global.exists())
            self.assertTrue(sibling.is_dir())
            text = expected.read_text(encoding="utf-8")
            self.assertIn("hek_onboarding_state_begin", text)
            self.assertIn("hek_onboarding_state_set", text)
            self.assertIn("hek_project_check", text)
            self.assertIn("hek://skill/engineering", text)
            self.assertIn("hek_skill_read", text)
            self.assertIn("不要尝试从项目读取 `.hek/kit/**`", text)
            self.assertNotIn("hek onboarding-state", text)
            self.assertNotIn("{{engineering_skill_path}}", text)
            self.assertIn("schema_version: 2", text)
            self.assertIn(AGENT_STATE_REL, text)
            self.assertIn("hek_onboarding_state_begin", result["prompt"])
            self.assertIn(ENGINEERING_SKILL_URI, result["prompt"])
            self.assertIn("hek_skill_read", result["prompt"])
            self.assertNotIn("~/.hek-desktop/skills/engineering", result["prompt"])
            self.assertNotIn("hek onboarding-state", result["prompt"])
            self.assertEqual(result["state_file"], AGENT_STATE_REL)
            self.assertIn("ready", result["state_machine"]["states"])
            self.assertEqual(result["engineering_skill_resource"], ENGINEERING_SKILL_URI)
            self.assertNotIn("engineering_skill", result)
            self.assertIn("hek_skill_read", result["mcp"]["tools"])
            self.assertFalse((global_dir / "skills" / "engineering").exists())
            ensure_guide()  # idempotent refresh

    def test_skills_check_reports_core_hosted_skill_status(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "skills-check")
            init_project(root, unit_id="skills-check")

            first = check_installation(root)
            self.assertTrue(first["ok"], first.get("diagnostics"))
            skills = [item for item in first["checks"] if item["name"] == "skills"]
            self.assertEqual(len(skills), 1)
            self.assertEqual(skills[0]["status"], "passed")
            expected_files = len(engineering_skill_files())
            info = inspect_engineering_skill()
            self.assertEqual(
                skills[0]["message"],
                f"engineering Skill {info['version']} hosted by HEK Core ({expected_files} files)",
            )
            self.assertTrue(first["skills"]["core_ok"])
            self.assertEqual(first["skills"]["hosted_by"], "mcp")
            self.assertEqual(first["skills"]["resource"], ENGINEERING_SKILL_URI)

            # Missing Core asset root fails closed with the assets diagnostic.
            empty_assets = Path(directory) / "empty-assets"
            empty_assets.mkdir()
            previous = os.environ.get("HEK_ASSETS_ROOT")
            os.environ["HEK_ASSETS_ROOT"] = str(empty_assets)
            try:
                missing = check_installation(root)
            finally:
                if previous is None:
                    os.environ.pop("HEK_ASSETS_ROOT", None)
                else:
                    os.environ["HEK_ASSETS_ROOT"] = previous
            self.assertFalse(missing["ok"])
            failed = [item for item in missing["checks"] if item["name"] == "skills"][0]
            self.assertEqual(failed["status"], "failed")
            self.assertIn("missing from Core", failed["message"])
            self.assertIn("onboarding.skills-assets-missing", [item["code"] for item in missing["diagnostics"]])

    def test_state_machine_flow_and_check_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "state-project")
            outcome = init_project(root, unit_id="state-project")
            self.assertEqual(outcome.get("status"), "ok", outcome)

            with self.assertRaises(AgentStateError) as ctx:
                transition(root, "inspecting")
            self.assertEqual(ctx.exception.code, "onboarding.state-not-started")

            info = show(root)
            self.assertFalse(info["present"])
            self.assertEqual(info["allowed_next"], ["pending"])

            started = begin(root, message="start", plan_id="plan-1")
            self.assertEqual(started["state"], "pending")
            self.assertIn("inspecting", started["allowed_next"])
            record = json.loads(state_path(root).read_text(encoding="utf-8"))
            self.assertEqual(record["schema_version"], 1)
            self.assertEqual(record["unit_id"], "state-project")
            self.assertEqual(record["workspace_id"], "product-x")
            self.assertEqual(len(record["history"]), 1)

            with self.assertRaises(AgentStateError) as ctx:
                begin(root)
            self.assertEqual(ctx.exception.code, "onboarding.state-exists")

            with self.assertRaises(AgentStateError) as ctx:
                transition(root, "ready")
            self.assertEqual(ctx.exception.code, "onboarding.state-invalid-transition")
            self.assertIn("inspecting", ctx.exception.message)

            with self.assertRaises(AgentStateError) as ctx:
                transition(root, "nope")
            self.assertEqual(ctx.exception.code, "onboarding.state-unknown")

            transition(root, "inspecting", message="read facts")
            transition(root, "configuring", message="fill placeholders")
            transition(root, "verifying", message="run check")

            with self.assertRaises(AgentStateError) as ctx:
                transition(root, "blocked")
            self.assertEqual(ctx.exception.code, "onboarding.state-message-required")
            transition(root, "blocked", message="needs user permission")
            self.assertEqual(
                inspect_state(root)["allowed_next"],
                ["inspecting", "configuring", "verifying"],
            )
            transition(root, "inspecting", message="permission granted")
            transition(root, "configuring", message="continue")
            transition(root, "verifying", message="check again")

            with self.assertRaises(AgentStateError) as ctx:
                transition(root, "failed")
            self.assertEqual(ctx.exception.code, "onboarding.state-message-required")
            transition(root, "failed", message="transient error")
            transition(root, "verifying", message="retry check")
            ready = transition(root, "ready", message="done")
            self.assertEqual(ready["state"], "ready")
            self.assertEqual(ready["allowed_next"], ["verifying"])
            self.assertEqual(inspect_state(root)["state"], "ready")
            record = json.loads(state_path(root).read_text(encoding="utf-8"))
            transitions = [(item["from"], item["to"]) for item in record["history"]]
            self.assertEqual(transitions[0], (None, "pending"))
            self.assertEqual(transitions[-1], ("verifying", "ready"))
            self.assertEqual(record["state"], "ready")

            check = check_installation(root)
            self.assertTrue(check["ok"], check.get("diagnostics"))
            self.assertEqual(check["agent_state"]["state"], "ready")
            from hek_core.engine.onboarding.service import shipped_kit_manifest

            manifest = shipped_kit_manifest()
            self.assertIn(".hek/kit/engineering/SKILL.md", manifest)
            self.assertIn(".hek/kit/engineering/references/onboarding.md", manifest)
            self.assertFalse((root / ".hek" / "kit").exists())
            entry = (root / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertIn("engineering Skill", entry)
            self.assertIn("hek://skill/engineering", entry)
            self.assertIn("hek_skill_read", entry)
            self.assertIn("Never read, create or rely on project-local `.hek/kit/**`", entry)
            self.assertNotIn(".claude/skills/engineering", entry)
            agent_check = [item for item in check["checks"] if item["name"] == "agent-onboarding"]
            self.assertEqual(len(agent_check), 1)
            self.assertEqual(agent_check[0]["status"], "passed")

    def test_ready_is_refused_until_check_passes(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "placeholder-state")
            plan = plan_onboarding(root, {"agent": "claude", "tier": 2})
            self.assertEqual(plan["status"], "preview")
            self.assertEqual(apply_onboarding(root, plan["plan_id"])["status"], "ok")
            begin(root)
            transition(root, "inspecting")
            transition(root, "configuring")
            transition(root, "verifying")
            with self.assertRaises(AgentStateError) as ctx:
                transition(root, "ready", message="done")
            self.assertEqual(ctx.exception.code, "onboarding.check-failed")
            self.assertIn("hek_project_check", ctx.exception.message)
            self.assertEqual(inspect_state(root)["state"], "verifying")

    def test_tampered_state_fails_check_and_rollback_removes_state_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "tamper-state")
            outcome = init_project(root, unit_id="tamper-state")
            self.assertEqual(outcome.get("status"), "ok")
            backup_id = str(outcome["backup_id"])
            begin(root)
            path = state_path(root)
            record = json.loads(path.read_text(encoding="utf-8"))
            record["state"] = "ready"  # forged: history still ends at pending
            path.write_text(json.dumps(record), encoding="utf-8")
            info = inspect_state(root)
            self.assertTrue(info["present"])
            self.assertFalse(info["valid"])
            check = check_installation(root)
            self.assertFalse(check["ok"])
            failed = [item for item in check["checks"] if item["name"] == "agent-onboarding"]
            self.assertEqual(failed[0]["status"], "failed")

            restored = restore_backup(root, backup_id)
            self.assertTrue(all(item["status"] == "ok" for item in restored["results"]))
            self.assertFalse(path.exists())
            self.assertFalse((root / ".hek").exists())

    def test_uninstall_removes_agent_state_record(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "uninstall-state")
            init_project(root, unit_id="uninstall-state")
            begin(root)
            plan = plan_uninstall(root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            targets = [item["target"] for item in plan["removals"]]
            self.assertIn(AGENT_STATE_REL, targets)
            applied = apply_uninstall(root, str(plan["plan_id"]))
            self.assertEqual(applied.get("status"), "ok", applied.get("errors"))
            self.assertFalse((root / AGENT_STATE_REL).exists())

    def test_cli_onboarding_state_command_removed(self) -> None:
        # Agent onboarding state is MCP-only; the legacy CLI subcommand is gone.
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr), self.assertRaises(SystemExit) as ctx:
            cli_main(["onboarding-state", "show"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("invalid choice", stderr.getvalue())

    def test_openspec_skills_are_registered_checked_and_repairable(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "platform-skills")
            outcome = init_project(root, unit_id="platform-skills", agent="claude")
            self.assertEqual(outcome.get("status"), "ok", outcome)
            # The engineering Skill is Core-hosted; no project copy is written.
            self.assertFalse((root / ".claude" / "skills" / "engineering").exists())
            self.assertEqual(legacy_engineering_skill_dirs(root), [])
            for name in OPENSPEC_SKILL_NAMES:
                self.assertTrue((root / ".claude" / "skills" / name / "SKILL.md").is_file(), name)
                self.assertIn(f".claude/skills/{name}/SKILL.md", platform_skill_files("claude"))
            self.assertTrue((root / ".claude" / "commands" / "opsx" / "apply.md").is_file())
            self.assertTrue((root / "openspec" / "schemas" / "harness-engineering" / "schema.yaml").is_file())
            self.assertTrue((root / "openspec" / "schemas" / "harness-engineering" / "templates" / "design.md").is_file())
            self.assertFalse(any("engineering" in path for path in platform_skill_files("claude")))

            check = check_installation(root)
            self.assertTrue(check["ok"], check["diagnostics"])
            platform = [item for item in check["checks"] if item["name"] == "platform-skills"][0]
            self.assertEqual(platform["status"], "passed")
            self.assertIn("OpenSpec Skills ready", platform["message"])
            copies = [item for item in check["checks"] if item["name"] == "skill-copies"][0]
            self.assertEqual(copies["status"], "passed")
            openspec_check = [item for item in check["checks"] if item["name"] == "openspec"][0]
            self.assertEqual(openspec_check["status"], "passed")
            self.assertIn("harness-engineering", openspec_check["message"])

            openspec_skill = root / ".claude" / "skills" / "openspec-explore" / "SKILL.md"
            openspec_skill.unlink()
            missing = check_installation(root)
            self.assertFalse(missing["ok"])
            failed = [item for item in missing["checks"] if item["name"] == "platform-skills"][0]
            self.assertEqual(failed["status"], "failed")
            self.assertIn("not registered", failed["message"])
            diag = repair_service.diagnose(root)
            self.assertIn("platform-skills-missing", {item["id"] for item in diag["findings"]})
            repair = repair_service.apply_repair(root, diag["plan_id"])
            self.assertEqual(repair["status"], "ok", repair.get("errors"))
            self.assertTrue(openspec_skill.is_file())
            self.assertTrue(check_installation(root)["ok"])

            # Legacy engineering Skill copies block check and are removed by repair.
            legacy_dir = root / ".claude" / "skills" / "engineering"
            legacy_dir.mkdir(parents=True)
            (legacy_dir / "SKILL.md").write_text("legacy copy\n", encoding="utf-8")
            (legacy_dir / "references").mkdir()
            (legacy_dir / "references" / "backend.md").write_text("legacy ref\n", encoding="utf-8")
            self.assertEqual(legacy_engineering_skill_dirs(root), [".claude/skills/engineering"])
            blocked = check_installation(root)
            self.assertFalse(blocked["ok"])
            self.assertIn("onboarding.legacy-skill-copy", [item["code"] for item in blocked["diagnostics"]])
            copies_failed = [item for item in blocked["checks"] if item["name"] == "skill-copies"][0]
            self.assertEqual(copies_failed["status"], "failed")
            diag_legacy = repair_service.diagnose(root)
            self.assertIn("legacy-engineering-skill", {item["id"] for item in diag_legacy["findings"]})
            legacy_repair = repair_service.apply_repair(root, diag_legacy["plan_id"])
            self.assertEqual(legacy_repair["status"], "ok", legacy_repair.get("errors"))
            self.assertFalse(legacy_dir.exists())
            self.assertTrue(check_installation(root)["ok"])

            schema_file = root / "openspec" / "schemas" / "harness-engineering" / "schema.yaml"
            schema_file.write_text("name: broken\n", encoding="utf-8")
            tampered = check_installation(root)
            self.assertFalse(tampered["ok"])
            self.assertIn("openspec.schema-missing", [item["code"] for item in tampered["diagnostics"]])
            diag2 = repair_service.diagnose(root)
            self.assertIn("openspec-schema-missing", {item["id"] for item in diag2["findings"]})
            repair2 = repair_service.apply_repair(root, diag2["plan_id"])
            self.assertEqual(repair2["status"], "ok", repair2.get("errors"))
            self.assertTrue(check_installation(root)["ok"])

    def test_legacy_engineering_copy_removed_by_reinstall_and_uninstall(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "legacy-reinstall")
            self.assertEqual(init_project(root, unit_id="legacy-reinstall", agent="claude").get("status"), "ok")
            legacy_dir = root / ".claude" / "skills" / "engineering"
            legacy_dir.mkdir(parents=True)
            legacy_file = legacy_dir / "SKILL.md"
            legacy_file.write_text("old copy\n", encoding="utf-8")

            plan = plan_reinstall(root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            actions = {action["target"]: action for action in plan["plan"]["actions"]}
            self.assertIn(".claude/skills/engineering", actions)
            self.assertEqual(actions[".claude/skills/engineering"]["kind"], "remove")
            outcome = apply_reinstall(root, str(plan["plan_id"]))
            self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))
            self.assertFalse(legacy_dir.exists())
            self.assertTrue(check_installation(root)["ok"])

            # Old receipts listed engineering platform Skills in managed_files;
            # uninstall still removes digest-verified legacy records.
            import hashlib

            legacy_dir.mkdir(parents=True)
            legacy_file.write_text("old copy\n", encoding="utf-8")
            digest = "sha256:" + hashlib.sha256(legacy_file.read_bytes()).hexdigest()
            onboarding_path = root / ".hek" / "state" / "onboarding.json"
            onboarding = json.loads(onboarding_path.read_text(encoding="utf-8"))
            onboarding.setdefault("managed_files", {})[".claude/skills/engineering/SKILL.md"] = digest
            onboarding_path.write_text(json.dumps(onboarding, indent=2) + "\n", encoding="utf-8")
            uninstall_plan = plan_uninstall(root)
            self.assertEqual(uninstall_plan["status"], "preview", uninstall_plan.get("errors"))
            removals = {item["target"] for item in uninstall_plan["removals"]}
            self.assertIn(".claude/skills/engineering/SKILL.md", removals)
            applied = apply_uninstall(root, str(uninstall_plan["plan_id"]))
            self.assertEqual(applied.get("status"), "ok", applied.get("errors"))
            self.assertFalse(legacy_file.exists())

    def test_legacy_v1_references_reported_and_migrated_by_upgrade_plan(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = git_repo(Path(directory) / "legacy-refs")
            self.assertEqual(init_project(root, unit_id="legacy-refs", agent="claude").get("status"), "ok")
            (root / "CLAUDE.md").write_text(
                "# Legacy Project\n\n## Workflow\n\nApply `.hek/kit/core/requirement-reflection.md`.\n"
                "Start at `.hek/kit/core/harness-engineering.md`.\n",
                encoding="utf-8",
            )
            (root / ".hek" / "context" / "ai.json").write_text(
                json.dumps(
                    {
                        "schema_version": 1,
                        "kind": "context-index",
                        "project": "legacy-refs",
                        "summary": "legacy context",
                        "entrypoints": {
                            "policy": ".hek/project/agent-policy.yaml",
                            "lifecycle": ".hek/kit/core/change-lifecycle.md",
                        },
                    },
                    indent=2,
                )
                + "\n",
                encoding="utf-8",
            )
            ai_md = root / ".hek" / "context" / "AI.md"
            ai_md.write_text(
                ai_md.read_text(encoding="utf-8") + "\n- HEK overview: `.hek/kit/core/harness-engineering.md`\n",
                encoding="utf-8",
            )
            policy = root / ".hek" / "project" / "agent-policy.yaml"
            policy.write_text(
                policy.read_text(encoding="utf-8")
                + "\ncontext:\n  architecture_overview: .hek/kit/core/harness-engineering.md\n"
                + "delivery:\n  migration_guide: openspec/README.md\n  production_policy: .hek/project/production/policy.yaml\n"
                + "methodology:\n  lifecycle: .hek/kit/core/change-lifecycle.md\n  engineering_skill: engineering\n",
                encoding="utf-8",
            )

            broken = check_installation(root)
            self.assertFalse(broken["ok"])
            self.assertIn("docs.legacy-references", [item["code"] for item in broken["diagnostics"]])
            refs_check = [item for item in broken["checks"] if item["name"] == "legacy-references"][0]
            self.assertEqual(refs_check["status"], "failed")

            plan = plan_reinstall(root)
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            actions = {action["target"]: action for action in plan["plan"]["actions"]}
            for target in ("CLAUDE.md", ".hek/context/ai.json", ".hek/context/AI.md", ".hek/project/agent-policy.yaml"):
                self.assertIn(target, actions)
                self.assertEqual(actions[target]["kind"], "sync")
                self.assertIn("legacy HEK v1 references", actions[target]["reason"])
            outcome = apply_reinstall(root, str(plan["plan_id"]))
            self.assertEqual(outcome.get("status"), "ok", outcome.get("errors"))
            migrated_root = (root / "CLAUDE.md").read_text(encoding="utf-8")
            self.assertIn("hek://skill/engineering", migrated_root)
            self.assertIn("hek_skill_read", migrated_root)
            self.assertNotIn(".claude/skills/engineering", migrated_root)
            self.assertNotIn(".hek/kit/core/", migrated_root)
            index = json.loads((root / ".hek" / "context" / "ai.json").read_text(encoding="utf-8"))
            self.assertNotIn("entrypoints", index)
            self.assertIn("entries", index)
            self.assertEqual(index.get("summary"), "legacy context")
            self.assertNotIn(".hek/kit/core/", ai_md.read_text(encoding="utf-8"))
            migrated_policy = policy.read_text(encoding="utf-8")
            self.assertNotIn(".hek/kit/core/", migrated_policy)
            self.assertNotIn("openspec/README.md", migrated_policy)
            self.assertIn("engineering_skill: engineering", migrated_policy)
            repaired = check_installation(root)
            self.assertTrue(repaired["ok"], repaired["diagnostics"])


if __name__ == "__main__":
    unittest.main()
