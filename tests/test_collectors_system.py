"""Tests of the system collector."""

from __future__ import annotations

import pytest

from systrail.collectors.system import SystemCollector, parse_stat_state
from systrail.errors import CollectorError

from collectors_helpers import by_key, copy_fixture, fixture_fs, remove, write


def test_parse_stat_state_with_parentheses_in_comm():
    line = fixture_fs("workstation").read_text("/proc/1337/stat")
    assert parse_stat_state(line) == ("Z", 1)
    line = fixture_fs("workstation").read_text("/proc/2048/stat")
    assert parse_stat_state(line) == ("R", 120)


@pytest.mark.parametrize("line", ["1 bash S 0", "1 (bash) S 1 2 3"])
def test_parse_stat_state_malformed(line):
    with pytest.raises(ValueError):
        parse_stat_state(line)


def test_system_workstation():
    samples = by_key(SystemCollector(fs=fixture_fs("workstation")).collect(1.0))
    assert samples["system.processes"].value == 6
    assert samples["system.zombies"].value == 2
    assert samples["system.threads"].value == 3620  # from /proc/loadavg
    assert samples["system.file_descriptors"].value == pytest.approx(27264 / 1048576 * 100)
    assert samples["system.file_descriptors"].details == {"allocated": 27264.0,
                                                          "max": 1048576.0}
    assert samples["system.uptime"].value == pytest.approx(411693.42)


def test_threads_fallback_to_num_threads(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    write(fs, "/proc/loadavg", "1.0 1.0 1.0\n")
    assert by_key(SystemCollector(fs=fs).collect(1.0))["system.threads"].value == 136


def test_vanished_and_malformed_processes_are_ignored(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/4242/status", "Name: gone\n")  # directory without stat: process exited
    write(fs, "/proc/4243/stat", "garbage\n")
    write(fs, "/proc/sys/placeholder", "")
    samples = by_key(SystemCollector(fs=fs).collect(1.0))
    assert samples["system.processes"].value == 3


def test_file_max_fallback_to_file_nr(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    samples = by_key(SystemCollector(fs=fs).collect(1.0))
    assert samples["system.file_descriptors"].details["max"] == 200000.0


def test_missing_optional_files(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    remove(fs, "/proc/sys/fs/file-nr")
    remove(fs, "/proc/uptime")
    samples = by_key(SystemCollector(fs=fs).collect(1.0))
    assert "system.file_descriptors" not in samples and "system.uptime" not in samples


def test_zero_file_max(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/sys/fs/file-nr", "10 0 0\n")
    assert "system.file_descriptors" not in by_key(SystemCollector(fs=fs).collect(1.0))


def test_malformed_file_nr(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/sys/fs/file-nr", "a b c\n")
    with pytest.raises(CollectorError):
        SystemCollector(fs=fs).collect(1.0)


def test_no_process(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    for pid in ("1", "300", "301"):
        remove(fs, f"/proc/{pid}")
    collector = SystemCollector(fs=fs)
    assert collector.available()
    with pytest.raises(CollectorError):
        collector.collect(1.0)
