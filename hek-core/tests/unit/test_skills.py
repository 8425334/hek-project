from __future__ import annotations

import json
import os
import shutil
import stat
import sys
import tempfile
import time
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from tests.support import isolated_env

from hek_core.engine import chat_actions, desktop_requests, skill_audit
from hek_core.engine.skills import catalog, runner, service, store


def _skill_md(name: str, description: str = "Test skill", body: str = "# Skill\n\nGuidance.\n") -> str:
    return f"---\nname: {name}\ndescription: {description}\n---\n\n{body}"


def _manifest_dict(name: str = "internal-troubleshoot", version: str = "1.0.0", **extra: object) -> dict:
    data = {
        "schema_version": 1,
        "name": name,
        "version": version,
        "description": "Troubleshoot with DB and log scripts",
        "entry": "SKILL.md",
        "actions": [
            {
                "id": "investigate",
                "kind": "prompt",
                "labels": {
                    "title": {"en": "Troubleshoot", "zh-CN": "问题排查"},
                    "description": {"en": "Investigate with DB logs", "zh-CN": "用数据库日志排查"},
                },
                "icon": "bug_report",
                "order": 40,
                "prompt": {"en": "Investigate {project_name} in {root} ({language}) for {input}", "zh-CN": "排查 {project_name}"},
                "reference": "references/runbook.md",
            }
        ],
    }
    data.update(extra)
    return data


def _dump_yaml(data: dict) -> str:
    from hek_core.kernel.yaml import dump_yaml

    return dump_yaml(data)


def _make_pack(
    directory: Path,
    *,
    name: str = "internal-troubleshoot",
    version: str = "1.0.0",
    manifest_extra: dict | None = None,
    scripts: dict[str, dict] | None = None,
    extra_files: dict[str, str] | None = None,
    manifest_override: dict | None = None,
    skill_body: str = "# Internal troubleshoot\n\nRead references/runbook.md first.\n",
) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "SKILL.md").write_text(_skill_md(name, body=skill_body), encoding="utf-8")
    (directory / "references").mkdir(exist_ok=True)
    (directory / "references" / "runbook.md").write_text("# Runbook\n\nUse scripts.\n", encoding="utf-8")
    manifest = manifest_override if manifest_override is not None else _manifest_dict(name, version, **(manifest_extra or {}))
    if manifest_override is not None:
        manifest = dict(manifest)
    if scripts:
        entries = []
        for script_id, spec in scripts.items():
            script_path = directory / "scripts" / f"{script_id}.py"
            script_path.parent.mkdir(exist_ok=True)
            script_path.write_text(str(spec.get("body") or "print('ok')"), encoding="utf-8")
            entry = {
                "id": script_id,
                "path": f"scripts/{script_id}.py",
                "runtime": spec.get("runtime", "python"),
                "args_schema": spec.get(
                    "args_schema",
                    {
                        "type": "object",
                        "properties": {"value": {"type": "string"}},
                        "additionalProperties": True,
                    },
                ),
                "timeout_seconds": spec.get("timeout_seconds", 30),
                "risk": spec.get("risk", "read"),
                "env_required": list(spec.get("env_required") or []),
            }
            if "description" in spec:
                entry["description"] = spec["description"]
            entries.append(entry)
        manifest = {**manifest, "scripts": entries}
    (directory / "manifest.yaml").write_text(_dump_yaml(manifest), encoding="utf-8")
    for relative, content in (extra_files or {}).items():
        target = directory / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    return directory


