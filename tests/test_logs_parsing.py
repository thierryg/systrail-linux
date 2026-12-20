"""Tests of systrail.logs.parsing (journal JSON, syslog text, /dev/kmsg)."""

from __future__ import annotations

import datetime as dt
import json
import time
from pathlib import Path

import pytest

from systrail.errors import LogSourceError
from systrail.logs.parsing import (decode_journal_message, infer_priority, parse_bsd_timestamp,
                                   parse_iso_timestamp, parse_journal_entry, parse_journal_line,
                                   parse_kmsg_line, parse_syslog_line, read_boot_time,
                                   unescape_kmsg)

FIXTURES = Path(__file__).parent / "fixtures" / "logs"


def local(year, month, day, hour=0, minute=0, second=0):
    return time.mktime(dt.datetime(year, month, day, hour, minute, second).timetuple())


# --- journal ------------------------------------------------------------------------------------
def test_recorded_kernel_journal_lines_parse():
    lines = (FIXTURES / "journal_kernel.jsonl").read_text().splitlines()
    records = [parse_journal_line(line, "kernel") for line in lines]
    assert len(records) == 20
    for record in records:
        assert record.source == "kernel"
        assert record.identifier == "kernel"
        assert 0 <= record.priority <= 7
        assert record.timestamp > 1.7e9
        assert record.host == "host01"
    assert [r.timestamp for r in records] == sorted(r.timestamp for r in records)


def test_recorded_syslog_journal_lines_parse():
    lines = (FIXTURES / "journal_syslog.jsonl").read_text().splitlines()
    records = [parse_journal_line(line, "syslog") for line in lines]
    identifiers = {r.identifier for r in records}
    assert "CRON" in identifiers
    assert all(r.message for r in records)
    with_pid = [r for r in records if r.identifier == "CRON"]
    assert all(isinstance(r.pid, int) for r in with_pid)


def test_journal_message_as_byte_array():
    entry = {"MESSAGE": list("héllo\n".encode("utf-8")), "PRIORITY": "3",
             "__REALTIME_TIMESTAMP": "1700000000500000", "SYSLOG_IDENTIFIER": "app"}
    record = parse_journal_entry(entry, "syslog")
    assert record.message == "héllo"
    assert record.priority == 3
    assert record.timestamp == pytest.approx(1700000000.5)


def test_journal_invalid_bytes_are_replaced():
    assert decode_journal_message([0x66, 0xFF, 0x6F]) == "f\ufffdo"
    assert decode_journal_message(None) == ""
    assert decode_journal_message(["x"]) == ""
    assert decode_journal_message(12) == "12"


def test_journal_missing_fields_get_defaults():
    before = time.time()
    record = parse_journal_entry({"MESSAGE": "hi", "_COMM": "bash"}, "syslog")
    assert record.timestamp >= before
    assert record.priority == 6
    assert record.identifier == "bash"
    assert record.pid is None and record.host == ""


def test_journal_identifier_fallbacks():
    assert parse_journal_entry({"MESSAGE": "x"}, "syslog").identifier == "unknown"
    kernel = parse_journal_entry({"MESSAGE": "x", "_TRANSPORT": "kernel",
                                  "SYSLOG_IDENTIFIER": "foo"}, "kernel")
    assert kernel.identifier == "kernel"
    assert parse_journal_entry({"MESSAGE": "x", "SYSLOG_PID": "42"}, "syslog").pid == 42


def test_journal_source_realtime_used_when_realtime_missing():
    record = parse_journal_entry({"MESSAGE": "x", "_SOURCE_REALTIME_TIMESTAMP": "2000000"},
                                 "syslog")
    assert record.timestamp == pytest.approx(2.0)


def test_journal_line_errors():
    assert parse_journal_line("   ", "syslog") is None
    with pytest.raises(LogSourceError):
        parse_journal_line("{not json", "syslog")
    with pytest.raises(LogSourceError):
        parse_journal_line(json.dumps([1, 2]), "syslog")


# --- priority inference -------------------------------------------------------------------------
@pytest.mark.parametrize("text, expected", [
    ("<3>usb 1-1: device descriptor read error", 3),
    ("Kernel panic - not syncing", 0),
    ("segfault at 0 ip 000", 2),
    ("Failed to start foo.service", 3),
    ("WARNING: CPU: 1 PID: 0", 4),
    ("Started session 3", 6),
])
def test_infer_priority(text, expected):
    assert infer_priority(text)[0] == expected


def test_infer_priority_strips_kernel_prefix():
    assert infer_priority("<12>hello") == (4, "hello")


# --- timestamps ---------------------------------------------------------------------------------
def test_iso_timestamp_variants():
    utc = dt.datetime(2026, 12, 20, 8, 23, 8, tzinfo=dt.timezone.utc).timestamp()
    assert parse_iso_timestamp("2026-12-20T09:23:08+01:00") == pytest.approx(utc)
    assert parse_iso_timestamp("2026-12-20T08:23:08Z") == pytest.approx(utc)
    assert parse_iso_timestamp("2026-12-20T09:23:08.123456789+0100") == pytest.approx(utc + 0.123456)
    assert parse_iso_timestamp("2026-12-20 08:23:08,5Z") == pytest.approx(utc + 0.5)
    assert parse_iso_timestamp("2026-12-20T09:23:08") == pytest.approx(local(2026, 12, 20, 9, 23, 8))
    with pytest.raises(ValueError):
        parse_iso_timestamp("yesterday")


def test_bsd_timestamp_current_year():
    now = local(2026, 12, 20, 12)
    assert parse_bsd_timestamp("Dec", 20, "09:23:08", now) == local(2026, 12, 20, 9, 23, 8)


