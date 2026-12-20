"""Log record value object and syslog priority vocabulary.

A :class:`LogRecord` is the normalized form of one line of the kernel ring buffer, the systemd
journal or a classic syslog text file. Every source converts its native format into this
immutable object, so the follower, the buffer and the UI never depend on where a line came from.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

#: Syslog severity names indexed by level (RFC 5424, section 6.2.1).
PRIORITY_NAMES = ("emerg", "alert", "crit", "err", "warning", "notice", "info", "debug")

#: Priority used when a source does not provide one.
DEFAULT_PRIORITY = 6

#: Record kinds (``LogRecord.source`` / ``LogSource.kind``).
KIND_KERNEL = "kernel"
KIND_SYSLOG = "syslog"
KINDS = (KIND_KERNEL, KIND_SYSLOG)


def clamp_priority(value: object, default: int = DEFAULT_PRIORITY) -> int:
    """Convert ``value`` to a valid syslog level (0..7), or return ``default``.

    Values above 7 are reduced with ``& 7`` because some producers send the full PRI field
    (``facility * 8 + severity``) instead of the severity alone.
    """
    try:
        number = int(str(value).strip())
    except (TypeError, ValueError):
        return default
    if number < 0:
        return default
    return number & 7


def priority_name(priority: int) -> str:
    """Return the short name of a syslog level (``3`` -> ``"err"``); unknown -> ``"info"``."""
    if 0 <= priority < len(PRIORITY_NAMES):
        return PRIORITY_NAMES[priority]
    return PRIORITY_NAMES[DEFAULT_PRIORITY]


@dataclass(frozen=True)
class LogRecord:
    """One normalized log line.

    Attributes:
        timestamp: Wall-clock time of the event, in seconds since the epoch.
        source: Record kind, ``"kernel"`` or ``"syslog"``.
        priority: Syslog level, 0 (emerg) to 7 (debug); 6 (info) when unknown.
        identifier: Program name (``SYSLOG_IDENTIFIER``); ``"kernel"`` for kernel messages.
        message: The message text, without trailing newline.
        pid: Process identifier of the emitter, when known.
        host: Host name of the emitter, when known.
    """

    timestamp: float
    source: str
    priority: int
    identifier: str
    message: str
    pid: Optional[int] = None
    host: str = ""

    @property
    def priority_name(self) -> str:
        """Short syslog name of :attr:`priority` (``"err"``, ``"warning"``...)."""
        return priority_name(self.priority)

    def matches_text(self, needle: str) -> bool:
        """Case-insensitive substring search in the identifier and the message."""
        needle = needle.lower()
        return needle in self.message.lower() or needle in self.identifier.lower()
