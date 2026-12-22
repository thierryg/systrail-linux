"""Log sources (Strategy pattern): systemd journal, syslog text files and ``/dev/kmsg``.

Every source implements the same small interface, :class:`LogSource`:

* :meth:`LogSource.available` - cheap check that the source can be read by this user;
* :meth:`LogSource.backlog` - the last ``n`` records, read once;
* :meth:`LogSource.follow` - a blocking generator of new records that returns within about
  half a second after the ``stop`` event is set.

Sources remember where the backlog ended (journal cursor, file offset, kmsg sequence number),
so that :meth:`follow` continues exactly there: no line is lost or duplicated between the two
phases, and a source restarted by :class:`~systrail.logs.follower.LogFollower` after a crash
resumes where it stopped.

Classes register themselves in :data:`LOG_SOURCES` (Registry pattern) so that the factory
(:mod:`systrail.logs.factory`) builds them by name.
"""

from __future__ import annotations

import abc
import collections
import errno
import json
import logging
import os
import selectors
import subprocess
import threading
import time
from typing import (IO, Any, Callable, Deque, Iterator, List, Optional, Sequence,
                    Tuple)

from systrail.collectors.base import CommandRunner, SysFS
from systrail.core.registry import Registry
from systrail.errors import CommandError, LogSourceError
from systrail.logs.model import KIND_KERNEL, KIND_SYSLOG, LogRecord
from systrail.logs.parsing import (parse_journal_entry, parse_kmsg_line, parse_syslog_line,
                                   read_boot_time)

log = logging.getLogger(__name__)

#: How long a ``follow`` loop waits for data before checking the stop event again (seconds).
POLL_INTERVAL = 0.25

#: Factory used to start child processes; same signature as :class:`subprocess.Popen`.
PopenFactory = Callable[..., Any]


class LogSource(abc.ABC):
    """Abstract log source (Strategy).

    Attributes:
        name: Unique, human-readable identifier (``"journal-kernel"``, ``"file:/var/log/syslog"``,
            ``"kmsg"``), used in error messages and in the UI.
        kind: ``"kernel"`` or ``"syslog"``; copied into every :class:`LogRecord` produced.
    """

    name: str = ""
    kind: str = KIND_SYSLOG

    @abc.abstractmethod
    def available(self) -> bool:
        """Return True when this user can read the source on this machine."""

    @abc.abstractmethod
    def backlog(self, lines: int) -> List[LogRecord]:
        """Return up to ``lines`` most recent records, oldest first.

        Raises:
            LogSourceError: the source cannot be read.
        """

    @abc.abstractmethod
    def follow(self, stop: threading.Event) -> Iterator[LogRecord]:
        """Yield new records as they are written, until ``stop`` is set.

        Raises:
            LogSourceError: the source failed (the follower restarts it with a backoff).
        """

    def __repr__(self) -> str:
        return f"{type(self).__name__}({self.name!r})"


LOG_SOURCES: "Registry[LogSource]" = Registry("log source")


