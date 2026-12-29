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
        self.assertEqual(payload["data"]["total_gates"], 75)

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


if __name__ == "__main__":
    unittest.main()
