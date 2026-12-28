from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from hek_core.kernel.paths import PathSafetyError, ensure_safe_target, ensure_within, normalize_posix, resolve_input_path


class PathTests(unittest.TestCase):
    def test_normalize_posix_rejects_escapes(self) -> None:
        self.assertEqual(normalize_posix("a\\b/./c"), "a/b/c")
        for bad in ("../x", "/abs", "C:/x", ""):
            with self.assertRaises(PathSafetyError):
                normalize_posix(bad)

    def test_ensure_within_and_safe_target(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            child = root / "a" / "b.txt"
            self.assertEqual(ensure_within(root, child), child.resolve() if child.exists() else Path(os.path.abspath(child)))
            with self.assertRaises(PathSafetyError):
                ensure_within(root, root.parent / "outside.txt")
            ensure_safe_target(root, child)

    def test_symlink_in_target_path_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            outside = root.parent / f"{root.name}-outside"
            outside.mkdir(exist_ok=True)
            try:
                link = root / "link"
                try:
                    os.symlink(outside, link, target_is_directory=True)
                except (OSError, NotImplementedError):
                    self.skipTest("symlink creation is not permitted on this platform")
                with self.assertRaises(PathSafetyError):
                    ensure_safe_target(root, link / "file.txt")
            finally:
                for child in outside.iterdir():
                    child.unlink()
                outside.rmdir()

    def test_resolve_input_path_contained(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / "x.txt"
            target.write_text("x", encoding="utf-8")
            self.assertEqual(resolve_input_path(root, "x.txt"), target.resolve())
            with self.assertRaises(PathSafetyError):
                resolve_input_path(root, "../x.txt")


if __name__ == "__main__":
    unittest.main()