# --- systemd journal ------------------------------------------------------------------------
@LOG_SOURCES.register("journal")
class JournalSource(LogSource):
    """systemd journal read through ``journalctl -o json`` (kernel ring or whole journal).

    ``kind="kernel"`` uses ``journalctl -k`` (kernel transport, current boot). ``kind="syslog"``
    reads the whole journal and, when ``exclude_kernel`` is True (the default), drops kernel
    transport entries so that they do not appear twice when both sources are enabled.

    The backlog is read with the injected :class:`CommandRunner`; the follow phase starts a
    long-lived ``journalctl -f`` child through the injected ``popen`` factory and multiplexes its
    standard output with a selector, so that :meth:`follow` notices the stop request within
    :data:`POLL_INTERVAL` seconds even when no line arrives. The child is always terminated and
    reaped (terminate, wait, kill, wait): no zombie survives a stop or a crash.
    """

    def __init__(self, kind: str = KIND_SYSLOG, runner: Optional[CommandRunner] = None,
                 popen: Optional[PopenFactory] = None, exclude_kernel: bool = True,
                 program: str = "journalctl", poll_interval: float = POLL_INTERVAL) -> None:
        if kind not in (KIND_KERNEL, KIND_SYSLOG):
            raise ValueError(f"invalid log kind {kind!r}")
        self.kind = kind
        self.name = f"journal-{kind}"
        self.runner = runner or CommandRunner()
        self.popen = popen or subprocess.Popen
        self.exclude_kernel = exclude_kernel and kind == KIND_SYSLOG
        self.program = program
        self.poll_interval = poll_interval
        self.cursor: Optional[str] = None
        self.process: Optional[Any] = None

    # -- helpers -------------------------------------------------------------------------------
    def base_args(self) -> List[str]:
        """Common ``journalctl`` arguments for this source."""
        args = [self.program, "-o", "json", "--no-pager", "-q"]
        if self.kind == KIND_KERNEL:
            args.append("-k")
        return args

    def follow_args(self) -> List[str]:
        """Arguments of the follow child: resume after the last cursor seen, else from now."""
        args = self.base_args() + ["-f"]
        if self.cursor:
            args.append(f"--after-cursor={self.cursor}")
        else:
            args += ["-n", "0"]
        return args

    def _convert(self, line: str) -> Optional[LogRecord]:
        """Parse one JSON line, remembering its cursor; ``None`` for skipped lines."""
        line = line.strip()
        if not line:
            return None
        try:
            entry = json.loads(line)
        except ValueError as exc:
            log.debug("%s: invalid JSON line: %s", self.name, exc)
            return None
        if not isinstance(entry, dict):
            return None
        cursor = entry.get("__CURSOR")
        if isinstance(cursor, str) and cursor:
            self.cursor = cursor
        if self.exclude_kernel and entry.get("_TRANSPORT") == "kernel":
            return None
        return parse_journal_entry(entry, self.kind)

    # -- LogSource -----------------------------------------------------------------------------
    def available(self) -> bool:
        if self.runner.which(self.program) is None:
            return False
        try:
            output = self.runner.run([self.program, "-n", "1", "-q"], timeout=5.0)
        except CommandError:
            return False
        # Without the adm/systemd-journal group, journalctl succeeds but only shows the user's
        # own journal, which is often empty: no output is treated as "cannot read".
        return bool(output.strip())

    def backlog(self, lines: int) -> List[LogRecord]:
        if lines <= 0:
            return []
        try:
            output = self.runner.run(self.base_args() + ["-n", str(int(lines))], timeout=15.0)
        except CommandError as exc:
            raise LogSourceError(f"{self.name}: {exc}") from None
        records = [r for r in (self._convert(line) for line in output.splitlines()) if r]
        return records[-lines:]

    def follow(self, stop: threading.Event) -> Iterator[LogRecord]:
        args = self.follow_args()
        try:
            process = self.popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                 stderr=subprocess.DEVNULL, close_fds=True)
        except (OSError, ValueError) as exc:
            raise LogSourceError(f"{self.name}: cannot start {self.program}: {exc}") from None
        self.process = process
        selector = selectors.DefaultSelector()
        pending = b""
        try:
            fd = process.stdout.fileno()
            selector.register(fd, selectors.EVENT_READ)
            while not stop.is_set():
                if not selector.select(timeout=self.poll_interval):
                    if process.poll() is not None:
                        raise LogSourceError(
                            f"{self.name}: {self.program} exited with status {process.returncode}")
                    continue
                try:
                    chunk = os.read(fd, 65536)
                except InterruptedError:
                    continue
                except OSError as exc:
                    raise LogSourceError(f"{self.name}: read error: {exc}") from None
                if not chunk:
                    status = process.wait(timeout=2.0) if process.poll() is None else \
                        process.returncode
                    raise LogSourceError(f"{self.name}: {self.program} exited with status {status}")
                pending += chunk
                *lines, pending = pending.split(b"\n")
                for raw in lines:
                    record = self._convert(raw.decode("utf-8", errors="replace"))
                    if record is not None:
                        yield record
                    if stop.is_set():
                        return
        except subprocess.TimeoutExpired:
            raise LogSourceError(f"{self.name}: {self.program} closed its output") from None
        finally:
            selector.close()
            terminate_process(process)
            self.process = None


def terminate_process(process: Any, timeout: float = 2.0) -> None:
    """Stop a child process and reap it: terminate, wait, then kill and wait again.

    Never raises: this runs in ``finally`` blocks.
    """
    try:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=timeout)
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("cannot stop child process: %s", exc)
    finally:
        stream = getattr(process, "stdout", None)
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass


