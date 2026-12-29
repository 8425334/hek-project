"""Cross-platform process helpers and tool discovery."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from .redact import redact_text

DEFAULT_MAX_OUTPUT = 65536
TRUNCATED_MARKER = "\n[output truncated]"


@dataclass(frozen=True)
class CommandResult:
    command: list[str]
    returncode: int
    stdout: str
    stderr: str
    duration_ms: int = 0
    truncated: bool = False
    timed_out: bool = False
    cancelled: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out and not self.cancelled


def which(command: str) -> str | None:
    return shutil.which(command)


def python_executable() -> str:
    return os.environ.get("HEK_PYTHON") or sys.executable


def resolve_command(command: list[str]) -> list[str]:
    """Resolve the executable through PATH so Windows .cmd/.bat shims work.

    ``subprocess.Popen`` cannot locate extensionless command names such as
    npm's ``openspec.CMD`` through ``PATHEXT``; ``shutil.which`` can. Resolve
    only the executable and keep the caller's arguments untouched.
    """
    if not command:
        return command
    resolved = which(command[0])
    if resolved is None or resolved == command[0]:
        return command
    return [resolved, *command[1:]]


def _truncate(text: str, limit: int) -> tuple[str, bool]:
    if limit > 0 and len(text) > limit:
        return text[:limit] + TRUNCATED_MARKER, True
    return text, False


def run_command(
    command: list[str],
    *,
    cwd: Path | None = None,
    env: dict[str, str] | None = None,
    timeout: int | None = None,
    input_text: str | None = None,
    cancel_check: Callable[[], bool] | None = None,
    max_output: int = DEFAULT_MAX_OUTPUT,
    redact: bool = False,
    poll_interval: float = 0.05,
) -> CommandResult:
    """Run a command without shell, enforcing timeout, cancellation and truncation."""
    started = time.monotonic()
    spawn_command = resolve_command(command)
    try:
        process = subprocess.Popen(
            spawn_command,
            cwd=str(cwd) if cwd else None,
            env=env,
            stdin=subprocess.PIPE if input_text is not None else subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except FileNotFoundError:
        return CommandResult(command, 127, "", "command not found", int((time.monotonic() - started) * 1000))
    except OSError as exc:
        return CommandResult(command, 126, "", f"failed to start command: {exc}", int((time.monotonic() - started) * 1000))

    # Drain stdout/stderr concurrently with the wait loop. Polling
    # ``process.poll()`` while output stays unread deadlocks as soon as the
    # child fills the OS pipe buffer (for example on Windows). Keep at most
    # ``max_output + 1`` characters so truncation stays cheap and bounded.
    captured: dict[str, str] = {"stdout": "", "stderr": ""}
    cap = max_output + 1 if max_output > 0 else None

    def _drain(stream: object, key: str) -> None:
        chunks: list[str] = []
        size = 0
        try:
            while True:
                chunk = stream.read(4096)  # type: ignore[attr-defined]
                if not chunk:
                    break
                if cap is None:
                    chunks.append(chunk)
                    size += len(chunk)
                elif size < cap:
                    take = chunk[: cap - size]
                    chunks.append(take)
                    size += len(take)
        except (OSError, ValueError):
            pass
        finally:
            captured[key] = "".join(chunks)

    readers = [
        threading.Thread(target=_drain, args=(process.stdout, "stdout"), daemon=True),
        threading.Thread(target=_drain, args=(process.stderr, "stderr"), daemon=True),
    ]
    for reader in readers:
        reader.start()

    if input_text is not None and process.stdin is not None:
        # Write stdin off the main thread so a child that produces output
        # before consuming stdin cannot deadlock the wait loop.
        def _feed_stdin(data: str) -> None:
            try:
                process.stdin.write(data)  # type: ignore[union-attr]
                process.stdin.close()  # type: ignore[union-attr]
            except (OSError, ValueError):
                pass

        threading.Thread(target=_feed_stdin, args=(input_text,), daemon=True).start()

    deadline = started + timeout if timeout else None
    timed_out = False
    cancelled = False
    if cancel_check is None:
        # Block directly on process completion instead of polling every
        # ``poll_interval``: short-lived probes (node/openspec/hek --version)
        # otherwise add a fixed 50 ms latency per subprocess.
        try:
            process.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            process.kill()
    else:
        while process.poll() is None:
            if cancel_check():
                cancelled = True
                process.kill()
                break
            now = time.monotonic()
            if deadline is not None and now >= deadline:
                timed_out = True
                process.kill()
                break
            wait_for = max(0.001, poll_interval)
            if deadline is not None:
                wait_for = min(wait_for, max(0.001, deadline - now))
            try:
                process.wait(timeout=wait_for)
            except subprocess.TimeoutExpired:
                pass
    if process.poll() is None:
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                pass
    for reader in readers:
        reader.join(timeout=5)
    for stream in (process.stdout, process.stderr, process.stdin):
        if stream is not None:
            try:
                stream.close()
            except (OSError, ValueError):
                pass
    stdout = captured["stdout"] or ""
    stderr = captured["stderr"] or ""
    if redact:
        stdout = redact_text(stdout)
        stderr = redact_text(stderr)
    stdout, clipped_out = _truncate(stdout, max_output)
    stderr, clipped_err = _truncate(stderr, max_output)
    duration_ms = int((time.monotonic() - started) * 1000)
    if cancelled:
        return CommandResult(command, 130, stdout, stderr or "command cancelled", duration_ms, clipped_out or clipped_err, False, True)
    if timed_out:
        return CommandResult(command, 124, stdout, stderr or "command timed out", duration_ms, clipped_out or clipped_err, True, False)
    return CommandResult(command, process.returncode if process.returncode is not None else 1, stdout, stderr, duration_ms, clipped_out or clipped_err)


_TOOL_VERSION_TTL = 60.0
_TOOL_VERSION_CACHE: dict[tuple[str, tuple[str, ...], str], tuple[float, str | None]] = {}
_TOOL_VERSION_LOCK = threading.Lock()


def clear_tool_version_cache() -> None:
    """Invalidate cached version probes (e.g. after PATH or binary changes)."""
    with _TOOL_VERSION_LOCK:
        _TOOL_VERSION_CACHE.clear()


def tool_version(command: str, args: tuple[str, ...] = ("--version",)) -> str | None:
    path = which(command)
    if path is None:
        return None
    key = (command, args, path)
    now = time.monotonic()
    with _TOOL_VERSION_LOCK:
        cached = _TOOL_VERSION_CACHE.get(key)
        if cached is not None and now - cached[0] < _TOOL_VERSION_TTL:
            return cached[1]
    result = run_command([command, *args], timeout=10)
    text = f"{result.stdout}\n{result.stderr}"
    version: str | None = None
    for token in text.replace("v", " ").split():
        cleaned = token.strip().strip(".,;")
        if all(part.isdigit() for part in cleaned.split(".")) and len(cleaned.split(".")) >= 2:
            version = cleaned
            break
    with _TOOL_VERSION_LOCK:
        _TOOL_VERSION_CACHE[key] = (time.monotonic(), version)
    return version
