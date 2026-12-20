"""Factory deciding which log sources to read on this machine.

Decision table (``LogConfig.source``):

==========  ==================================================================================
``auto``    journal when ``journalctl`` exists *and* this user can read the journal (probed
            with ``journalctl -n 1 -q``); otherwise text files, then ``/dev/kmsg`` for the
            kernel log.
``journal`` journal only; a problem is reported when it cannot be read.
``files``   text files only: ``kernel_files`` then ``/dev/kmsg`` for the kernel log, the
            first readable of ``files`` (``/var/log/syslog``, ``/var/log/messages``) for syslog.
==========  ==================================================================================

The result is a :class:`LogSetup`: the sources to follow plus a list of translated, user-facing
``problems`` explaining what could not be opened and how to fix it (for example joining the
``adm`` or ``systemd-journal`` group). :func:`create_log_sources` keeps the simple contract of
returning a list; the list it returns is a :class:`SourceList` that also carries ``problems``.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import List, Optional

from systrail.collectors.base import CommandRunner, SysFS
from systrail.config.schema import LogConfig
from systrail.i18n import tr
from systrail.logs.model import KIND_KERNEL, KIND_SYSLOG
from systrail.logs.sources import (FileTailSource, JournalSource, KmsgSource, LogSource,
                                   PopenFactory, readable_file)

log = logging.getLogger(__name__)


class SourceList(List[LogSource]):
    """A list of sources that also carries the user-facing ``problems`` found while building it."""

    def __init__(self, sources: Optional[List[LogSource]] = None,
                 problems: Optional[List[str]] = None) -> None:
        super().__init__(sources or [])
        self.problems: List[str] = list(problems or [])


@dataclass
class LogSetup:
    """Outcome of the source selection.

    Attributes:
        sources: Sources to follow (possibly empty).
        problems: Translated explanations of what could not be read, shown by the log viewer.
    """

    sources: List[LogSource] = field(default_factory=list)
    problems: List[str] = field(default_factory=list)

    @property
    def names(self) -> List[str]:
        """Names of the selected sources."""
        return [source.name for source in self.sources]


def _journal_hint() -> str:
    return tr("Add yourself to the adm or systemd-journal group to read the system log")


def setup_log_sources(config: LogConfig, fs: Optional[SysFS] = None,
                      runner: Optional[CommandRunner] = None,
                      popen: Optional[PopenFactory] = None) -> LogSetup:
    """Select the log sources according to ``config`` and what this user can read (Factory).

    Args:
        config: The ``logs`` section of the configuration.
        fs: Filesystem root (tests use a fixture tree).
        runner: Command runner used to probe and read ``journalctl``.
        popen: Process factory for the journal follow child (tests use a fake).
    """
    fs = fs or SysFS()
    runner = runner or CommandRunner()
    setup = LogSetup()
    if not (config.kernel or config.syslog):
        return setup

    use_journal = False
    if config.source in ("auto", "journal"):
        probe = JournalSource(KIND_SYSLOG, runner=runner, popen=popen)
        use_journal = probe.available()
        if not use_journal:
            if runner.which("journalctl") is None:
                if config.source == "journal":
                    setup.problems.append(tr("journalctl is not installed"))
            else:
                setup.problems.append(tr("Cannot read the systemd journal.") + " "
                                      + _journal_hint())
    if use_journal:
        if config.kernel:
            setup.sources.append(JournalSource(KIND_KERNEL, runner=runner, popen=popen))
        if config.syslog:
            setup.sources.append(JournalSource(KIND_SYSLOG, runner=runner, popen=popen,
                                               exclude_kernel=config.kernel))
        return setup
    if config.source == "journal":
        return setup

    # Text files (and /dev/kmsg) fallback.
    if config.kernel:
        path = readable_file(fs, config.kernel_files)
        if path is not None:
            setup.sources.append(FileTailSource(path, KIND_KERNEL, fs=fs))
        else:
            kmsg = KmsgSource(fs=fs)
            if kmsg.available():
                setup.sources.append(kmsg)
            else:
                setup.problems.append(tr("Cannot read the kernel log.") + " " + _journal_hint())
    if config.syslog:
        path = readable_file(fs, config.files)
        if path is not None:
            setup.sources.append(FileTailSource(path, KIND_SYSLOG, fs=fs))
        else:
            existing = [p for p in config.files if fs.exists(p)]
            if existing:
                setup.problems.append(tr("Cannot read {path}.", path=existing[0]) + " "
                                      + _journal_hint())
            else:
                setup.problems.append(tr("No syslog file found"))
    for problem in setup.problems:
        log.info("log sources: %s", problem)
    return setup


def create_log_sources(config: LogConfig, fs: Optional[SysFS] = None,
                       runner: Optional[CommandRunner] = None,
                       popen: Optional[PopenFactory] = None) -> SourceList:
    """Contract entry point: like :func:`setup_log_sources` but returns a :class:`SourceList`."""
    setup = setup_log_sources(config, fs=fs, runner=runner, popen=popen)
    return SourceList(setup.sources, setup.problems)
