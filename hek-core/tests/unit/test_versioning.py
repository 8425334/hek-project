from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from hek_core.kernel.versioning import (
    classify_versions,
    compare_versions,
    parse_version,
    source_fingerprint,
)


class VersioningTests(unittest.TestCase):
    def test_parse_and_compare_semver(self) -> None:
        self.assertEqual(compare_versions(parse_version("1.2.3"), parse_version("1.2.3")), 0)
        self.assertEqual(compare_versions(parse_version("1.2.3"), parse_version("1.2.4")), -1)
        self.assertEqual(compare_versions(parse_version("1.10.0"), parse_version("1.9.9")), 1)
        self.assertEqual(compare_versions(parse_version("2.0.0-alpha"), parse_version("2.0.0")), -1)
        with self.assertRaises(ValueError):
            parse_version("not-a-version")

    def test_classify_versions(self) -> None:
        self.assertEqual(classify_versions(None, "1.0.0"), "fresh")
        self.assertEqual(classify_versions("0.9.0", "1.0.0"), "upgrade")
        self.assertEqual(classify_versions("1.0.0", "1.0.0"), "same")
        self.assertEqual(classify_versions("1.1.0", "1.0.0"), "downgrade")
        self.assertEqual(classify_versions("bad", "1.0.0"), "invalid")
        self.assertEqual(classify_versions("1.0.0", None), "unknown-target")

    def test_source_fingerprint_tracks_content(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "VERSION").write_text("1.0.0\n", encoding="utf-8")
            (root / "core").mkdir()
            (root / "core" / "doc.md").write_text("one\n", encoding="utf-8")
            first = source_fingerprint(root)
            (root / "core" / "doc.md").write_text("two\n", encoding="utf-8")
            second = source_fingerprint(root)
            self.assertNotEqual(first, second)


class ReleaseVersionTests(unittest.TestCase):
    def test_release_version_is_2_0_x_and_consistent_everywhere(self) -> None:
        import re

        from hek_core import KIT_VERSION, __version__

        root = Path(__file__).resolve().parents[3]
        core_init = (root / "hek-core/src/hek_core/__init__.py").read_text(encoding="utf-8")
        desktop_init = (root / "hek-desktop/src/hek_desktop/__init__.py").read_text(encoding="utf-8")
        core_py = (root / "hek-core/pyproject.toml").read_text(encoding="utf-8")
        desktop_py = (root / "hek-desktop/pyproject.toml").read_text(encoding="utf-8")

        def find(pattern: str, text: str) -> str:
            match = re.search(pattern, text, re.MULTILINE)
            self.assertIsNotNone(match, pattern)
            return match.group(1)

        versions = {
            "__version__": __version__,
            "KIT_VERSION": KIT_VERSION,
            "desktop.__version__": find(r'^__version__ = "([^"]+)"', desktop_init),
            "core.pyproject": find(r'^version = "([^"]+)"', core_py),
            "desktop.pyproject": find(r'^version = "([^"]+)"', desktop_py),
            "desktop.hek-core": find(r'"hek-core>=([^"]+)"', desktop_py),
        }
        self.assertEqual(len(set(versions.values())), 1, versions)
        self.assertRegex(KIT_VERSION, r"^2\.0\.\d+$")
        self.assertIn(f'KIT_VERSION = "{KIT_VERSION}"', core_init)


if __name__ == "__main__":
    unittest.main()