# --- syslog text files ----------------------------------------------------------------------
@LOG_SOURCES.register("file")
class FileTailSource(LogSource):
    """``tail -F`` of a syslog text file in pure Python.

    * the backlog is read backwards from the end in blocks (no full read of a 1 GiB file);
    * the follow loop polls for growth every ``poll_interval`` seconds;
    * rotation is detected when the path points to a new inode (``logrotate`` with ``create``):
      the rest of the old file is drained, then the new file is read from its beginning;
    * truncation (``copytruncate``) is detected when the size drops below the read position;
    * a temporarily missing file (between rename and create) is waited for.

    Lines are parsed with :func:`~systrail.logs.parsing.parse_syslog_line`; an incomplete last
    line is kept until its newline arrives.
    """

    BLOCK = 65536
    #: Most bytes read back for the backlog (a file without newlines must not fill the memory).
    MAX_BACKLOG = 16 * 1024 * 1024

    def __init__(self, path: str, kind: str = KIND_SYSLOG, fs: Optional[SysFS] = None,
                 poll_interval: float = POLL_INTERVAL,
                 now: Callable[[], float] = time.time) -> None:
        if kind not in (KIND_KERNEL, KIND_SYSLOG):
            raise ValueError(f"invalid log kind {kind!r}")
        self.path = path
        self.kind = kind
        self.name = f"file:{path}"
        self.fs = fs or SysFS()
        self.poll_interval = poll_interval
        self.now = now
        self.position: Optional[Tuple[int, int]] = None      # (inode, offset) after backlog

    @property
    def real_path(self) -> str:
        """Path on the host filesystem (re-rooted by :class:`SysFS`)."""
        return self.fs.path(self.path)

    def available(self) -> bool:
        path = self.real_path
        return os.path.isfile(path) and os.access(path, os.R_OK)

    def _parse(self, line: str) -> Optional[LogRecord]:
        return parse_syslog_line(line, self.kind, self.now())

    def backlog(self, lines: int) -> List[LogRecord]:
        try:
            with open(self.real_path, "rb") as handle:
                stat = os.fstat(handle.fileno())
                end = stat.st_size
                self.position = (stat.st_ino, end)
                if lines <= 0:
                    return []
                data = b""
                offset = end
                while (offset > 0 and data.count(b"\n") <= lines
                       and len(data) < self.MAX_BACKLOG):
                    step = min(self.BLOCK, offset)
                    offset -= step
                    handle.seek(offset)
                    data = handle.read(step) + data
        except OSError as exc:
            raise LogSourceError(f"{self.name}: {exc.strerror or exc}") from None
        text_lines = data.decode("utf-8", errors="replace").split("\n")
        if offset > 0:
            text_lines = text_lines[1:]                 # first line is probably partial
        if text_lines and text_lines[-1] == "":
            text_lines.pop()
        records = [r for r in (self._parse(line) for line in text_lines[-lines:]) if r]
        return records

    def _open(self) -> Optional[IO[bytes]]:
        try:
            return open(self.real_path, "rb")
        except FileNotFoundError:
            return None
        except OSError as exc:
            raise LogSourceError(f"{self.name}: {exc.strerror or exc}") from None

    def follow(self, stop: threading.Event) -> Iterator[LogRecord]:
        handle = self._open()
        if handle is not None:
            stat = os.fstat(handle.fileno())
            if self.position is not None and self.position[0] == stat.st_ino \
                    and self.position[1] <= stat.st_size:
                handle.seek(self.position[1])
            else:
                handle.seek(0, os.SEEK_END)
        pending = b""
        try:
            while not stop.is_set():
                if handle is None:
                    handle = self._open()
                    if handle is None:
                        stop.wait(self.poll_interval)
                        continue
                chunk = handle.read(self.BLOCK)
                if chunk:
                    pending += chunk
                    *lines, pending = pending.split(b"\n")
                    self.position = (os.fstat(handle.fileno()).st_ino, handle.tell() - len(pending))
                    for raw in lines:
                        record = self._parse(raw.decode("utf-8", errors="replace"))
                        if record is not None:
                            yield record
                    continue                              # drain quickly while data flows
                # No new data: check rotation or truncation.
                current = os.fstat(handle.fileno())
                try:
                    on_disk = os.stat(self.real_path)
                except FileNotFoundError:
                    on_disk = None
                except OSError as exc:
                    raise LogSourceError(f"{self.name}: {exc.strerror or exc}") from None
                if on_disk is not None and on_disk.st_ino != current.st_ino:
                    log.debug("%s rotated, reopening", self.path)
                    if pending:
                        record = self._parse(pending.decode("utf-8", errors="replace"))
                        pending = b""
                        if record is not None:
                            yield record
                    handle.close()
                    handle = self._open()
                    self.position = None
                    continue
                if on_disk is not None and on_disk.st_size < handle.tell():
                    log.debug("%s truncated, reading from the start", self.path)
                    handle.seek(0)
                    pending = b""
                    continue
                stop.wait(self.poll_interval)
        finally:
            if handle is not None:
                handle.close()


