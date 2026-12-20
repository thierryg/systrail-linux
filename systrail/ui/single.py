"""Single-instance guard over a per-user local socket (QLocalServer / QLocalSocket).

The first SysTrail tray listens on ``systrail-<uid>``. A second launch connects, sends a
one-line command (``dashboard``, ``settings``, ``inventory``, ``logs``, ``reload-config``) and
exits, so that ``systrail dashboard`` from a desktop applet or a launcher simply raises the
existing window. The command line sends ``reload-config`` through the Qt-free client of
:mod:`systrail.ui.ipc` after ``systrail config set``.
"""

from __future__ import annotations

import importlib
import logging
from typing import Callable, Optional

from systrail.ui.ipc import COMMANDS, server_name
from systrail.ui.qt import BINDING, QtCore

log = logging.getLogger(__name__)

QtNetwork = importlib.import_module(f"{BINDING}.QtNetwork")

__all__ = ["COMMANDS", "SingleInstance", "send_command", "server_name"]


def send_command(command: str, name: Optional[str] = None, timeout_ms: int = 1000) -> bool:
    """Send ``command`` to a running instance; True when one received it."""
    socket = QtNetwork.QLocalSocket()
    socket.connectToServer(name or server_name())
    if not socket.waitForConnected(timeout_ms):
        return False
    data = (command.strip() + "\n").encode("utf-8")
    ok = socket.write(data) == len(data)
    socket.flush()
    # flush() usually writes everything at once; wait only for what is still buffered.
    if ok and socket.bytesToWrite() > 0:
        ok = socket.waitForBytesWritten(timeout_ms)
    socket.disconnectFromServer()
    return bool(ok)


class SingleInstance(QtCore.QObject):
    """Owns the listening server of the first instance and dispatches received commands."""

    def __init__(self, on_command: Callable[[str], None], name: Optional[str] = None,
                 parent: "QtCore.QObject" = None) -> None:
        super().__init__(parent)
        self.name = name or server_name()
        self._on_command = on_command
        self._server: Optional["QtNetwork.QLocalServer"] = None

    def acquire(self) -> bool:
        """Become the primary instance; False when another instance already runs."""
        if send_command("ping", self.name, 300):
            return False
        server = QtNetwork.QLocalServer(self)
        if not server.listen(self.name):
            # A stale socket left by a crash: remove it and retry once.
            QtNetwork.QLocalServer.removeServer(self.name)
            if not server.listen(self.name):
                log.warning("cannot listen on %s: %s", self.name, server.errorString())
                return True               # run anyway: the guard is a convenience
        server.newConnection.connect(self._accept)
        self._server = server
        return True

    def _accept(self) -> None:
        # Commands are one short line written right after connecting, so they are read
        # synchronously (bounded wait) and the connection is closed at once. This avoids
        # keeping per-connection slots alive after Qt deleted the socket.
        while self._server is not None and self._server.hasPendingConnections():
            connection = self._server.nextPendingConnection()
            try:
                command = self._read_line(connection)
            finally:
                connection.disconnectFromServer()
                connection.deleteLater()
            if command in COMMANDS and command != "ping":
                try:
                    self._on_command(command)
                except Exception:  # noqa: BLE001 - a bad command must not kill the server
                    log.exception("command %r failed", command)

    @staticmethod
    def _read_line(connection: "QtNetwork.QLocalSocket", timeout_ms: int = 500) -> str:
        waited = 0
        while not connection.canReadLine() and waited < timeout_ms:
            if not connection.waitForReadyRead(50):
                if connection.state() != QtNetwork.QLocalSocket.LocalSocketState.ConnectedState:
                    break
            waited += 50
        raw = bytes(connection.readLine() if connection.canReadLine()
                    else connection.readAll())
        return raw.decode("utf-8", "replace").strip()

    def release(self) -> None:
        if self._server is not None:
            self._server.close()
            self._server = None
