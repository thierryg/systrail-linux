"""Tests of systrail.logs.buffer (LogBuffer and LogFilter)."""

from __future__ import annotations

import threading

import pytest

from systrail.logs.buffer import LogBuffer, LogFilter
from systrail.logs.model import LogRecord


def rec(message, priority=6, source="syslog", identifier="app"):
    return LogRecord(0.0, source, priority, identifier, message)


@pytest.fixture
def buffer():
    buf = LogBuffer(100)
    buf.extend([rec("disk sda error", 3, "kernel", "kernel"),
                rec("Started cron job", 6, "syslog", "CRON"),
                rec("link is up", 6, "kernel", "kernel"),
                rec("Low battery warning", 4, "syslog", "upower"),
                rec("debug details", 7, "syslog", "app")])
    return buf


def test_buffer_is_bounded():
    buf = LogBuffer(3)
    for i in range(10):
        buf.append(rec(str(i)))
    assert [r.message for r in buf.records()] == ["7", "8", "9"]
    assert len(buf) == 3 and buf.total == 10 and buf.max_lines == 3


def test_invalid_capacity():
    with pytest.raises(ValueError):
        LogBuffer(0)
    with pytest.raises(ValueError):
        LogBuffer(5).resize(-1)


def test_resize_keeps_recent(buffer):
    buffer.resize(2)
    assert [r.message for r in buffer.records()] == ["Low battery warning", "debug details"]


def test_filter_text_case_insensitive(buffer):
    assert [r.message for r in buffer.records(LogFilter(text="ERROR"))] == ["disk sda error"]
    assert [r.identifier for r in buffer.records(LogFilter(text="cron"))] == ["CRON"]


def test_filter_regex(buffer):
    flt = LogFilter(text=r"^(link|disk)\b", regex=True)
    assert [r.message for r in buffer.records(flt)] == ["disk sda error", "link is up"]
    assert flt.valid


def test_invalid_regex_falls_back_to_substring(buffer):
    flt = LogFilter(text="error(", regex=True)
    assert not flt.valid
    assert buffer.records(flt) == []
    flt2 = LogFilter(text="[", regex=True)
    buffer.append(rec("odd [ bracket"))
    assert [r.message for r in buffer.records(flt2)] == ["odd [ bracket"]


def test_filter_priority(buffer):
    assert [r.priority for r in buffer.records(LogFilter(max_priority=4))] == [3, 4]
    assert len(buffer.records(LogFilter(max_priority=7))) == 5


def test_filter_kinds_and_identifiers(buffer):
    assert len(buffer.records(LogFilter(kinds=frozenset({"kernel"})))) == 2
    assert [r.message for r in buffer.records(LogFilter(identifiers=frozenset({"upower"})))] \
        == ["Low battery warning"]


def test_filters_combine(buffer):
    flt = LogFilter(text="up", kinds=frozenset({"kernel"}), max_priority=6)
    assert [r.message for r in buffer.records(flt)] == ["link is up"]
    assert flt(rec("up", 6, "kernel"))
    assert not flt(rec("up", 6, "syslog"))


def test_limit(buffer):
    assert [r.message for r in buffer.records(limit=2)] == ["Low battery warning", "debug details"]
    assert buffer.records(limit=0) == []


def test_identifiers_and_clear(buffer):
    assert buffer.identifiers() == ["CRON", "app", "kernel", "upower"]
    generation = buffer.generation
    buffer.clear()
    assert len(buffer) == 0 and buffer.generation > generation


def test_generation_changes_on_append(buffer):
    before = buffer.generation
    buffer.append(rec("x"))
    assert buffer.generation == before + 1


def test_concurrent_appends_are_safe():
    buf = LogBuffer(100000)

    def worker(n):
        for i in range(2000):
            buf.append(rec(f"{n}-{i}"))

    threads = [threading.Thread(target=worker, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(buf) == 16000 and buf.total == 16000
