from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tests.support import commit_all, init_project, isolated_env

from hek_core import __version__
from hek_core.cli.main import main


class CliTests(unittest.TestCase):
    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_version(self) -> None:
        code, out, _ = self._run(["--version"])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), __version__)

    def test_gates_catalog_json(self) -> None:
        code, out, _ = self._run(["gates", "catalog", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["data"]["total_gates"], 76)

    def test_environment_json(self) -> None:
        code, out, _ = self._run(["environment", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertIn("data", payload)
        self.assertIn("python", payload["data"])

    def test_project_inspect_non_git(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            code, out, _ = self._run(["project", "inspect", "--path", directory, "--json"])
            self.assertEqual(code, 2)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "blocked")

    def test_check_command_is_implemented(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            code, out, _err = self._run(["check", "--path", directory, "--json"])
            self.assertEqual(code, 2)
            payload = json.loads(out)
            self.assertEqual(payload["operation"], "project.check")
            self.assertEqual(payload["status"], "blocked")

    def test_gates_status_and_run_workspace_flag(self) -> None:
        from hek_core.engine.gates import service as gates_service

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "ws-cli-gates"
            init_project(root, unit_id="ws-cli-gates", workspace_id="ws-cli", commit=True)
            (root / "src").mkdir()
            (root / "src" / "app.py").write_text('"""App."""\n', encoding="utf-8")
            commit_all(root, "app")
            cfg = {
                "schema_version": 1,
                "preset": "standard",
                "auto_detect": True,
                "gates": {"common.sdd-quality": {"enabled": True, "hard_gate": True, "tier": "fast"}},
            }
            planned = gates_service.workspace_gates_plan("ws-cli", cfg)
            self.assertEqual(planned["status"], "preview", planned.get("errors"))
            self.assertEqual(
                gates_service.workspace_gates_apply("ws-cli", planned["plan_id"])["status"], "ok"
            )
            code, out, _err = self._run(
                ["gates", "status", "--path", str(root), "--workspace", "ws-cli", "--json"]
            )
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertEqual(payload["status"], "ok")
            self.assertIn("workspace_config_digest", payload["data"])
            plain_code, plain_out, _ = self._run(["gates", "status", "--path", str(root), "--json"])
            self.assertEqual(plain_code, 0)
            plain = json.loads(plain_out)
            self.assertNotIn("workspace_config_digest", plain["data"])
            run_code, run_out, _ = self._run(
                [
                    "gates",
                    "run",
                    "--path",
                    str(root),
                    "--stage",
                    "review",
                    "--tier",
                    "fast",
                    "--workspace",
                    "ws-cli",
                    "--json",
                ]
            )
            self.assertIn(run_code, (0, 2))
            run_payload = json.loads(run_out)
            self.assertEqual(run_payload["operation"], "gates.run")
            self.assertIn(
                run_payload["data"]["status"],
                ("passed", "passed_with_warnings", "blocked", "ok"),
            )

    def test_init_command_is_absent(self) -> None:
        with self.assertRaises(SystemExit) as caught:
            self._run(["init"])
        self.assertEqual(caught.exception.code, 2)

    def test_knowledge_commands_read_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory)
            kdir = root / ".hek" / "knowledge"
            kdir.mkdir(parents=True)
            (kdir / "auth-session.md").write_text(
                "---\ntitle: Session policy\nkind: decision\nstatus: active\ntags: [auth]\npaths: [backend/auth]\n---\n\nRotate tokens daily.\n",
                encoding="utf-8",
            )
            (kdir / "draft-note.md").write_text(
                "---\ntitle: Draft note\nkind: reference\n---\n\nWIP\n",
                encoding="utf-8",
            )
            code, out, _err = self._run(["knowledge", "search", "auth", "--project-root", str(root)])
            self.assertEqual(code, 0)
            payload = json.loads(out)
            self.assertEqual(payload["operation"], "knowledge.search")
            self.assertEqual([item["id"] for item in payload["data"]["entries"]], ["auth-session"])
            self.assertEqual(payload["data"]["entries"][0]["authority"], "advisory")

            code, out, _err = self._run(["knowledge", "list", "--project-root", str(root), "--all"])
            self.assertEqual(code, 0)
            listed = json.loads(out)
            self.assertEqual({item["id"] for item in listed["data"]["entries"]}, {"auth-session", "draft-note"})

            code, out, _err = self._run(["knowledge", "read", "auth-session", "--project-root", str(root)])
            self.assertEqual(code, 0)
            read = json.loads(out)
            self.assertIn("Rotate tokens daily.", read["data"]["content"])

            (root / "openspec" / "changes" / "add-x").mkdir(parents=True)
            code, out, _err = self._run(
                ["knowledge", "preflight", "add-x", "--project-root", str(root), "--keyword", "auth"]
            )
            self.assertEqual(code, 0)
            preflight = json.loads(out)
            self.assertEqual(preflight["data"]["count"], 1)
            self.assertTrue((root / "openspec" / "changes" / "add-x" / "knowledge-preflight.json").is_file())

            with self.assertRaises(SystemExit) as caught:
                self._run(["knowledge", "add", "x"])
            self.assertEqual(caught.exception.code, 2)

            code, out, _err = self._run(["knowledge", "read", "missing", "--project-root", str(root)])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(out)["error_code"], "knowledge.not-found")


class SkillCliTests(unittest.TestCase):
    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_skills_cli_list_import_apply_toggle_remove(self) -> None:
        from hek_core.engine.skills import store as skill_store
        from tests.unit.test_skills import _make_pack

        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            root = base / "project"
            root.mkdir()
            pack = _make_pack(base / "pack")
            code, out, _err = self._run(["skills", "list", "--path", str(root), "--json"])
            self.assertEqual(code, 0)
            listing = json.loads(out)
            self.assertEqual(listing["operation"], "skill.catalog")
            self.assertIn("workspace-actions", [item["name"] for item in listing["data"]["skills"]])

            code, out, _err = self._run(["skills", "import", str(pack), "--scope", "global", "--json"])
            self.assertEqual(code, 0)
            plan = json.loads(out)
            self.assertEqual(plan["status"], "preview")
            plan_id = plan["data"]["plan_id"]
            self.assertFalse((skill_store.global_plugins_dir() / "internal-troubleshoot").exists())

            code, out, _err = self._run(["skills", "apply", "--plan-id", plan_id, "--scope", "global", "--json"])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(out)["error_code"], "operation.confirm-required")

            code, out, _err = self._run(
                ["skills", "apply", "--plan-id", plan_id, "--scope", "global", "--confirm", "--json"]
            )
            self.assertEqual(code, 0)
            applied = json.loads(out)
            self.assertEqual(applied["operation"], "skill.apply")
            self.assertEqual(applied["status"], "ok")
            self.assertIn("receipt", applied["data"])
            self.assertTrue((skill_store.global_plugins_dir() / "internal-troubleshoot" / "SKILL.md").is_file())

            code, out, _err = self._run(["skills", "list", "--path", str(root), "--json"])
            self.assertEqual(code, 0)
            self.assertIn("internal-troubleshoot", [item["name"] for item in json.loads(out)["data"]["skills"]])

            code, out, _err = self._run(
                ["skills", "disable", "internal-troubleshoot", "--scope", "global", "--confirm", "--json"]
            )
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["status"], "ok")
            code, out, _err = self._run(["skills", "list", "--path", str(root), "--json"])
            self.assertNotIn("internal-troubleshoot", [item["name"] for item in json.loads(out)["data"]["skills"]])
            code, out, _err = self._run(["skills", "list", "--path", str(root), "--all", "--json"])
            disabled_entry = next(
                item for item in json.loads(out)["data"]["skills"] if item["name"] == "internal-troubleshoot"
            )
            self.assertFalse(disabled_entry["enabled"])

            code, out, _err = self._run(
                ["skills", "enable", "internal-troubleshoot", "--scope", "global", "--confirm", "--json"]
            )
            self.assertEqual(code, 0)
            code, out, _err = self._run(
                ["skills", "disable", "--action", "workspace-actions.code_analysis", "--scope", "global", "--confirm", "--json"]
            )
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["status"], "ok")

            code, out, _err = self._run(
                ["skills", "remove", "internal-troubleshoot", "--scope", "global", "--confirm", "--json"]
            )
            self.assertEqual(code, 0)
            self.assertFalse((skill_store.global_plugins_dir() / "internal-troubleshoot").exists())

            code, out, _err = self._run(["skills", "remove", "workspace-actions", "--scope", "global", "--json"])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(out)["error_code"], "skill.builtin-readonly")
            code, out, _err = self._run(["skills", "import", str(pack), "--scope", "project", "--json"])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(out)["error_code"], "project.root-missing")


if __name__ == "__main__":
    unittest.main()
