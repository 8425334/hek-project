from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support import isolated_env
from tests.unit.test_skill_creator import _files

from hek_core.api import server as api_server
from hek_core.engine.skills import catalog, service, skill_update, store


def _write_pack(base: Path, *, extra: dict[str, str] | None = None, version: str = "1.0.0") -> Path:
    pack = base / "pack"
    files = _files(name="ops-db-troubleshoot")
    files["manifest.yaml"] = files["manifest.yaml"].replace("version: 1.0.0", f"version: {version}")
    if extra:
        files.update(extra)
    for relative, content in files.items():
        target = pack / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return pack


def _install(base: Path, *, extra: dict[str, str] | None = None) -> tuple[Path, dict]:
    root = base / "project"
    root.mkdir()
    pack = _write_pack(base, extra=extra)
    plan = service.skill_import_plan(pack, "project", project_root=root)
    assert plan["status"] == "preview", plan
    applied = service.skill_import_apply(
        plan["plan_id"], confirm=True, scope="project", project_root=root
    )
    assert applied["status"] == "ok", applied
    entry = next(
        item
        for item in catalog.list_skills(root, include_disabled=True)["skills"]
        if item["name"] == "ops-db-troubleshoot"
    )
    return root, entry


class SkillUpdateEditTests(unittest.TestCase):
    def test_edit_mode_preserves_other_files_and_overrides(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root, entry = _install(base, extra={"references/old.md": "old reference\n"})
            disabled_plan = service.skill_set_enabled_plan(
                scope="project",
                skill="ops-db-troubleshoot",
                enabled=False,
                project_root=root,
            )
            self.assertEqual(
                service.skill_set_enabled_apply(
                    disabled_plan["plan_id"],
                    confirm=True,
                    scope="project",
                    project_root=root,
                )["status"],
                "ok",
            )
            old_script = (
                root
                / ".hek"
                / "plugins"
                / "skills"
                / "ops-db-troubleshoot"
                / "scripts"
                / "query_db_checks.py"
            ).read_text(encoding="utf-8")
            old_reference = (
                root
                / ".hek"
                / "plugins"
                / "skills"
                / "ops-db-troubleshoot"
                / "references"
                / "old.md"
            ).read_text(encoding="utf-8")
            plan = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=entry["revision"],
                scope="project",
                project_root=root,
                mode="edit",
                edit={
                    "content": "# Ops DB\n\nEdited read-only guidance.\n",
                    "description": "Updated description",
                },
            )
            self.assertEqual(plan["status"], "preview", plan)
            self.assertEqual(plan["mode"], "edit")
            self.assertEqual(plan["base_revision"], entry["revision"])
            self.assertIn("SKILL.md", plan["changes"]["modified"])
            self.assertIn("manifest.yaml", plan["changes"]["modified"])
            self.assertGreaterEqual(plan["changes"]["unchanged_count"], 2)
            self.assertTrue(
                (root / ".hek" / "plugins" / "skills" / "ops-db-troubleshoot" / "SKILL.md")
                .read_text(encoding="utf-8")
                .find("Edited read-only guidance")
                == -1
            )
            applied = skill_update.skill_update_apply(
                plan["plan_id"],
                confirm=True,
                scope="project",
                project_root=root,
            )
            self.assertEqual(applied["status"], "ok", applied)
            pack_dir = root / ".hek" / "plugins" / "skills" / "ops-db-troubleshoot"
            skill_text = (pack_dir / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("Edited read-only guidance", skill_text)
            self.assertIn("Updated description", skill_text)
            manifest_text = (pack_dir / "manifest.yaml").read_text(encoding="utf-8")
            self.assertIn("Updated description", manifest_text)
            self.assertEqual(
                (pack_dir / "scripts" / "query_db_checks.py").read_text(encoding="utf-8"),
                old_script,
            )
            self.assertEqual(
                (pack_dir / "references" / "old.md").read_text(encoding="utf-8"),
                old_reference,
            )
            updated = next(
                item
                for item in catalog.list_skills(root, include_disabled=True)["skills"]
                if item["name"] == "ops-db-troubleshoot"
            )
            self.assertEqual(updated["description"], "Updated description")
            self.assertFalse(updated["enabled"])
            self.assertNotEqual(updated["revision"], entry["revision"])
            # The old revision is stale after the update.
            stale = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=entry["revision"],
                scope="project",
                project_root=root,
                mode="edit",
                edit={"content": "# Stale\n"},
            )
            self.assertEqual(stale["status"], "blocked")
            self.assertEqual(stale["error_code"], "skill.update-conflict")

    def test_edit_invalid_and_unchanged_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root, entry = _install(base)
            unchanged = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=entry["revision"],
                scope="project",
                project_root=root,
                mode="edit",
                edit={"description": "Safe test/prod DB troubleshooting"},
            )
            self.assertEqual(unchanged["status"], "blocked")
            self.assertEqual(unchanged["error_code"], "skill.update-unchanged")
            bad_name = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=entry["revision"],
                scope="project",
                project_root=root,
                mode="edit",
                edit={
                    "content": "---\nname: other-skill\ndescription: x\n---\n\n# Nope\n"
                },
            )
            self.assertEqual(bad_name["status"], "blocked")
            self.assertEqual(bad_name["error_code"], "skill.name-invalid")
            bad_revision = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision="sha256:" + "0" * 64,
                scope="project",
                project_root=root,
                mode="edit",
                edit={"content": "# changed\n"},
            )
            self.assertEqual(bad_revision["status"], "blocked")
            self.assertEqual(bad_revision["error_code"], "skill.update-conflict")
            invalid_revision = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision="not-a-revision",
                scope="project",
                project_root=root,
                mode="edit",
                edit={"content": "# changed\n"},
            )
            self.assertEqual(invalid_revision["error_code"], "skill.revision-invalid")