def test_bsd_timestamp_year_inference_around_new_year():
    now = local(2027, 1, 1, 0, 30)
    assert parse_bsd_timestamp("Dec", 31, "23:59:00", now) == local(2026, 12, 31, 23, 59)
    assert parse_bsd_timestamp("Jan", 1, "00:10:00", now) == local(2027, 1, 1, 0, 10)


def test_bsd_timestamp_invalid():
    with pytest.raises(ValueError):
        parse_bsd_timestamp("Foo", 1, "00:00:00", time.time())
    with pytest.raises(ValueError):
        parse_bsd_timestamp("Feb", 31, "00:00:00", time.time())


# --- syslog lines -------------------------------------------------------------------------------
NOW = local(2026, 12, 20, 12)


def test_rfc3164_line_with_pid():
    record = parse_syslog_line("Dec 20 09:23:08 host01 sshd[1234]: Accepted publickey\n",
                               "syslog", NOW)
    assert record.timestamp == local(2026, 12, 20, 9, 23, 8)
    assert (record.host, record.identifier, record.pid) == ("host01", "sshd", 1234)
    assert record.message == "Accepted publickey"
    assert record.priority == 6


def test_rfc3164_line_without_pid_and_single_digit_day():
    record = parse_syslog_line("Dec  2 01:02:03 host01 CRON: job done", "syslog", NOW)
    assert record.identifier == "CRON" and record.pid is None
    assert record.timestamp == local(2026, 12, 2, 1, 2, 3)


def test_rfc3164_with_network_pri_prefix():
    record = parse_syslog_line("<34>Oct 11 22:14:15 mymachine su: 'su root' failed", "syslog", NOW)
    assert record.priority == 2
    assert record.identifier == "su"


def test_rfc3164_message_containing_colons_keeps_the_rest():
    record = parse_syslog_line(
        "Dec 20 10:11:48 host01 systemd[1]: systemd-hostnamed.service: Deactivated successfully.",
        "syslog", NOW)
    assert record.identifier == "systemd" and record.pid == 1
    assert record.message == "systemd-hostnamed.service: Deactivated successfully."


def test_kernel_file_line_strips_uptime_and_infers_priority():
    record = parse_syslog_line(
        "Dec 20 09:00:00 host01 kernel: [ 1234.567890] usb 1-1: device descriptor read/64, error -71",
        "kernel", NOW)
    assert record.identifier == "kernel"
    assert record.message.startswith("usb 1-1")
    assert record.priority == 3
    assert record.source == "kernel"


def test_iso_file_format_line():
    record = parse_syslog_line(
        "2026-12-20T09:23:08.123456+01:00 host01 NetworkManager[812]: <info>  [1797754988.1] ok",
        "syslog", NOW)
    utc = dt.datetime(2026, 12, 20, 8, 23, 8, 123456, tzinfo=dt.timezone.utc).timestamp()
    assert record.timestamp == pytest.approx(utc)
    assert record.identifier == "NetworkManager" and record.pid == 812


def test_rfc5424_full_line():
    record = parse_syslog_line(
        '<165>1 2026-12-20T08:23:08.003Z host01 evntslog 42 ID47 [exampleSDID@32473 iut="3"] '
        "An application event", "syslog", NOW)
    assert record.priority == 5
    assert record.identifier == "evntslog" and record.pid == 42
    assert record.host == "host01"
    assert record.message == "An application event"


def test_rfc5424_nil_values():
    record = parse_syslog_line("<14>1 2026-12-20T08:23:08Z - - - - - hello", "syslog", NOW)
    assert record.identifier == "" and record.host == "" and record.pid is None
    assert record.message == "hello" and record.priority == 6


def test_unknown_format_keeps_the_whole_line():
    record = parse_syslog_line("something odd happened: error", "syslog", NOW)
    assert record.timestamp == NOW
    assert record.message == "something odd happened: error"
    assert record.priority == 3


def test_blank_line_returns_none():
    assert parse_syslog_line("  \n", "syslog", NOW) is None


# --- kmsg ---------------------------------------------------------------------------------------
def test_kmsg_line():
    seq, record = parse_kmsg_line("6,1234,5000000,-;usb 1-1: new device", 1000.0)
    assert seq == 1234
    assert record.timestamp == pytest.approx(1005.0)
    assert record.priority == 6 and record.identifier == "kernel" and record.source == "kernel"


def test_kmsg_priority_masks_facility_and_extra_flags():
    seq, record = parse_kmsg_line("12,7,1,c,caller=T1;hello", 0.0)
    assert record.priority == 4 and seq == 7 and record.message == "hello"


def test_kmsg_continuation_and_blank_lines_are_ignored():
    assert parse_kmsg_line(" SUBSYSTEM=usb", 0.0) is None
    assert parse_kmsg_line("", 0.0) is None


@pytest.mark.parametrize("line", ["no separator", "6,x,1,-;msg", "6,1;msg"])
def test_kmsg_malformed(line):
    with pytest.raises(LogSourceError):
        parse_kmsg_line(line, 0.0)


def test_kmsg_unescape():
    assert unescape_kmsg("tab\\x09here") == "tab\there"
    assert unescape_kmsg("caf\\xc3\\xa9") == "café"
    assert unescape_kmsg("plain") == "plain"


def test_read_boot_time():
    assert read_boot_time("cpu 1 2 3\nbtime 1797000000\nprocesses 5\n") == 1797000000.0
    with pytest.raises(LogSourceError):
        read_boot_time("cpu 1 2 3\n")
