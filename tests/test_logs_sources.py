"""Tests of systrail.logs.sources (journal with a fake process, file tail, /dev/kmsg)."""

from __future__ import annotations

import errno
import os
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import List

import pytest

from systrail.collectors.base import FakeRunner, SysFS
from systrail.errors import CommandError, LogSourceError
from systrail.logs import sources as src
from systrail.logs.sources import (LOG_SOURCES, FileTailSource, JournalSource, KmsgSource,
                                   readable_file, terminate_process)

FIXTURES = Path(__file__).parent / "fixtures" / "logs"
KERNEL_JSON = (FIXTURES / "journal_kernel.jsonl").read_text()
SYSLOG_JSON = (FIXTURES / "journal_syslog.jsonl").read_text()


def wait_for(predicate, timeout=3.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


class FakeProcess:
    """Minimal Popen stand-in whose stdout is a real pipe fed by the test."""

    def __init__(self, ignore_terminate=False):
        read_fd, self._write_fd = os.pipe()
        self.stdout = os.fdopen(read_fd, "rb", buffering=0)
        self.returncode = None
        self.ignore_terminate = ignore_terminate
        self.terminated = self.killed = False

    def write(self, data: str) -> None:
        os.write(self._write_fd, data.encode("utf-8"))

    def _close_writer(self):
        if self._write_fd is not None:
            os.close(self._write_fd)
            self._write_fd = None

    def exit(self, code=1):
        self.returncode = code
        self._close_writer()

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        if not self.ignore_terminate:
            self.exit(-15)

    def kill(self):
        self.killed = True
        self.exit(-9)

    def wait(self, timeout=None):
        if self.returncode is None:
            raise subprocess.TimeoutExpired("fake", timeout)
        return self.returncode


class FakePopen:
    def __init__(self, process):
        self.process = process
        self.calls: List[list] = []

    def __call__(self, args, **kwargs):
        self.calls.append(list(args))
        assert kwargs["stdout"] is subprocess.PIPE
        return self.process


class Collector:
    """Runs ``source.follow`` in a thread and collects the records."""

    def __init__(self, source):
        self.source = source
        self.stop = threading.Event()
        self.records = []
        self.error = None
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        try:
            for record in self.source.follow(self.stop):
                self.records.append(record)
        except Exception as exc:  # noqa: BLE001 - recorded for assertions
            self.error = exc

    def start(self):
        self.thread.start()
        return self

    def finish(self, timeout=2.0):
        self.stop.set()
        self.thread.join(timeout)
        return not self.thread.is_alive()


def test_registry_contains_the_three_sources():
    assert {"journal", "file", "kmsg"} <= set(LOG_SOURCES.names())


# --- journal ------------------------------------------------------------------------------------
def journal_runner(kind="kernel", backlog=20, output=KERNEL_JSON):
    source = JournalSource(kind)
    return FakeRunner({tuple(source.base_args() + ["-n", str(backlog)]): output,
                       ("journalctl", "-n", "1", "-q"): "line\n"})


def test_journal_args():
    kernel = JournalSource("kernel")
    assert kernel.name == "journal-kernel"
    assert kernel.base_args() == ["journalctl", "-o", "json", "--no-pager", "-q", "-k"]
    assert JournalSource("syslog").base_args()[-1] == "-q"
    assert kernel.follow_args()[-3:] == ["-f", "-n", "0"]


def test_journal_invalid_kind():
    with pytest.raises(ValueError):
        JournalSource("audit")


def test_journal_backlog_parses_recorded_output_and_remembers_cursor():
    source = JournalSource("kernel", runner=journal_runner())
    records = source.backlog(20)
    assert len(records) == 20
    assert records[0].source == "kernel"
    assert source.cursor and source.cursor.startswith("s=")
    assert source.follow_args()[-1] == f"--after-cursor={source.cursor}"


def test_journal_backlog_limits_and_zero():
    source = JournalSource("kernel", runner=journal_runner(backlog=5))
    assert len(source.backlog(5)) <= 5
    assert source.backlog(0) == []


def test_journal_syslog_excludes_kernel_transport():
    mixed = KERNEL_JSON + SYSLOG_JSON
    runner = journal_runner("syslog", 40, mixed)
    records = JournalSource("syslog", runner=runner).backlog(40)
    assert records and all(r.identifier != "kernel" for r in records)
    keep = JournalSource("syslog", runner=runner, exclude_kernel=False).backlog(40)
    assert any(r.identifier == "kernel" for r in keep)


def test_journal_backlog_command_error():
    runner = FakeRunner({"journalctl": CommandError("journalctl: exit status 1")})
    with pytest.raises(LogSourceError):
        JournalSource("kernel", runner=runner).backlog(10)


def test_journal_backlog_skips_invalid_lines():
    runner = journal_runner(output="garbage\n[1]\n" + KERNEL_JSON.splitlines()[0] + "\n")
    assert len(JournalSource("kernel", runner=runner).backlog(20)) == 1


@pytest.mark.parametrize("outputs, expected", [
    ({}, False),
    ({"journalctl": CommandError("denied")}, False),
    ({("journalctl", "-n", "1", "-q"): "   \n"}, False),
    ({("journalctl", "-n", "1", "-q"): "Dec 20 host x: y\n"}, True),
])
def test_journal_available(outputs, expected):
    assert JournalSource("syslog", runner=FakeRunner(outputs)).available() is expected


def test_journal_follow_yields_records_and_stops_quickly():
    process = FakeProcess()
    popen = FakePopen(process)
    source = JournalSource("kernel", popen=popen, poll_interval=0.05)
    collector = Collector(source).start()
    lines = KERNEL_JSON.splitlines()
    process.write(lines[0] + "\n" + lines[1][:30])        # second line split across writes
    process.write(lines[1][30:] + "\n")
    assert wait_for(lambda: len(collector.records) == 2)
    started = time.monotonic()
    assert collector.finish()
    assert time.monotonic() - started < 0.6
    assert process.terminated
    assert popen.calls[0][:2] == ["journalctl", "-o"] and "-f" in popen.calls[0]
    assert collector.error is None


def test_journal_follow_process_exit_raises():
    process = FakeProcess()
    source = JournalSource("kernel", popen=FakePopen(process), poll_interval=0.05)
    collector = Collector(source).start()
    process.exit(1)
    assert wait_for(lambda: collector.error is not None)
    assert isinstance(collector.error, LogSourceError)
    assert "exited" in str(collector.error)
    collector.finish()


def test_journal_follow_popen_failure():
    def broken(args, **kwargs):
        raise FileNotFoundError(2, "No such file")
    source = JournalSource("kernel", popen=broken)
    with pytest.raises(LogSourceError):
        next(source.follow(threading.Event()))


def test_journal_follow_with_real_child_leaves_no_zombie():
    script = ("import sys,time\n"
              "sys.stdout.write('{\"MESSAGE\":\"hello\",\"PRIORITY\":\"4\",\"__CURSOR\":\"c1\"}\\n')\n"
              "sys.stdout.flush()\n"
              "time.sleep(60)\n")
    started: List[subprocess.Popen] = []

    def popen(args, **kwargs):
        process = subprocess.Popen([sys.executable, "-c", script], **kwargs)
        started.append(process)
        return process

    source = JournalSource("syslog", popen=popen, poll_interval=0.05)
    collector = Collector(source).start()
    assert wait_for(lambda: collector.records, timeout=5)
    assert collector.records[0].message == "hello" and collector.records[0].priority == 4
    assert source.cursor == "c1"
    assert collector.finish(timeout=3)
    assert started[0].poll() is not None                    # reaped, not a zombie


def test_terminate_process_kills_stubborn_child():
    process = FakeProcess(ignore_terminate=True)
    terminate_process(process, timeout=0.01)
    assert process.terminated and process.killed
    assert process.stdout.closed


# --- file tail ----------------------------------------------------------------------------------
LINE = "Dec 20 09:23:{:02d} host01 app[1]: message {}\n"


def write_lines(path, start, count, mode="a"):
    with open(path, mode) as handle:
        for i in range(start, start + count):
            handle.write(LINE.format(i % 60, i))


def tail(tmp_path, name="syslog", kind="syslog"):
    log_dir = tmp_path / "var" / "log"
    log_dir.mkdir(parents=True, exist_ok=True)
    path = log_dir / name
    path.touch()
    source = FileTailSource(f"/var/log/{name}", kind, fs=SysFS(str(tmp_path)), poll_interval=0.02)
    return source, path


def test_file_source_name_and_availability(tmp_path):
    source, path = tail(tmp_path)
    assert source.name == "file:/var/log/syslog"
    assert source.available()
    path.unlink()
    assert not source.available()


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_file_source_unreadable(tmp_path):
    source, path = tail(tmp_path)
    path.chmod(0)
    assert not source.available()
    with pytest.raises(LogSourceError):
        source.backlog(5)


def test_file_backlog_last_lines(tmp_path):
    source, path = tail(tmp_path)
    write_lines(path, 0, 50)
    records = source.backlog(10)
    assert [r.message for r in records] == [f"message {i}" for i in range(40, 50)]
    assert records[0].identifier == "app" and records[0].pid == 1


def test_file_backlog_reads_backwards_across_blocks(tmp_path, monkeypatch):
    monkeypatch.setattr(FileTailSource, "BLOCK", 64)
    source, path = tail(tmp_path)
    write_lines(path, 0, 30)
    assert [r.message for r in source.backlog(4)] == [f"message {i}" for i in range(26, 30)]
    assert len(source.backlog(100)) == 30


def test_file_backlog_empty_and_missing(tmp_path):
    source, path = tail(tmp_path)
    assert source.backlog(10) == []
    path.unlink()
    with pytest.raises(LogSourceError):
        source.backlog(10)


def test_file_follow_new_lines_and_partial_line(tmp_path):
    source, path = tail(tmp_path)
    write_lines(path, 0, 3)
    collector = Collector(source).start()
    time.sleep(0.1)
    write_lines(path, 3, 2)
    with open(path, "a") as handle:
        handle.write("Dec 20 09:24:00 host01 app[1]: part")
    assert wait_for(lambda: len(collector.records) == 2)
    time.sleep(0.1)
    assert len(collector.records) == 2                   # incomplete line not yet emitted
    with open(path, "a") as handle:
        handle.write("ial\n")
    assert wait_for(lambda: len(collector.records) == 3)
    assert collector.records[-1].message == "partial"
    assert collector.finish()


def test_file_follow_continues_after_backlog_without_loss(tmp_path):
    source, path = tail(tmp_path)
    write_lines(path, 0, 5)
    assert len(source.backlog(5)) == 5
    write_lines(path, 5, 2)                              # written between backlog and follow
    collector = Collector(source).start()
    assert wait_for(lambda: len(collector.records) == 2)
    assert [r.message for r in collector.records] == ["message 5", "message 6"]
    collector.finish()


def test_file_follow_detects_rotation(tmp_path):
    source, path = tail(tmp_path)
    collector = Collector(source).start()
    time.sleep(0.1)
    write_lines(path, 0, 1)
    assert wait_for(lambda: len(collector.records) == 1)
    os.rename(path, str(path) + ".1")
    time.sleep(0.1)                                      # file missing for a moment
    write_lines(path, 1, 2, mode="w")                    # new inode
    assert wait_for(lambda: len(collector.records) == 3)
    assert [r.message for r in collector.records] == ["message 0", "message 1", "message 2"]
    assert collector.finish()
    assert collector.error is None


def test_file_follow_detects_truncation(tmp_path):
    source, path = tail(tmp_path)
    write_lines(path, 0, 20)
    collector = Collector(source).start()
    time.sleep(0.1)
    with open(path, "w"):                                # copytruncate
        pass
    time.sleep(0.1)
    write_lines(path, 100, 1)
    assert wait_for(lambda: len(collector.records) == 1)
    assert collector.records[0].message == "message 100"
    collector.finish()


def test_file_follow_waits_for_missing_file(tmp_path):
    source, path = tail(tmp_path)
    path.unlink()
    collector = Collector(source).start()
    time.sleep(0.1)
    write_lines(path, 7, 1, mode="w")
    assert wait_for(lambda: len(collector.records) == 1)
    assert collector.finish()


def test_file_follow_stops_quickly(tmp_path):
    source, _ = tail(tmp_path)
    source.poll_interval = 0.25
    collector = Collector(source).start()
    time.sleep(0.05)
    started = time.monotonic()
    assert collector.finish()
    assert time.monotonic() - started < 0.5


def test_readable_file_picks_first_readable(tmp_path):
    (tmp_path / "var" / "log").mkdir(parents=True)
    (tmp_path / "var" / "log" / "messages").write_text("x\n")
    fs = SysFS(str(tmp_path))
    assert readable_file(fs, ["/var/log/syslog", "/var/log/messages"]) == "/var/log/messages"
    assert readable_file(fs, ["/var/log/none"]) is None


# --- kmsg ---------------------------------------------------------------------------------------
def kmsg_root(tmp_path, lines):
    (tmp_path / "dev").mkdir()
    (tmp_path / "proc").mkdir()
    (tmp_path / "proc" / "stat").write_text("cpu 1 2 3\nbtime 1797000000\n")
    (tmp_path / "dev" / "kmsg").write_text("".join(line + "\n" for line in lines))
    return SysFS(str(tmp_path))


def test_kmsg_unavailable_without_device(tmp_path):
    assert not KmsgSource(fs=SysFS(str(tmp_path))).available()
    with pytest.raises(LogSourceError):
        KmsgSource(fs=SysFS(str(tmp_path))).backlog(5)


def test_kmsg_backlog_parses_records(tmp_path):
    fs = kmsg_root(tmp_path, ["6,1,1000000,-;first", " DEVICE=+usb:1-1", "3,2,2000000,-;second",
                              "garbage", "4,3,3000000,-;third"])
    source = KmsgSource(fs=fs)
    assert source.available()
    records = source.backlog(2)
    assert [r.message for r in records] == ["second", "third"]
    assert records[0].priority == 3
    assert records[0].timestamp == pytest.approx(1797000002.0)
    assert source.last_seq == 3


def test_kmsg_follow_continues_after_backlog_sequence(tmp_path):
    fs = kmsg_root(tmp_path, ["6,1,1,-;one", "6,2,2,-;two"])
    source = KmsgSource(fs=fs, poll_interval=0.02)
    source.backlog(10)
    with open(tmp_path / "dev" / "kmsg", "a") as handle:
        handle.write("6,3,3,-;three\n")
    collector = Collector(source).start()
    assert wait_for(lambda: len(collector.records) == 1)
    assert collector.records[0].message == "three"
    assert collector.finish()


def test_kmsg_follow_without_backlog_starts_at_end(tmp_path):
    fs = kmsg_root(tmp_path, ["6,1,1,-;old"])
    source = KmsgSource(fs=fs, poll_interval=0.02)
    collector = Collector(source).start()
    time.sleep(0.1)
    with open(tmp_path / "dev" / "kmsg", "a") as handle:
        handle.write("6,2,2,-;new\n")
    assert wait_for(lambda: len(collector.records) == 1)
    assert collector.records[0].message == "new"
    collector.finish()


def test_kmsg_epipe_is_skipped(tmp_path, monkeypatch):
    source = KmsgSource(fs=kmsg_root(tmp_path, []))
    results = [OSError(errno.EPIPE, "Broken pipe"), b"6,9,1,-;after overrun\n"]

    def fake_read(fd, size):
        value = results.pop(0)
        if isinstance(value, BaseException):
            raise value
        return value

    monkeypatch.setattr(src.os, "read", fake_read)
    assert source._read_chunk(0) == b"6,9,1,-;after overrun\n"


def test_kmsg_other_read_errors_raise(tmp_path, monkeypatch):
    source = KmsgSource(fs=kmsg_root(tmp_path, []))
    monkeypatch.setattr(src.os, "read", lambda fd, size: (_ for _ in ()).throw(
        OSError(errno.EIO, "I/O error")))
    with pytest.raises(LogSourceError):
        source._read_chunk(0)


def test_kmsg_blocking_read_returns_none(tmp_path, monkeypatch):
    source = KmsgSource(fs=kmsg_root(tmp_path, []))
    monkeypatch.setattr(src.os, "read", lambda fd, size: (_ for _ in ()).throw(BlockingIOError()))
    assert source._read_chunk(0) is None


def test_kmsg_missing_boot_time(tmp_path):
    (tmp_path / "dev").mkdir()
    (tmp_path / "dev" / "kmsg").write_text("6,1,1,-;x\n")
    with pytest.raises(LogSourceError):
        KmsgSource(fs=SysFS(str(tmp_path))).backlog(1)
