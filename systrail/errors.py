"""Exception hierarchy.

Every error raised on purpose by SysTrail derives from :class:`SysTrailError`, so callers (the
CLI, the tray) can report it cleanly and keep running, while programming errors still surface as
ordinary Python exceptions.
"""

from __future__ import annotations


class SysTrailError(Exception):
    """Base class of all SysTrail errors."""


class ConfigError(SysTrailError):
    """The configuration file cannot be read, parsed or written."""


class CollectorError(SysTrailError):
    """A metric collector failed to read its source (missing file, parse error, tool failure)."""

    def __init__(self, collector: str, message: str) -> None:
        super().__init__(f"{collector}: {message}")
        self.collector = collector


class CommandError(SysTrailError):
    """An external command failed, timed out or is not installed."""


class InventoryError(SysTrailError):
    """The hardware/OS inventory could not be built or exported."""


class LogSourceError(SysTrailError):
    """A log source (journal, file, /dev/kmsg) cannot be opened or followed."""


class AlertError(SysTrailError):
    """An alert action (notification, beep, voice) failed."""


class TTSError(AlertError):
    """A text-to-speech engine is unavailable or failed to synthesize speech."""


class PlatformError(SysTrailError):
    """The platform (distribution, desktop, display server) cannot be determined."""
