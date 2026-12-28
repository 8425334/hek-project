"""Best-effort detection of local tool versions (Python, Node, OpenSpec, agents).

All probes are read-only and bounded by a short timeout. Missing optional
agents (Codex, Claude Code, ...) are simply omitted from the result.
"""

from __future__ import annotations

import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass

from ..i18n import tr

_VERSION_PATTERN = re.compile(
    r"(?<![0-9A-Za-z])v?(\d+\.\d+(?:\.\d+)?(?:[-+][0-9A-Za-z.-]+)?)"
)
_PROBE_TIMEOUT_SECONDS = 2.0
_INSTALL_TIMEOUT_SECONDS = 300.0
OPENSPEC_PACKAGE = "@fission-ai/openspec@1.12.0"

CORE_TOOLS: tuple[tuple[str, str, str], ...] = (
    ("python", "Python", "python"),
    ("node", "Node.js", "node"),
    ("openspec", "OpenSpec", "openspec"),
    ("core", "HEK Core", ""),
)
REQUIRED_RUNTIME_KEYS: tuple[str, ...] = ("python", "node", "openspec", "core")
CORE_VERSION_KEY = "core"

def _optional_agent_tools() -> tuple[tuple[str, str, str], ...]:
    """Derive optional agent probes from the Core managed descriptor registry."""
    try:
        from hek_core.adapters.agents.registry import managed_agents  # type: ignore[import-not-found]

        return tuple(
            (spec.id, spec.label, spec.command or spec.id)
            for spec in managed_agents()
        )
    except Exception:  # noqa: BLE001 - Core descriptors unavailable
        return ()


# (key, display name, executable) — shown only when detected.
OPTIONAL_AGENT_TOOLS: tuple[tuple[str, str, str], ...] = _optional_agent_tools()


@dataclass(frozen=True)
class ToolInfo:
    key: str
    name: str
    version: str | None = None
    path: str | None = None


@dataclass(frozen=True)
class InstallResult:
    ok: bool
    message: str = ""


def parse_version_output(text: str) -> str | None:
    """Extract the first semantic-ish version number from command output."""
    if not text:
        return None
    match = _VERSION_PATTERN.search(text)
    return match.group(1) if match else None


def _argv_for(path: str, *args: str) -> list[str]:
    if os.name == "nt" and path.lower().endswith((".cmd", ".bat")):
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", path, *args]
    return [path, *args]


def _run_version(command: str, path: str) -> str | None:
    args = _argv_for(path, "--version")
    options: dict[str, object] = {}
    if os.name == "nt":
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_PROBE_TIMEOUT_SECONDS,
            check=False,
            **options,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    output = f"{completed.stdout or ''}\n{completed.stderr or ''}"
    return parse_version_output(output)


def _probe_command(command: str) -> tuple[str | None, str | None]:
    try:
        path = shutil.which(command)
    except OSError:
        path = None
    if not path:
        return None, None
    return _run_version(command, path), path


def probe_agents() -> list[ToolInfo]:
    """Return installed optional agent CLIs (Codex, Claude Code, ...)."""
    agents: list[ToolInfo] = []
    for key, name, command in OPTIONAL_AGENT_TOOLS:
        version, path = _probe_command(command)
        if version is not None:
            agents.append(ToolInfo(key, name, version, path))
    return agents


def probe_core_version() -> str | None:
    """Return the bundled HEK Core version."""
    try:
        import hek_core  # type: ignore[import-not-found]

        version = getattr(hek_core, "__version__", None)
        if isinstance(version, str) and version.strip():
            return version.strip()
    except Exception:  # noqa: BLE001 - core may not be importable in some dev setups
        pass
    try:
        from importlib import metadata

        return metadata.version("hek-core")
    except Exception:  # noqa: BLE001 - metadata unavailable
        return None


def probe_tools() -> list[ToolInfo]:
    """Return core tool versions, followed by detected agent CLI versions."""
    tools: list[ToolInfo] = []
    for key, name, command in CORE_TOOLS:
        if key == "python":
            tools.append(ToolInfo(key, name, platform.python_version(), sys.executable))
            continue
        if key == CORE_VERSION_KEY:
            tools.append(ToolInfo(key, name, probe_core_version()))
            continue
        version, path = _probe_command(command)
        tools.append(ToolInfo(key, name, version, path))
    tools.extend(probe_agents())
    return tools


def _refresh_windows_path() -> None:
    """Reload PATH from the registry after a Windows install adds new entries."""
    if os.name != "nt":
        return
    try:
        import winreg
    except ImportError:
        return
    paths: list[str] = []
    locations = (
        (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        (winreg.HKEY_CURRENT_USER, "Environment"),
    )
    for root, subkey in locations:
        try:
            with winreg.OpenKey(root, subkey) as key:
                value, _kind = winreg.QueryValueEx(key, "Path")
            if isinstance(value, str):
                paths.extend(part for part in value.split(os.pathsep) if part)
        except OSError:
            continue
    current = [part for part in os.environ.get("PATH", "").split(os.pathsep) if part]
    merged = list(dict.fromkeys([*paths, *current]))
    if merged:
        os.environ["PATH"] = os.pathsep.join(merged)


def _build_install_command(tool_key: str) -> tuple[list[str] | None, str]:
    system = platform.system()
    if tool_key == "openspec":
        npm = shutil.which("npm")
        if not npm:
            return None, tr("environment.install_requires_npm")
        return _argv_for(npm, "install", "-g", OPENSPEC_PACKAGE), ""
    if tool_key == "node":
        package_id = "OpenJS.NodeJS.LTS"
        brew_package = "node"
    elif tool_key == "python":
        package_id = "Python.Python.3.11"
        brew_package = "python@3.11"
    else:
        return None, tr("environment.install_unavailable")
    if system == "Windows":
        winget = shutil.which("winget")
        if not winget:
            return None, tr("environment.install_unavailable")
        args = [
            winget,
            "install",
            "--id",
            package_id,
            "-e",
            "--silent",
            "--accept-package-agreements",
            "--accept-source-agreements",
        ]
        return _argv_for(*args), ""
    if system == "Darwin":
        brew = shutil.which("brew")
        if not brew:
            return None, tr("environment.install_unavailable")
        return _argv_for(brew, "install", brew_package), ""
    return None, tr("environment.install_unavailable")


def install_tool(tool_key: str) -> InstallResult:
    """Install a required runtime tool via the platform package manager.

    The user triggers this explicitly from the UI — nothing is installed
    silently.  Returns the outcome so the caller can re-probe afterwards.
    """
    args, reason = _build_install_command(tool_key)
    if args is None:
        return InstallResult(False, reason)
    options: dict[str, object] = {}
    if os.name == "nt":
        options["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        completed = subprocess.run(
            args,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=_INSTALL_TIMEOUT_SECONDS,
            check=False,
            **options,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return InstallResult(False, str(exc))
    if completed.returncode != 0:
        output = (completed.stderr or completed.stdout or "").strip()
        return InstallResult(False, output[-400:] or f"exit code {completed.returncode}")
    _refresh_windows_path()
    return InstallResult(True)
