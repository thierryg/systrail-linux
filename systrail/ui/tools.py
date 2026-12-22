"""External programs offered on the dashboard tabs (disk cleaning, file manager, monitors...).

Each :class:`Tool` belongs to one or more *zones*, the ids of the tabs whose tool bar shows it.
Programs installed by ``install.sh`` or asked for explicitly (``always``) keep their button when
they are missing, and explain what to install; the others only appear when they are present.
Programs are started detached from SysTrail, never as root and never with a cleaning option:
the user decides in the program itself.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from dataclasses import dataclass
from typing import Callable, List, Optional, Sequence, Tuple

from systrail.i18n import N_

STORAGE = "storage-network"
CPU_MEMORY = "cpu-memory"
THERMAL_POWER = "thermal-power"
SYSTEM = "system"
LOGS = "@logs"

Which = Callable[[str], Optional[str]]


@dataclass(frozen=True)
class Tool:
    """One external program: ``~`` in ``args`` is the home directory."""

    program: str
    name: str                       # proper name, not translated
    description: str
    zones: Tuple[str, ...]
    args: Tuple[str, ...] = ()
    terminal: bool = False          # text program, needs a terminal emulator
    always: bool = False            # show the button even when it is not installed


TOOLS: Tuple[Tool, ...] = (
    Tool("baobab", "Baobab", N_("Disk usage analyzer"), (STORAGE,), always=True),
    Tool("nautilus", "Nautilus", N_("File manager"), (STORAGE,), ("--new-window", "~"),
         always=True),
    Tool("ncdu", "ncdu", N_("Disk usage analyzer in a terminal (home directory)"), (STORAGE,),
         ("~",), terminal=True, always=True),
    Tool("bleachbit", "BleachBit", N_("Disk cleaner"), (STORAGE,), always=True),
    Tool("gnome-disks", "GNOME Disks", N_("Disk management"), (STORAGE,)),
    Tool("htop", "htop", N_("Process viewer in a terminal"), (CPU_MEMORY, SYSTEM),
         terminal=True),
    Tool("nvtop", "nvtop", N_("GPU monitor in a terminal"), (CPU_MEMORY,), terminal=True),
    Tool("gnome-system-monitor", "GNOME System Monitor", N_("System monitor"),
         (CPU_MEMORY, SYSTEM)),
    Tool("gnome-power-statistics", "GNOME Power Statistics", N_("Power statistics"),
         (THERMAL_POWER,)),
    Tool("gnome-logs", "GNOME Logs", N_("Journal viewer"), (LOGS,)),
)

#: Terminal emulators in order of preference, with the option that precedes the command.
TERMINALS: Tuple[Tuple[str, str], ...] = (
    ("x-terminal-emulator", "-e"), ("ptyxis", "--"), ("gnome-terminal", "--"), ("kgx", "--"),
    ("konsole", "-e"), ("xfce4-terminal", "-x"), ("lxterminal", "-e"), ("xterm", "-e"),
)


class NoTerminalError(Exception):
    """A text program was requested but no known terminal emulator is installed."""


def tools_for(zone: str, which: Which = shutil.which) -> List[Tool]:
    """The tools to show in ``zone`` on this machine."""
    return [t for t in TOOLS if zone in t.zones and (t.always or which(t.program))]


def command_for(tool: Tool, which: Which = shutil.which) -> List[str]:
    """Command line of ``tool``.

    Raises:
        FileNotFoundError: The program is not installed.
        NoTerminalError: It needs a terminal emulator and none was found.
    """
    if which(tool.program) is None:
        raise FileNotFoundError(tool.program)
    command = [tool.program, *(os.path.expanduser(arg) for arg in tool.args)]
    if not tool.terminal:
        return command
    for terminal, option in TERMINALS:
        if which(terminal):
            return [terminal, option, *command]
    raise NoTerminalError(tool.program)


def start_detached(command: Sequence[str]) -> None:
    """Start ``command`` in its own session, so that it outlives SysTrail."""
    process = subprocess.Popen(list(command), stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                               start_new_session=True)
    # Collect the exit status, otherwise a closed tool stays a zombie while SysTrail runs.
    threading.Thread(target=process.wait, name="systrail-tool", daemon=True).start()
