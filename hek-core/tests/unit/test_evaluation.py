from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import isolated_env

from hek_core.engine import evaluation


def _write_manifest(path: Path, text: str) -> Path:
    path.write_text(text, encoding="utf-8")
    return path


def _manifest(project: Path, *, baseline: str = "HEAD") -> str:
    return (
        "name: demo-eval\n"
        "version: 1\n"
        f"baseline: {baseline}\n"
        f"project: {project.as_posix()}\n"
        "tasks:\n"
        "  - id: blind-print\n"
        "    kind: tests\n"
        "    split: blind\n"
        f"    acceptance:\n"
        f"      - [{sys.executable!r}, -c, 'print(1)']\n"
        "  - id: heldout-fail\n"
        "    kind: bugfix\n"
        "    split: heldout\n"
        "    tuning_used: false\n"
        f"    acceptance:\n"
        f"      - [{sys.executable!r}, -c, 'raise SystemExit(3)']\n"
        "    timeout_seconds: 30\n"
    )


class EvaluationTests(unittest.TestCase):
    def test_manifest_validation_rejects_contaminated_heldout(self) -> None:
        bad = {
            "name": "bad",
            "baseline": "HEAD",
            "tasks": [
                {
                    "id": "x",
                    "split": "heldout",
                    "tuning_used": True,
                    "acceptance": [["true"]],
                },
                {
                    "id": "x",
                    "split": "other",
                    "acceptance": [],
                },
            ],
        }
        errors = evaluation.validate_manifest(bad)
        self.assertTrue(any("tuning_used" in item for item in errors), errors)
        self.assertTrue(any("duplicate" in item for item in errors), errors)
        self.assertTrue(any("split" in item for item in errors), errors)

    def test_run_evaluation_report_and_bundle(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            project = base / "project"
            project.mkdir()
            manifest = _write_manifest(base / "eval.yaml", _manifest(project))
            out = base / "out" / "report.json"
            bundle = base / "bundle"
            result = evaluation.run_evaluation(project, manifest, out_path=out, bundle_dir=bundle)
            report = result["report"]
            self.assertEqual(report["format"], evaluation.REPORT_FORMAT)
            self.assertEqual(report["totals"]["tasks"], 2)
            self.assertEqual(report["totals"]["passed"], 1)
            self.assertEqual(report["totals"]["by_split"]["blind"]["success_rate"], 1.0)
            self.assertEqual(report["totals"]["by_split"]["heldout"]["success_rate"], 0.0)
            failed = next(item for item in report["tasks"] if item["id"] == "heldout-fail")
            self.assertFalse(failed["success"])
            self.assertEqual(failed["failed_commands"], 1)
            self.assertTrue(out.is_file())
            written = json.loads(out.read_text(encoding="utf-8"))
            self.assertEqual(written["manifest_digest"], report["manifest_digest"])
            self.assertTrue((bundle / "report.json").is_file())
            self.assertTrue((bundle / "manifest.json").is_file())
            self.assertTrue((bundle / "policy.json").is_file())
            self.assertTrue((bundle / "REPRODUCE.md").is_file())
            checksums = json.loads((bundle / "checksums.json").read_text(encoding="utf-8"))
            self.assertIn("report.json", checksums)
            self.assertTrue(checksums["report.json"].startswith("sha256:"))

    def test_change_id_requires_checked_openspec_tasks(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            base = Path(directory)
            project = base / "project"
            project.mkdir()
            change = project / "openspec" / "changes" / "add-x"
            change.mkdir(parents=True)
            (change / "tasks.md").write_text("- [ ] 1.1 do it\n", encoding="utf-8")
            manifest_text = (
                "name: change-eval\n"
                "version: 1\n"
                "baseline: HEAD\n"
                f"project: {project.as_posix()}\n"
                "tasks:\n"
                "  - id: change-task\n"
                "    split: blind\n"
                "    change_id: add-x\n"
                f"    acceptance:\n"
                f"      - [{sys.executable!r}, -c, 'print(1)']\n"
            )
            manifest = _write_manifest(base / "eval.yaml", manifest_text)
            report = evaluation.run_evaluation(project, manifest)["report"]
            task = report["tasks"][0]
            self.assertFalse(task["success"])
            self.assertFalse(task["change_ok"])
            (change / "tasks.md").write_text("- [x] 1.1 do it\n", encoding="utf-8")
            report = evaluation.run_evaluation(project, manifest)["report"]
            self.assertTrue(report["tasks"][0]["success"])
            self.assertTrue(report["tasks"][0]["change_ok"])

    def test_invalid_manifest_raises(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            path = Path(directory) / "eval.yaml"
            path.write_text("name: x\ntasks: []\n", encoding="utf-8")
            with self.assertRaises(evaluation.EvaluationError):
                evaluation.load_manifest(path)


if __name__ == "__main__":
    unittest.main()
