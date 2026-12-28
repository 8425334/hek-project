"""Pseudo-terminal session backends for the embedded terminal widget.

Windows uses ConPTY through ``pywinpty``; POSIX uses the stdlib ``pty`` module.
Sessions expose a small blocking ``read`` / ``write`` / ``resize`` interface so
the Qt widget can run reads on a worker thread.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path


class TerminalSessionError(RuntimeError):
    """The terminal session could not be started."""


def resolve_command(argv: list[str]) -> list[str]:
    """Resolve ``argv[0]`` on PATH and wrap Windows batch shims via cmd.exe."""
    if not argv:
        raise TerminalSessionError("empty command")
    command = argv[0]
    resolved = shutil.which(command) or (command if Path(command).is_file() else None)
    if not resolved:
        raise TerminalSessionError(f"command not found: {command}")
    if os.name == "nt" and resolved.lower().endswith((".cmd", ".bat")):
        return [os.environ.get("COMSPEC", "cmd.exe"), "/c", resolved, *argv[1:]]
    return [resolved, *argv[1:]]


class TerminalSession:
    def read(self, size: int = 4096) -> bytes:  # pragma: no cover - interface
        raise NotImplementedError

    def write(self, data: bytes) -> None:  # pragma: no cover - interface
        raise NotImplementedError

    def resize(self, cols: int, rows: int) -> None:
        pass

    def terminate(self) -> None:
        pass

    def close(self) -> None:
        pass

    @property
    def is_alive(self) -> bool:
        return False


class WindowsPtySession(TerminalSession):
    def __init__(
        self,
        argv: list[str],
        cwd: str | Path,
        cols: int = 80,
        rows: int = 24,
        env: dict[str, str] | None = None,
    ) -> None:
        try:
            from winpty import PtyProcess  # type: ignore[import-not-found]
        except Exception as exc:  # noqa: BLE001 - optional platform dependency
            raise TerminalSessionError(f"pywinpty is not available: {exc}") from exc
        resolved = resolve_command(argv)
        try:
            self._proc = PtyProcess.spawn(
                resolved,
                cwd=str(cwd),
                env=env,
                dimensions=(rows, cols),
            )
        except Exception as exc:  # noqa: BLE001 - surface as terminal error
            raise TerminalSessionError(str(exc)) from exc
        self._closed = False

    def read(self, size: int = 4096) -> bytes:
        if self._closed:
            return b""
        try:
            data = self._proc.read(size)
        except EOFError:
            return b""
        except Exception:  # noqa: BLE001 - closed/dead PTY
            return b""
        if not data:
            return b""
        if isinstance(data, str):
            return data.encode("utf-8", errors="replace")
        return bytes(data)

    def write(self, data: bytes) -> None:
        if self._closed:
            return
        try:
            self._proc.write(data.decode("utf-8", errors="replace"))
        except Exception:  # noqa: BLE001 - session may have exited
            pass

    def resize(self, cols: int, rows: int) -> None:
        if self._closed:
            return
        try:
            self._proc.setwinsize(rows, cols)
        except Exception:  # noqa: BLE001
            pass

    def terminate(self) -> None:
        if self._closed:
            return
        try:
            if self._proc.isalive():
                self._proc.terminate(force=True)
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self._proc.close()
        except Exception:  # noqa: BLE001
            pass

    @property
    def is_alive(self) -> bool:
        if self._closed:
            return False
        try:
            return bool(self._proc.isalive())
        except Exception:  # noqa: BLE001
            return False


class PosixPtySession(TerminalSession):
    def __init__(
        self,
        argv: list[str],
        cwd: str | Path,
        cols: int = 80,
        rows: int = 24,
        env: dict[str, str] | None = None,
    ) -> None:
        import pty

        resolved = resolve_command(argv)
        self._master_fd, slave_fd = pty.openpty()
        self._set_winsize(cols, rows)
        try:
            self._proc = subprocess.Popen(
                resolved,
                cwd=str(cwd),
                env=env,
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                close_fds=True,
                start_new_session=True,
            )
        except OSError as exc:
            os.close(self._master_fd)
            os.close(slave_fd)
            raise TerminalSessionError(str(exc)) from exc
        finally:
            try:
                os.close(slave_fd)
            except OSError:
                pass
        self._closed = False

    def _set_winsize(self, cols: int, rows: int) -> None:
        try:
            import fcntl
            import struct
            import termios

            fcntl.ioctl(
                self._master_fd,
                termios.TIOCSWINSZ,
                struct.pack("HHHH", rows, cols, 0, 0),
            )
        except Exception:  # noqa: BLE001 - best effort resize
            pass

    def read(self, size: int = 4096) -> bytes:
        if self._closed:
            return b""
        try:
            return os.read(self._master_fd, size)
        except OSError:
            return b""

    def write(self, data: bytes) -> None:
        if self._closed:
            return
        try:
            os.write(self._master_fd, data)
        except OSError:
            pass

    def resize(self, cols: int, rows: int) -> None:
        if not self._closed:
            self._set_winsize(cols, rows)

    def terminate(self) -> None:
        if self._closed:
            return
        try:
            if self._proc.poll() is None:
                self._proc.terminate()
                try:
                    self._proc.wait(timeout=1.0)
                except subprocess.TimeoutExpired:
                    self._proc.kill()
        except OSError:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            os.close(self._master_fd)
        except OSError:
            pass
        try:
            if self._proc.poll() is None:
                self._proc.kill()
        except OSError:
            pass

    @property
    def is_alive(self) -> bool:
        if self._closed:
            return False
        return self._proc.poll() is None


def create_pty_session(
    argv: list[str],
    cwd: str | Path,
    cols: int = 80,
    rows: int = 24,
    env: dict[str, str] | None = None,
) -> TerminalSession:
    if os.name == "nt":
        return WindowsPtySession(argv, cwd, cols, rows, env)
    return PosixPtySession(argv, cwd, cols, rows, env)
