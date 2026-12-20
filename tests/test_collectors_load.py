"""Tests of the load average collector."""

from __future__ import annotations

import pytest

from systrail.collectors.load import LoadCollector
from systrail.errors import CollectorError

from collectors_helpers import by_key, copy_fixture, fixture_fs, write


def test_load_values_and_details():
    samples = by_key(LoadCollector(fs=fixture_fs("workstation")).collect(10.0))
    assert samples["cpu.load1"].value == pytest.approx(5.83)
    assert samples["cpu.load5"].value == pytest.approx(5.06)
    assert samples["cpu.load15"].value == pytest.approx(4.81)
    assert samples["cpu.load1"].details == {"running": 8.0, "entities": 3620.0}


def test_load_without_entities_field(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/loadavg", "0.10 0.20 0.30\n")
    samples = by_key(LoadCollector(fs=fs).collect(1.0))
    assert samples["cpu.load15"].value == pytest.approx(0.30)
    assert samples["cpu.load1"].details == {}


@pytest.mark.parametrize("content", ["", "1.0 2.0", "a b c 1/2 3"])
def test_load_malformed(tmp_path, content):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/loadavg", content)
    with pytest.raises(CollectorError):
        LoadCollector(fs=fs).collect(1.0)


def test_load_available(tmp_path):
    assert LoadCollector(fs=fixture_fs("vm_old")).available()
    assert not LoadCollector(fs=fixture_fs("vm_old").__class__(str(tmp_path))).available()