class SkillPackValidationTests(unittest.TestCase):
    def test_valid_pack_returns_normalized_manifest_and_digest(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            pack = _make_pack(Path(directory) / "pack")
            files, diagnostics = store.collect_pack_source(pack)
            self.assertEqual(diagnostics, [])
            manifest, diagnostics = store.validate_pack(files)
            self.assertEqual(diagnostics, [])
            assert manifest is not None
            self.assertEqual(manifest["name"], "internal-troubleshoot")
            self.assertEqual(manifest["actions"][0]["order"], 40)
            self.assertEqual(manifest["actions"][0]["icon"], "bug_report")
            self.assertTrue(manifest["digest"].startswith("sha256:"))
            self.assertIn("SKILL.md", manifest["files"])

    def test_reserved_and_invalid_names_rejected(self) -> None:
        for name, expected in (
            ("engineering", "skill.name-reserved"),
            ("workspace-actions", "skill.name-reserved"),
            ("openspec-helper", "skill.name-reserved"),
            ("BadName", "skill.name-invalid"),
            ("-bad", "skill.name-invalid"),
        ):
            with tempfile.TemporaryDirectory() as directory:
                pack = _make_pack(Path(directory) / "pack", name=name)
                files, _ = store.collect_pack_source(pack)
                _manifest, diagnostics = store.validate_pack(files)
                self.assertTrue(diagnostics, name)
                self.assertEqual(diagnostics[0]["code"], expected, name)

    def test_schema_version_and_unknown_fields_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            pack = _make_pack(Path(directory) / "pack")
            files, _ = store.collect_pack_source(pack)
            manifest = store.load_manifest_text(files["manifest.yaml"].decode("utf-8"))[0]
            bad_version = dict(manifest, schema_version=2)
            _normed, diagnostics = store.validate_manifest(bad_version, files=files)
            self.assertEqual(diagnostics[0]["code"], "skill.schema-unsupported")
            unknown = dict(manifest, unexpected=True)
            _normed, diagnostics = store.validate_manifest(unknown, files=files)
            self.assertEqual(diagnostics[0]["code"], "skill.manifest-invalid")

    def test_script_and_action_declarations_validated(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            pack = _make_pack(
                base / "pack-kind",
                manifest_override={
                    **_manifest_dict(),
                    "actions": [
                        {
                            "id": "run_it",
                            "kind": "run",
                            "labels": {"title": {"en": "Run"}},
                            "prompt": {"en": "run"},
                        }
                    ],
                },
            )
            files, _ = store.collect_pack_source(pack)
            _manifest, diagnostics = store.validate_pack(files)
            self.assertIn("skill.action-kind-unsupported", [item["code"] for item in diagnostics])

            pack_runtime = _make_pack(
                base / "pack-runtime",
                scripts={"query": {"body": "print(1)", "runtime": "node"}},
            )
            files, _ = store.collect_pack_source(pack_runtime)
            _manifest, diagnostics = store.validate_pack(files)
            self.assertTrue(diagnostics)
            # schema enum rejects runtime before engine semantic check; both fail closed
            self.assertIn(diagnostics[0]["code"], ("skill.manifest-invalid", "skill.runtime-unsupported"))

            pack_var = _make_pack(
                base / "pack-var",
                manifest_override={
                    **_manifest_dict(),
                    "actions": [
                        {
                            "id": "bad_prompt",
                            "labels": {"title": {"en": "Bad"}},
                            "prompt": {"en": "Use {unknown_variable}"},
                        }
                    ],
                },
            )
            files, _ = store.collect_pack_source(pack_var)
            _manifest, diagnostics = store.validate_pack(files)
            self.assertIn("skill.prompt-invalid", [item["code"] for item in diagnostics])

            pack_where = _make_pack(
                base / "pack-where",
                manifest_override={
                    **_manifest_dict(),
                    "actions": [
                        {
                            "id": "bad_when",
                            "labels": {"title": {"en": "Bad"}},
                            "prompt": {"en": "ok"},
                            "when": {"unknown_predicate": ["x"]},
                        }
                    ],
                },
            )
            files, _ = store.collect_pack_source(pack_where)
            _manifest, diagnostics = store.validate_pack(files)
            self.assertTrue(diagnostics)
            self.assertTrue(all(item["code"] == "skill.manifest-invalid" for item in diagnostics))

            pack_env = _make_pack(
                base / "pack-env",
                scripts={"query": {"body": "print(1)", "env_required": ["not a name"]}},
            )
            files, _ = store.collect_pack_source(pack_env)
            _manifest, diagnostics = store.validate_pack(files)
            self.assertTrue(diagnostics)

            pack_i18n = _make_pack(
                base / "pack-i18n",
                manifest_override={
                    **_manifest_dict(),
                    "actions": [
                        {
                            "id": "keyed",
                            "labels": {"title_i18n_key": "workspace.chat.aux_code_analysis"},
                            "prompt": {"i18n_key": "workspace.chat.prompt_code_analysis"},
                        }
                    ],
                },
            )
            files, _ = store.collect_pack_source(pack_i18n)
            _manifest, diagnostics = store.validate_pack(files)
            self.assertTrue(diagnostics)
            self.assertTrue(all(item["code"] == "skill.manifest-invalid" for item in diagnostics))

    def test_skill_md_and_frontmatter_rules(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            pack = _make_pack(Path(directory) / "pack", skill_body="no frontmatter")
            (pack / "SKILL.md").write_text("no frontmatter", encoding="utf-8")
            files, _ = store.collect_pack_source(pack)
            _manifest, diagnostics = store.validate_pack(files)
            self.assertTrue(diagnostics)
            pack2 = _make_pack(Path(directory) / "pack2", name="demo-skill")
            (pack2 / "SKILL.md").write_text("---\nname: other-name\ndescription: x\n---\nbody\n", encoding="utf-8")
            files, _ = store.collect_pack_source(pack2)
            _manifest, diagnostics = store.validate_pack(files)
            self.assertIn("skill.manifest-invalid", [item["code"] for item in diagnostics])
            # missing reference file
            manifest = _manifest_dict()
            manifest["actions"][0]["reference"] = "references/missing.md"
            pack3 = _make_pack(Path(directory) / "pack3", manifest_override=manifest)
            files, _ = store.collect_pack_source(pack3)
            _manifest, diagnostics = store.validate_pack(files)
            self.assertIn("skill.manifest-invalid", [item["code"] for item in diagnostics])


class SkillPackSafetyTests(unittest.TestCase):
    def test_unsupported_files_credentials_and_size_limits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            pack = _make_pack(base / "pack-bin", extra_files={"bin/tool.bin": "x"})
            files, diagnostics = store.collect_pack_source(pack)
            self.assertIn("skill.file-type-unsupported", [item["code"] for item in diagnostics])

            pack_env = _make_pack(base / "pack-env", extra_files={".env": "SECRET=x"})
            files, diagnostics = store.collect_pack_source(pack_env)
            self.assertIn("skill.credentials-rejected", [item["code"] for item in diagnostics])

            pack_secrets = _make_pack(base / "pack-secrets", extra_files={"secrets/db.txt": "SECRET=x"})
            files, diagnostics = store.collect_pack_source(pack_secrets)
            self.assertIn("skill.credentials-rejected", [item["code"] for item in diagnostics])

            pack_big = _make_pack(base / "pack-big", extra_files={"notes.txt": "x" * (512 * 1024 + 1)})
            files, diagnostics = store.collect_pack_source(pack_big)
            self.assertIn("skill.pack-too-large", [item["code"] for item in diagnostics])

    def test_zip_slip_symlink_and_unsafe_entries_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            archive = base / "bad.zip"
            with zipfile.ZipFile(archive, "w") as handle:
                handle.writestr("SKILL.md", _skill_md("evil"))
                handle.writestr("manifest.yaml", _dump_yaml(_manifest_dict("evil")))
                handle.writestr("../escape.txt", "x")
            files, diagnostics = store.collect_pack_source(archive)
            self.assertIn("skill.path-invalid", [item["code"] for item in diagnostics])
            self.assertEqual(files, {})

            archive2 = base / "link.zip"
            with zipfile.ZipFile(archive2, "w") as handle:
                handle.writestr("SKILL.md", _skill_md("evil"))
                handle.writestr("manifest.yaml", _dump_yaml(_manifest_dict("evil")))
                info = zipfile.ZipInfo("references/link.md")
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                handle.writestr(info, "target")
            files, diagnostics = store.collect_pack_source(archive2)
            self.assertIn("skill.symlink-rejected", [item["code"] for item in diagnostics])

    def test_directory_symlink_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            pack = _make_pack(base / "pack")
            target = base / "outside.txt"
            target.write_text("outside", encoding="utf-8")
            link = pack / "references" / "link.md"
            try:
                link.symlink_to(target)
            except (OSError, NotImplementedError):
                self.skipTest("symlink creation is not permitted on this platform")
            files, diagnostics = store.collect_pack_source(pack)
            self.assertIn("skill.symlink-rejected", [item["code"] for item in diagnostics])


class BuiltinSkillTests(unittest.TestCase):
    def test_builtin_workspace_actions_pack(self) -> None:
        manifest, diagnostics = store.load_builtin_pack("workspace-actions")
        self.assertEqual(diagnostics, [])
        assert manifest is not None
        self.assertEqual(manifest["name"], "workspace-actions")
        actions = manifest["actions"]
        self.assertEqual([item["id"] for item in actions], ["requirement_create", "requirement_explore", "code_analysis"])
        self.assertEqual([item["icon"] for item in actions], ["add_task", "explore", "code"])
        self.assertEqual([item["order"] for item in actions], [10, 20, 30])
        self.assertEqual(actions[0]["labels"]["title_i18n_key"], "workspace.chat.aux_requirement_create")
        self.assertEqual(actions[0]["labels"]["description_i18n_key"], "workspace.chat.aux_requirement_create_desc")
        self.assertEqual(actions[0]["prompt"], {"i18n_key": "workspace.chat.prompt_requirement_create"})
        self.assertEqual(
            [item["reference"] for item in actions],
            [
                "references/requirement-create.md",
                "references/requirement-explore.md",
                "references/code-analysis.md",
            ],
        )
        self.assertEqual(manifest["scripts"], [])

    def test_builtin_catalog_includes_engineering_and_workspace_actions(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            listing = catalog.list_skills(root)
            names = [item["name"] for item in listing["skills"]]
            self.assertEqual(names, ["engineering", "skills-creator", "workspace-actions"])
            eng = listing["skills"][0]
            self.assertTrue(eng["legacy"])
            self.assertEqual(eng["source"], "builtin")
            self.assertEqual(eng["scripts"], [])
            self.assertEqual(eng["actions"], [])
            creator = listing["skills"][1]
            self.assertEqual(creator["source"], "builtin")
            self.assertEqual([action["id"] for action in creator["actions"]], [
                "skills-creator.create_skill",
            ])
            self.assertEqual(creator["actions"][0]["title"], {
                "i18n_key": "workspace.chat.aux_skill_creator",
            })
            wa = listing["skills"][2]
            self.assertEqual([action["id"] for action in wa["actions"]], [
                "workspace-actions.requirement_create",
                "workspace-actions.requirement_explore",
                "workspace-actions.code_analysis",
            ])


class SkillCatalogTests(unittest.TestCase):
    def test_import_project_precedence_disable_and_tamper_detection(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            pack_v1 = _make_pack(base / "pack-v1", version="1.0.0")
            pack_v2 = _make_pack(base / "pack-v2", version="2.0.0", skill_body="# v2\n")
            plan = service.skill_import_plan(pack_v1, "global")
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            applied = service.skill_import_apply(plan["plan_id"], confirm=True)
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            listing = catalog.list_skills(root)
            names = [item["name"] for item in listing["skills"]]
            self.assertIn("internal-troubleshoot", names)
            entry = next(item for item in listing["skills"] if item["name"] == "internal-troubleshoot")
            self.assertEqual(entry["source"], "global")
            self.assertEqual(entry["version"], "1.0.0")
            self.assertEqual(entry["scripts"], [])
            self.assertEqual([action["id"] for action in entry["actions"]], ["internal-troubleshoot.investigate"])
            self.assertEqual(entry["actions"][0]["title"], {"i18n": {"en": "Troubleshoot", "zh-CN": "问题排查"}})

            # project-scoped skill with the same name shadows the global one
            plan2 = service.skill_import_plan(pack_v2, "project", project_root=root)
            self.assertEqual(plan2["status"], "preview", plan2.get("errors"))
            applied2 = service.skill_import_apply(plan2["plan_id"], confirm=True, scope="project", project_root=root)
            self.assertEqual(applied2["status"], "ok", applied2.get("errors"))
            listing2 = catalog.list_skills(root)
            entries = [item for item in listing2["skills"] if item["name"] == "internal-troubleshoot"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0]["source"], "project")
            self.assertEqual(entries[0]["version"], "2.0.0")

            # disable the project skill -> global is shadowed? Disabled project skill excluded; global becomes visible
            disable = service.skill_set_enabled_plan(scope="project", skill="internal-troubleshoot", enabled=False, project_root=root)
            self.assertEqual(disable["status"], "preview", disable.get("errors"))
            applied3 = service.skill_set_enabled_apply(disable["plan_id"], confirm=True, scope="project", project_root=root)
            self.assertEqual(applied3["status"], "ok", applied3.get("errors"))
            listing3 = catalog.list_skills(root)
            entries3 = [item for item in listing3["skills"] if item["name"] == "internal-troubleshoot"]
            # project-scoped disabled entry shadows the global copy and hides the name
            self.assertEqual(entries3, [])
            with_disabled = catalog.list_skills(root, include_disabled=True)
            project_entries = [
                item
                for item in with_disabled["skills"]
                if item["name"] == "internal-troubleshoot" and item["source"] == "project"
            ]
            self.assertEqual(len(project_entries), 1)
            self.assertFalse(project_entries[0]["enabled"])

            # tamper with the global installed pack -> excluded with digest mismatch diagnostic
            installed = store.global_plugins_dir() / "internal-troubleshoot" / "SKILL.md"
            installed.write_text(_skill_md("internal-troubleshoot", body="tampered"), encoding="utf-8")
            listing4 = catalog.list_skills(root)
            self.assertNotIn("internal-troubleshoot", [item["name"] for item in listing4["skills"]])
            codes = [item["code"] for item in listing4["diagnostics"]]
            self.assertIn("skill.digest-mismatch", codes)

    def test_unmanaged_directory_and_read_errors(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            orphan = store.global_plugins_dir() / "orphan-skill"
            orphan.mkdir(parents=True)
            (orphan / "SKILL.md").write_text(_skill_md("orphan-skill"), encoding="utf-8")
            (orphan / "manifest.yaml").write_text(_dump_yaml(_manifest_dict("orphan-skill")), encoding="utf-8")
            listing = catalog.list_skills(root)
            self.assertNotIn("orphan-skill", [item["name"] for item in listing["skills"]])
            self.assertIn("skill.state-missing", [item["code"] for item in listing["diagnostics"]])

            read = catalog.read_skill_file(root, "workspace-actions", "references/code-analysis.md")
            self.assertEqual(read["status"], "ok")
            self.assertIn("read-only", read["content"].lower())
            self.assertEqual(catalog.read_skill_file(root, "nope", "SKILL.md")["error_code"], "skill.not-found")
            self.assertEqual(
                catalog.read_skill_file(root, "workspace-actions", "../SKILL.md")["error_code"],
                "skill.path-invalid",
            )
            alias = catalog.read_skill_file(root, "workspace-actions", "hek://skill/workspace-actions")
            self.assertEqual(alias["status"], "ok")
            self.assertEqual(alias["path"], "SKILL.md")

    def test_engineering_assets_unchanged_and_project_root_validation(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            read = catalog.read_skill_file(root, "engineering", "SKILL.md")
            self.assertEqual(read["status"], "ok")
            self.assertEqual(read["skill"], "engineering")
            pack = _make_pack(base / "pack")
            missing = service.skill_import_plan(pack, "project", project_root=base / "missing")
            self.assertEqual(missing["status"], "blocked")
            self.assertEqual(missing["error_code"], "project.root-missing")
            bad_scope = service.skill_import_plan(pack, "workspace")
            self.assertEqual(bad_scope["status"], "blocked")
            self.assertEqual(bad_scope["error_code"], "skill.scope-invalid")


class SkillImportTransactionTests(unittest.TestCase):
    def test_plan_apply_receipt_and_update_preserves_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            pack = _make_pack(base / "pack", version="1.0.0")
            plan = service.skill_import_plan(pack, "global")
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            self.assertTrue(plan.get("plan_id"))
            preview = plan["preview"]
            self.assertEqual(preview["name"], "internal-troubleshoot")
            self.assertFalse(preview["update"])
            self.assertEqual([item["path"] for item in preview["files"]], ["SKILL.md", "manifest.yaml", "references/runbook.md"])
            self.assertEqual(preview["actions"][0]["id"], "internal-troubleshoot.investigate")
            # plan has no side effects
            self.assertFalse((store.global_plugins_dir() / "internal-troubleshoot").exists())
            self.assertFalse(store.global_state_path().exists())

            no_confirm = service.skill_import_apply(plan["plan_id"], confirm=False)
            self.assertEqual(no_confirm["status"], "blocked")
            self.assertEqual(no_confirm["error_code"], "operation.confirm-required")
            unknown = service.skill_import_apply("missing-plan", confirm=True)
            self.assertEqual(unknown["status"], "blocked")
            self.assertEqual(unknown["error_code"], "operation.not-found")

            applied = service.skill_import_apply(plan["plan_id"], confirm=True)
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            self.assertTrue((store.global_plugins_dir() / "internal-troubleshoot" / "SKILL.md").is_file())
            state, _diags = store.read_global_state()
            entry = state["skills"]["internal-troubleshoot"]
            self.assertEqual(entry["version"], "1.0.0")
            self.assertTrue(entry["enabled"])
            self.assertTrue(entry["digest"].startswith("sha256:"))
            receipts = list((store.global_plan_root() / ".hek" / "state" / "receipts").glob("*.json"))
            self.assertTrue(receipts, applied)
            self.assertEqual(service.skill_import_apply(plan["plan_id"], confirm=True)["status"], "blocked")

            # disable the imported skill then update to 2.0.0; disabled state must be preserved
            disable_plan = service.skill_set_enabled_plan(scope="global", skill="internal-troubleshoot", enabled=False)
            self.assertEqual(disable_plan["status"], "preview", disable_plan.get("errors"))
            disabled = service.skill_set_enabled_apply(disable_plan["plan_id"], confirm=True)
            self.assertEqual(disabled["status"], "ok", disabled.get("errors"))
            state_after_disable, _ = store.read_global_state()
            self.assertFalse(state_after_disable["skills"]["internal-troubleshoot"]["enabled"])

            pack2 = _make_pack(base / "pack2", version="2.0.0", skill_body="# v2 updated\n")
            update_plan = service.skill_import_plan(pack2, "global")
            self.assertEqual(update_plan["status"], "preview", update_plan.get("errors"))
            self.assertTrue(update_plan["preview"]["update"])
            self.assertEqual(update_plan["preview"]["previous_version"], "1.0.0")
            updated = service.skill_import_apply(update_plan["plan_id"], confirm=True)
            self.assertEqual(updated["status"], "ok", updated.get("errors"))
            state_after_update, _ = store.read_global_state()
            entry2 = state_after_update["skills"]["internal-troubleshoot"]
            self.assertEqual(entry2["version"], "2.0.0")
            self.assertFalse(entry2["enabled"])
            content = (store.global_plugins_dir() / "internal-troubleshoot" / "SKILL.md").read_text(encoding="utf-8")
            self.assertIn("# v2 updated", content)

            # enable it back and remove
            enable_plan = service.skill_set_enabled_plan(scope="global", skill="internal-troubleshoot", enabled=True)
            self.assertEqual(service.skill_set_enabled_apply(enable_plan["plan_id"], confirm=True)["status"], "ok")
            remove_plan = service.skill_remove_plan("internal-troubleshoot", scope="global")
            self.assertEqual(remove_plan["status"], "preview", remove_plan.get("errors"))
            removed = service.skill_remove_apply(remove_plan["plan_id"], confirm=True)
            self.assertEqual(removed["status"], "ok", removed.get("errors"))
            self.assertFalse((store.global_plugins_dir() / "internal-troubleshoot").exists())
            state_after_remove, _ = store.read_global_state()
            self.assertNotIn("internal-troubleshoot", state_after_remove["skills"])
            listing = catalog.list_skills(base)
            self.assertNotIn("internal-troubleshoot", [item["name"] for item in listing["skills"]])

    def test_stale_plan_and_builtin_protection(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            pack = _make_pack(base / "pack", version="1.0.0")
            plan = service.skill_import_plan(pack, "global")
            # Change the target state after planning -> apply must reject as plan.changed
            state = store.empty_state()
            state["disabled_actions"] = ["workspace-actions.code_analysis"]
            store.global_state_path().parent.mkdir(parents=True, exist_ok=True)
            store.global_state_path().write_text(store.state_text(state, fmt="json"), encoding="utf-8")
            stale = service.skill_import_apply(plan["plan_id"], confirm=True)
            self.assertEqual(stale["status"], "plan-changed")
            self.assertEqual(stale["error_code"], "plan.changed")
            self.assertFalse((store.global_plugins_dir() / "internal-troubleshoot").exists())

            reserved = service.skill_import_plan(_make_pack(base / "p2", name="workspace-actions"), "global")
            self.assertEqual(reserved["status"], "blocked")
            self.assertEqual(reserved["error_code"], "skill.name-reserved")
            for operation in (
                service.skill_remove_plan("workspace-actions", scope="global"),
                service.skill_remove_plan("engineering", scope="global"),
                service.skill_set_enabled_plan(scope="global", skill="workspace-actions", enabled=False),
            ):
                self.assertEqual(operation["status"], "blocked")
                self.assertEqual(operation["error_code"], "skill.builtin-readonly")

    def test_action_disable_override_and_unknown_action(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            plan = service.skill_set_enabled_plan(
                scope="global",
                action_id="workspace-actions.code_analysis",
                enabled=False,
            )
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            applied = service.skill_set_enabled_apply(plan["plan_id"], confirm=True)
            self.assertEqual(applied["status"], "ok", applied.get("errors"))
            actions = chat_actions.catalog_chat_actions(root, locale="en")
            ids = [item["id"] for item in actions["actions"]]
            self.assertEqual(
                ids,
                [
                    "skills-creator.create_skill",
                    "workspace-actions.requirement_create",
                    "workspace-actions.requirement_explore",
                ],
            )
            self.assertEqual(actions["disabled_actions"], ["workspace-actions.code_analysis"])
            unknown = service.skill_set_enabled_plan(scope="global", action_id="workspace-actions.nope", enabled=False)
            self.assertEqual(unknown["status"], "blocked")
            self.assertEqual(unknown["error_code"], "skill.not-found")
            # re-enable
            enable_plan = service.skill_set_enabled_plan(
                scope="global",
                action_id="workspace-actions.code_analysis",
                enabled=True,
            )
            self.assertEqual(service.skill_set_enabled_apply(enable_plan["plan_id"], confirm=True)["status"], "ok")
            ids2 = [item["id"] for item in chat_actions.catalog_chat_actions(root)["actions"]]
            self.assertEqual(len(ids2), 4)

    def test_rollback_on_apply_failure(self) -> None:
        from hek_core.kernel import apply as kernel_apply

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            pack = _make_pack(base / "pack")
            plan = service.skill_import_plan(pack, "global")
            original = kernel_apply._execute_action
            calls = {"count": 0}

            def flaky(action, root):
                calls["count"] += 1
                if calls["count"] == 2:
                    raise RuntimeError("simulated apply failure")
                return original(action, root)

            with mock.patch.object(kernel_apply, "_execute_action", side_effect=flaky):
                result = service.skill_import_apply(plan["plan_id"], confirm=True)
            self.assertEqual(result["status"], "error")
            self.assertTrue(result.get("rolled_back"))
            self.assertFalse((store.global_plugins_dir() / "internal-troubleshoot").exists())
            self.assertFalse(store.global_state_path().exists())


class SkillAuditTests(unittest.TestCase):
    def test_new_events_metrics_and_metadata_only_detail(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for event, script, code in (
                ("run", "query_db", ""),
                ("run-failed", "query_db", "skill.script-failed"),
                ("run-denied", "write_it", "skill.denied"),
            ):
                recorded = skill_audit.record_skill_event(
                    root,
                    event,
                    skill="internal-troubleshoot",
                    version="1.0.0",
                    actor="mcp-agent",
                    detail={
                        "script": script,
                        "exit_code": 0,
                        "ok": event == "run",
                        "error_code": code,
                        "stdout": "SECRET OUTPUT MUST NOT BE STORED",
                        "secret": "value",
                    },
                )
                self.assertTrue(recorded["ok"], recorded)
            metrics = skill_audit.skill_metrics(root, skill="internal-troubleshoot")
            self.assertEqual(metrics["by_event"], {"run": 1, "run-failed": 1, "run-denied": 1})
            self.assertEqual(metrics["by_script"], {"query_db": 2, "write_it": 1})
            raw = (root / skill_audit.SKILL_EVENTS_REL).read_text(encoding="utf-8")
            self.assertNotIn("SECRET OUTPUT", raw)
            self.assertNotIn('"secret"', raw)
            bad = skill_audit.record_skill_event(root, "unknown")
            self.assertEqual(bad["error_code"], "skill.event-invalid")
            for old_event in ("loaded", "selected", "verified", "fallback", "completed"):
                self.assertTrue(skill_audit.record_skill_event(root, old_event)["ok"])


class SkillRunnerTests(unittest.TestCase):
    def _install(self, base: Path, scripts: dict[str, dict], *, name: str = "internal-troubleshoot", version: str = "1.0.0") -> Path:
        root = base / "project"
        root.mkdir(exist_ok=True)
        pack = _make_pack(base / "pack", name=name, version=version, scripts=scripts)
        plan = service.skill_import_plan(pack, "global")
        self.assertEqual(plan["status"], "preview", plan.get("errors"))
        applied = service.skill_import_apply(plan["plan_id"], confirm=True)
        self.assertEqual(applied["status"], "ok", applied.get("errors"))
        return root

    def test_read_script_success_and_env_isolation(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            script_body = (
                "import json, os, sys\n"
                "args = json.loads(open(sys.argv[1], encoding='utf-8').read())\n"
                "print(json.dumps({'value': args.get('value'), 'token': os.environ.get('TROUBLE_TOKEN', ''), "
                "'has_session': 'HEK_DESKTOP_SESSION_TOKEN' in os.environ, 'has_global': 'HEK_GLOBAL_DIR' in os.environ, "
                "'cwd': os.getcwd()}))\n"
            )
            root = self._install(
                base,
                {"query_db": {"body": script_body, "env_required": ["TROUBLE_TOKEN"]}},
            )
            env = {"TROUBLE_TOKEN": "topsecretvalue", "HEK_DESKTOP_SESSION_TOKEN": "session-token-should-not-leak"}
            with mock.patch.dict(os.environ, env, clear=False):
                result = runner.run_skill_script(root, "internal-troubleshoot", "query_db", {"value": "select 1"})
            self.assertEqual(result["status"], "ok", result)
            data = result["data"]
            self.assertEqual(data["skill"], "internal-troubleshoot")
            self.assertEqual(data["script"], "query_db")
            self.assertEqual(data["exit_code"], 0)
            self.assertEqual(data["stderr"], "")
            self.assertFalse(data["truncated"])
            self.assertTrue(data["redacted"])
            self.assertNotIn("topsecretvalue", data["stdout"])
            self.assertIn("[REDACTED]", data["stdout"])
            parsed_line = data["stdout"].strip().splitlines()[-1]
            parsed = json.loads(parsed_line.replace("[REDACTED]", "topsecretvalue"))
            self.assertEqual(parsed["value"], "select 1")
            self.assertEqual(parsed["token"], "topsecretvalue")
            self.assertFalse(parsed["has_session"])
            self.assertFalse(parsed["has_global"])
            self.assertEqual(os.path.normcase(parsed["cwd"]), os.path.normcase(str(root.resolve())))
            events_text = (root / ".hek" / "state" / "skill-events.jsonl").read_text(encoding="utf-8")
            self.assertIn('"event": "run"', events_text)
            self.assertNotIn("topsecretvalue", events_text)
            self.assertNotIn("select 1", events_text)

    def test_invalid_arguments_and_env_missing_do_not_spawn(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            marker = base / "spawned.txt"
            body = (
                "import json, pathlib, sys\n"
                "pathlib.Path(%r).write_text('x', encoding='utf-8')\n"
                "print(json.loads(open(sys.argv[1], encoding='utf-8').read()))\n"
            ) % str(marker)
            root = self._install(
                base,
                {"query_db": {"body": body, "env_required": ["MISSING_TOKEN_XYZ"]}},
            )
            schema = {
                "type": "object",
                "properties": {"value": {"type": "integer"}},
                "required": ["value"],
                "additionalProperties": False,
            }
            # install a second script with strict schema and no env requirement
            pack2 = base / "pack-strict"
            _make_pack(
                pack2,
                scripts={"strict": {"body": body, "args_schema": schema}},
            )
            plan = service.skill_import_plan(pack2, "global")
            # same skill name -> update; includes both scripts from the new manifest
            self.assertEqual(plan["status"], "preview", plan.get("errors"))
            self.assertEqual(service.skill_import_apply(plan["plan_id"], confirm=True)["status"], "ok")

            bad_args = runner.run_skill_script(root, "internal-troubleshoot", "strict", {"value": "wrong", "extra": 1})
            self.assertEqual(bad_args["status"], "blocked")
            self.assertEqual(bad_args["error_code"], "skill.args-invalid")
            self.assertFalse(marker.exists())

            missing_env = runner.run_skill_script(root, "internal-troubleshoot", "strict", {"value": 3})
            # strict has no env_required; ensure query_db style env_required error is covered next
            self.assertEqual(missing_env["status"], "ok", missing_env)

            marker.unlink(missing_ok=True)
            pack3 = base / "pack-env2"
            _make_pack(pack3, scripts={"needs_env": {"body": body, "env_required": ["MISSING_TOKEN_XYZ"]}})
            plan3 = service.skill_import_plan(pack3, "global")
            self.assertEqual(service.skill_import_apply(plan3["plan_id"], confirm=True)["status"], "ok")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("MISSING_TOKEN_XYZ", None)
                result = runner.run_skill_script(root, "internal-troubleshoot", "needs_env", {"value": "ok"})
            self.assertEqual(result["status"], "blocked")
            self.assertEqual(result["error_code"], "skill.env-missing")
            self.assertEqual(result["data"]["missing_env"], ["MISSING_TOKEN_XYZ"])
            self.assertFalse(marker.exists())

    def test_failure_timeout_truncation_and_unknown_script(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            scripts = {
                "failer": {"body": "import sys\nprint('partial-out')\nprint('bad-err', file=sys.stderr)\nsys.exit(3)\n"},
                "sleeper": {"body": "import time\ntime.sleep(5)\nprint('late')\n", "timeout_seconds": 1},
                "big": {"body": "import sys\nsys.stdout.write('x' * 70000)\n"},
            }
            root = self._install(base, scripts)
            failure = runner.run_skill_script(root, "internal-troubleshoot", "failer", {})
            self.assertEqual(failure["status"], "blocked")
            self.assertEqual(failure["error_code"], "skill.script-failed")
            self.assertEqual(failure["data"]["exit_code"], 3)
            self.assertIn("partial-out", failure["data"]["stdout"])
            self.assertIn("bad-err", failure["data"]["stderr"])
            events = (root / ".hek" / "state" / "skill-events.jsonl").read_text(encoding="utf-8")
            self.assertIn('"event": "run-failed"', events)

            timeout = runner.run_skill_script(root, "internal-troubleshoot", "sleeper", {})
            self.assertEqual(timeout["status"], "blocked")
            self.assertEqual(timeout["error_code"], "skill.timeout")
            self.assertNotIn("late", timeout["data"]["stdout"])

            big = runner.run_skill_script(root, "internal-troubleshoot", "big", {})
            self.assertEqual(big["status"], "ok", big)
            self.assertTrue(big["data"]["truncated"])
            self.assertIn("output truncated", big["data"]["stdout"])
            self.assertLess(len(big["data"]["stdout"]), 70000)

            unknown = runner.run_skill_script(root, "internal-troubleshoot", "nope", {})
            self.assertEqual(unknown["error_code"], "skill.script-unknown")
            no_skill = runner.run_skill_script(root, "nope-skill", "nope", {})
            self.assertEqual(no_skill["error_code"], "skill.not-found")

    def test_secrets_file_fallback_and_redaction(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            body = "import os\nprint('token=' + os.environ.get('FILE_SECRET_TOKEN', ''))\n"
            root = self._install(base, {"secrets_check": {"body": body, "env_required": ["FILE_SECRET_TOKEN"]}})
            secrets_path = store.global_secrets_path("internal-troubleshoot")
            secrets_path.parent.mkdir(parents=True, exist_ok=True)
            secrets_path.write_text("FILE_SECRET_TOKEN=file-secret-value\n", encoding="utf-8")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("FILE_SECRET_TOKEN", None)
                result = runner.run_skill_script(root, "internal-troubleshoot", "secrets_check", {})
            self.assertEqual(result["status"], "ok", result)
            self.assertNotIn("file-secret-value", result["data"]["stdout"])
            self.assertIn("[REDACTED]", result["data"]["stdout"])
            self.assertTrue(result["data"]["redacted"])


class SkillApprovalTests(unittest.TestCase):
    def _install_write(self, base: Path, marker: Path) -> Path:
        root = base / "project"
        root.mkdir(exist_ok=True)
        body = (
            "import json, pathlib, sys\n"
            "args = json.loads(open(sys.argv[1], encoding='utf-8').read())\n"
            "target = pathlib.Path(%r)\n"
            "count = int(target.read_text(encoding='utf-8')) + 1 if target.exists() else 1\n"
            "target.write_text(str(count), encoding='utf-8')\n"
            "print('ran:' + str(args.get('value', '')))\n"
        ) % str(marker)
        pack = _make_pack(base / "pack", scripts={"write_it": {"body": body, "risk": "write"}})
        plan = service.skill_import_plan(pack, "global")
        self.assertEqual(plan["status"], "preview", plan.get("errors"))
        self.assertEqual(service.skill_import_apply(plan["plan_id"], confirm=True)["status"], "ok")
        return root

    def test_write_requires_confirmation_and_executes_once(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            marker = base / "write-count.txt"
            root = self._install_write(base, marker)
            session = desktop_requests.create_desktop_session(root, kind="workspace")
            env = dict(session["env"])
            with mock.patch.dict(os.environ, env, clear=False):
                pending = runner.run_skill_script(root, "internal-troubleshoot", "write_it", {"value": "a"})
                self.assertEqual(pending["status"], "pending", pending)
                self.assertTrue(pending["data"]["requires_approval"])
                request_id = pending["data"]["request_id"]
                self.assertFalse(marker.exists())
                # still pending when user has not answered
                not_ready = runner.run_skill_script(
                    root,
                    "internal-troubleshoot",
                    "write_it",
                    {"value": "a"},
                    approval_request_id=request_id,
                )
                self.assertEqual(not_ready["status"], "blocked")
                self.assertEqual(not_ready["error_code"], "skill.approval-invalid")
                # different arguments must not execute even after confirmation
                desktop_requests.decide_request(
                    root,
                    request_id,
                    "answered",
                    result={"kind": "confirm", "confirmed": True},
                    actor="desktop-gui",
                )
                mismatch = runner.run_skill_script(
                    root,
                    "internal-troubleshoot",
                    "write_it",
                    {"value": "different"},
                    approval_request_id=request_id,
                )
                self.assertEqual(mismatch["error_code"], "skill.approval-invalid")
                self.assertFalse(marker.exists())
                # identical arguments execute once
                ok = runner.run_skill_script(
                    root,
                    "internal-troubleshoot",
                    "write_it",
                    {"value": "a"},
                    approval_request_id=request_id,
                )
                self.assertEqual(ok["status"], "ok", ok)
                self.assertEqual(marker.read_text(encoding="utf-8"), "1")
                self.assertIn("ran:a", ok["data"]["stdout"])
                # replay rejected
                replay = runner.run_skill_script(
                    root,
                    "internal-troubleshoot",
                    "write_it",
                    {"value": "a"},
                    approval_request_id=request_id,
                )
                self.assertEqual(replay["error_code"], "skill.approval-invalid")
                self.assertEqual(marker.read_text(encoding="utf-8"), "1")
                # approval belongs to this session; another session cannot use it
                other_session = desktop_requests.create_desktop_session(root, kind="workspace")
                with mock.patch.dict(os.environ, other_session["env"], clear=False):
                    cross = runner.run_skill_script(
                        root,
                        "internal-troubleshoot",
                        "write_it",
                        {"value": "a"},
                        approval_request_id=request_id,
                    )
                self.assertEqual(cross["error_code"], "skill.approval-invalid")
            events = (root / ".hek" / "state" / "skill-events.jsonl").read_text(encoding="utf-8")
            self.assertIn('"event": "run"', events)
            self.assertIn('"event": "run-denied"', events)
            desktop_requests.end_desktop_session(session["session_id"])
            desktop_requests.end_desktop_session(other_session["session_id"])

    def test_denied_and_manual_cli_write_calls(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            marker = base / "write-count.txt"
            root = self._install_write(base, marker)
            # manual CLI (no Desktop session env) fails closed
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HEK_DESKTOP_SESSION_ID", None)
                os.environ.pop("HEK_DESKTOP_SESSION_TOKEN", None)
                manual = runner.run_skill_script(root, "internal-troubleshoot", "write_it", {"value": "a"})
            self.assertEqual(manual["status"], "blocked")
            self.assertEqual(manual["error_code"], "desktop.channel-unavailable")
            self.assertEqual(desktop_requests.list_requests(root), [])
            self.assertFalse(marker.exists())

            session = desktop_requests.create_desktop_session(root, kind="workspace")
            with mock.patch.dict(os.environ, dict(session["env"]), clear=False):
                pending = runner.run_skill_script(root, "internal-troubleshoot", "write_it", {"value": "a"})
                request_id = pending["data"]["request_id"]
                desktop_requests.decide_request(
                    root,
                    request_id,
                    "cancelled",
                    actor="desktop-gui",
                )
                denied = runner.run_skill_script(
                    root,
                    "internal-troubleshoot",
                    "write_it",
                    {"value": "a"},
                    approval_request_id=request_id,
                )
                self.assertEqual(denied["status"], "blocked")
                self.assertEqual(denied["error_code"], "skill.denied")
                self.assertFalse(marker.exists())
                # cancelled request also denied
                pending2 = runner.run_skill_script(root, "internal-troubleshoot", "write_it", {"value": "b"})
                request_id2 = pending2["data"]["request_id"]
                desktop_requests.decide_request(root, request_id2, "cancelled", actor="desktop-gui")
                denied2 = runner.run_skill_script(
                    root,
                    "internal-troubleshoot",
                    "write_it",
                    {"value": "b"},
                    approval_request_id=request_id2,
                )
                self.assertEqual(denied2["error_code"], "skill.denied")
            events = (root / ".hek" / "state" / "skill-events.jsonl").read_text(encoding="utf-8")
            self.assertIn('"event": "run-denied"', events)
            desktop_requests.end_desktop_session(session["session_id"])

    def test_read_script_does_not_require_desktop_session(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            pack = _make_pack(base / "pack", scripts={"query_db": {"body": "print('db-ok')\n"}})
            plan = service.skill_import_plan(pack, "global")
            self.assertEqual(service.skill_import_apply(plan["plan_id"], confirm=True)["status"], "ok")
            with mock.patch.dict(os.environ, {}, clear=False):
                os.environ.pop("HEK_DESKTOP_SESSION_ID", None)
                os.environ.pop("HEK_DESKTOP_SESSION_TOKEN", None)
                result = runner.run_skill_script(root, "internal-troubleshoot", "query_db", {})
            self.assertEqual(result["status"], "ok", result)
            self.assertIn("db-ok", result["data"]["stdout"])


if __name__ == "__main__":
    unittest.main()
