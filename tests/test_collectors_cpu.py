"""Tests of the CPU collector."""

from __future__ import annotations

import pytest

from systrail.collectors.cpu import (CpuCollector, CpuTimes, compute_shares, parse_proc_stat)
from systrail.errors import CollectorError

from collectors_helpers import by_key, copy_fixture, fixture_fs, remove, write

STAT_1 = """cpu  100 0 100 700 100 0 0 0 0 0
cpu0 50 0 50 350 50 0 0 0 0 0
cpu1 50 0 50 350 50 0 0 0 0 0
intr 1000 1 2
ctxt 5000
"""
# +200 jiffies: cpu0 fully busy (100 user), cpu1 idle 50 + iowait 50.
STAT_2 = """cpu  200 0 100 750 150 0 0 0 0 0
cpu0 150 0 50 350 50 0 0 0 0 0
cpu1 50 0 50 400 100 0 0 0 0 0
intr 3000 1 2
ctxt 9000
"""


def _two_step(tmp_path, first=STAT_1, second=STAT_2, scenario="vm_old", elapsed=2.0):
    fs = copy_fixture(scenario, tmp_path)
    write(fs, "/proc/stat", first)
    collector = CpuCollector(fs=fs)
    first_samples = by_key(collector.collect(100.0))
    write(fs, "/proc/stat", second)
    return first_samples, by_key(collector.collect(100.0 + elapsed))


def test_cpu_times_total_excludes_guest():
    times = CpuTimes.parse("100 10 20 300 5 1 2 7 50 5".split())
    assert times.total == 100 + 10 + 20 + 300 + 5 + 1 + 2 + 7


def test_cpu_times_old_kernel_with_four_fields():
    assert CpuTimes.parse(["1", "2", "3", "4"]).total == 10


def test_cpu_times_too_short():
    with pytest.raises(ValueError):
        CpuTimes.parse(["1", "2", "3"])


def test_parse_proc_stat():
    cpus, counters = parse_proc_stat(STAT_1)
    assert set(cpus) == {"cpu", "cpu0", "cpu1"}
    assert counters == {"intr": 1000, "ctxt": 5000}


def test_compute_shares_none_without_elapsed_time():
    times = CpuTimes(1, 0, 1, 1)
    assert compute_shares(times, times) is None


def test_compute_shares_clamps_backwards_iowait():
    previous = CpuTimes(0, 0, 0, 0, iowait=100)
    current = CpuTimes(50, 0, 0, 100, iowait=90)  # iowait went backwards
    shares = compute_shares(previous, current)
    assert shares is not None
    assert shares.iowait == 0.0
    assert 0.0 <= shares.usage <= 100.0


def test_first_call_has_no_shares_but_frequency(tmp_path):
    first, _ = _two_step(tmp_path, scenario="workstation")
    assert set(first) == {"cpu.frequency"}


def test_usage_iowait_and_per_core(tmp_path):
    _, second = _two_step(tmp_path)
    # total delta 200: idle 50 + iowait 50 -> usage 50 %, iowait 25 %.
    assert second["cpu.usage"].value == pytest.approx(50.0)
    assert second["cpu.iowait"].value == pytest.approx(25.0)
    assert second["cpu.steal"].value == pytest.approx(0.0)
    assert second["cpu.usage"].details == pytest.approx({"cpu0": 100.0, "cpu1": 0.0})


def test_rates_of_context_switches_and_interrupts(tmp_path):
    _, second = _two_step(tmp_path, elapsed=2.0)
    assert second["cpu.context_switches"].value == pytest.approx(2000.0)
    assert second["cpu.interrupts"].value == pytest.approx(1000.0)


def test_steal_on_virtual_machine(tmp_path):
    first = "cpu  100 0 0 100 0 0 0 0 0 0\n"
    second = "cpu  150 0 0 150 0 0 0 100 40 0\n"  # guest (40) is inside user, not added
    _, samples = _two_step(tmp_path, first, second)
    assert samples["cpu.steal"].value == pytest.approx(50.0)
    assert samples["cpu.usage"].value == pytest.approx(75.0)


def test_counter_reset_yields_no_shares(tmp_path):
    _, samples = _two_step(tmp_path, STAT_2, STAT_1)
    assert "cpu.usage" not in samples
    assert "cpu.context_switches" not in samples


def test_offline_core_is_skipped(tmp_path):
    second = "\n".join(line for line in STAT_2.splitlines() if not line.startswith("cpu1"))
    _, samples = _two_step(tmp_path, STAT_1, second)
    assert set(samples["cpu.usage"].details) == {"cpu0"}


def test_natural_core_order(tmp_path):
    lines = ["cpu  0 0 0 0"] + [f"cpu{i} 0 0 0 0" for i in range(12)]
    lines2 = ["cpu  12 0 0 12"] + [f"cpu{i} 1 0 0 1" for i in range(12)]
    _, samples = _two_step(tmp_path, "\n".join(lines), "\n".join(lines2))
    assert list(samples["cpu.usage"].details)[:3] == ["cpu0", "cpu1", "cpu2"]
    assert list(samples["cpu.usage"].details)[-1] == "cpu11"


def test_frequency_from_cpufreq():
    samples = by_key(CpuCollector(fs=fixture_fs("workstation")).collect(1.0))
    freq = samples["cpu.frequency"]
    assert freq.value == pytest.approx(2000.0)
    assert freq.details == pytest.approx({"cpu0": 1600.0, "cpu1": 2400.0, "cpu2": 800.0,
                                          "cpu3": 3200.0})


def test_frequency_fallback_to_cpuinfo():
    samples = by_key(CpuCollector(fs=fixture_fs("laptop_amd")).collect(1.0))
    assert samples["cpu.frequency"].value == pytest.approx(2500.0)


def test_no_frequency_source():
    assert "cpu.frequency" not in by_key(CpuCollector(fs=fixture_fs("vm_old")).collect(1.0))


def test_malformed_cpuinfo_line_is_ignored(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/cpuinfo", "cpu MHz : fast\ncpu MHz : 1000.0\n")
    assert by_key(CpuCollector(fs=fs).collect(1.0))["cpu.frequency"].value == 1000.0


def test_missing_aggregate_line(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/stat", "cpu0 1 2 3 4\n")
    with pytest.raises(CollectorError):
        CpuCollector(fs=fs).collect(1.0)


def test_malformed_stat(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/stat", "cpu  1 2 x 4\n")
    with pytest.raises(CollectorError):
        CpuCollector(fs=fs).collect(1.0)


def test_missing_stat(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    remove(fs, "/proc/stat")
    collector = CpuCollector(fs=fs)
    assert not collector.available()
    with pytest.raises(CollectorError):
        collector.collect(1.0)
