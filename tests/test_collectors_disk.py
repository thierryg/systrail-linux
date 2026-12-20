"""Tests of the disk I/O collector."""

from __future__ import annotations

import pytest

from systrail.collectors.disk import DiskCollector, DiskCounters, parse_diskstats
from systrail.errors import CollectorError

from collectors_helpers import by_key, copy_fixture, fixture_fs, write

LINE = " 253       0 vda {r} 0 {sr} 0 {w} 0 {sw} 0 0 {t} 0\n"


def _stats(r=0, sr=0, w=0, sw=0, t=0, extra=""):
    return LINE.format(r=r, sr=sr, w=w, sw=sw, t=t) + extra


def test_parse_diskstats():
    stats = parse_diskstats(_stats(1, 2, 3, 4, 5))
    assert stats["vda"] == DiskCounters(reads=1, sectors_read=2, writes=3, sectors_written=4,
                                        io_ticks_ms=5)


def test_parse_diskstats_malformed():
    with pytest.raises(ValueError):
        parse_diskstats(" 8 0 sda 1 2 3\n")


def test_physical_disk_selection():
    collector = DiskCollector(fs=fixture_fs("workstation"))
    assert collector.is_physical("nvme0n1")
    assert collector.is_physical("sda")
    for name in ("nvme0n1p1", "sda1", "dm-0", "loop0", "md0", "zram0", "ram0", "nbd0"):
        assert not collector.is_physical(name), name


def test_first_call_has_no_rates():
    assert DiskCollector(fs=fixture_fs("workstation")).collect(1.0) == []


def test_rates_and_details(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/diskstats", _stats(10, 100, 20, 200, 0))
    collector = DiskCollector(fs=fs)
    collector.collect(10.0)
    write(fs, "/proc/diskstats", _stats(110, 2148, 70, 4296, 500))
    samples = by_key(collector.collect(12.0))
    assert samples["disk.read"].value == pytest.approx(2048 * 512 / 2)
    assert samples["disk.write"].value == pytest.approx(4096 * 512 / 2)
    assert samples["disk.iops"].value == pytest.approx(75.0)
    assert samples["disk.busy"].value == pytest.approx(25.0)
    assert set(samples["disk.read"].details) == {"vda"}


def test_busy_is_max_and_throughput_is_sum(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    sr0 = "  11 0 sr0 0 0 {s} 0 0 0 0 0 0 {t} 0\n"
    write(fs, "/proc/diskstats", _stats() + sr0.format(s=0, t=0))
    collector = DiskCollector(fs=fs)
    collector.collect(0.0)
    write(fs, "/proc/diskstats", _stats(sr=2, t=900) + sr0.format(s=2, t=100))
    samples = by_key(collector.collect(1.0))
    assert samples["disk.busy"].value == pytest.approx(90.0)
    assert samples["disk.read"].value == pytest.approx(2048.0)
    assert samples["disk.busy"].details == pytest.approx({"vda": 90.0, "sr0": 10.0})


def test_busy_is_capped(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/diskstats", _stats(t=0))
    collector = DiskCollector(fs=fs)
    collector.collect(0.0)
    write(fs, "/proc/diskstats", _stats(t=1500))
    assert by_key(collector.collect(1.0))["disk.busy"].value == 100.0


def test_partitions_and_virtual_devices_are_not_counted(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    collector = DiskCollector(fs=fs)
    collector.collect(0.0)
    text = fs.read_text("/proc/diskstats").replace(" dm-0 9956531 0 353587465",
                                                   " dm-0 9956531 0 999999999")
    write(fs, "/proc/diskstats", text)
    samples = by_key(collector.collect(1.0))
    assert set(samples["disk.read"].details) == {"nvme0n1", "sda"}
    assert samples["disk.read"].value == 0.0


def test_counter_reset_skips_disk(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/diskstats", _stats(100, 100, 100, 100, 100))
    collector = DiskCollector(fs=fs)
    collector.collect(0.0)
    write(fs, "/proc/diskstats", _stats(1, 1, 1, 1, 1))
    assert collector.collect(1.0) == []
    write(fs, "/proc/diskstats", _stats(2, 1, 1, 1, 1))
    assert by_key(collector.collect(2.0))["disk.iops"].value == pytest.approx(1.0)


def test_removed_disk_is_forgotten(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/diskstats", _stats(5))
    collector = DiskCollector(fs=fs)
    collector.collect(0.0)
    write(fs, "/proc/diskstats", "")
    assert collector.collect(1.0) == []
    write(fs, "/proc/diskstats", _stats(50))
    assert collector.collect(2.0) == []  # re-plugged: starts fresh, no bogus rate


def test_malformed_diskstats(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/diskstats", " 253 0 vda 1 2 3 4 5 6 7 8 9 x 11\n")
    with pytest.raises(CollectorError):
        DiskCollector(fs=fs).collect(0.0)
