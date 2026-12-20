"""Network collector: interface throughput and errors (``/proc/net/dev``), TCP connections."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence

from systrail.collectors.base import COLLECTORS, Collector, CommandRunner, RateCounter, SysFS
from systrail.core.clock import Clock
from systrail.core.model import Sample
from systrail.errors import CollectorError

log = logging.getLogger(__name__)

NET_DEV = "/proc/net/dev"
TCP_TABLES = ("/proc/net/tcp", "/proc/net/tcp6")
#: ``st`` column value of an established TCP socket in ``/proc/net/tcp*``.
TCP_ESTABLISHED = "01"


@dataclass(frozen=True)
class InterfaceCounters:
    """Cumulative counters of one interface in ``/proc/net/dev``."""

    rx_bytes: int
    rx_errors: int
    rx_drops: int
    tx_bytes: int
    tx_errors: int
    tx_drops: int

    @property
    def faults(self) -> int:
        """Errors plus drops, both directions."""
        return self.rx_errors + self.rx_drops + self.tx_errors + self.tx_drops


def parse_net_dev(text: str) -> Dict[str, InterfaceCounters]:
    """Parse ``/proc/net/dev`` (two header lines, then ``iface: 16 counters``).

    The kernel prints no space after the colon when the first counter is wide
    (``eth0:123456789 ...``), hence the split on ``:`` rather than on whitespace.

    Raises:
        ValueError: when an interface line has fewer than 16 numeric counters.
    """
    interfaces: Dict[str, InterfaceCounters] = {}
    for line in text.splitlines():
        name, sep, rest = line.partition(":")
        if not sep or "|" in line:
            continue  # header lines
        fields = rest.split()
        if len(fields) < 16:
            raise ValueError(f"malformed {NET_DEV} line {line.strip()!r}")
        numbers = [int(value) for value in fields[:16]]
        interfaces[name.strip()] = InterfaceCounters(
            rx_bytes=numbers[0], rx_errors=numbers[2], rx_drops=numbers[3],
            tx_bytes=numbers[8], tx_errors=numbers[10], tx_drops=numbers[11])
    return interfaces


def count_established(text: str) -> int:
    """Count established sockets in a ``/proc/net/tcp`` or ``tcp6`` table."""
    count = 0
    for line in text.splitlines()[1:]:  # skip the header
        fields = line.split()
        if len(fields) > 3 and fields[3] == TCP_ESTABLISHED:
            count += 1
    return count


@COLLECTORS.register("network")
class NetworkCollector(Collector):
    """Reports receive/transmit throughput, errors and established TCP connections.

    All interfaces except those in ``excluded`` (loopback by default) are summed; every rate
    metric carries a per-interface breakdown in its details. Note that bridges, VPN tunnels and
    container interfaces are counted too, so traffic routed through them appears twice in the
    total: the details let the user see where it flows.
    """

    name = "network"
    keys = ("network.rx", "network.tx", "network.errors", "network.connections")

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 clock: Optional[Clock] = None, excluded: Sequence[str] = ("lo",)) -> None:
        super().__init__(fs, runner, clock)
        self.excluded = frozenset(excluded)
        self._rates = RateCounter()

    def available(self) -> bool:
        return self.fs.exists(NET_DEV)

    def _collect(self, now: float) -> List[Sample]:
        try:
            interfaces = parse_net_dev(self.fs.read_text(NET_DEV))
        except ValueError as exc:
            raise CollectorError(self.name, str(exc)) from exc
        interfaces = {name: c for name, c in interfaces.items() if name not in self.excluded}
        for name in self._rates.names():
            if name.partition(" ")[0] not in interfaces:
                self._rates.forget(name)  # interface removed (VPN down, USB unplugged...)

        per_key: Dict[str, Dict[str, float]] = {"network.rx": {}, "network.tx": {},
                                                 "network.errors": {}}
        for name, counters in interfaces.items():
            for key, value in (("network.rx", counters.rx_bytes),
                               ("network.tx", counters.tx_bytes),
                               ("network.errors", counters.faults)):
                # Interface names never contain whitespace: a safe separator.
                rate = self._rates.update(f"{name} {key}", value, now)
                if rate is not None:
                    per_key[key][name] = rate

        samples = [self.sample(key, sum(details.values()), now, details)
                   for key, details in per_key.items() if details]
        connections = self._connections()
        if connections is not None:
            samples.append(self.sample("network.connections", connections[0], now,
                                       connections[1]))
        return samples

    def _connections(self) -> Optional[tuple]:
        """Established TCP sockets (total, ``{"ipv4": n, "ipv6": n}``), None if unknown."""
        details: Dict[str, float] = {}
        for path, label in zip(TCP_TABLES, ("ipv4", "ipv6")):
            text = self.fs.read_optional(path)
            if text is not None:  # tcp6 is absent when IPv6 is disabled
                details[label] = float(count_established(text))
        if not details:
            return None
        return sum(details.values()), details
