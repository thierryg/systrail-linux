"""Tests of the memory collector."""

from __future__ import annotations

import pytest

from systrail.collectors.memory import MemoryCollector, available_bytes, parse_meminfo
from systrail.errors import CollectorError

from collectors_helpers import by_key, copy_fixture, fixture_fs, remove, write

KB = 1024


def test_parse_meminfo_units_and_garbage():
    info = parse_meminfo("MemTotal: 100 kB\nHugePages_Total: 3\nBroken: x kB\nNoColon\n")
    assert info == {"MemTotal": 100 * KB, "HugePages_Total": 3}


def test_available_bytes_fallback():
    info = {"MemFree": 1, "Buffers": 2, "Cached": 3, "SReclaimable": 4}
    assert available_bytes(info) == 10
    assert available_bytes({**info, "MemAvailable": 7}) == 7


def test_memory_workstation():
    samples = by_key(MemoryCollector(fs=fixture_fs("workstation")).collect(1.0))
    total, available = 40720668 * KB, 13587904 * KB
    assert samples["memory.usage"].value == pytest.approx(100.0 * (total - available) / total)
    assert samples["memory.available"].value == available
    assert samples["memory.swap"].value == pytest.approx(50.0)
    assert samples["memory.dirty"].value == 12020 * KB
    details = samples["memory.usage"].details
    assert details["total"] == total and details["cached"] == 10563668 * KB
    assert details["shared"] == 3959956 * KB


def test_memory_old_kernel_without_memavailable_and_no_swap():
    samples = by_key(MemoryCollector(fs=fixture_fs("vm_old")).collect(1.0))
    available = (512000 + 102400 + 409600 + 102400) * KB
    assert samples["memory.available"].value == available
    assert samples["memory.usage"].value == pytest.approx(45.0)
    assert samples["memory.swap"].value == 0.0
    assert samples["memory.swap"].details == {"total": 0.0, "used": 0.0}


def test_memory_available_capped_at_total(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/meminfo", "MemTotal: 100 kB\nMemAvailable: 150 kB\n")
    samples = by_key(MemoryCollector(fs=fs).collect(1.0))
    assert samples["memory.usage"].value == 0.0
    assert "memory.dirty" not in samples


@pytest.mark.parametrize("content", ["", "MemTotal: 0 kB\n", "MemFree: 10 kB\n"])
def test_memory_without_total(tmp_path, content):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/meminfo", content)
    with pytest.raises(CollectorError):
        MemoryCollector(fs=fs).collect(1.0)


def test_memory_missing_file(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    remove(fs, "/proc/meminfo")
    assert not MemoryCollector(fs=fs).available()
    with pytest.raises(CollectorError):
        MemoryCollector(fs=fs).collect(1.0)
