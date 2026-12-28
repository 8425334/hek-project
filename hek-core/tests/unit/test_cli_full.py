from __future__ import annotations

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from tests.support import commit_all, create_change, git_repo, init_project, isolated_env

from hek_core import __version__
from hek_core.cli.main import build_parser, main
from hek_core.contracts import validate
from hek_core.kernel.yaml import dump_yaml


class CliFullTests(unittest.TestCase):
    def _run(self, argv: list[str]) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = main(argv)
            except SystemExit as exc:  # argparse errors
                code = int(exc.code or 0)
        return code, out.getvalue(), err.getvalue()

    def test_version_json_envelope_and_no_init(self) -> None:
        code, out, _ = self._run(["--version"])
        self.assertEqual(code, 0)
        self.assertEqual(out.strip(), __version__)
        code, out, _ = self._run(["--version", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(validate("api-envelope.v1", payload), [])
        for key in ("core_version", "kit_version", "source_fingerprint", "api_schema_version", "protocol"):
            self.assertIn(key, payload["data"])
        parser = build_parser()
        subparser_actions = [action for action in parser._actions if hasattr(action, "choices") and action.choices]
        choices = set(subparser_actions[0].choices) if subparser_actions else set()
        self.assertNotIn("init", choices)
        for name in ("check", "doctor", "repair", "uninstall", "gates", "workspace", "project", "environment", "api"):
            self.assertIn(name, choices)
        with tempfile.TemporaryDirectory() as directory:
            code, _out, err = self._run(["init", "--path", directory])
            self.assertEqual(code, 2)
            self.assertTrue(err)
            self.assertEqual(list(Path(directory).iterdir()), [])
        help_code, out, _ = self._run(["--help"])
        self.assertEqual(help_code, 0)
        self.assertNotIn("\n    init ", out)

    def test_environment_and_catalog_envelopes(self) -> None:
        code, out, _ = self._run(["environment", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(validate("api-envelope.v1", payload), [])
        code, out, _ = self._run(["gates", "catalog", "--group", "backend", "--stack", "java", "--json"])
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(validate("api-envelope.v1", payload), [])
        self.assertEqual(payload["data"]["total_gates"], 20)
        code, _out, _ = self._run(["gates", "catalog", "--group", "nope", "--json"])
        self.assertEqual(code, 2)

    def test_project_lifecycle_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "cli-project"
            init_project(root, unit_id="cli-project", workspace_id="ws-cli", commit=True)
            code, out, _ = self._run(["check", "--path", str(root), "--json"])
            self.assertEqual(code, 0, out)
            payload = json.loads(out)
            self.assertEqual(validate("api-envelope.v1", payload), [])
            self.assertEqual(payload["status"], "ok")
            code, out, _ = self._run(["project", "check", "--path", str(root), "--json"])
            self.assertEqual(code, 0)
            code, out, _ = self._run(["doctor", "--path", str(root), "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["data"]["findings"])
            code, out, _ = self._run(["gates", "status", "--path", str(root), "--json"])
            self.assertEqual(code, 0, out)
            code, out, _ = self._run(["gates", "run", "--path", str(root), "--stage", "review", "--tier", "fast", "--json"])
            self.assertEqual(code, 0, out)
            report = json.loads(out)["data"]["report"]
            self.assertEqual(validate("gate-report.v1", report), [])
            # Detection / explain
            code, out, _ = self._run(["gates", "detect", "--path", str(root), "--json"])
            self.assertEqual(code, 0)
            code, out, _ = self._run(["gates", "explain", "common.sdd-quality", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out)["data"]["id"], "common.sdd-quality")
            # Gates plan/apply via config file
            config_file = Path(directory) / "gates.yaml"
            config = {"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {}}
            config_file.write_text(dump_yaml(config), encoding="utf-8")
            code, out, _ = self._run(["gates", "plan", "--path", str(root), "--config", str(config_file), "--json"])
            self.assertEqual(code, 0, out)
            plan_id = json.loads(out)["data"]["plan_id"]
            code, out, _ = self._run(["gates", "apply", "--path", str(root), "--plan-id", plan_id, "--json"])
            self.assertEqual(code, 0, out)
            risky_file = Path(directory) / "risky.yaml"
            risky_file.write_text(dump_yaml({"schema_version": 1, "preset": "standard", "auto_detect": True, "gates": {"common.sdd-quality": {"enabled": False}}}), encoding="utf-8")
            code, out, _ = self._run(["gates", "plan", "--path", str(root), "--config", str(risky_file), "--json"])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(out)["status"], "blocked")
            # Approval config read-only + CLI approval rejection
            code, out, _ = self._run(["approval", "list", "--path", str(root), "--json"])
            self.assertEqual(code, 0)
            create_change(root, "cli-change")
            code, out, _ = self._run(["approval", "preview", "--path", str(root), "--scope", "design", "--change-id", "cli-change", "--requester", "agent", "--json"])
            self.assertEqual(code, 0, out)
            code, out, _ = self._run(["approval", "apply", "--path", str(root), "--scope", "design", "--json"])
            self.assertEqual(code, 2)
            self.assertEqual(json.loads(out)["error_code"], "approval.channel-forbidden")
            # Repair flow via CLI
            (root / ".hek/state/kit-identity.json").unlink()
            code, out, _ = self._run(["repair", "diagnose", "--path", str(root), "--json"])
            self.assertEqual(code, 0)
            repair_plan = json.loads(out)["data"]["plan_id"]
            self.assertTrue(repair_plan)
            code, out, _ = self._run(["repair", "apply", "--path", str(root), "--plan-id", repair_plan, "--json"])
            self.assertEqual(code, 0, out)
            self.assertTrue((root / ".hek/state/kit-identity.json").is_file())
            # Backup list and support export
            code, out, _ = self._run(["backup", "list", "--path", str(root), "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(json.loads(out)["data"]["backups"])
            code, out, _ = self._run(["support", "--path", str(root), "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(Path(json.loads(out)["data"]["path"]).is_file())
            # Preset export/validate
            code, out, _ = self._run(["preset", "export", "--path", str(root), "--name", "cli-preset", "--json"])
            self.assertEqual(code, 0)
            preset_file = Path(directory) / "preset.json"
            preset_file.write_text(out, encoding="utf-8")
            # export --json outputs envelope; extract preset payload
            exported_preset = json.loads(out)["data"]["preset"]
            preset_file.write_text(json.dumps(exported_preset), encoding="utf-8")
            code, out, _ = self._run(["preset", "validate", "--file", str(preset_file), "--json"])
            self.assertEqual(code, 0, out)
            # Uninstall preview + apply
            code, out, _ = self._run(["uninstall", "plan", "--path", str(root), "--json"])
            self.assertEqual(code, 0, out)
            uninstall_plan = json.loads(out)["data"]["plan_id"]
            code, out, _ = self._run(["uninstall", "apply", "--path", str(root), "--plan-id", uninstall_plan, "--json"])
            self.assertEqual(code, 0, out)
            self.assertTrue((root / ".hek/state/uninstall.json").is_file())

    def test_workspace_git_and_guard_commands(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            api = base / "api"
            init_project(api, unit_id="backend-api", workspace_id="product-x", primary=True, commit=True)
            web = base / "web"
            init_project(web, unit_id="web", workspace_id="product-x", primary=False, unit_kind="frontend", commit=True)
            binding_file = base / "binding.json"
            binding_file.write_text(
                json.dumps({"schema_version": 1, "workspace_id": "product-x", "name": "Product X", "primary_unit_id": "backend-api", "units": [{"unit_id": "backend-api", "path": str(api)}, {"unit_id": "web", "path": str(web)}]}),
                encoding="utf-8",
            )
            code, out, _ = self._run(["workspace", "create", "--binding", str(binding_file), "--json"])
            self.assertEqual(code, 0, out)
            code, out, _ = self._run(["workspace", "list", "--json"])
            self.assertEqual(code, 0)
            self.assertTrue(any(item["workspace_id"] == "product-x" for item in json.loads(out)["data"]["workspaces"]))
            code, out, _ = self._run(["workspace", "brief", "--workspace-id", "product-x", "--path", str(web), "--json"])
            self.assertEqual(code, 0, out)
            code, out, _ = self._run(["workspace", "status", "product-x", "--json"])
            self.assertEqual(code, 0, out)
            code, out, _ = self._run(["workspace", "verify", "product-x", "--json"])
            self.assertIn(code, (0, 2))
            code, out, _ = self._run(["workspace", "board", "product-x", "--json"])
            self.assertEqual(code, 0, out)
            session_out = None
            code, out, _ = self._run(["workspace", "session-config", "product-x", "--path", str(api), "--json"])
            self.assertEqual(code, 0, out)
            env = json.loads(out)["data"]["env"]
            import os

            saved = {key: os.environ.get(key) for key in env}
            os.environ.update(env)
            try:
                code, out, _ = self._run(["workspace", "guard", "--path", str(web / "file.ts"), "--json"])
                self.assertEqual(code, 0, out)
                code, out, _ = self._run(["workspace", "guard", "--path", str(base / "outside.txt"), "--json"])
                self.assertEqual(code, 2)
                self.assertEqual(json.loads(out)["data"]["code"], "boundary.outside-workspace")
            finally:
                for key, value in saved.items():
                    if value is None:
                        os.environ.pop(key, None)
                    else:
                        os.environ[key] = value
            code, out, _ = self._run(["workspace", "guard", "--path", str(web / "f.ts"), "--session-root", str(api), "--json"])
            # Without workspace env, unit session blocks cross-repo.
            self.assertEqual(code, 2)
            # Git CLI commands
            (web / "new.ts").write_text("export const x = 1;\n", encoding="utf-8")
            code, out, _ = self._run(["git", "status", "--repo", str(web), "--json"])
            self.assertEqual(code, 0)
            code, out, _ = self._run(["git", "diff", "--repo", str(web), "--files", "new.ts", "--json"])
            self.assertEqual(code, 0)
            code, out, _ = self._run(["git", "commit", "--repo", str(web), "--files", "new.ts", "--message", "feat: cli commit", "--json"])
            self.assertEqual(code, 0, out)
            # add-member routing for fresh repo
            fresh = git_repo(base / "fresh-cli")
            code, out, _ = self._run(["workspace", "add-member", "product-x", "--path", str(fresh), "--json"])
            self.assertEqual(code, 0, out)
            add_payload = json.loads(out)
            self.assertEqual(add_payload["data"]["status"], "onboarding-required")
            self.assertEqual(add_payload["data"]["next_action"], "initialize-and-associate")
            self.assertFalse((fresh / ".hek").exists())


if __name__ == "__main__":
    unittest.main()
