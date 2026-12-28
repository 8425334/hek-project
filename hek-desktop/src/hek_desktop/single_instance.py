"""Single-instance lock built on QLocalServer / QLocalSocket.

The first process listens on a local IPC name.  A second process connects,
forwards its command-line arguments and exits, so two windows can never edit
the same workspace concurrently.
"""

from __future__ import annotations

import json
import time
from typing import Any

from PySide6.QtCore import QCoreApplication, QEventLoop, QObject, Signal
from PySide6.QtNetwork import QLocalServer, QLocalSocket

from .i18n import tr

DEFAULT_INSTANCE_KEY = "hek_core-desktop-v2-instance"
_CONNECT_TIMEOUT_MS = 300
_WRITE_TIMEOUT_MS = 1000
_READ_TIMEOUT_MS = 500


def _pump_until(predicate: Any, timeout_ms: int) -> None:
    """Process events until predicate holds or timeout expires."""
    deadline = time.monotonic() + timeout_ms / 1000.0
    while not predicate() and time.monotonic() < deadline:
        QCoreApplication.processEvents(QEventLoop.ProcessEventsFlag.AllEvents, 20)


class SingleInstanceGuard(QObject):
    message_received = Signal(list)

    def __init__(self, key: str = DEFAULT_INSTANCE_KEY, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._key = key
        self._server: QLocalServer | None = None

    @property
    def key(self) -> str:
        return self._key

    def is_primary(self) -> bool:
        return self._server is not None

    def try_acquire(self, args: list[str] | None = None) -> bool:
        """Return True when this process owns the instance; otherwise forward args."""
        probe = QLocalSocket()
        probe.connectToServer(self._key)
        if probe.waitForConnected(_CONNECT_TIMEOUT_MS):
            payload = json.dumps(list(args or []), ensure_ascii=False).encode("utf-8")
            probe.write(payload)
            probe.flush()
            # Keep the socket alive and pump events until the payload is flushed;
            # otherwise a short-lived process can discard buffered bytes.
            _pump_until(
                lambda: probe.bytesToWrite() == 0
                or probe.state() == QLocalSocket.LocalSocketState.UnconnectedState,
                _WRITE_TIMEOUT_MS,
            )
            probe.disconnectFromServer()
            _pump_until(
                lambda: probe.state() == QLocalSocket.LocalSocketState.UnconnectedState,
                _WRITE_TIMEOUT_MS,
            )
            return False

        # No live listener: clear any stale socket/pipe left by a crash.
        QLocalServer.removeServer(self._key)
        server = QLocalServer(self)
        server.newConnection.connect(self._on_new_connection)
        if not server.listen(self._key):
            raise RuntimeError(tr("single_instance.error", error=server.errorString()))
        self._server = server
        return True

    def _on_new_connection(self) -> None:
        if self._server is None:
            return
        while self._server.hasPendingConnections():
            connection = self._server.nextPendingConnection()
            if connection is None:
                continue
            data = bytearray()
            connection.waitForReadyRead(_READ_TIMEOUT_MS)
            data.extend(bytes(connection.readAll()))
            connection.disconnectFromServer()
            connection.deleteLater()
            self.message_received.emit(self._decode(bytes(data)))

    @staticmethod
    def _decode(raw: bytes) -> list[str]:
        if not raw:
            return []
        try:
            parsed: Any = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, ValueError):
            return []
        if not isinstance(parsed, list):
            return []
        return [str(item) for item in parsed]

    def close(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
            QLocalServer.removeServer(self._key)
