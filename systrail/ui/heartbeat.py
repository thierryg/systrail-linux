"""Native panel applet heartbeat: avoid showing the same indicators twice.

A native applet (GNOME Shell extension, KDE Plasma widget, XFCE genmon script) draws the live
curves directly in the desktop panel. While it is enabled it rewrites
``$XDG_RUNTIME_DIR/systrail/applet.json`` every few seconds::

    {"applet": "gnome", "pid": 1234, "timestamp": 1797754988.6}

(``pid`` is optional) and removes the file when it is disabled. The tray application reads the
file periodically and, depending on ``tray.native_applet``, hides its ``QSystemTrayIcon``
objects while the heartbeat is fresh (see :func:`tray_icons_visible`).

This module does not import Qt: the CLI (``systrail applet-heartbeat NAME``) and the genmon
script write heartbeats without any GUI toolkit. Writes are atomic (temporary file plus
``os.replace``) so a reader never sees a truncated document.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from typing import Any, Dict, Mapping, Optional, Union

from systrail.core.clock import Clock, SystemClock
from systrail.errors import SysTrailError

log = logging.getLogger(__name__)

#: File name of the heartbeat, next to ``state.json``.
HEARTBEAT_NAME = "applet.json"
#: Period at which applets rewrite the heartbeat, in seconds.
HEARTBEAT_PERIOD_S = 5.0
#: A heartbeat older than this is ignored (the applet was disabled or crashed).
HEARTBEAT_MAX_AGE_S = 15.0
#: Applet names accepted by :func:`write_heartbeat` (letters, digits, ``-`` and ``_``).
_MAX_NAME = 32


class HeartbeatError(SysTrailError):
    """The heartbeat file cannot be written."""


def heartbeat_path(env: Optional[Mapping[str, str]] = None) -> Path:
    """``$XDG_RUNTIME_DIR/systrail/applet.json`` (same directory as the state file)."""
    from systrail.config import paths
    return paths.runtime_dir(env) / HEARTBEAT_NAME


def valid_applet_name(name: str) -> bool:
    """True for a short identifier such as ``gnome``, ``kde`` or ``xfce``."""
    return (isinstance(name, str) and 0 < len(name) <= _MAX_NAME
            and all(c.isascii() and (c.isalnum() or c in "-_") for c in name))


def write_heartbeat(name: str, path: Optional[Union[str, Path]] = None,
                    clock: Optional[Clock] = None, pid: Optional[int] = None,
                    env: Optional[Mapping[str, str]] = None) -> Path:
    """Write (or refresh) the heartbeat of applet ``name``; return the file path.

    Raises:
        ValueError: ``name`` is not a valid applet identifier.
        HeartbeatError: the file cannot be written.
    """
    if not valid_applet_name(name):
        raise ValueError(f"invalid applet name: {name!r}")
    target = Path(path) if path is not None else heartbeat_path(env)
    document: Dict[str, Any] = {"applet": name,
                                "timestamp": round((clock or SystemClock()).time(), 3)}
    if pid is not None:
        document["pid"] = int(pid)
    tmp = None
    try:
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".applet-", suffix=".json", dir=str(target.parent))
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            os.fchmod(handle.fileno(), 0o600)
            json.dump(document, handle, separators=(",", ":"))
            handle.write("\n")
        os.replace(tmp, target)
        tmp = None
    except OSError as exc:
        raise HeartbeatError(f"cannot write {target}: {exc.strerror or exc}") from exc
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass
    return target


def remove_heartbeat(path: Optional[Union[str, Path]] = None,
                     env: Optional[Mapping[str, str]] = None) -> bool:
    """Delete the heartbeat (applet disabled); return True when a file was removed."""
    target = Path(path) if path is not None else heartbeat_path(env)
    try:
        target.unlink()
        return True
    except FileNotFoundError:
        return False
    except OSError as exc:
        log.warning("cannot remove %s: %s", target, exc)
        return False


def read_heartbeat(path: Optional[Union[str, Path]] = None,
                   env: Optional[Mapping[str, str]] = None) -> Optional[Dict[str, Any]]:
    """The heartbeat document, or None when missing or malformed."""
    target = Path(path) if path is not None else heartbeat_path(env)
    try:
        with open(target, encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict) or not isinstance(data.get("timestamp"), (int, float)) \
            or isinstance(data.get("timestamp"), bool):
        return None
    return data


def fresh_applet(now: float, path: Optional[Union[str, Path]] = None,
                 max_age: float = HEARTBEAT_MAX_AGE_S,
                 env: Optional[Mapping[str, str]] = None) -> Optional[str]:
    """Name of the applet whose heartbeat is younger than ``max_age`` seconds, or None.

    A timestamp slightly in the future (clock adjustments) still counts as fresh; one more than
    ``max_age`` in the future is rejected as bogus.
    """
    data = read_heartbeat(path, env)
    if data is None:
        return None
    age = now - float(data["timestamp"])
    if -max_age <= age <= max_age:
        return str(data.get("applet") or "applet")
    return None


def tray_icons_visible(mode: str, applet_active: bool, state_file: bool = True) -> bool:
    """Whether the Qt tray icons must be shown.

    Args:
        mode: ``tray.native_applet``: ``auto``, ``always`` (applet only) or ``never`` (tray
            icons only). Unknown values behave like ``auto``.
        applet_active: A fresh heartbeat exists.
        state_file: ``config.state_file``. An applet without state file shows nothing, so in
            ``auto`` mode the icons stay visible when the state file is disabled.
    """
    if mode == "never":
        return True
    if mode == "always":
        return False
    return not (applet_active and state_file)
