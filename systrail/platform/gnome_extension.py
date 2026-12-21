"""Status of the SysTrail GNOME Shell extension, for ``systrail doctor``.

Four facts, each obtained without changing anything:

* **installed**: ``gnome-shell/extensions/systrail@systrail.local`` in ``$XDG_DATA_HOME`` (or
  ``~/.local/share``), then in every ``$XDG_DATA_DIRS`` entry;
* **enabled**: listed by ``gnome-extensions list --enabled``;
* **state**: ``gnome-extensions info`` (``ENABLED`` on GNOME 40-44, ``ACTIVE`` on 45 and later,
  ``ERROR``, ``OUT OF DATE``...), "" when the running shell does not know the extension;
* **heartbeat**: ``$XDG_RUNTIME_DIR/systrail/applet.json`` written recently by the extension
  (see :mod:`systrail.ui.heartbeat`), proof that it really draws the curves.

The command runner and the clock are injectable, so the tests never touch the real session.
"""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from typing import Callable, List, Mapping, Optional, Sequence

from systrail.errors import SysTrailError
from systrail.i18n import tr

UUID = "systrail@systrail.local"
LOADED_STATES = ("ENABLED", "ACTIVE")
BROKEN_STATES = ("ERROR", "OUT OF DATE")

#: Runs a command and returns (exit status, standard output); never raises for a missing tool.
Runner = Callable[[Sequence[str]], "tuple[int, str]"]


def _run(command: Sequence[str]) -> "tuple[int, str]":
    try:
        done = subprocess.run(list(command), capture_output=True, text=True, timeout=5,
                              check=False)
    except (OSError, subprocess.SubprocessError):
        return 127, ""
    return done.returncode, done.stdout


@dataclass(frozen=True)
class ExtensionStatus:
    """What ``systrail doctor`` reports about the extension."""

    path: str          #: Installed directory ("" when not installed).
    enabled: bool      #: In the enabled list of the user's settings.
    state: str         #: State in the running shell ("" when unknown to it).
    heartbeat: bool    #: A fresh heartbeat exists.

    @property
    def installed(self) -> bool:
        return bool(self.path)

    @property
    def loaded(self) -> bool:
        return self.state in LOADED_STATES


def extension_dirs(env: Optional[Mapping[str, str]] = None) -> List[str]:
    """Candidate installation directories, most specific first."""
    env = os.environ if env is None else env
    home = env.get("HOME", os.path.expanduser("~"))
    data_home = env.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    data_dirs = (env.get("XDG_DATA_DIRS") or "/usr/local/share:/usr/share").split(":")
    return [os.path.join(d, "gnome-shell", "extensions", UUID)
            for d in [data_home, *data_dirs] if d]


def parse_state(info: str) -> str:
    """The ``State:`` value of ``gnome-extensions info`` output, upper case ("" if absent)."""
    for line in info.splitlines():
        key, sep, value = line.strip().partition(":")
        if sep and key.strip().lower() == "state":
            return value.strip().upper()
    return ""


def extension_status(env: Optional[Mapping[str, str]] = None, runner: Runner = _run,
                     now: Callable[[], float] = time.time) -> ExtensionStatus:
    """Collect the four facts (read-only)."""
    from systrail.ui.heartbeat import fresh_applet, heartbeat_path

    path = next((d for d in extension_dirs(env) if os.path.isdir(d)), "")
    status, out = runner(["gnome-extensions", "list", "--enabled"])
    enabled = status == 0 and UUID in out.split()
    status, out = runner(["gnome-extensions", "info", UUID])
    state = parse_state(out) if status == 0 else ""
    try:
        beat = fresh_applet(now(), heartbeat_path(env), env=env) is not None
    except (OSError, SysTrailError):
        beat = False
    return ExtensionStatus(path, enabled, state, beat)


def describe(status: ExtensionStatus) -> str:
    """One doctor line; raises :class:`SysTrailError` when the extension is broken."""
    if not status.installed:
        return tr("not installed (the SysTrail tray icons are used)")
    parts = [tr("installed: {path}", path=status.path),
             tr("enabled") if status.enabled else tr("disabled"),
             tr("state: {state}", state=status.state or tr("not loaded yet"))]
    if status.loaded:
        parts.append(tr("heartbeat fresh") if status.heartbeat else tr("no heartbeat"))
    text = ", ".join(parts)
    if status.state in BROKEN_STATES:
        raise SysTrailError(text + " — " + tr("see: journalctl --user -b -g systrail"))
    if status.loaded and not status.heartbeat:
        raise SysTrailError(text + " — " + tr("the extension does not draw the curves; the "
                                              "SysTrail tray icons are used"))
    return text


def is_gnome(env: Optional[Mapping[str, str]] = None) -> bool:
    """True in a GNOME session (``XDG_CURRENT_DESKTOP`` contains GNOME)."""
    env = os.environ if env is None else env
    return "gnome" in env.get("XDG_CURRENT_DESKTOP", "").lower()
