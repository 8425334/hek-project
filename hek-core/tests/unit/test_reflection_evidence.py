from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from tests.support import isolated_env

from hek_core.engine.workflow.reflection import (
    reflection_digest,
    reflection_path,
    validate_reflection,
)


def _write_reflection(root: Path, evidence: list[dict] | None) -> Path:
    change = root / "openspec" / "changes" / "c1"
    change.mkdir(parents=True, exist_ok=True)
    (change / "proposal.md").write_text("# c1\n", encoding="utf-8")
    (change / "design.md").write_text("# design\n", encoding="utf-8")
    finding: dict = {
        "id": "F1",
        "category": "risk",
        "summary": "risk reviewed",
        "disposition": "resolved",
        "note": "fixed in code",
    }
    if evidence is not None:
        finding["evidence"] = evidence
    payload = {
        "schema_version": 1,
        "kind": "reflection",
        "stage": "design",
        "change_id": "c1",
        "summary": "design summary",
        "findings": [finding],
        "acceptance_mapping": [{"criterion": "works", "verification": "tests"}],
        "reviewed_digest": reflection_digest(root, "c1", "design"),
    }
    path = reflection_path(root, "c1", "design")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


class ReflectionEvidenceTests(unittest.TestCase):
    def test_valid_evidence_passes_and_bad_evidence_blocks(self) -> None:
        with tempfile.TemporaryDirectory() as directory, isolated_env():
            root = Path(directory) / "project"
            source = root / "src" / "app.py"
            source.parent.mkdir(parents=True)
            source.write_text("line one\nline two\nline three\n", encoding="utf-8")
            _write_reflection(root, [{"path": "src/app.py", "line": 2, "excerpt": "line two"}])
            outcome = validate_reflection(root, "c1", "design")
            self.assertEqual(outcome["status"], "ok", outcome)

            _write_reflection(root, [{"path": "src/missing.py"}])
            missing = validate_reflection(root, "c1", "design")
            self.assertEqual(missing["status"], "invalid")
            self.assertIn("reflection.evidence-missing", [d["code"] for d in missing["diagnostics"]])

            _write_reflection(root, [{"path": "src/app.py", "line": 99}])
            out_of_range = validate_reflection(root, "c1", "design")
            self.assertEqual(out_of_range["status"], "invalid")
            self.assertIn("reflection.evidence-invalid", [d["code"] for d in out_of_range["diagnostics"]])

            _write_reflection(root, [{"path": "src/app.py", "excerpt": "not present"}])
            excerpt = validate_reflection(root, "c1", "design")
            self.assertEqual(excerpt["status"], "invalid")

            _write_reflection(root, [{"path": "../escape.py"}])
            escape = validate_reflection(root, "c1", "design")
            self.assertEqual(escape["status"], "invalid")

            _write_reflection(root, None)
            legacy = validate_reflection(root, "c1", "design")
            self.assertEqual(legacy["status"], "ok", legacy)


if __name__ == "__main__":
    unittest.main()
