#!/usr/bin/env python3
"""Bump and synchronize the HEK v2 patch version (2.0.X).

Usage:
  python scripts/bump_version.py          # bump 2.0.X -> 2.0.(X+1) and sync all locations
  python scripts/bump_version.py --show   # print current versions/consistency
  python scripts/bump_version.py --set 2.0.5
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CORE_INIT = ROOT / "hek-core" / "src" / "hek_core" / "__init__.py"
DESKTOP_INIT = ROOT / "hek-desktop" / "src" / "hek_desktop" / "__init__.py"
CORE_PYPROJECT = ROOT / "hek-core" / "pyproject.toml"
DESKTOP_PYPROJECT = ROOT / "hek-desktop" / "pyproject.toml"
SEMVER_RE = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _write_text(path: Path, text: str) -> None:
    path.write_text(text, encoding="utf-8")


def _extract(pattern: str, text: str, label: str) -> str:
    match = re.search(pattern, text, re.MULTILINE)
    if not match:
        raise SystemExit(f"cannot find version in {label}")
    return match.group(1)


def current_versions() -> dict[str, str]:
    core_init = _read_text(CORE_INIT)
    desktop_init = _read_text(DESKTOP_INIT)
    core_py = _read_text(CORE_PYPROJECT)
    desktop_py = _read_text(DESKTOP_PYPROJECT)
    return {
        "core.__version__": _extract(r'^__version__ = "([^"]+)"', core_init, "core __init__"),
        "KIT_VERSION": _extract(r'^KIT_VERSION = "([^"]+)"', core_init, "core __init__"),
        "desktop.__version__": _extract(r'^__version__ = "([^"]+)"', desktop_init, "desktop __init__"),
        "core.pyproject": _extract(r'^version = "([^"]+)"', core_py, "core pyproject"),
        "desktop.pyproject": _extract(r'^version = "([^"]+)"', desktop_py, "desktop pyproject"),
        "desktop.hek-core": _extract(r'"hek-core>=([^"]+)"', desktop_py, "desktop pyproject"),
    }


def next_patch(version: str) -> str:
    match = SEMVER_RE.match(version)
    if not match:
        raise SystemExit(f"invalid semantic version: {version}")
    major, minor, patch = (int(part) for part in match.groups())
    if major != 2 or minor != 0:
        raise SystemExit(f"expected a 2.0.X version, got {version}")
    return f"{major}.{minor}.{patch + 1}"


def apply_version(version: str) -> None:
    if not SEMVER_RE.match(version) or not version.startswith("2.0."):
        raise SystemExit(f"version must match 2.0.X: {version}")

    core_init = _read_text(CORE_INIT)
    core_init = re.sub(r'^__version__ = "[^"]+"', f'__version__ = "{version}"', core_init, flags=re.MULTILINE)
    core_init = re.sub(r'^KIT_VERSION = "[^"]+"', f'KIT_VERSION = "{version}"', core_init, flags=re.MULTILINE)
    _write_text(CORE_INIT, core_init)

    desktop_init = _read_text(DESKTOP_INIT)
    desktop_init = re.sub(r'^__version__ = "[^"]+"', f'__version__ = "{version}"', desktop_init, flags=re.MULTILINE)
    _write_text(DESKTOP_INIT, desktop_init)

    core_py = _read_text(CORE_PYPROJECT)
    core_py = re.sub(r'^version = "[^"]+"', f'version = "{version}"', core_py, count=1, flags=re.MULTILINE)
    _write_text(CORE_PYPROJECT, core_py)

    desktop_py = _read_text(DESKTOP_PYPROJECT)
    desktop_py = re.sub(r'^version = "[^"]+"', f'version = "{version}"', desktop_py, count=1, flags=re.MULTILINE)
    desktop_py = re.sub(r'"hek-core>=[^"]+"', f'"hek-core>={version}"', desktop_py, count=1)
    _write_text(DESKTOP_PYPROJECT, desktop_py)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bump and synchronize the HEK v2 version (2.0.X)")
    parser.add_argument("--show", action="store_true", help="show current versions")
    parser.add_argument("--set", dest="explicit", default=None, help="set an explicit 2.0.X version")
    args = parser.parse_args(argv)

    versions = current_versions()
    if args.show:
        for key, value in versions.items():
            print(f"{key}: {value}")
        consistent = len(set(versions.values())) == 1
        print("consistent:", consistent)
        return 0 if consistent else 1

    if args.explicit:
        target = args.explicit
    else:
        target = next_patch(versions["KIT_VERSION"])
    apply_version(target)
    print(f"version: {versions['KIT_VERSION']} -> {target}")
    print("updated:", ", ".join(str(p.relative_to(ROOT)) for p in (CORE_INIT, DESKTOP_INIT, CORE_PYPROJECT, DESKTOP_PYPROJECT)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
