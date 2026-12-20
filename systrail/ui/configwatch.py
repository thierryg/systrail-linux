"""Watch the configuration file for changes made outside the tray (``systrail config set``).

``QFileSystemWatcher`` follows an inode: when a program replaces the file atomically (write a
temporary file, then ``rename()`` it over the old one, as :class:`ConfigStore` and most editors
do), the watched inode disappears and Qt silently drops the path. :class:`ConfigWatcher`
therefore watches both the file and its directory, re-adds the file after every change, and
debounces the notifications (an atomic save produces several events in a few milliseconds).

The callback is invoked only when the file's signature (inode, size, modification time) has
changed since the last call, which filters out unrelated changes in the directory. Deciding
whether the *content* differs from the running configuration (and ignoring the tray's own
saves) is the caller's job: see :meth:`SysTrailApp.reload_config`.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Callable, Optional, Tuple, Union

from systrail.ui.qt import QtCore

log = logging.getLogger(__name__)

Signature = Optional[Tuple[int, int, int]]


def file_signature(path: Union[str, Path]) -> Signature:
    """``(inode, size, mtime_ns)`` of ``path``, or ``None`` when it does not exist."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return (st.st_ino, st.st_size, st.st_mtime_ns)


class ConfigWatcher(QtCore.QObject):
    """Calls ``on_change()`` (GUI thread) after the configuration file changed on disk.

    Observer over ``QFileSystemWatcher``, with a single-shot timer as debouncer.

    Args:
        path: Configuration file to watch (it may not exist yet).
        on_change: Callback run once per burst of changes.
        debounce_ms: Quiet time before ``on_change`` runs.
    """

    def __init__(self, path: Union[str, Path], on_change: Callable[[], None],
                 debounce_ms: int = 300, parent: Optional["QtCore.QObject"] = None) -> None:
        super().__init__(parent)
        self.path = Path(path)
        self._on_change = on_change
        self._watcher = QtCore.QFileSystemWatcher(self)
        self._watcher.fileChanged.connect(self._schedule)
        self._watcher.directoryChanged.connect(self._schedule)
        self._timer = QtCore.QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.setInterval(int(debounce_ms))
        self._timer.timeout.connect(self._fire)
        self._signature: Signature = file_signature(self.path)
        self._started = False

    def start(self) -> bool:
        """Start watching; False when the directory cannot be watched (no live reload)."""
        directory = self.path.parent
        try:
            directory.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            log.warning("cannot create %s: %s; external changes will not be applied",
                        directory, exc)
            return False
        if str(directory) not in self._watcher.directories() \
                and not self._watcher.addPath(str(directory)):
            log.warning("cannot watch %s; external changes will not be applied", directory)
            return False
        self._watch_file()
        self._signature = file_signature(self.path)
        self._started = True
        return True

    def stop(self) -> None:
        """Stop watching (idempotent)."""
        self._timer.stop()
        paths = list(self._watcher.files()) + list(self._watcher.directories())
        if paths:
            self._watcher.removePaths(paths)
        self._started = False

    @property
    def active(self) -> bool:
        """True between :meth:`start` and :meth:`stop`."""
        return self._started

    def _watch_file(self) -> None:
        if self.path.exists() and str(self.path) not in self._watcher.files():
            self._watcher.addPath(str(self.path))

    def _schedule(self, _path: str = "") -> None:
        self._watch_file()                 # re-add after an atomic rename replaced the inode
        self._timer.start()

    def _fire(self) -> None:
        self._watch_file()
        signature = file_signature(self.path)
        if signature == self._signature:
            return
        self._signature = signature
        if signature is None:
            return                         # deleted: keep the running configuration
        try:
            self._on_change()
        except Exception:  # noqa: BLE001 - isolation boundary: a reload must not kill the watcher
            log.exception("configuration reload failed")

    def check_now(self) -> None:
        """Run the signature check immediately (tests, and after a ``reload-config`` command)."""
        self._timer.stop()
        self._fire()
