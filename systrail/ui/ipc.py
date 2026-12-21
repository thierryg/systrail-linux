"""Qt-free client of the single-instance socket (used by the command line).

The running tray listens with ``QLocalServer`` on ``systrail-<uid>`` (see
:mod:`systrail.ui.single`). On Unix, Qt creates that socket as a regular Unix domain socket in
``QDir::tempPath()``, which is ``$TMPDIR`` when it is set and not empty, ``/tmp`` otherwise. The
protocol is one UTF-8 line per connection, so the command line can talk to the tray with the
standard :mod:`socket` module, without importing Qt (``systrail config set`` works over SSH and
on machines without a Qt binding).
"""

from __future__ import annotations

import logging
import os
import socket
from typing import Mapping, Optional

log = logging.getLogger(__name__)

#: Commands understood by the running instance. ``reload-config`` re-reads the configuration
#: file (sent by ``systrail config set/reset``); ``ping`` only checks that an instance runs.
COMMANDS = ("dashboard", "curves", "settings", "inventory", "logs", "reload-config", "ping")


def server_name(suffix: str = "") -> str:
    """Per-user socket name (QLocalServer places it in the temporary directory)."""
    return f"systrail-{os.getuid()}{suffix}"


def socket_path(name: Optional[str] = None, env: Optional[Mapping[str, str]] = None) -> str:
    """Filesystem path of the socket ``name``, as ``QLocalServer`` creates it on Unix.

    An absolute ``name`` is used as is (Qt does the same).
    """
    name = name or server_name()
    if os.path.isabs(name):
        return name
    env = os.environ if env is None else env
    tmp = (env.get("TMPDIR") or "").strip() or "/tmp"
    return os.path.join(os.path.normpath(tmp), name)


def send_command(command: str, name: Optional[str] = None, timeout_s: float = 1.0,
                 env: Optional[Mapping[str, str]] = None) -> bool:
    """Send ``command`` to the running instance; True when one accepted the connection.

    Never raises: no instance (no socket, connection refused, stale socket) simply returns
    False, so callers can use it as a best-effort notification.
    """
    if command not in COMMANDS:
        raise ValueError(f"unknown instance command {command!r} (expected one of {COMMANDS})")
    path = socket_path(name, env)
    data = (command.strip() + "\n").encode("utf-8")
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as sock:
            sock.settimeout(timeout_s)
            sock.connect(path)
            sock.sendall(data)
            try:
                sock.shutdown(socket.SHUT_WR)
            except OSError:                       # the server closed first: data was sent
                pass
        return True
    except OSError as exc:
        log.debug("no running instance on %s: %s", path, exc)
        return False
