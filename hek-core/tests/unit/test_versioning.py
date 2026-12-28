from __future__ import annotations

import importlib.util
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
    def test_core_and_desktop_versions_are_consistent_within_each_package(self) -> None:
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

        core_versions = {
            "__version__": __version__,
            "KIT_VERSION": KIT_VERSION,
            "core.pyproject": find(r'^version = "([^"]+)"', core_py),
        }
        desktop_versions = {
            "desktop.__version__": find(r'^__version__ = "([^"]+)"', desktop_init),
            "desktop.pyproject": find(r'^version = "([^"]+)"', desktop_py),
        }
        self.assertEqual(len(set(core_versions.values())), 1, core_versions)
        self.assertEqual(len(set(desktop_versions.values())), 1, desktop_versions)
        self.assertRegex(KIT_VERSION, r"^2\.0\.\d+$")
        self.assertRegex(desktop_versions["desktop.__version__"], r"^2\.0\.\d+$")
        self.assertIn(f'KIT_VERSION = "{KIT_VERSION}"', core_init)

        floor = find(r'"hek-core>=([^"]+)"', desktop_py)
        self.assertRegex(floor, r"^2\.0\.\d+$")

        def key(value: str) -> tuple[int, ...]:
            return tuple(int(part) for part in value.split("."))

        # Desktop may lag behind Core; it must never require a future Core version.
        self.assertLessEqual(key(floor), key(__version__))

    def test_bundled_core_snapshot_matches_current_core_version(self) -> None:
        from hek_core import KIT_VERSION
        from hek_core.engine.version_snapshot import (
            build_snapshot,
            load_snapshot,
            verify_snapshot_digest,
        )

        snapshot = build_snapshot()
        bundled = load_snapshot(KIT_VERSION)
        self.assertIsNotNone(bundled)
        assert bundled is not None
        self.assertTrue(verify_snapshot_digest(bundled))
        self.assertEqual(bundled["core_version"], KIT_VERSION)
        self.assertEqual(bundled["kit_version"], KIT_VERSION)
        self.assertEqual(bundled["snapshot_digest"], snapshot["snapshot_digest"])
        self.assertIn(".hek/kit/core/README.md", bundled["kit_files"])
        self.assertIn("schemas/plan.v1.json", bundled["contracts"])


class BumpVersionScriptTests(unittest.TestCase):
    def _run_main(self, module, args: list[str]) -> int:
        import contextlib
        import io

        with contextlib.redirect_stdout(io.StringIO()):
            return module.main(args)

    def _load_script(self, root: Path):
        script = Path(__file__).resolve().parents[3] / "scripts" / "bump_version.py"
        spec = importlib.util.spec_from_file_location("hek_bump_version_test", script)
        self.assertIsNotNone(spec and spec.loader)
        module = importlib.util.module_from_spec(spec)
        assert spec.loader is not None
        spec.loader.exec_module(module)

        core_init = root / "hek-core/src/hek_core/__init__.py"
        desktop_init = root / "hek-desktop/src/hek_desktop/__init__.py"
        core_py = root / "hek-core/pyproject.toml"
        desktop_py = root / "hek-desktop/pyproject.toml"
        for path in (core_init, desktop_init):
            path.parent.mkdir(parents=True, exist_ok=True)
        core_init.write_text(
            '__version__ = "2.0.7"\nAPI_SCHEMA_VERSION = 1\nKIT_VERSION = "2.0.7"\n',
            encoding="utf-8",
        )
        desktop_init.write_text('__version__ = "2.0.12"\n', encoding="utf-8")
        core_py.write_text('[project]\nname = "hek-core"\nversion = "2.0.7"\n', encoding="utf-8")
        desktop_py.write_text(
            '[project]\nname = "hek-desktop"\nversion = "2.0.12"\n'
            'dependencies = ["hek-core>=2.0.7"]\n',
            encoding="utf-8",
        )
        module.ROOT = root
        module.CORE_INIT = core_init
        module.DESKTOP_INIT = desktop_init
        module.CORE_PYPROJECT = core_py
        module.DESKTOP_PYPROJECT = desktop_py
        return module

    def test_desktop_bump_leaves_core_version_untouched(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            module = self._load_script(Path(directory))
            self.assertEqual(self._run_main(module, ["--desktop"]), 0)
            versions = module.current_versions()
            self.assertEqual(versions["core.__version__"], "2.0.7")
            self.assertEqual(versions["KIT_VERSION"], "2.0.7")
            self.assertEqual(versions["core.pyproject"], "2.0.7")
            self.assertEqual(versions["desktop.__version__"], "2.0.13")
            self.assertEqual(versions["desktop.pyproject"], "2.0.13")
            self.assertEqual(versions["desktop.hek-core"], "2.0.7")

    def test_core_bump_updates_dependency_floor_but_not_desktop_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            module = self._load_script(Path(directory))
            self.assertEqual(self._run_main(module, ["--core"]), 0)
            versions = module.current_versions()
            self.assertEqual(versions["core.__version__"], "2.0.8")
            self.assertEqual(versions["KIT_VERSION"], "2.0.8")
            self.assertEqual(versions["core.pyproject"], "2.0.8")
            self.assertEqual(versions["desktop.__version__"], "2.0.12")
            self.assertEqual(versions["desktop.pyproject"], "2.0.12")
            self.assertEqual(versions["desktop.hek-core"], "2.0.8")

    def test_all_bump_advances_each_package_from_its_own_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            module = self._load_script(Path(directory))
            self.assertEqual(self._run_main(module, ["--all"]), 0)
            versions = module.current_versions()
            self.assertEqual(versions["core.__version__"], "2.0.8")
            self.assertEqual(versions["desktop.__version__"], "2.0.13")
            self.assertEqual(versions["desktop.hek-core"], "2.0.8")

    def test_show_is_consistent_when_core_and_desktop_differ(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            module = self._load_script(Path(directory))
            versions, consistent, problems = module.consistency_report()
            self.assertTrue(consistent, problems)
            self.assertNotEqual(versions["core.__version__"], versions["desktop.__version__"])


if __name__ == "__main__":
    unittest.main()
