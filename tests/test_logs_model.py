"""Tests of systrail.logs.model (LogRecord and priority helpers)."""

from __future__ import annotations

import dataclasses

import pytest

from systrail.logs.model import (DEFAULT_PRIORITY, PRIORITY_NAMES, LogRecord, clamp_priority,
                                 priority_name)


def test_priority_names_are_the_eight_syslog_levels():
    assert PRIORITY_NAMES == ("emerg", "alert", "crit", "err", "warning", "notice", "info",
                              "debug")


@pytest.mark.parametrize("raw, expected", [("3", 3), (5, 5), (" 7 ", 7), (14, 6), ("abc", 6),
                                           (None, 6), (-1, 6)])
def test_clamp_priority(raw, expected):
    assert clamp_priority(raw) == expected


def test_priority_name_and_unknown_level():
    assert priority_name(3) == "err"
    assert priority_name(42) == PRIORITY_NAMES[DEFAULT_PRIORITY]


def test_record_is_immutable_and_has_defaults():
    record = LogRecord(1.0, "kernel", 4, "kernel", "usb 1-1: reset")
    assert record.pid is None and record.host == ""
    assert record.priority_name == "warning"
    with pytest.raises(dataclasses.FrozenInstanceError):
        record.message = "x"  # type: ignore[misc]


def test_record_text_matching_is_case_insensitive():
    record = LogRecord(1.0, "syslog", 6, "NetworkManager", "Device WLAN up")
    assert record.matches_text("wlan")
    assert record.matches_text("networkmanager")
    assert not record.matches_text("ethernet")
