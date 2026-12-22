"""Discovery of the text log files present under ``/var/log`` and raw line follower.

:func:`discover_log_files` lists what exists on *this* machine (names differ between
distributions): the main logs first (:data:`MAIN_LOGS`), then every other ``*.log`` file of
``/var/log`` and of its direct subdirectories. Rotated, compressed and binary files are left
out. Files this user cannot read are listed too, with ``readable=False``, so that the UI can
explain why instead of hiding them.

:class:`RawFileSource` follows one of them like ``tail -F`` and keeps each line exactly as
written: unlike syslog, files such as ``dpkg.log`` or ``Xorg.0.log`` have no common format.
"""

from __future__ import annotations

import grp
import os
import re
import stat
from dataclasses import dataclass
from typing import Dict, List, Optional

from systrail.collectors.base import SysFS
from systrail.logs.model import LogRecord
from systrail.logs.parsing import parse_syslog_line
from systrail.logs.sources import FileTailSource

LOG_DIR = "/var/log"

#: Main system logs of the supported distributions, in display order (relative to LOG_DIR).
MAIN_LOGS = ("syslog", "messages", "kern.log", "kern", "auth.log", "secure", "daemon.log",
             "user.log", "cron.log", "cron", "mail.log", "maillog", "debug", "dmesg",
             "boot.log", "audit/audit.log")

_ROTATED = re.compile(r"(?:[.-]\d+|\.old)(?:\.log)?$")
#: ``Xorg.0.log`` looks rotated but is the live log of display 0.
_XORG = re.compile(r"^Xorg\.\d+\.log$")


@dataclass(frozen=True)
class LogFile:
    """One log file: ``path``, ``label`` (relative to the log directory) and access."""

    path: str
    label: str
    readable: bool
    group: str = ""                 # group allowed to read the file, "" when only its owner can


def _is_log_name(name: str) -> bool:
    if _XORG.match(name):
        return True
    return name.endswith(".log") and not _ROTATED.search(name)


def _describe(fs: SysFS, path: str, label: str) -> Optional[LogFile]:
    real = fs.path(path)
    try:
        info = os.stat(real)
    except OSError:                 # vanished, dangling link or closed directory
        return None
    if not stat.S_ISREG(info.st_mode):
        return None
    group = ""
    if info.st_mode & stat.S_IRGRP:
        try:
            group = grp.getgrgid(info.st_gid).gr_name
        except KeyError:
            group = str(info.st_gid)
    return LogFile(path, label, os.access(real, os.R_OK), group)


def discover_log_files(fs: Optional[SysFS] = None, log_dir: str = LOG_DIR) -> List[LogFile]:
    """The log files present in ``log_dir``: main logs first, then the others by name."""
    fs = fs or SysFS()
    labels: Dict[str, None] = dict.fromkeys(MAIN_LOGS)
    others: List[str] = []
    for name in fs.listdir(log_dir):
        if _is_log_name(name):
            others.append(name)
        elif fs.isdir(f"{log_dir}/{name}"):
            others.extend(f"{name}/{child}" for child in fs.listdir(f"{log_dir}/{name}")
                          if _is_log_name(child))
    labels.update(dict.fromkeys(sorted(others, key=str.lower)))
    found = (_describe(fs, f"{log_dir}/{label}", label) for label in labels)
    return [item for item in found if item is not None]


class RawFileSource(FileTailSource):
    """``tail -F`` of any text file: whole line as message, priority guessed from the line."""

    def _parse(self, line: str) -> Optional[LogRecord]:
        record = parse_syslog_line(line, self.kind, self.now())
        if record is None:
            return None
        text = "".join(c if c.isprintable() or c == "\t" else " " for c in line.rstrip("\r\n"))
        return LogRecord(record.timestamp, self.kind, record.priority, "", text)
