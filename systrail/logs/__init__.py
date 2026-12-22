"""Kernel log and syslog: sources, live follower and in-memory buffer.

Typical use (the composition root of the tray)::

    setup = setup_log_sources(config.logs)
    buffer = LogBuffer(config.logs.max_lines)
    follower = LogFollower(setup.sources, buffer.append, on_error=show_error,
                           backlog=config.logs.backlog)
    follower.start()
    ...
    follower.stop()
"""

from __future__ import annotations

from systrail.logs.buffer import LogBuffer, LogFilter
from systrail.logs.factory import LogSetup, SourceList, create_log_sources, setup_log_sources
from systrail.logs.files import LogFile, RawFileSource, discover_log_files
from systrail.logs.follower import LogFollower
from systrail.logs.model import PRIORITY_NAMES, LogRecord, priority_name
from systrail.logs.sources import (LOG_SOURCES, FileTailSource, JournalSource, KmsgSource,
                                   LogSource)

__all__ = [
    "PRIORITY_NAMES", "LogRecord", "priority_name", "LogSource", "LOG_SOURCES", "JournalSource",
    "FileTailSource", "KmsgSource", "LogSetup", "SourceList", "setup_log_sources",
    "create_log_sources", "LogFollower", "LogBuffer", "LogFilter",
    "LogFile", "RawFileSource", "discover_log_files",
]
