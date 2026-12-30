from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from tests.support import isolated_env
from tests.unit.test_skill_creator import _files

from hek_core.engine.skills import catalog, env_config, runner, service, store


def _install_project_skill(base: Path) -> Path:
    root = base / "project"
    root.mkdir()
    pack = base / "pack"
    (pack / "scripts").mkdir(parents=True)
    for relative, content in _files().items():
        target = pack / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    plan = service.skill_import_plan(pack, "project", project_root=root)
    assert plan["status"] == "preview", plan
    applied = service.skill_import_apply(
        plan["plan_id"], confirm=True, scope="project", project_root=root
    )
    assert applied["status"] == "ok", applied
    return root


class SkillCredentialStoreTests(unittest.TestCase):
    def test_structured_bindings_statuses_and_no_secret_values(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _install_project_skill(Path(directory))
            saved = env_config.save_skill_env(
                "ops-db-troubleshoot",
                {
                    "set": [
                        {
                            "environment": "test",
                            "env_key": "OPS_TEST_DB_DSN",
                            "credential_key": "OPS_TEST_DB_DSN",
                            "value": "test-secret-value",
                        },
                        {
                            "environment": "prod",
                            "env_key": "OPS_PROD_DB_DSN",
                            "credential_key": "OPS_PROD_DB_DSN",
                            "value": "prod-secret-value",
                        },
                    ]
                },
            )
            self.assertEqual(saved["status"], "ok", saved)
            self.assertNotIn("test-secret-value", json.dumps(saved))
            self.assertNotIn("prod-secret-value", json.dumps(saved))
            self.assertTrue(store.global_credentials_path().is_file())
            self.assertEqual(
                store.read_secrets_file("ops-db-troubleshoot"),
                {
                    "OPS_TEST_DB_DSN": "test-secret-value",
                    "OPS_PROD_DB_DSN": "prod-secret-value",
                },
            )
            listing = catalog.list_skills(root)
            entry = next(
                item for item in listing["skills"] if item["name"] == "ops-db-troubleshoot"
            )
            self.assertEqual(entry["missing_env"], [])
            self.assertEqual(
                entry["env_status"]["test"]["OPS_TEST_DB_DSN"], "configured"
            )
            self.assertEqual(
                entry["env_status"]["prod"]["OPS_PROD_DB_DSN"], "configured"
            )
            self.assertNotIn("test-secret-value", json.dumps(listing))
            self.assertNotIn("prod-secret-value", json.dumps(listing))
            self.assertTrue(entry["env_bindings"])

    def test_distinct_test_prod_credential_keys_stay_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            saved = env_config.save_skill_env(
                "ops-db-troubleshoot",
                {
                    "set": [
                        {
                            "environment": "test",
                            "env_key": "OPS_DB_DSN",
                            "credential_key": "TEST_RO",
                            "value": "test-value",
                        },
                        {
                            "environment": "prod",
                            "env_key": "OPS_DB_DSN",
                            "credential_key": "PROD_RO",
                            "value": "prod-value",
                        },
                    ]
                },
            )
            self.assertEqual(saved["status"], "ok", saved)
            test_values, test_status = env_config.resolve_skill_env(
                "ops-db-troubleshoot", "test", ["OPS_DB_DSN"]
            )
            prod_values, prod_status = env_config.resolve_skill_env(
                "ops-db-troubleshoot", "prod", ["OPS_DB_DSN"]
            )
            self.assertEqual(test_values, {"OPS_DB_DSN": "test-value"})
            self.assertEqual(test_status, {"OPS_DB_DSN": "configured"})
            self.assertEqual(prod_values, {"OPS_DB_DSN": "prod-value"})
            self.assertEqual(prod_status, {"OPS_DB_DSN": "configured"})
            self.assertNotIn("prod-value", json.dumps(test_values))

    def test_patch_preserves_other_keys_and_preserves_comments(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            secret_path = store.global_secrets_path("ops-db-troubleshoot")
            secret_path.parent.mkdir(parents=True, exist_ok=True)
            secret_path.write_text(
                "# keep this comment\nOPS_TEST_DB_DSN=test-old\n", encoding="utf-8"
            )
            first = env_config.save_skill_env(
                "ops-db-troubleshoot", {"OPS_TEST_DB_DSN": "test-value", "OPS_PROD_DB_DSN": "prod-value"}
            )
            self.assertEqual(first["status"], "ok", first)
            patched = env_config.save_skill_env(
                "ops-db-troubleshoot", {"OPS_PROD_DB_DSN": "prod-new"}
            )
            self.assertEqual(patched["status"], "ok", patched)
            values = store.read_secrets_file("ops-db-troubleshoot")
            self.assertEqual(values["OPS_TEST_DB_DSN"], "test-value")
            self.assertEqual(values["OPS_PROD_DB_DSN"], "prod-new")
            self.assertIn("# keep this comment", secret_path.read_text(encoding="utf-8"))
            removed = env_config.save_skill_env(
                "ops-db-troubleshoot", {"OPS_TEST_DB_DSN": ""}
            )
            self.assertEqual(removed["status"], "ok", removed)
            values_after = store.read_secrets_file("ops-db-troubleshoot")
            self.assertNotIn("OPS_TEST_DB_DSN", values_after)
            self.assertEqual(values_after["OPS_PROD_DB_DSN"], "prod-new")

    def test_disable_keeps_value_and_blocks_runner(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _install_project_skill(Path(directory))
            env_config.save_skill_env(
                "ops-db-troubleshoot",
                {
                    "set": [
                        {
                            "environment": "test",
                            "env_key": "OPS_TEST_DB_DSN",
                            "credential_key": "OPS_TEST_DB_DSN",
                            "value": "test-val",
                        }
                    ]
                },
            )
            disabled = env_config.save_skill_env(
                "ops-db-troubleshoot",
                {
                    "disable": [
                        {
                            "environment": "test",
                            "env_key": "OPS_TEST_DB_DSN",
                            "credential_key": "OPS_TEST_DB_DSN",
                        }
                    ]
                },
            )
            self.assertEqual(disabled["status"], "ok", disabled)
            self.assertIn("OPS_TEST_DB_DSN", disabled["disabled"])
            entry = next(
                item
                for item in catalog.list_skills(root)["skills"]
                if item["name"] == "ops-db-troubleshoot"
            )
            self.assertEqual(entry["env_status"]["test"]["OPS_TEST_DB_DSN"], "disabled")
            self.assertIn("OPS_TEST_DB_DSN", entry["missing_env"])
            blocked = runner.run_skill_script(
                root,
                "ops-db-troubleshoot",
                "query_db_checks",
                {"env": "test", "check": "slow_queries"},
            )
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["error_code"], "skill.credential-disabled")
            self.assertEqual(
                store.read_secrets_file("ops-db-troubleshoot")["OPS_TEST_DB_DSN"],
                "test-val",
            )
            enabled = env_config.save_skill_env(
                "ops-db-troubleshoot",
                {
                    "enable": [
                        {
                            "environment": "test",
                            "env_key": "OPS_TEST_DB_DSN",
                            "credential_key": "OPS_TEST_DB_DSN",
                        }
                    ]
                },
            )
            self.assertEqual(enabled["status"], "ok", enabled)
            result = runner.run_skill_script(
                root,
                "ops-db-troubleshoot",
                "query_db_checks",
                {"env": "test", "check": "slow_queries"},
            )
            self.assertEqual(result["status"], "ok", result)

    def test_conflict_and_invalid_metadata_block_before_spawn(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _install_project_skill(Path(directory))
            env_config.save_skill_env(
                "ops-db-troubleshoot",
                {
                    "set": [
                        {
                            "environment": "test",
                            "env_key": "OPS_TEST_DB_DSN",
                            "credential_key": "TEST_A",
                            "value": "a-value",
                        }
                    ]
                },
            )
            meta_path = store.global_credentials_path()
            meta = json.loads(meta_path.read_text(encoding="utf-8"))
            bindings = meta["skills"]["ops-db-troubleshoot"]["bindings"]
            bindings.append(
                {
                    "environment": "test",
                    "env_key": "OPS_TEST_DB_DSN",
                    "credential_key": "TEST_B",
                    "status": "active",
                    "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-01-01T00:00:00Z",
                    "last_used_at": None,
                }
            )
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            statuses = env_config.skill_env_status(
                "ops-db-troubleshoot", "test", ["OPS_TEST_DB_DSN"]
            )
            self.assertEqual(statuses["OPS_TEST_DB_DSN"], "conflict")
            blocked = runner.run_skill_script(
                root,
                "ops-db-troubleshoot",
                "query_db_checks",
                {"env": "test", "check": "slow_queries"},
            )
            self.assertEqual(blocked["status"], "blocked")
            self.assertEqual(blocked["error_code"], "skill.credential-conflict")

            meta["skills"]["ops-db-troubleshoot"]["bindings"] = [
                {
                    "environment": "test",
                    "env_key": "OPS_TEST_DB_DSN",
                    "credential_key": "bad-key",
                    "status": "active",
                    "created_at": "2026-01-01T00:00:00Z",
                    "updated_at": "2026-01-01T00:00:00Z",
                    "last_used_at": None,
                }
            ]
            meta_path.write_text(json.dumps(meta), encoding="utf-8")
            invalid_status = env_config.skill_env_status(
                "ops-db-troubleshoot", "test", ["OPS_TEST_DB_DSN"]
            )
            self.assertEqual(invalid_status["OPS_TEST_DB_DSN"], "invalid")
            invalid = runner.run_skill_script(
                root,
                "ops-db-troubleshoot",
                "query_db_checks",
                {"env": "test", "check": "slow_queries"},
            )
            self.assertEqual(invalid["status"], "blocked")
            self.assertEqual(invalid["error_code"], "skill.credential-invalid")

    def test_rotation_and_last_used_metadata(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _install_project_skill(Path(directory))
            env_config.save_skill_env(
                "ops-db-troubleshoot",
                {
                    "set": [
                        {
                            "environment": "test",
                            "env_key": "OPS_TEST_DB_DSN",
                            "credential_key": "OPS_TEST_DB_DSN",
                            "value": "old-value",
                        }
                    ]
                },
            )
            rotated = env_config.save_skill_env(
                "ops-db-troubleshoot",
                {
                    "set": [
                        {
                            "environment": "test",
                            "env_key": "OPS_TEST_DB_DSN",
                            "credential_key": "OPS_TEST_DB_DSN",
                            "value": "new-value",
                        }
                    ]
                },
            )
            self.assertEqual(rotated["status"], "ok", rotated)
            values, _statuses = env_config.resolve_skill_env(
                "ops-db-troubleshoot", "test", ["OPS_TEST_DB_DSN"]
            )
            self.assertEqual(values["OPS_TEST_DB_DSN"], "new-value")
            result = runner.run_skill_script(
                root,
                "ops-db-troubleshoot",
                "query_db_checks",
                {"env": "test", "check": "slow_queries"},
            )
            self.assertEqual(result["status"], "ok", result)
            binding = next(
                item
                for item in env_config.credential_bindings("ops-db-troubleshoot")
                if item["environment"] == "test"
                and item["env_key"] == "OPS_TEST_DB_DSN"
            )
            self.assertTrue(binding["last_used_at"])

    def test_invalid_updates_preserve_previous_state_and_symlink_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            saved = env_config.save_skill_env(
                "ops-db-troubleshoot", {"OPS_TEST_DB_DSN": "ok-value"}
            )
            self.assertEqual(saved["status"], "ok", saved)
            for bad in (
                {"bad key": "value"},
                {"OK_VAR": "line1\nline2"},
                {"OK_VAR": "x" * (store.MAX_SECRET_VALUE_LENGTH + 1)},
                {"set": "not-a-list"},
                {"set": [{"environment": "BAD ENV", "env_key": "OK_VAR", "value": "x"}]},
            ):
                result = env_config.save_skill_env("ops-db-troubleshoot", bad)
                self.assertEqual(result["status"], "blocked", (bad, result))
                self.assertEqual(result["error_code"], "skill.env-invalid")
            self.assertEqual(
                store.read_secrets_file("ops-db-troubleshoot"),
                {"OPS_TEST_DB_DSN": "ok-value"},
            )
            invalid_name = env_config.save_skill_env("../evil", {"A": "b"})
            self.assertEqual(invalid_name["status"], "blocked")
            self.assertEqual(invalid_name["error_code"], "skill.name-invalid")

    def test_legacy_secrets_file_derives_active_bindings(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            root.mkdir()
            pack = Path(directory) / "legacy"
            (pack / "scripts").mkdir(parents=True)
            (pack / "manifest.yaml").write_text(
                "schema_version: 1\nname: legacy-env\nversion: 1.0.0\n"
                "description: Legacy env\nentry: SKILL.md\n"
                "scripts:\n  - id: q\n    path: scripts/q.py\n    runtime: python\n"
                "    risk: read\n    env_required: [LEGACY_TOKEN]\n",
                encoding="utf-8",
            )
            (pack / "SKILL.md").write_text(
                "---\nname: legacy-env\ndescription: Legacy env\n---\n\n# Legacy\n",
                encoding="utf-8",
            )
            (pack / "scripts" / "q.py").write_text("print('ok')\n", encoding="utf-8")
            plan = service.skill_import_plan(pack, "project", project_root=root)
            self.assertEqual(plan["status"], "preview", plan)
            self.assertEqual(
                service.skill_import_apply(
                    plan["plan_id"], confirm=True, scope="project", project_root=root
                )["status"],
                "ok",
            )
            secret_path = store.global_secrets_path("legacy-env")
            secret_path.parent.mkdir(parents=True, exist_ok=True)
            secret_path.write_text("LEGACY_TOKEN=legacy-value\n", encoding="utf-8")
            entry = next(
                item
                for item in catalog.list_skills(root)["skills"]
                if item["name"] == "legacy-env"
            )
            self.assertEqual(entry["missing_env"], [])
            self.assertEqual(entry["env_status"]["default"]["LEGACY_TOKEN"], "configured")
            self.assertTrue(
                any(
                    binding["env_key"] == "LEGACY_TOKEN"
                    and binding["credential_key"] == "LEGACY_TOKEN"
                    for binding in entry["env_bindings"]
                )
            )
            result = runner.run_skill_script(root, "legacy-env", "q", {})
            self.assertEqual(result["status"], "ok", result)

    def test_failed_write_restores_previous_value_file(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            env_config.save_skill_env(
                "ops-db-troubleshoot", {"OPS_TEST_DB_DSN": "stable"}
            )
            original_atomic = env_config._atomic_write
            calls = {"count": 0}

            def flaky(path, data):
                calls["count"] += 1
                if calls["count"] == 2:
                    raise OSError("simulated metadata write failure")
                return original_atomic(path, data)

            with mock.patch.object(env_config, "_atomic_write", side_effect=flaky):
                failed = env_config.save_skill_env(
                    "ops-db-troubleshoot", {"OPS_PROD_DB_DSN": "new"}
                )
            self.assertEqual(failed["status"], "blocked")
            self.assertEqual(failed["error_code"], "skill.env-invalid")
            self.assertEqual(
                store.read_secrets_file("ops-db-troubleshoot"),
                {"OPS_TEST_DB_DSN": "stable"},
            )


if __name__ == "__main__":
    unittest.main()
