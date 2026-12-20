"""Collector framework: filesystem/command abstractions and the Collector base class.

Collectors never touch ``/proc``, ``/sys`` or ``subprocess`` directly: they go through
:class:`SysFS` and :class:`CommandRunner`, which are injected. Unit tests build a fake root
directory (``tests/fixtures/...``) and a fake runner, so every collector is tested against
recorded real-world files without root privileges or specific hardware.
"""

from __future__ import annotations

import abc
import glob as _glob
import logging
import os
import shutil
import subprocess
from typing import ClassVar, Dict, List, Mapping, Optional, Sequence, Tuple

from systrail.core.catalog import get_spec
from systrail.core.clock import Clock, SystemClock
from systrail.core.model import MetricSpec, Sample
from systrail.core.registry import Registry
from systrail.errors import CollectorError, CommandError

log = logging.getLogger(__name__)


class SysFS:
    """Read-only access to a Linux filesystem tree rooted at ``root`` (``/`` in production).

    Paths are always given as absolute Linux paths (``/proc/stat``); they are re-rooted under
    ``root``. Methods raising ``OSError`` are wrapped by :meth:`Collector.collect`.
    """

    def __init__(self, root: str = "/") -> None:
        self.root = os.path.abspath(root)

    def path(self, linux_path: str) -> str:
        if self.root == "/":
            return linux_path
        return os.path.join(self.root, linux_path.lstrip("/"))

    def exists(self, linux_path: str) -> bool:
        return os.path.exists(self.path(linux_path))

    def isdir(self, linux_path: str) -> bool:
        return os.path.isdir(self.path(linux_path))

    def read_text(self, linux_path: str) -> str:
        with open(self.path(linux_path), "r", encoding="utf-8", errors="replace") as handle:
            return handle.read()

    def read_optional(self, linux_path: str, default: Optional[str] = None) -> Optional[str]:
        """Return the stripped content, or ``default`` if the file is missing or unreadable."""
        try:
            return self.read_text(linux_path).strip()
        except OSError:
            return default

    def read_int(self, linux_path: str, default: Optional[int] = None) -> Optional[int]:
        text = self.read_optional(linux_path)
        if text is None:
            return default
        try:
            return int(text.split()[0])
        except (ValueError, IndexError):
            return default

    def read_lines(self, linux_path: str) -> List[str]:
        return self.read_text(linux_path).splitlines()

    def listdir(self, linux_path: str) -> List[str]:
        """Sorted entries of a directory, or ``[]`` if it does not exist."""
        try:
            return sorted(os.listdir(self.path(linux_path)))
        except OSError:
            return []

    def glob(self, pattern: str) -> List[str]:
        """Glob a Linux path pattern; results are returned as Linux paths (without ``root``)."""
        matches = sorted(_glob.glob(self.path(pattern)))
        if self.root == "/":
            return matches
        return ["/" + os.path.relpath(m, self.root) for m in matches]

    def realpath(self, linux_path: str) -> str:
        real = os.path.realpath(self.path(linux_path))
        if self.root == "/":
            return real
        return "/" + os.path.relpath(real, self.root)

    def statvfs(self, linux_path: str) -> os.statvfs_result:
        return os.statvfs(self.path(linux_path))


class CommandRunner:
    """Runs external tools with a timeout; injectable so tests can replay recorded output."""

    def which(self, program: str) -> Optional[str]:
        return shutil.which(program)

    def run(self, args: Sequence[str], timeout: float = 5.0) -> str:
        """Return the standard output of ``args``; raise :class:`CommandError` on any failure."""
        if not args:
            raise CommandError("empty command")
        if self.which(args[0]) is None:
            raise CommandError(f"{args[0]}: command not found")
        try:
            completed = subprocess.run(list(args), capture_output=True, text=True,
                                       timeout=timeout, check=False,
                                       env={**os.environ, "LC_ALL": "C"})
        except subprocess.TimeoutExpired:
            raise CommandError(f"{args[0]}: timed out after {timeout:g} s") from None
        except OSError as exc:
            raise CommandError(f"{args[0]}: {exc.strerror or exc}") from None
        if completed.returncode != 0:
            detail = (completed.stderr or completed.stdout).strip().splitlines()[:1]
            raise CommandError(f"{args[0]}: exit status {completed.returncode}"
                               + (f" ({detail[0]})" if detail else ""))
        return completed.stdout


