"""Hide the Qt tray icons while a native panel applet shows the same indicators.

The GNOME Shell extension, the KDE Plasma widget and the XFCE genmon script write a heartbeat
file next to the state file (see :mod:`systrail.ui.heartbeat`). :class:`NativeAppletWatcher`
reads it every :data:`CHECK_MS` milliseconds and applies ``tray.native_applet``:

``auto``    hide the tray icons while a fresh heartbeat exists (and the state file is enabled),
            show them again when it disappears or gets stale;
``always``  never show the tray icons (the applet is the only view);
``never``   always show the tray icons.

GNOME Shell disables its extensions while the screen is locked: the heartbeat disappears, and so
does the tray host (AppIndicator extension). The icons then stay hidden, otherwise they would be
registered next to the applet at each unlock.

The check is a single small file read, done in the GUI thread.
"""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any, Callable, Optional, Union

from systrail.ui.heartbeat import HEARTBEAT_MAX_AGE_S, fresh_applet, tray_icons_visible
from systrail.ui.qt import QtCore
from systrail.ui.trayicon import tray_host_present

log = logging.getLogger(__name__)

#: Period of the heartbeat check, in milliseconds.
CHECK_MS = 5000


def icons_visible(config: Any, applet: Optional[str]) -> bool:
    """Whether ``config`` wants the tray icons visible, given the active ``applet`` (or None)."""
    return tray_icons_visible(getattr(config.tray, "native_applet", "auto"),
                              applet is not None, bool(config.state_file))


def icons_visible_at_start(config: Any, path: Union[str, Path],
                           now: Optional[float] = None) -> bool:
    """The same decision before the tray icons (and the watcher) exist."""
    moment = time.time() if now is None else now
    return icons_visible(config, fresh_applet(moment, path, HEARTBEAT_MAX_AGE_S))


class NativeAppletWatcher(QtCore.QObject):
    """Periodically toggles :meth:`TrayController.set_hidden` from the applet heartbeat.

    Args:
        tray: Object with ``set_hidden(bool)`` (the :class:`~systrail.ui.tray.TrayController`).
        config: Callable returning the current :class:`~systrail.config.schema.AppConfig`.
        path: Heartbeat file (normally ``applet.json`` next to ``state.json``).
        now: Clock (``time.time`` by default; tests inject a fake).
    """

    def __init__(self, tray: Any, config: Callable[[], Any], path: Union[str, Path],
                 now: Optional[Callable[[], float]] = None,
                 parent: Optional["QtCore.QObject"] = None) -> None:
        super().__init__(parent)
        self.tray = tray
        self._config = config
        self.path = Path(path)
        self._now = now or time.time
        self.applet: Optional[str] = None
        self._last_applet: Optional[str] = None
        self._locked = False
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(CHECK_MS)
        self._timer.timeout.connect(self.check)

    def start(self) -> None:
        """Check now, then every :data:`CHECK_MS` milliseconds."""
        self.check()
        self._timer.start()

    def stop(self) -> None:
        self._timer.stop()

    @property
    def active(self) -> bool:
        return self._timer.isActive()

    def check(self) -> bool:
        """Apply the policy once; return True when the tray icons must be visible."""
        config = self._config()
        applet = fresh_applet(self._now(), self.path, HEARTBEAT_MAX_AGE_S)
        if applet != self.applet:
            log.info("native panel applet: %s", applet or "none")
            self.applet = applet
        suspended = self._shell_suspended(applet)
        visible = icons_visible(config, applet)
        if suspended and config.tray.native_applet != "never" and config.state_file:
            visible = False
        self.tray.set_hidden(not visible)
        return visible

    def _shell_suspended(self, applet: Optional[str]) -> bool:
        """True while GNOME Shell has its extensions disabled (locked screen).

        Stays True for one more check once the tray host is back, since the applet may restart
        slightly after it.
        """
        if applet is not None:
            self._last_applet = applet
            self._locked = False
            return False
        if self._last_applet != "gnome":
            return False
        was_locked, self._locked = self._locked, tray_host_present() is False
        return self._locked or was_locked
