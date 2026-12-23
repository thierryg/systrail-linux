"""Tray icon that really leaves the panel when hidden, and tray host detection.

Qt 5 publishes every ``QSystemTrayIcon`` on its own D-Bus connection, named after its service
(``org.kde.StatusNotifierItem-<pid>-<n>``), and never closes it: ``hide()`` only removes the
object. The GNOME AppIndicator extension drops an item when its *connection* disappears, so a
hidden icon stayed in the panel as a frozen ghost. :class:`PanelTrayIcon` closes that connection.

QtDBus is optional: without it the icons behave like plain ``QSystemTrayIcon`` objects.
"""

from __future__ import annotations

import importlib
import logging
import os
from typing import Any, Optional, Set

from systrail.ui.qt import BINDING, QtCore, QtGui, QtWidgets, Signal

log = logging.getLogger(__name__)

WATCHER_SERVICE = "org.kde.StatusNotifierWatcher"
#: Connection numbers probed past the highest one seen (Qt also uses some for its own checks).
PROBE_AHEAD = 256

try:
    QtDBus: Any = importlib.import_module(f"{BINDING}.QtDBus")
except ImportError:
    QtDBus = None

_highest = 0


def _service_name(number: int) -> str:
    return f"org.kde.StatusNotifierItem-{os.getpid()}-{number}"


def _open_connections() -> Set[int]:
    """Numbers of the tray icon D-Bus connections currently open in this process."""
    global _highest
    if QtDBus is None:
        return set()
    found = {n for n in range(1, _highest + PROBE_AHEAD)
             if QtDBus.QDBusConnection(_service_name(n)).isConnected()}
    _highest = max(found, default=_highest)
    return found


def _close_connections(numbers: Set[int]) -> None:
    for number in numbers:
        QtDBus.QDBusConnection.disconnectFromBus(_service_name(number))


def tray_host_present() -> Optional[bool]:
    """Whether a StatusNotifierItem host runs; None when it cannot be told."""
    if QtDBus is None:
        return None
    bus = QtDBus.QDBusConnection.sessionBus()
    if not bus.isConnected():
        return None
    reply = bus.interface().isServiceRegistered(WATCHER_SERVICE)
    return bool(reply.value()) if reply.isValid() else None


class PanelTrayIcon(QtCore.QObject):
    """The part of ``QSystemTrayIcon`` used by the tray controller, with a clean ``hide()``.

    The Qt icon exists only while shown: once its connection is closed it cannot be reused, so
    ``show()`` creates a new one from the remembered icon, tooltip and menu.
    """

    activated = Signal(object)

    def __init__(self, parent: Optional["QtCore.QObject"] = None) -> None:
        super().__init__(parent)
        self._icon = QtGui.QIcon()
        self._tooltip = ""
        self._menu: Any = None
        self._qt: Any = None
        self._connections: Set[int] = set()

    def setIcon(self, icon: "QtGui.QIcon") -> None:  # noqa: N802 - Qt API name
        self._icon = icon
        if self._qt is not None:
            self._qt.setIcon(icon)

    def setToolTip(self, text: str) -> None:  # noqa: N802 - Qt API name
        self._tooltip = text
        if self._qt is not None:
            self._qt.setToolTip(text)

    def setContextMenu(self, menu: Any) -> None:  # noqa: N802 - Qt API name
        self._menu = menu
        if self._qt is not None:
            self._qt.setContextMenu(menu)

    def isVisible(self) -> bool:  # noqa: N802 - Qt API name
        return self._qt is not None

    def geometry(self) -> "QtCore.QRect":
        return self._qt.geometry() if self._qt is not None else QtCore.QRect()

    def showMessage(self, *args: Any) -> None:  # noqa: N802 - Qt API name
        if self._qt is not None:
            self._qt.showMessage(*args)

    def show(self) -> None:
        if self._qt is not None:
            return
        before = _open_connections()          # Qt connects as early as setContextMenu()/setIcon()
        icon = QtWidgets.QSystemTrayIcon()
        icon.setContextMenu(self._menu)
        icon.setIcon(self._icon)
        icon.setToolTip(self._tooltip)
        icon.activated.connect(self.activated.emit)
        icon.show()
        self._connections = _open_connections() - before
        self._qt = icon

    def hide(self) -> None:
        icon, self._qt = self._qt, None
        if icon is None:
            return
        numbers, self._connections = self._connections, set()
        icon.hide()
        icon.setContextMenu(None)
        icon.deleteLater()
        # Connections are reference counted: this drops Qt's global reference, and the socket is
        # closed with the last one, when the icon is deleted by the event loop.
        _close_connections(numbers)
