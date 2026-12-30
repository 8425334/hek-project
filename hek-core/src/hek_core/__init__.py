"""HEK v2 Core.

Project: HEK v2
Package: HEK Core
CLI command: hek (Python Core CLI, non-initialization commands only)
"""

from __future__ import annotations

__version__ = "2.0.118"
API_SCHEMA_VERSION = 1
KIT_VERSION = "2.0.118"


def project_root() -> "object":
    """Return the repository root for the development checkout."""
    from pathlib import Path

    return Path(__file__).resolve().parents[2]
