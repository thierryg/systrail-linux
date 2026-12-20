"""Bounded, thread-safe store of recent log records, with filtering for the log viewer."""

from __future__ import annotations

import collections
import re
import threading
from dataclasses import dataclass, field
from typing import Deque, FrozenSet, Iterable, List, Optional, Pattern

from systrail.logs.model import LogRecord


@dataclass(frozen=True)
class LogFilter:
    """Criteria applied by :meth:`LogBuffer.records` (all must match).

    Attributes:
        text: Text searched in the identifier and message (case-insensitive); empty = any.
        regex: Interpret ``text`` as a regular expression. An invalid expression falls back to
            a plain substring search (:attr:`valid` is then False) instead of raising, so that
            typing in a search box never breaks the viewer.
        max_priority: Least severe level shown (records with ``priority <= max_priority``);
            this is ``LogConfig.min_priority`` ("show up to this level").
        kinds: Record kinds shown (``"kernel"``, ``"syslog"``); empty = all.
        identifiers: Program names shown; empty = all.
    """

    text: str = ""
    regex: bool = False
    max_priority: int = 7
    kinds: FrozenSet[str] = field(default_factory=frozenset)
    identifiers: FrozenSet[str] = field(default_factory=frozenset)

    def _pattern(self) -> Optional[Pattern[str]]:
        if not (self.text and self.regex):
            return None
        try:
            return re.compile(self.text, re.IGNORECASE)
        except re.error:
            return None

    @property
    def valid(self) -> bool:
        """False when ``regex`` is set and ``text`` is not a valid regular expression."""
        return not (self.text and self.regex) or self._pattern() is not None

    def matcher(self):
        """Return a predicate ``LogRecord -> bool`` (the regex is compiled once)."""
        pattern = self._pattern()
        needle = self.text.lower()
        kinds, identifiers, max_priority = self.kinds, self.identifiers, self.max_priority

        def match(record: LogRecord) -> bool:
            if record.priority > max_priority:
                return False
            if kinds and record.source not in kinds:
                return False
            if identifiers and record.identifier not in identifiers:
                return False
            if pattern is not None:
                return bool(pattern.search(record.message) or pattern.search(record.identifier))
            if needle:
                return needle in record.message.lower() or needle in record.identifier.lower()
            return True

        return match

    def __call__(self, record: LogRecord) -> bool:
        return self.matcher()(record)


class LogBuffer:
    """Ring buffer of the last ``max_lines`` records, safe to fill from several threads.

    :meth:`append` has the ``on_record`` signature of :class:`~systrail.logs.follower.LogFollower`
    and can be passed directly as its callback. :attr:`generation` increases at every change so
    that a viewer polling the buffer knows when to refresh.
    """

    def __init__(self, max_lines: int = 5000) -> None:
        if max_lines <= 0:
            raise ValueError("max_lines must be positive")
        self._records: Deque[LogRecord] = collections.deque(maxlen=max_lines)
        self._lock = threading.Lock()
        self.generation = 0
        self.total = 0                      # records ever appended (including evicted ones)

    @property
    def max_lines(self) -> int:
        """Capacity of the buffer."""
        return self._records.maxlen or 0

    def resize(self, max_lines: int) -> None:
        """Change the capacity, keeping the most recent records."""
        if max_lines <= 0:
            raise ValueError("max_lines must be positive")
        with self._lock:
            self._records = collections.deque(self._records, maxlen=max_lines)
            self.generation += 1

    def append(self, record: LogRecord) -> None:
        """Add one record (oldest records are evicted when full)."""
        with self._lock:
            self._records.append(record)
            self.total += 1
            self.generation += 1

    def extend(self, records: Iterable[LogRecord]) -> None:
        """Add several records at once."""
        with self._lock:
            before = len(self._records)
            items = list(records)
            self._records.extend(items)
            self.total += len(items)
            if items or before != len(self._records):
                self.generation += 1

    def clear(self) -> None:
        """Remove every record."""
        with self._lock:
            self._records.clear()
            self.generation += 1

    def records(self, flt: Optional[LogFilter] = None, limit: Optional[int] = None) -> List[LogRecord]:
        """Return a snapshot of the records (oldest first), optionally filtered and limited
        to the ``limit`` most recent matches."""
        with self._lock:
            snapshot = list(self._records)
        if flt is not None:
            match = flt.matcher()
            snapshot = [record for record in snapshot if match(record)]
        if limit is not None:
            snapshot = snapshot[-limit:] if limit > 0 else []
        return snapshot

    def identifiers(self) -> List[str]:
        """Sorted distinct program names present in the buffer (for a filter combo box)."""
        with self._lock:
            return sorted({record.identifier for record in self._records if record.identifier})

    def __len__(self) -> int:
        with self._lock:
            return len(self._records)
