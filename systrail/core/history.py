"""Bounded in-memory history of samples, used to draw graphs and sparklines."""

from __future__ import annotations

import threading
from collections import deque
from typing import Deque, Dict, Iterable, List, Mapping, Optional

from systrail.core.model import Sample


class History:
    """Per-metric ring buffers of the last ``size`` samples (thread-safe)."""

    def __init__(self, size: int = 120) -> None:
        if size < 2:
            raise ValueError("history size must be at least 2")
        self._size = size
        self._series: Dict[str, Deque[Sample]] = {}
        self._lock = threading.Lock()

    @property
    def size(self) -> int:
        return self._size

    def resize(self, size: int) -> None:
        if size < 2:
            raise ValueError("history size must be at least 2")
        with self._lock:
            self._size = size
            self._series = {k: deque(v, maxlen=size) for k, v in self._series.items()}

    def extend(self, samples: Iterable[Sample]) -> None:
        with self._lock:
            for sample in samples:
                series = self._series.get(sample.key)
                if series is None:
                    series = self._series[sample.key] = deque(maxlen=self._size)
                series.append(sample)

    def add_poll(self, samples: Mapping[str, Sample]) -> None:
        self.extend(samples.values())

    def values(self, key: str) -> List[float]:
        with self._lock:
            return [s.value for s in self._series.get(key, ())]

    def samples(self, key: str) -> List[Sample]:
        with self._lock:
            return list(self._series.get(key, ()))

    def latest(self, key: str) -> Optional[Sample]:
        with self._lock:
            series = self._series.get(key)
            return series[-1] if series else None

    def keys(self) -> List[str]:
        with self._lock:
            return list(self._series)

    def clear(self) -> None:
        with self._lock:
            self._series.clear()
