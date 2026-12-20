"""Live follower of several log sources (one daemon thread per source, Observer callbacks).

Each thread first delivers the source backlog, then follows it. When a source fails (journalctl
killed, file unreadable...), ``on_error`` is called and the source is restarted after an
exponential backoff (1 s, 2 s, 4 s ... up to 30 s); the backoff returns to its initial value as
soon as the restarted source delivers a record. :meth:`LogFollower.stop` sets a shared event
that every source honors within about half a second, then joins the threads.

Callbacks run in the source threads: GUI code must marshal them to its own thread (the Qt UI
uses a queued signal).
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Dict, List, Optional, Sequence

from systrail.errors import LogSourceError
from systrail.logs.model import LogRecord
from systrail.logs.sources import LogSource

log = logging.getLogger(__name__)

RecordCallback = Callable[[LogRecord], None]
ErrorCallback = Callable[[str, str], None]


class LogFollower:
    """Follows log sources in background threads and forwards records to callbacks.

    Args:
        sources: Sources to follow.
        on_record: Called with every record (backlog first, then live records).
        on_error: Called with ``(source_name, message)`` when a source fails.
        backlog: Number of past records requested from each source at start.
        initial_backoff: First restart delay after a failure, in seconds.
        max_backoff: Upper bound of the restart delay, in seconds.
    """

    def __init__(self, sources: Sequence[LogSource], on_record: RecordCallback,
                 on_error: Optional[ErrorCallback] = None, backlog: int = 200,
                 initial_backoff: float = 1.0, max_backoff: float = 30.0) -> None:
        self.sources = list(sources)
        self.on_record = on_record
        self.on_error = on_error
        self.backlog = max(0, int(backlog))
        self.initial_backoff = initial_backoff
        self.max_backoff = max_backoff
        self._stop = threading.Event()
        self._threads: List[threading.Thread] = []
        self._lock = threading.Lock()
        #: Number of (re)starts of the follow phase per source name (diagnostics, tests).
        self.restarts: Dict[str, int] = {}

    @property
    def running(self) -> bool:
        """True while at least one source thread is alive."""
        return any(thread.is_alive() for thread in self._threads)

    def start(self) -> None:
        """Start one daemon thread per source (no-op if already running)."""
        with self._lock:
            if self.running:
                return
            self._stop.clear()
            self._threads = []
            for source in self.sources:
                thread = threading.Thread(target=self._run, args=(source,),
                                          name=f"systrail-log-{source.name}", daemon=True)
                self._threads.append(thread)
                thread.start()

    def stop(self, timeout: float = 5.0) -> None:
        """Ask every source to stop and join the threads within ``timeout`` seconds overall."""
        self._stop.set()
        deadline = time.monotonic() + timeout
        with self._lock:
            for thread in self._threads:
                remaining = max(0.0, deadline - time.monotonic())
                thread.join(remaining)
                if thread.is_alive():
                    log.warning("log thread %s did not stop within %.1f s", thread.name, timeout)

    # -- internals -------------------------------------------------------------------------------
    def _emit(self, record: LogRecord) -> None:
        try:
            self.on_record(record)
        except Exception:  # noqa: BLE001 - isolation boundary: a bad callback must not kill the source
            log.exception("log record callback failed")

    def _report(self, source: LogSource, message: str) -> None:
        log.warning("log source %s: %s", source.name, message)
        if self.on_error is not None:
            try:
                self.on_error(source.name, message)
            except Exception:  # noqa: BLE001 - isolation boundary
                log.exception("log error callback failed")

    def _run(self, source: LogSource) -> None:
        delay = self.initial_backoff
        if self.backlog:
            try:
                for record in source.backlog(self.backlog):
                    if self._stop.is_set():
                        return
                    self._emit(record)
            except LogSourceError as exc:
                self._report(source, str(exc))
            except Exception as exc:  # noqa: BLE001 - isolation boundary per source thread
                log.exception("log source %s backlog crashed", source.name)
                self._report(source, f"{type(exc).__name__}: {exc}")
        while not self._stop.is_set():
            self.restarts[source.name] = self.restarts.get(source.name, 0) + 1
            delivered = False
            try:
                for record in source.follow(self._stop):
                    delivered = True
                    self._emit(record)
                if self._stop.is_set():
                    return
                self._report(source, "the source ended unexpectedly")
            except LogSourceError as exc:
                self._report(source, str(exc))
            except Exception as exc:  # noqa: BLE001 - isolation boundary per source thread
                log.exception("log source %s crashed", source.name)
                self._report(source, f"{type(exc).__name__}: {exc}")
            if delivered:
                delay = self.initial_backoff
            if self._stop.wait(delay):
                return
            delay = min(delay * 2, self.max_backoff)
