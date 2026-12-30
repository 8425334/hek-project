from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support import commit_all, git_repo, isolated_env

from hek_core.engine.gates import diff_quality
from hek_core.engine.gates.builtins import run_builtin


def _project(directory: Path) -> Path:
    root = git_repo(directory / "diff-project")
    (root / "pyproject.toml").write_text(
        '[project]\nname = "diff-project"\nversion = "1.0.0"\ndependencies = ["requests>=2"]\n',
        encoding="utf-8",
    )
    (root / "package.json").write_text(
        json.dumps({"dependencies": {"react": "^18.0.0"}}),
        encoding="utf-8",
    )
    (root / "app.py").write_text("print('base')\n", encoding="utf-8")
    (root / "helper.py").write_text("def help():\n    return 1\n", encoding="utf-8")
    (root / "legacy.env").write_text('api_key = "sk-ABCDEFGHIJKLMNOPQRST"\n', encoding="utf-8")
    commit_all(root, "fixture")
    return root


class DiffQualityGateTests(unittest.TestCase):
    def test_reports_new_imports_async_secrets_syntax_and_js_drift(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            (root / "app.py").write_text(
                "import os\n"
                "import requests\n"
                "import helper\n"
                "import fake_dep\n"
                "import asyncio\n"
                "asyncio.create_task(work())\n",
                encoding="utf-8",
            )
            (root / "broken.py").write_text("def broken(:\n", encoding="utf-8")
            (root / "web.ts").write_text(
                "import React from 'react';\n"
                "import leftPad from 'left-pad';\n"
                "fetch('/api');\n"
                "await fetch('/ok');\n",
                encoding="utf-8",
            )
            (root / "notes.md").write_text(
                'token = "ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456"\n',
                encoding="utf-8",
            )
            outcome = diff_quality.evaluate_diff_quality(root)
            self.assertEqual(outcome["status"], "failed", outcome)
            messages = "\n".join(item["message"] for item in outcome["diagnostics"])
            self.assertIn("fake_dep", messages)
            self.assertNotIn("'requests'", messages)
            self.assertNotIn("'helper'", messages)
            self.assertNotIn("'os'", messages)
            self.assertNotIn("'asyncio'", messages)
            self.assertIn("floating_async", messages)
            self.assertIn("syntax_error", messages)
            self.assertIn("left-pad", messages)
            self.assertIn("floating_async", messages)
            self.assertIn("secret_leak", messages)
            self.assertNotIn("sk-ABCDEFGHIJKLMNOPQRST", messages)
            self.assertNotIn("ghp_ABCDEFGHIJKLMNOPQRSTUVWXYZ123456", messages)  # only the last 4 chars are recorded
            # legacy.env is committed and unchanged, so its secret is not reported.
            self.assertFalse(any(item["file"] == "legacy.env" for item in outcome["diagnostics"]))

    def test_fail_on_blocker_and_exclude_relax_major_findings(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            (root / "app.py").write_text("print('ok')\n", encoding="utf-8")
            (root / "web.ts").write_text("fetch('/x');\n", encoding="utf-8")
            relaxed = diff_quality.evaluate_diff_quality(root, fail_on="blocker")
            self.assertEqual(relaxed["status"], "passed", relaxed)
            excluded = diff_quality.evaluate_diff_quality(root, exclude=["web.*"])
            self.assertEqual(excluded["status"], "passed", excluded)

    def test_gate_runner_entry_works(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            (root / "app.py").write_text("import fake_dep\n", encoding="utf-8")
            outcome = run_builtin(
                "common.diff_quality",
                {"root": root, "gate": {"id": "common.diff-quality"}, "params": {}, "stage": "review"},
            )
            self.assertEqual(outcome["status"], "failed", outcome)
            self.assertEqual(outcome["exit_code"], 1)

    def test_secrets_scan_changed_only_skips_unchanged_legacy_secret(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = _project(Path(directory))
            full = run_builtin(
                "common.secrets_scan",
                {"root": root, "gate": {"id": "common.secrets-scan"}, "params": {}, "stage": "review"},
            )
            self.assertEqual(full["status"], "failed", full)
            (root / "app.py").write_text("print('changed')\n", encoding="utf-8")
            changed = run_builtin(
                "common.secrets_scan",
                {
                    "root": root,
                    "gate": {"id": "common.secrets-scan"},
                    "params": {"changed_only": True},
                    "stage": "review",
                },
            )
            self.assertEqual(changed["status"], "passed", changed)
            (root / "new.txt").write_text('password = "supersecret123"\n', encoding="utf-8")
            leaked = run_builtin(
                "common.secrets_scan",
                {
                    "root": root,
                    "gate": {"id": "common.secrets-scan"},
                    "params": {"changed_only": True},
                    "stage": "review",
                },
            )
            self.assertEqual(leaked["status"], "failed", leaked)

    def test_non_git_project_reports_error(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "plain"
            root.mkdir()
            outcome = diff_quality.evaluate_diff_quality(root)
            self.assertEqual(outcome["status"], "error")
            self.assertEqual(outcome["exit_code"], 2)


if __name__ == "__main__":
    unittest.main()