# --- /dev/kmsg ------------------------------------------------------------------------------
@LOG_SOURCES.register("kmsg")
class KmsgSource(LogSource):
    """Kernel ring buffer read from ``/dev/kmsg`` (one record per ``read``).

    Usually reserved to root: ``kernel.dmesg_restrict=1`` makes ``open`` fail with ``EPERM`` for
    other users, in which case :meth:`available` is False. When the reader is too slow and the
    kernel overwrites unread records, ``read`` fails once with ``EPIPE``; the source logs it and
    continues with the oldest record still available.
    """

    DEVICE = "/dev/kmsg"
    RECORD_SIZE = 8192

    def __init__(self, fs: Optional[SysFS] = None, poll_interval: float = POLL_INTERVAL) -> None:
        self.kind = KIND_KERNEL
        self.name = "kmsg"
        self.fs = fs or SysFS()
        self.poll_interval = poll_interval
        self.last_seq: Optional[int] = None
        self._boot_time: Optional[float] = None

    def boot_time(self) -> float:
        """Epoch time of the boot, from ``btime`` in ``/proc/stat`` (cached)."""
        if self._boot_time is None:
            try:
                self._boot_time = read_boot_time(self.fs.read_text("/proc/stat"))
            except OSError as exc:
                raise LogSourceError(f"kmsg: cannot read /proc/stat: {exc}") from None
        return self._boot_time

    def _open(self) -> int:
        try:
            return os.open(self.fs.path(self.DEVICE), os.O_RDONLY | os.O_NONBLOCK)
        except OSError as exc:
            raise LogSourceError(f"kmsg: {exc.strerror or exc}") from None

    def available(self) -> bool:
        try:
            fd = self._open()
        except LogSourceError:
            return False
        os.close(fd)
        return True

    def _read_chunk(self, fd: int) -> Optional[bytes]:
        """One ``read``: bytes, ``b""`` at the end of a regular file, ``None`` when no data."""
        while True:
            try:
                return os.read(fd, self.RECORD_SIZE)
            except BlockingIOError:
                return None
            except InterruptedError:
                continue
            except OSError as exc:
                if exc.errno == errno.EPIPE:
                    log.info("kmsg: records were overwritten before being read, continuing")
                    continue
                raise LogSourceError(f"kmsg: read error: {exc.strerror or exc}") from None

    def _records(self, chunk: bytes) -> Iterator[Tuple[int, LogRecord]]:
        boot = self.boot_time()
        for line in chunk.decode("utf-8", errors="replace").split("\n"):
            try:
                parsed = parse_kmsg_line(line, boot)
            except LogSourceError as exc:
                log.debug("%s", exc)
                continue
            if parsed is not None:
                yield parsed

    def backlog(self, lines: int) -> List[LogRecord]:
        fd = self._open()
        kept: Deque[LogRecord] = collections.deque(maxlen=max(lines, 1))
        try:
            while True:
                chunk = self._read_chunk(fd)
                if not chunk:
                    break
                for seq, record in self._records(chunk):
                    self.last_seq = seq
                    kept.append(record)
        finally:
            os.close(fd)
        return list(kept) if lines > 0 else []

    def follow(self, stop: threading.Event) -> Iterator[LogRecord]:
        fd = self._open()
        try:
            if self.last_seq is None:
                try:
                    os.lseek(fd, 0, os.SEEK_END)
                except OSError as exc:
                    raise LogSourceError(f"kmsg: cannot seek: {exc}") from None
            selector = selectors.DefaultSelector()
            try:
                selector.register(fd, selectors.EVENT_READ)
                regular = not _is_char_device(fd)
            except (OSError, ValueError, PermissionError):
                selector.close()
                selector = None
                regular = True
            try:
                while not stop.is_set():
                    if selector is not None and not regular:
                        if not selector.select(timeout=self.poll_interval):
                            continue
                    chunk = self._read_chunk(fd)
                    if not chunk:
                        stop.wait(self.poll_interval)
                        continue
                    for seq, record in self._records(chunk):
                        if self.last_seq is not None and seq <= self.last_seq:
                            continue
                        self.last_seq = seq
                        yield record
            finally:
                if selector is not None:
                    selector.close()
        finally:
            os.close(fd)


def _is_char_device(fd: int) -> bool:
    import stat as _stat

    return _stat.S_ISCHR(os.fstat(fd).st_mode)


def readable_file(fs: SysFS, candidates: Sequence[str]) -> Optional[str]:
    """Return the first of ``candidates`` that is a readable regular file, else ``None``."""
    for path in candidates:
        real = fs.path(path)
        if os.path.isfile(real) and os.access(real, os.R_OK):
            return path
    return None
