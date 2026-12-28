"""Environment and asset path resolution for the core package."""

from __future__ import annotations

import os
from pathlib import Path


def assets_root() -> Path:
    """Return the asset root.

    Resolution order:
    1. ``HEK_ASSETS_ROOT`` override;
    2. package-local ``hek_core/assets`` (wheel / PyInstaller single-file installs);
    3. source checkout ``hek-core/assets`` (editable/dev installs).
    """
    override = os.environ.get("HEK_ASSETS_ROOT")
    if override:
        return Path(override).expanduser().resolve()
    packaged = Path(__file__).resolve().parent / "assets"
    if packaged.is_dir():
        return packaged
    source = Path(__file__).resolve().parents[2] / "assets"
    if source.is_dir():
        return source
    return packaged


def package_root() -> Path:
    return Path(__file__).resolve().parent


def schema_dir() -> Path:
    return package_root() / "contracts" / "schemas"


def global_dir() -> Path:
    """Return the HEK global data directory (default ``~/.hek-desktop``).

    Can be overridden with HEK_GLOBAL_DIR (used by tests and portable
    installations).
    """
    override = os.environ.get("HEK_GLOBAL_DIR")
    if override:
        return Path(override).expanduser().resolve()
    return Path.home() / ".hek-desktop"
