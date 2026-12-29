"""OpenSpec Node CLI adapter (Python-controlled subprocesses).

Design decision (P0-1): OpenSpec keeps its Node CLI invocation. GUI detects
Node/OpenSpec presence; Python Core controls subprocesses (isolated HOME,
UTF-8, timeout, cancellation, telemetry disabled, PATH whitelist, output
truncation/redaction and diagnostic mapping). HEK itself exposes no
node/npm/npx commands.
"""

from __future__ import annotations

import os
import tempfile
import threading
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterator

from ...kernel.process import CommandResult, run_command, tool_version, which
from ...kernel.redact import redact_text
from ...kernel.versioning import compare_versions, parse_version

MIN_NODE_VERSION = "20.19.0"
MIN_OPENSPEC_VERSION = "1.12.0"
MAX_OPENSPEC_VERSION = "1.13.0"  # exclusive upper bound for the pinned line


@dataclass(frozen=True)
class Prerequisite:
    name: str
    available: bool
    version: str | None
    path: str | None
    reason: str | None = None
    code: str | None = None

    def to_dict(self) -> dict[str, object]:
        return {
            "name": self.name,
            "available": self.available,
            "version": self.version,
            "path": self.path,
            "reason": self.reason,
            "code": self.code,
        }


@dataclass
class OpenSpecAdapter:
    node_command: str = "node"
    openspec_command: str = "openspec"
    timeout: int = 120
    max_output: int = 65536
    whitelist_path: bool = False
    _probe_cache: dict[str, Prerequisite] = field(default_factory=dict, repr=False)
    _calls: list[dict[str, object]] = field(default_factory=list, repr=False)
    _lock: threading.RLock = field(
        default_factory=threading.RLock, repr=False, compare=False
    )

    def clear_cache(self) -> None:
        with self._lock:
            self._probe_cache.clear()

    def probe_node(self, *, use_cache: bool = False) -> Prerequisite:
        with self._lock:
            if use_cache and "node" in self._probe_cache:
                return self._probe_cache["node"]
            path = which(self.node_command)
            if path is None:
                result = Prerequisite("node", False, None, None, "node not found on PATH", "node.missing")
            else:
                version = tool_version(self.node_command)
                if version is None:
                    result = Prerequisite("node", False, None, path, "unable to read node version", "node.missing")
                else:
                    try:
                        ok = compare_versions(parse_version(version), parse_version(MIN_NODE_VERSION)) >= 0
                    except ValueError:
                        ok = False
                    reason = None if ok else f"Node >= {MIN_NODE_VERSION} required"
                    result = Prerequisite("node", ok, version, path, reason, None if ok else "node.version-unsupported")
            self._probe_cache["node"] = result
            return result

    def probe_openspec(self, *, use_cache: bool = False) -> Prerequisite:
        with self._lock:
            if use_cache and "openspec" in self._probe_cache:
                return self._probe_cache["openspec"]
            path = which(self.openspec_command)
            if path is None:
                result = Prerequisite("openspec", False, None, None, "openspec not found on PATH", "openspec.missing")
            else:
                version = tool_version(self.openspec_command, ("--version",))
                if version is None:
                    result = Prerequisite("openspec", False, None, path, "unable to read openspec version", "openspec.missing")
                else:
                    try:
                        parsed = parse_version(version)
                        ok = (
                            compare_versions(parsed, parse_version(MIN_OPENSPEC_VERSION)) >= 0
                            and compare_versions(parsed, parse_version(MAX_OPENSPEC_VERSION)) < 0
                        )
                    except ValueError:
                        ok = False
                    reason = None if ok else f"OpenSpec {MIN_OPENSPEC_VERSION} is required"
                    result = Prerequisite("openspec", ok, version, path, reason, None if ok else "openspec.version-unsupported")
            self._probe_cache["openspec"] = result
            return result

    def prerequisites(self, *, use_cache: bool = False) -> list[Prerequisite]:
        return [self.probe_node(use_cache=use_cache), self.probe_openspec(use_cache=use_cache)]

    def ready(self) -> bool:
        return all(item.available for item in self.prerequisites())

    def diagnostics(self) -> list[dict[str, object]]:
        return [
            {
                "code": item.code,
                "level": "blocked",
                "area": "environment",
                "message": f"{item.name}: {item.reason}",
                "remedy": f"Install {item.name} (Node >= {MIN_NODE_VERSION}, OpenSpec {MIN_OPENSPEC_VERSION})",
            }
            for item in self.prerequisites()
            if not item.available
        ]

    def environment(self, *, isolated_home: Path | None = None, whitelist_path: bool | None = None) -> dict[str, str]:
        env = dict(os.environ)
        env["PYTHONIOENCODING"] = "utf-8"
        env["OPENSPEC_TELEMETRY"] = "0"
        env["NO_COLOR"] = "1"
        if isolated_home is not None:
            env["HOME"] = str(isolated_home)
            env["USERPROFILE"] = str(isolated_home)
            env["XDG_CONFIG_HOME"] = str(isolated_home / ".config")
        use_whitelist = self.whitelist_path if whitelist_path is None else whitelist_path
        if use_whitelist:
            env["PATH"] = self.whitelisted_path()
        return env

    def whitelisted_path(self) -> str:
        allowed: list[str] = []
        for command in (self.node_command, self.openspec_command):
            found = which(command)
            if found:
                directory = str(Path(found).parent)
                if directory not in allowed:
                    allowed.append(directory)
        for system_dir in ("/usr/bin", "/bin", "/usr/local/bin", "/opt/homebrew/bin"):
            if Path(system_dir).is_dir() and system_dir not in allowed:
                allowed.append(system_dir)
        return os.pathsep.join(allowed)

    @contextmanager
    def isolated_home(self) -> Iterator[Path]:
        with tempfile.TemporaryDirectory(prefix="hek-openspec-home-") as directory:
            yield Path(directory)

    def _record(self, arguments: tuple[str, ...], result: CommandResult, error_code: str | None) -> None:
        self._calls.append(
            {
                "command": [self.openspec_command, *arguments],
                "returncode": result.returncode,
                "duration_ms": result.duration_ms,
                "timed_out": result.timed_out,
                "cancelled": result.cancelled,
                "truncated": result.truncated,
                "error_code": error_code,
            }
        )
        if len(self._calls) > 50:
            del self._calls[:-50]

    def call_log(self) -> list[dict[str, object]]:
        return list(self._calls)

    @staticmethod
    def classify_result(result: CommandResult) -> str | None:
        if result.cancelled or result.returncode == 130:
            return "operation.cancelled"
        if result.timed_out or result.returncode == 124:
            return "openspec.timeout"
        if result.returncode == 127:
            return "openspec.missing"
        if result.returncode != 0:
            return "openspec.exec-error"
        return None

    def run(
        self,
        *arguments: str,
        cwd: Path,
        isolated: bool = False,
        timeout: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> CommandResult:
        """Run the OpenSpec CLI through a controlled subprocess."""
        command = [self.openspec_command, *arguments]
        effective_timeout = timeout if timeout is not None else self.timeout
        if isolated:
            with self.isolated_home() as home:
                result = run_command(
                    command,
                    cwd=cwd,
                    env=self.environment(isolated_home=home),
                    timeout=effective_timeout,
                    cancel_check=cancel_check,
                    max_output=self.max_output,
                    redact=True,
                )
        else:
            result = run_command(
                command,
                cwd=cwd,
                env=self.environment(),
                timeout=effective_timeout,
                cancel_check=cancel_check,
                max_output=self.max_output,
                redact=True,
            )
        self._record(arguments, result, self.classify_result(result))
        return result

    def run_checked(
        self,
        *arguments: str,
        cwd: Path,
        isolated: bool = False,
        timeout: int | None = None,
        cancel_check: Callable[[], bool] | None = None,
    ) -> dict[str, object]:
        """Run OpenSpec and return a diagnostic-mapped result dictionary."""
        result = self.run(
            *arguments,
            cwd=cwd,
            isolated=isolated,
            timeout=timeout,
            cancel_check=cancel_check,
        )
        code = self.classify_result(result)
        return {
            "ok": code is None,
            "code": code,
            "returncode": result.returncode,
            "duration_ms": result.duration_ms,
            "stdout": redact_text(result.stdout),
            "stderr": redact_text(result.stderr),
            "truncated": result.truncated,
            "command": result.command,
        }

    def status(self, *, use_cache: bool = False) -> dict[str, object]:
        node = self.probe_node(use_cache=use_cache)
        openspec = self.probe_openspec(use_cache=use_cache)
        return {
            "node": node.to_dict(),
            "openspec": openspec.to_dict(),
            "ready": node.available and openspec.available,
            "diagnostics": self.diagnostics(),
        }
