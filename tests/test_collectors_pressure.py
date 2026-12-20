"""Tests of the PSI collector."""

from __future__ import annotations

import pytest

from systrail.collectors.base import SysFS
from systrail.collectors.pressure import PressureCollector, parse_psi
from systrail.errors import CollectorError

from collectors_helpers import by_key, copy_fixture, fixture_fs, remove, write


def test_parse_psi():
    psi = parse_psi("some avg10=1.50 avg60=0.80 avg300=0.10 total=17\n"
                    "full avg10=0.75 avg60=0.40 avg300=0.05 total=14\n")
    assert psi["some"]["avg10"] == 1.5
    assert psi["full"]["total"] == 14


def test_parse_psi_malformed():
    with pytest.raises(ValueError):
        parse_psi("some avg10")


def test_pressure_values():
    samples = by_key(PressureCollector(fs=fixture_fs("workstation")).collect(5.0))
    assert samples["pressure.cpu"].value == pytest.approx(0.34)
    assert samples["pressure.memory"].value == pytest.approx(1.5)
    assert samples["pressure.io"].value == pytest.approx(12.99)
    assert samples["pressure.io"].details["full_avg10"] == pytest.approx(10.67)
    assert samples["pressure.io"].details["some_avg300"] == pytest.approx(0.33)
    assert "some_total" not in samples["pressure.io"].details


def test_pressure_missing_resource_is_skipped():
    samples = by_key(PressureCollector(fs=fixture_fs("laptop_amd")).collect(5.0))
    assert set(samples) == {"pressure.cpu", "pressure.memory"}
    assert "full_avg10" not in samples["pressure.cpu"].details


def test_pressure_unavailable_without_proc_pressure(tmp_path):
    assert not PressureCollector(fs=fixture_fs("vm_old")).available()
    assert PressureCollector(fs=fixture_fs("vm_old")).collect(1.0) == []
    assert PressureCollector(fs=fixture_fs("workstation")).available()
    assert not PressureCollector(fs=SysFS(str(tmp_path))).available()


def test_pressure_without_some_line(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    write(fs, "/proc/pressure/cpu", "full avg10=0.00 avg60=0.00 avg300=0.00 total=0\n")
    with pytest.raises(CollectorError):
        PressureCollector(fs=fs).collect(1.0)


def test_pressure_psi_disabled(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    for name in ("cpu", "memory", "io"):
        remove(fs, f"/proc/pressure/{name}")
    assert not PressureCollector(fs=fs).available()
