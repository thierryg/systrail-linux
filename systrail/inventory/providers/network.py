"""Network section: interfaces, addresses, default routes and DNS resolvers."""

from __future__ import annotations

import ipaddress
import json
import logging
import socket
import struct
from typing import Dict, List, Optional

from systrail.i18n import N_
from systrail.inventory.base import PROVIDERS, InventoryContext, Provider, device_driver
from systrail.inventory.node import InventoryNode

log = logging.getLogger(__name__)


def parse_ip_json(output: str) -> Dict[str, List[str]]:
    """``ip -j addr`` output -> ``ifname -> ["192.0.2.10/24", ...]``; ``{}`` if not JSON."""
    try:
        data = json.loads(output)
    except ValueError:
        return {}
    result: Dict[str, List[str]] = {}
    if not isinstance(data, list):
        return result
    for entry in data:
        if not isinstance(entry, dict) or "ifname" not in entry:
            continue
        addresses = result.setdefault(str(entry["ifname"]), [])
        for info in entry.get("addr_info", []) or []:
            if isinstance(info, dict) and info.get("local"):
                addresses.append(f"{info['local']}/{info.get('prefixlen', '?')}")
    return result


def parse_if_inet6(text: str) -> Dict[str, List[str]]:
    """``/proc/net/if_inet6`` -> ``ifname -> ["fe80::1/64", ...]`` (fallback without ``ip``)."""
    result: Dict[str, List[str]] = {}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 6 or len(parts[0]) != 32:
            continue
        try:
            address = ipaddress.IPv6Address(bytes.fromhex(parts[0]))
            prefix = int(parts[2], 16)
        except ValueError:
            continue
        result.setdefault(parts[5], []).append(f"{address}/{prefix}")
    return result


def parse_default_route(text: str) -> Optional[str]:
    """IPv4 default gateway from ``/proc/net/route`` (``"192.0.2.1 via wlan0"``)."""
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) < 8 or parts[1] != "00000000" or parts[7] != "00000000":
            continue
        try:
            gateway = socket.inet_ntoa(struct.pack("<L", int(parts[2], 16)))
        except (ValueError, struct.error, OSError):
            continue
        return f"{gateway} via {parts[0]}"
    return None


def parse_default_route6(text: str) -> Optional[str]:
    """IPv6 default gateway from ``/proc/net/ipv6_route``."""
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 10 or parts[0] != "0" * 32 or parts[1] != "00":
            continue
        if parts[4] == "0" * 32 or parts[9] == "lo":
            continue
        try:
            gateway = ipaddress.IPv6Address(bytes.fromhex(parts[4]))
        except ValueError:
            continue
        return f"{gateway} via {parts[9]}"
    return None


def parse_resolv_conf(text: str) -> Dict[str, List[str]]:
    """``nameserver`` and ``search`` entries of ``/etc/resolv.conf``."""
    result: Dict[str, List[str]] = {"nameserver": [], "search": []}
    for line in text.splitlines():
        parts = line.split("#", 1)[0].split()
        if len(parts) >= 2 and parts[0] == "nameserver":
            result["nameserver"].append(parts[1])
        elif len(parts) >= 2 and parts[0] in ("search", "domain"):
            result["search"].extend(parts[1:])
    return result


def interface_kind(ctx: InventoryContext, name: str) -> str:
    """Classify an interface from its sysfs attributes."""
    fs = ctx.fs
    base = f"/sys/class/net/{name}"
    if fs.read_optional(f"{base}/type") == "772":
        return "loopback"
    if fs.isdir(f"{base}/wireless") or fs.exists(f"{base}/phy80211"):
        return "wireless"
    if fs.isdir(f"{base}/bridge"):
        return "bridge"
    if fs.exists(f"{base}/tun_flags"):
        return "tun/tap"
    if fs.isdir(f"{base}/bonding"):
        return "bond"
    if not fs.exists(f"{base}/device"):
        return "virtual"
    return "ethernet"


@PROVIDERS.register("network")
class NetworkProvider(Provider):
    """Interfaces from ``/sys/class/net``, addresses from ``ip -j addr`` (or ``/proc``)."""

    name = "network"
    title = N_("Network")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        output = ctx.run_optional(["ip", "-j", "addr"])
        addresses = parse_ip_json(output) if output else {}
        if not addresses:
            addresses = parse_if_inet6(fs.read_optional("/proc/net/if_inet6", "") or "")

        for path in fs.glob("/sys/class/net/*"):
            name = path.rsplit("/", 1)[-1]
            kind = interface_kind(ctx, name)
            iface = node.add(N_("Interface"), name)
            iface.add(N_("Type"), kind)
            iface.add_if(N_("State"), fs.read_optional(f"{path}/operstate"))
            if kind != "loopback":
                mac = fs.read_optional(f"{path}/address")
                if mac and mac != "00:00:00:00:00:00":
                    iface.add(N_("MAC address"), mac)
            iface.add_if(N_("MTU"), fs.read_optional(f"{path}/mtu"))
            speed = fs.read_int(f"{path}/speed")
            if speed is not None and speed > 0:
                iface.add(N_("Speed"), f"{speed} Mb/s")
            if fs.exists(f"{path}/device"):
                iface.add_if(N_("Driver"), device_driver(fs, f"{path}/device"))
            for address in addresses.get(name, []):
                iface.add(N_("Address"), address)

        route = parse_default_route(fs.read_optional("/proc/net/route", "") or "")
        node.add(N_("Default route"), route or "none")
        route6 = parse_default_route6(fs.read_optional("/proc/net/ipv6_route", "") or "")
        if route6:
            node.add(N_("Default IPv6 route"), route6)

        resolv = parse_resolv_conf(fs.read_optional("/etc/resolv.conf", "") or "")
        dns = node.add(N_("DNS servers"), ", ".join(resolv["nameserver"]) or "none")
        if "127.0.0.53" in resolv["nameserver"]:
            dns.add(N_("Resolver"), "systemd-resolved (local stub)")
        if resolv["search"]:
            node.add(N_("Search domains"), " ".join(resolv["search"]))