class FakeRunner(CommandRunner):
    """Test double: maps a command (tuple of arguments, or its program name) to recorded output.

    A value that is an exception instance is raised instead of returned.
    """

    def __init__(self, outputs: Optional[Mapping[object, object]] = None) -> None:
        self.outputs: Dict[object, object] = dict(outputs or {})
        self.calls: List[Tuple[str, ...]] = []

    def which(self, program: str) -> Optional[str]:
        known = {k if isinstance(k, str) else k[0] for k in self.outputs}
        return f"/usr/bin/{program}" if program in known else None

    def run(self, args: Sequence[str], timeout: float = 5.0) -> str:
        key = tuple(args)
        self.calls.append(key)
        value = self.outputs.get(key, self.outputs.get(key[0]) if key else None)
        if value is None:
            raise CommandError(f"{key[0] if key else '?'}: command not found")
        if isinstance(value, BaseException):
            raise value
        return str(value)


class RateCounter:
    """Turns monotonically increasing kernel counters into per-second rates.

    The first update of a counter returns None (no previous value). A counter that decreases
    (overflow, device removed and re-added, counter reset) restarts without producing a bogus
    negative or huge rate.
    """

    def __init__(self) -> None:
        self._last: Dict[str, Tuple[float, float]] = {}

    def update(self, name: str, value: float, now: float) -> Optional[float]:
        previous = self._last.get(name)
        self._last[name] = (value, now)
        if previous is None:
            return None
        last_value, last_time = previous
        elapsed = now - last_time
        if elapsed <= 0 or value < last_value:
            return None
        return (value - last_value) / elapsed

    def forget(self, name: str) -> None:
        self._last.pop(name, None)

    def names(self) -> List[str]:
        return list(self._last)


class Collector(abc.ABC):
    """Base class of metric collectors (Template Method + Strategy).

    Subclasses declare ``name`` and ``keys`` (catalog keys they produce) and implement
    :meth:`_collect`. :meth:`collect` wraps it and converts low-level failures (``OSError``,
    ``ValueError``, :class:`CommandError`...) into :class:`CollectorError`. Collectors measuring
    rates return no sample for a key on the first call (they need two readings).
    """

    name: ClassVar[str] = ""
    keys: ClassVar[Tuple[str, ...]] = ()

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 clock: Optional[Clock] = None) -> None:
        self.fs = fs or SysFS()
        self.runner = runner or CommandRunner()
        self.clock = clock or SystemClock()

    def specs(self) -> List[MetricSpec]:
        return [get_spec(key) for key in self.keys]

    def available(self) -> bool:
        """Whether this machine can provide at least one of the keys (default: yes)."""
        return True

    def collect(self, now: float) -> List[Sample]:
        """Return the current samples; raise :class:`CollectorError` on failure."""
        try:
            return list(self._collect(now))
        except CollectorError:
            raise
        except (OSError, ValueError, IndexError, KeyError, CommandError) as exc:
            raise CollectorError(self.name, f"{type(exc).__name__}: {exc}") from exc

    @abc.abstractmethod
    def _collect(self, now: float) -> List[Sample]:
        """Read the sources and build samples (implemented by each collector)."""

    def sample(self, key: str, value: float, now: float,
               details: Optional[Mapping[str, float]] = None) -> Sample:
        """Helper building a :class:`Sample`, checking that ``key`` is declared."""
        if key not in self.keys:
            raise CollectorError(self.name, f"undeclared metric key {key!r}")
        return Sample(key, float(value), now, dict(details or {}))


COLLECTORS: "Registry[Collector]" = Registry("collector")


def build_collectors(fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                     clock: Optional[Clock] = None, only_available: bool = True) -> List[Collector]:
    """Instantiate every registered collector (Factory), keeping the available ones."""
    import systrail.collectors  # noqa: F401  - importing the package registers the collectors

    fs = fs or SysFS()
    runner = runner or CommandRunner()
    result: List[Collector] = []
    for name, cls in COLLECTORS.items():
        try:
            collector = cls(fs=fs, runner=runner, clock=clock)
            if not only_available or collector.available():
                result.append(collector)
        except Exception:  # noqa: BLE001 - one broken plug-in must not block the others
            log.exception("cannot initialize collector %s", name)
    return result
