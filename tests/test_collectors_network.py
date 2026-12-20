"""Tests of the network collector."""

from __future__ import annotations

import pytest

from systrail.collectors.network import NetworkCollector, count_established, parse_net_dev
from systrail.errors import CollectorError

from collectors_helpers import by_key, copy_fixture, fixture_fs, remove, write

HEADER = ("Inter-|   Receive                                                |  Transmit\n"
          " face |bytes    packets errs drop fifo frame compressed multicast|bytes    packets "
          "errs drop fifo colls carrier compressed\n")


def _dev(**ifaces):
    lines = [HEADER.rstrip("\n")]
    for name, (rx, rerr, rdrop, tx, terr, tdrop) in ifaces.items():
        lines.append(f"{name}: {rx} 0 {rerr} {rdrop} 0 0 0 0 {tx} 0 {terr} {tdrop} 0 0 0 0")
    return "\n".join(lines) + "\n"


def test_parse_net_dev_without_space_after_colon():
    interfaces = parse_net_dev(fixture_fs("workstation").read_text("/proc/net/dev"))
    assert interfaces["wg0"].rx_bytes == 7366059800
    assert interfaces["wg0"].tx_errors == 3967
    assert interfaces["wlp0s20f3"].rx_drops == 1092
    assert "lo" in interfaces


def test_parse_net_dev_malformed():
    with pytest.raises(ValueError):
        parse_net_dev(HEADER + "eth0: 1 2 3\n")


def test_count_established():
    text = fixture_fs("workstation").read_text("/proc/net/tcp")
    assert count_established(text) == 2


def test_first_call_only_connections():
    samples = by_key(NetworkCollector(fs=fixture_fs("workstation")).collect(1.0))
    assert set(samples) == {"network.connections"}
    assert samples["network.connections"].value == 3
    assert samples["network.connections"].details == {"ipv4": 2.0, "ipv6": 1.0}


def test_rates_exclude_loopback(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/net/dev", _dev(lo=(0, 0, 0, 0, 0, 0), eth0=(0, 0, 0, 0, 0, 0),
                                    wlan0=(0, 0, 0, 0, 0, 0)))
    collector = NetworkCollector(fs=fs)
    collector.collect(0.0)
    write(fs, "/proc/net/dev", _dev(lo=(9999, 0, 0, 9999, 0, 0), eth0=(1000, 1, 2, 500, 3, 4),
                                    wlan0=(3000, 0, 0, 1500, 0, 0)))
    samples = by_key(collector.collect(2.0))
    assert samples["network.rx"].value == pytest.approx(2000.0)
    assert samples["network.tx"].value == pytest.approx(1000.0)
    assert samples["network.errors"].value == pytest.approx(5.0)
    assert samples["network.rx"].details == pytest.approx({"eth0": 500.0, "wlan0": 1500.0})


def test_custom_exclusion(tmp_path):
    fs = copy_fixture("workstation", tmp_path)
    collector = NetworkCollector(fs=fs, excluded=("lo", "docker0", "wg0"))
    collector.collect(0.0)
    samples = by_key(collector.collect(1.0))
    assert set(samples["network.rx"].details) == {"enp0s31f6", "wlp0s20f3"}


def test_interface_counter_reset_and_removal(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/net/dev", _dev(eth0=(1000, 0, 0, 1000, 0, 0)))
    collector = NetworkCollector(fs=fs)
    collector.collect(0.0)
    write(fs, "/proc/net/dev", _dev(eth0=(10, 0, 0, 10, 0, 0)))  # interface re-created
    assert "network.rx" not in by_key(collector.collect(1.0))
    write(fs, "/proc/net/dev", _dev(eth0=(20, 0, 0, 20, 0, 0)))
    assert by_key(collector.collect(2.0))["network.rx"].value == pytest.approx(10.0)
    write(fs, "/proc/net/dev", _dev())
    assert "network.rx" not in by_key(collector.collect(3.0))


def test_no_ipv6_table():
    samples = by_key(NetworkCollector(fs=fixture_fs("vm_old")).collect(1.0))
    assert samples["network.connections"].details == {"ipv4": 1.0}


def test_no_tcp_table(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    remove(fs, "/proc/net/tcp")
    assert "network.connections" not in by_key(NetworkCollector(fs=fs).collect(1.0))


def test_malformed_net_dev(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    write(fs, "/proc/net/dev", HEADER + "eth0: 1 2 three 4 5 6 7 8 9 10 11 12 13 14 15 16\n")
    with pytest.raises(CollectorError):
        NetworkCollector(fs=fs).collect(1.0)


def test_network_available(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    assert NetworkCollector(fs=fs).available()
    remove(fs, "/proc/net/dev")
    assert not NetworkCollector(fs=fs).available()