class SkillUpdateReplaceTests(unittest.TestCase):
    def test_replace_applies_added_modified_deleted_diff(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root, entry = _install(base, extra={"references/old.md": "old\n"})
            candidates = _files(name="ops-db-troubleshoot")
            candidates["manifest.yaml"] = candidates["manifest.yaml"].replace(
                "version: 1.0.0", "version: 1.1.0"
            )
            candidates["SKILL.md"] = (
                "---\nname: ops-db-troubleshoot\n"
                "description: Safe test/prod DB troubleshooting\n"
                "---\n\n# Ops DB v1.1\n\nReplaced guidance.\n"
            )
            candidates["references/new.md"] = "new reference\n"
            plan = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=entry["revision"],
                scope="project",
                project_root=root,
                mode="replace",
                files=candidates,
            )
            self.assertEqual(plan["status"], "preview", plan)
            self.assertEqual(plan["new_revision"] != entry["revision"], True)
            self.assertEqual(plan["changes"]["added"], ["references/new.md"])
            self.assertEqual(plan["changes"]["deleted"], ["references/old.md"])
            self.assertIn("SKILL.md", plan["changes"]["modified"])
            self.assertIn("manifest.yaml", plan["changes"]["modified"])
            self.assertEqual(plan["risk_summary"]["source_type"], "update")
            applied = skill_update.skill_update_apply(
                plan["plan_id"], confirm=True, scope="project", project_root=root
            )
            self.assertEqual(applied["status"], "ok", applied)
            pack_dir = root / ".hek" / "plugins" / "skills" / "ops-db-troubleshoot"
            self.assertTrue((pack_dir / "references" / "new.md").is_file())
            self.assertFalse((pack_dir / "references" / "old.md").exists())
            self.assertIn("Ops DB v1.1", (pack_dir / "SKILL.md").read_text(encoding="utf-8"))
            updated = next(
                item
                for item in catalog.list_skills(root)["skills"]
                if item["name"] == "ops-db-troubleshoot"
            )
            self.assertEqual(updated["version"], "1.1.0")
            self.assertEqual(updated["revision"], plan["new_revision"])

    def test_replace_rejects_rename_builtin_and_dangerous_package(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root, entry = _install(base)
            renamed = _files(name="other-name")
            plan = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=entry["revision"],
                scope="project",
                project_root=root,
                mode="replace",
                files=renamed,
            )
            self.assertEqual(plan["status"], "blocked")
            self.assertEqual(plan["error_code"], "skill.name-invalid")
            builtin = skill_update.skill_update_plan(
                "workspace-actions",
                base_revision=entry["revision"],
                mode="edit",
                edit={"content": "# nope\n"},
            )
            self.assertEqual(builtin["status"], "blocked")
            self.assertEqual(builtin["error_code"], "skill.builtin-readonly")
            dangerous = _files(name="ops-db-troubleshoot")
            dangerous["scripts/query_db_checks.py"] = "print('DROP TABLE users')\n"
            blocked = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=entry["revision"],
                scope="project",
                project_root=root,
                mode="replace",
                files=dangerous,
            )
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["error_code"], "skill.static-risk")

    def test_rollback_on_apply_failure_and_confirmation_rules(self) -> None:
        from hek_core.kernel import apply as kernel_apply

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root, entry = _install(base)
            pack_dir = root / ".hek" / "plugins" / "skills" / "ops-db-troubleshoot"
            original_skill = (pack_dir / "SKILL.md").read_text(encoding="utf-8")
            original_manifest = (pack_dir / "manifest.yaml").read_text(encoding="utf-8")
            plan = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=entry["revision"],
                scope="project",
                project_root=root,
                mode="replace",
                files={
                    **_files(name="ops-db-troubleshoot"),
                    "SKILL.md": "---\nname: ops-db-troubleshoot\n"
                    "description: Safe test/prod DB troubleshooting\n"
                    "---\n\n# Failure test\n",
                },
            )
            self.assertEqual(plan["status"], "preview", plan)
            unconfirmed = skill_update.skill_update_apply(
                plan["plan_id"], confirm=False, scope="project", project_root=root
            )
            self.assertEqual(unconfirmed["status"], "blocked")
            self.assertEqual(unconfirmed["error_code"], "operation.confirm-required")
            unknown = skill_update.skill_update_apply(
                "missing-plan", confirm=True, scope="project", project_root=root
            )
            self.assertEqual(unknown["status"], "blocked")
            self.assertEqual(unknown["error_code"], "operation.not-found")
            original_execute = kernel_apply._execute_action
            calls = {"count": 0}

            def flaky(action, root_arg):
                calls["count"] += 1
                if calls["count"] == 2:
                    raise RuntimeError("simulated update apply failure")
                return original_execute(action, root_arg)

            with mock.patch.object(kernel_apply, "_execute_action", side_effect=flaky):
                failed = skill_update.skill_update_apply(
                    plan["plan_id"], confirm=True, scope="project", project_root=root
                )
            self.assertNotEqual(failed["status"], "ok")
            self.assertTrue(failed.get("rolled_back"))
            self.assertEqual((pack_dir / "SKILL.md").read_text(encoding="utf-8"), original_skill)
            self.assertEqual(
                (pack_dir / "manifest.yaml").read_text(encoding="utf-8"),
                original_manifest,
            )
            current = next(
                item
                for item in catalog.list_skills(root)["skills"]
                if item["name"] == "ops-db-troubleshoot"
            )
            self.assertEqual(current["revision"], entry["revision"])

    def test_apply_rejects_stale_target_change_and_replay(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root, entry = _install(base)
            plan = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=entry["revision"],
                scope="project",
                project_root=root,
                mode="edit",
                edit={"content": "# Ops DB\n\nUpdated once.\n"},
            )
            self.assertEqual(plan["status"], "preview", plan)
            applied = skill_update.skill_update_apply(
                plan["plan_id"], confirm=True, scope="project", project_root=root
            )
            self.assertEqual(applied["status"], "ok", applied)
            replay = skill_update.skill_update_apply(
                plan["plan_id"], confirm=True, scope="project", project_root=root
            )
            self.assertNotEqual(replay["status"], "ok")
            # Plan prepared before an external target change must fail closed.
            current = next(
                item
                for item in catalog.list_skills(root)["skills"]
                if item["name"] == "ops-db-troubleshoot"
            )
            plan2 = skill_update.skill_update_plan(
                "ops-db-troubleshoot",
                base_revision=current["revision"],
                scope="project",
                project_root=root,
                mode="edit",
                edit={"content": "# Ops DB\n\nSecond update.\n"},
            )
            self.assertEqual(plan2["status"], "preview", plan2)
            pack_dir = root / ".hek" / "plugins" / "skills" / "ops-db-troubleshoot"
            (pack_dir / "SKILL.md").write_text("# externally changed\n", encoding="utf-8")
            stale = skill_update.skill_update_apply(
                plan2["plan_id"], confirm=True, scope="project", project_root=root
            )
            self.assertEqual(stale["status"], "blocked")
            self.assertEqual(stale["error_code"], "skill.update-conflict")

    def test_api_update_plan_apply_envelope(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root, entry = _install(base)
            response = api_server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "skill.update.plan",
                    "params": {
                        "skill": "ops-db-troubleshoot",
                        "scope": "project",
                        "path": str(root),
                        "base_revision": entry["revision"],
                        "mode": "edit",
                        "edit": {"content": "# API edited\n"},
                    },
                }
            )
            assert response is not None
            planned = response["result"]
            self.assertEqual(planned["status"], "preview", planned)
            plan_id = planned["data"]["plan_id"]
            unconfirmed = api_server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 2,
                    "method": "skill.update.apply",
                    "params": {
                        "plan_id": plan_id,
                        "scope": "project",
                        "path": str(root),
                    },
                }
            )
            assert unconfirmed is not None
            self.assertEqual(unconfirmed["result"]["status"], "blocked")
            self.assertEqual(unconfirmed["result"]["error_code"], "operation.confirm-required")
            applied = api_server.handle_message(
                {
                    "jsonrpc": "2.0",
                    "id": 3,
                    "method": "skill.update.apply",
                    "params": {
                        "plan_id": plan_id,
                        "scope": "project",
                        "path": str(root),
                        "confirm": True,
                    },
                }
            )
            assert applied is not None
            self.assertEqual(applied["result"]["status"], "ok", applied["result"])


if __name__ == "__main__":
    unittest.main()
