"""Tests for the single-framework QML gate scanner (S1.5)."""

from __future__ import annotations

import contextlib
import io
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from hek_desktop.tools import qml_gate_checks  # noqa: E402


class QmlGateChecksTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.root = Path(self._tmp.name)

    def _write(self, rel: str, content: str) -> Path:
        path = self.root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
        return path

    def test_current_package_has_zero_violations(self) -> None:
        violations = qml_gate_checks.scan(SRC / "hek_desktop")
        self.assertEqual([v.format() for v in violations], [])

    def test_detects_negative_examples(self) -> None:
        self._write(
            "qml/Hek/Controls/m3/Ok.qml",
            "import QtQuick\nimport QtQuick.Controls.Material\n"
            "Rectangle { color: '#112233'; Material.elevation: 1 }\n",
        )
        self._write(
            "qml/pages/Bad.qml",
            'import QtQuick\nimport QtQuick.Controls.Material\n'
            'Rectangle {\n  color: "#ff0000"\n  text: "Hardcoded"\n}\n',
        )
        self._write(
            "qml/Hek/Theme/Theme.qml",
            'import QtQuick\nQtObject {\n  property string ok: Tr.t("some.key")\n'
            '  property string empty: ""\n}\n',
        )
        self._write(
            "qml_bridge/bad.py",
            "from PySide6.QtWidgets import QWidget\n",
        )
        self._write(
            "qml_preview.py",
            "import PySide6.QtWidgets\n",
        )
        self._write("app.py", "from PySide6.QtWidgets import QApplication\n")

        violations = qml_gate_checks.scan(self.root)
        by_rule: dict[str, list[qml_gate_checks.Violation]] = {}
        for violation in violations:
            by_rule.setdefault(violation.rule, []).append(violation)

        self.assertEqual(
            {v.path for v in by_rule.get("forbidden-qt-widgets", [])},
            {"qml_bridge/bad.py", "qml_preview.py"},
        )
        self.assertEqual(
            {v.path for v in by_rule.get("material-import-boundary", [])},
            {"qml/pages/Bad.qml"},
        )
        color_violations = by_rule.get("qml-hardcoded-color", [])
        self.assertEqual(len(color_violations), 1)
        self.assertEqual(color_violations[0].path, "qml/pages/Bad.qml")
        self.assertEqual(color_violations[0].line, 4)
        text_violations = by_rule.get("qml-hardcoded-text", [])
        self.assertEqual(len(text_violations), 1)
        self.assertEqual(text_violations[0].path, "qml/pages/Bad.qml")
        self.assertEqual(text_violations[0].line, 5)
        self.assertTrue(color_violations[0].format().startswith("qml/pages/Bad.qml:4:"))

    def test_allows_bindings_empty_strings_and_m3_material(self) -> None:
        self._write(
            "qml/Hek/Controls/m3/Button.qml",
            "import QtQuick.Controls.Material\nItem { color: '#ffffff' }\n",
        )
        self._write(
            "qml/pages/Good.qml",
            'import QtQuick\nItem {\n  property string label: Tr.t("k")\n'
            '  property string empty: ""\n  property var dyn: someValue\n'
            '  property string color: Theme.color("primary")\n}\n',
        )
        self.assertEqual(qml_gate_checks.scan(self.root), [])

    def test_cli_exit_codes(self) -> None:
        clean = self.root / "clean"
        clean.mkdir()
        (clean / "ok.py").write_text("x = 1\n", encoding="utf-8")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(qml_gate_checks.main([str(clean)]), 0)

        bad = self.root / "bad"
        (bad / "qml_bridge").mkdir(parents=True)
        (bad / "qml_bridge" / "bad.py").write_text(
            "from PySide6.QtWidgets import QWidget\n", encoding="utf-8"
        )
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = qml_gate_checks.main([str(bad)])
        self.assertEqual(rc, 1)
        self.assertIn("qml_bridge/bad.py:1: forbidden-qt-widgets", out.getvalue())
        self.assertIn("violation", err.getvalue())


if __name__ == "__main__":
    unittest.main()
