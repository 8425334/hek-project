#!/usr/bin/env python3
"""Bump HEK v2 versions independently for Core and Desktop (2.0.X).

Usage:
  python scripts/bump_version.py --core            # bump core patch only
  python scripts/bump_version.py --desktop         # bump desktop patch only
  python scripts/bump_version.py --all             # bump each package's own patch
  python scripts/bump_version.py --show            # print current versions/consistency
  python scripts/bump_version.py --set-core 2.0.5  # set an explicit core version
  python scripts/bump_version.py --set-desktop 2.0.7

Core version locations (kept synchronized):
  hek-core/src/hek_core/__init__.py (__version__, KIT_VERSION)
  hek-core/pyproject.toml (version)
  hek-desktop/pyproject.toml (hek-core>= floor)

Desktop version locations (kept synchronized):
  hek-desktop/src/hek_desktop/__init__.py (__version__)
  hek-desktop/pyproject.toml (version)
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


def _semver_tuple(version: str) -> tuple[int, int, int] | None:
    match = SEMVER_RE.match(version)
    if not match:
        return None
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def current_versions() -> dict[str, str]:
    core_init = _read_text(CORE_INIT)
    desktop_init = _read_text(DESKTOP_INIT)
    core_py = _read_text(CORE_PYPROJECT)
    desktop_py = _read_text(DESKTOP_PYPROJECT)
    return {
        "core.__version__": _extract(r'^__version__ = "([^"]+)"', core_init, "core __init__"),
        "KIT_VERSION": _extract(r'^KIT_VERSION = "([^"]+)"', core_init, "core __init__"),
        "core.pyproject": _extract(r'^version = "([^"]+)"', core_py, "core pyproject"),
        "desktop.__version__": _extract(r'^__version__ = "([^"]+)"', desktop_init, "desktop __init__"),
        "desktop.pyproject": _extract(r'^version = "([^"]+)"', desktop_py, "desktop pyproject"),
        "desktop.hek-core": _extract(r'"hek-core>=([^"]+)"', desktop_py, "desktop pyproject"),
    }


def consistency_report() -> tuple[dict[str, str], bool, list[str]]:
    versions = current_versions()
    problems: list[str] = []
    core_versions = {
        versions["core.__version__"],
        versions["KIT_VERSION"],
        versions["core.pyproject"],
    }
    desktop_versions = {
        versions["desktop.__version__"],
        versions["desktop.pyproject"],
    }
    if len(core_versions) != 1:
        problems.append("core version locations disagree")
    if len(desktop_versions) != 1:
        problems.append("desktop version locations disagree")
    for key in (
        "core.__version__",
        "KIT_VERSION",
        "core.pyproject",
        "desktop.__version__",
        "desktop.pyproject",
        "desktop.hek-core",
    ):
        value = versions[key]
        if not value.startswith("2.0.") or _semver_tuple(value) is None:
            problems.append(f"{key} must match 2.0.X: {value}")
    core_key = _semver_tuple(versions["core.__version__"])
    floor_key = _semver_tuple(versions["desktop.hek-core"])
    if core_key is not None and floor_key is not None and floor_key > core_key:
        problems.append(
            "desktop requires hek-core>=%s but repo core is %s"
            % (versions["desktop.hek-core"], versions["core.__version__"])
        )
    return versions, not problems, problems


def next_patch(version: str) -> str:
    match = SEMVER_RE.match(version)
    if not match:
        raise SystemExit(f"invalid semantic version: {version}")
    major, minor, patch = (int(part) for part in match.groups())
    if major != 2 or minor != 0:
        raise SystemExit(f"expected a 2.0.X version, got {version}")
    return f"{major}.{minor}.{patch + 1}"


def _validate_target(version: str) -> None:
    if not SEMVER_RE.match(version) or not version.startswith("2.0."):
        raise SystemExit(f"version must match 2.0.X: {version}")


def write_core_snapshot(version: str) -> Path | None:
    """Write the bundled Core version snapshot for ``version`` when assets exist."""
    core_root = CORE_INIT.parents[2]
    assets_dir = core_root / "assets"
    snapshot_module = CORE_INIT.parent / "engine" / "version_snapshot.py"
    if not assets_dir.is_dir() or not snapshot_module.is_file():
        return None
    src_dir = str(CORE_INIT.parents[1])
    if src_dir not in sys.path:
        sys.path.insert(0, src_dir)
    from hek_core.engine.version_snapshot import snapshot_json, build_snapshot  # noqa: PLC0415

    snapshot = build_snapshot(version)
    directory = CORE_INIT.parent / "version_snapshots"
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / f"{version}.json"
    path.write_text(snapshot_json(snapshot), encoding="utf-8")
    return path


def apply_core_version(version: str) -> Path | None:
    """Update Core's own version and Desktop's minimum compatible Core floor."""
    _validate_target(version)

    core_init = _read_text(CORE_INIT)
    core_init = re.sub(r'^__version__ = "[^"]+"', f'__version__ = "{version}"', core_init, flags=re.MULTILINE)
    core_init = re.sub(r'^KIT_VERSION = "[^"]+"', f'KIT_VERSION = "{version}"', core_init, flags=re.MULTILINE)
    _write_text(CORE_INIT, core_init)

    core_py = _read_text(CORE_PYPROJECT)
    core_py = re.sub(r'^version = "[^"]+"', f'version = "{version}"', core_py, count=1, flags=re.MULTILINE)
    _write_text(CORE_PYPROJECT, core_py)

    desktop_py = _read_text(DESKTOP_PYPROJECT)
    desktop_py = re.sub(r'"hek-core>=[^"]+"', f'"hek-core>={version}"', desktop_py, count=1)
    _write_text(DESKTOP_PYPROJECT, desktop_py)
    return write_core_snapshot(version)


def apply_desktop_version(version: str) -> None:
    """Update only Desktop's own version; Core and its dependency floor stay untouched."""
    _validate_target(version)

    desktop_init = _read_text(DESKTOP_INIT)
    desktop_init = re.sub(r'^__version__ = "[^"]+"', f'__version__ = "{version}"', desktop_init, flags=re.MULTILINE)
    _write_text(DESKTOP_INIT, desktop_init)

    desktop_py = _read_text(DESKTOP_PYPROJECT)
    desktop_py = re.sub(r'^version = "[^"]+"', f'version = "{version}"', desktop_py, count=1, flags=re.MULTILINE)
    _write_text(DESKTOP_PYPROJECT, desktop_py)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Bump HEK v2 Core/Desktop versions independently (2.0.X)")
    parser.add_argument("--core", action="store_true", help="bump hek-core patch version only")
    parser.add_argument("--desktop", action="store_true", help="bump hek-desktop patch version only")
    parser.add_argument("--all", action="store_true", help="bump both packages' own patch versions")
    parser.add_argument("--show", action="store_true", help="show current versions and consistency")
    parser.add_argument("--set-core", dest="set_core", default=None, help="set an explicit 2.0.X core version")
    parser.add_argument(
        "--set-desktop", dest="set_desktop", default=None, help="set an explicit 2.0.X desktop version"
    )
    parser.add_argument(
        "--set",
        dest="legacy_set",
        default=None,
        help="set an explicit 2.0.X version for both packages",
    )
    args = parser.parse_args(argv)

    versions, consistent, problems = consistency_report()
    if args.show:
        for key, value in versions.items():
            print(f"{key}: {value}")
        print("consistent:", consistent)
        for problem in problems:
            print("problem:", problem)
        return 0 if consistent else 1

    if args.legacy_set and (args.set_core is not None or args.set_desktop is not None):
        parser.error("--set cannot be combined with --set-core/--set-desktop")
    if args.legacy_set and (args.core or args.desktop or args.all):
        parser.error("--set sets both packages; do not combine it with --core/--desktop/--all")

    bump_core = args.core or args.set_core is not None
    bump_desktop = args.desktop or args.set_desktop is not None
    if args.all:
        bump_core = bump_desktop = True
    if args.legacy_set is not None:
        bump_core = bump_desktop = True
    if not bump_core and not bump_desktop:
        parser.error("specify --core, --desktop, or --all (or --set-core/--set-desktop)")

    snapshot_path: Path | None = None
    if bump_core:
        target_core = args.set_core or args.legacy_set or next_patch(versions["core.__version__"])
        snapshot_path = apply_core_version(target_core)
        print(f"core: {versions['core.__version__']} -> {target_core}")
    else:
        print(f"core: {versions['core.__version__']} (unchanged)")

    if bump_desktop:
        target_desktop = args.set_desktop or args.legacy_set or next_patch(versions["desktop.__version__"])
        apply_desktop_version(target_desktop)
        print(f"desktop: {versions['desktop.__version__']} -> {target_desktop}")
    else:
        print(f"desktop: {versions['desktop.__version__']} (unchanged)")

    updated: list[Path] = []
    if bump_core:
        updated.extend([CORE_INIT, CORE_PYPROJECT, DESKTOP_PYPROJECT])
        if snapshot_path is not None:
            updated.append(snapshot_path)
    if bump_desktop:
        updated.extend([DESKTOP_INIT, DESKTOP_PYPROJECT])
    print("updated:", ", ".join(str(path.relative_to(ROOT)) for path in dict.fromkeys(updated)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
