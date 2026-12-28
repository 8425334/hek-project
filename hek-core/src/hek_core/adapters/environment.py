"""Environment probing shared by CLI, API and Desktop."""

from __future__ import annotations

import os
import platform
import sys
from pathlib import Path
from typing import Any

from .. import API_SCHEMA_VERSION, KIT_VERSION, __version__
from ..config import assets_root
from ..kernel.process import which, tool_version
from .openspec import OpenSpecAdapter


def python_info() -> dict[str, Any]:
    return {
        "executable": sys.executable,
        "version": platform.python_version(),
        "ok": sys.version_info >= (3, 11),
    }


def git_info() -> dict[str, Any]:
    path = which("git")
    return {"path": path, "ok": path is not None}


def capabilities() -> dict[str, Any]:
    return {
        "workspace_mcp": False,
        "gui_initialization_only": True,
        "python_cli": True,
        "jsonrpc_stdio": True,
        "api_schema_version": API_SCHEMA_VERSION,
        "extensions": {
            "mcp": {
                "enabled": True,
                "reserved": False,
                "transport": "stdio",
                "command": "hek mcp",
                "protocol_versions": [
                    "2025-06-18",
                    "2025-03-26",
                    "2024-11-05",
                ],
            },
            "realtime_query": {"enabled": True, "transport": "jsonrpc-notifications"},
        },
    }


def handshake_data() -> dict[str, Any]:
    return {
        "app_name": "HEK Desktop",
        "app_version": __version__,
        "core_version": __version__,
        "kit_version": KIT_VERSION,
        "api_schema_version": API_SCHEMA_VERSION,
        "platform": platform.system(),
        "assets_root": str(assets_root()),
        "capabilities": capabilities(),
        "extensions": {},
    }


def hek_cli_info() -> dict[str, Any]:
    """Report which ``hek`` executable PATH resolves to and detect v1 shadowing.

    Legacy HEK 1.0.0 is a Node CLI that reports conflicts against HEK v2 project
    facts. Agents must be able to detect it quickly instead of trusting the
    first ``hek`` on PATH.
    """
    path = which("hek")
    version = tool_version("hek", ("--version",)) if path else None
    exe_dir = Path(sys.executable).resolve().parent
    script_dirs = (exe_dir, exe_dir / "Scripts", exe_dir / "bin")
    names = ("hek.exe", "hek") if os.name == "nt" else ("hek",)
    candidates = [directory / name for directory in script_dirs for name in names]
    v2_path = next((str(candidate) for candidate in candidates if candidate.is_file()), None)
    legacy_shadow = False
    if version:
        try:
            legacy_shadow = int(version.split(".")[0]) < 2
        except ValueError:
            legacy_shadow = False
    return {
        "path": path,
        "version": version,
        "v2_path": v2_path,
        "legacy_shadow": legacy_shadow,
    }


def probe_environment(adapter: OpenSpecAdapter | None = None) -> dict[str, Any]:
    openspec = adapter or OpenSpecAdapter()
    return {
        "python": python_info(),
        "git": git_info(),
        "node": openspec.probe_node().to_dict(),
        "openspec": openspec.probe_openspec().to_dict(),
        "hek": hek_cli_info(),
        "core": {
            "version": __version__,
            "kit_version": KIT_VERSION,
            "api_schema_version": API_SCHEMA_VERSION,
            "assets_root": str(assets_root()),
            "assets_present": Path(assets_root()).is_dir(),
        },
    }
