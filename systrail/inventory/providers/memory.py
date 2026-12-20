"""Memory section: RAM, swap devices, zram, huge pages and (when readable) DIMM modules."""

from __future__ import annotations

import logging
from typing import Dict, List, Optional

from systrail.core.units import format_bytes
from systrail.i18n import N_
from systrail.inventory.base import PROVIDERS, InventoryContext, Provider, bracketed
from systrail.inventory.node import InventoryNode

log = logging.getLogger(__name__)


def parse_meminfo(text: str) -> Dict[str, int]:
    """``/proc/meminfo`` as ``key -> value``; ``kB`` values are converted to bytes."""
    result: Dict[str, int] = {}
    for line in text.splitlines():
        key, sep, rest = line.partition(":")
        parts = rest.split()
        if not sep or not parts:
            continue
        try:
            value = int(parts[0])
        except ValueError:
            continue
        if len(parts) > 1 and parts[1].lower() == "kb":
            value *= 1024
        result[key.strip()] = value
    return result


def parse_swaps(text: str) -> List[Dict[str, str]]:
    """``/proc/swaps`` rows (header skipped); sizes are in KiB in the kernel file."""
    rows: List[Dict[str, str]] = []
    for line in text.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 5:
            rows.append({"name": parts[0].replace("\\040", " "), "type": parts[1],
                         "size": parts[2], "used": parts[3], "priority": parts[4]})
    return rows


def parse_dmidecode_memory(output: str) -> List[Dict[str, str]]:
    """Populated ``Memory Device`` records of ``dmidecode -t memory``."""
    devices: List[Dict[str, str]] = []
    current: Optional[Dict[str, str]] = None
    for line in output.splitlines():
        if line.strip() == "Memory Device":
            current = {}
            devices.append(current)
            continue
        if current is None:
            continue
        if not line.strip():
            current = None
            continue
        if line.startswith("\t\t"):
            continue                       # multi-line values (e.g. feature lists)
        key, sep, value = line.strip().partition(":")
        if sep:
            current[key.strip()] = value.strip()
    return [d for d in devices if d.get("Size") and not d["Size"].lower().startswith("no module")]


@PROVIDERS.register("memory")
class MemoryProvider(Provider):
    """RAM and swap from ``/proc``; DIMM details only when ``dmidecode`` works without root."""

    name = "memory"
    title = N_("Memory")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        info = parse_meminfo(fs.read_text("/proc/meminfo"))
        if "MemTotal" in info:
            node.add(N_("Total RAM"), format_bytes(info["MemTotal"]))
        if "MemAvailable" in info:
            node.add(N_("Available"), format_bytes(info["MemAvailable"]))
        swap_total = info.get("SwapTotal", 0)
        node.add(N_("Swap"), format_bytes(swap_total) if swap_total else "none")

        swaps_text = fs.read_optional("/proc/swaps")
        rows = parse_swaps(swaps_text) if swaps_text else []
        if rows:
            devices = node.section(N_("Swap devices"))
            for row in rows:
                try:
                    size = format_bytes(int(row["size"]) * 1024)
                    used = format_bytes(int(row["used"]) * 1024)
                except ValueError:
                    size = used = "?"
                devices.add(row["name"], f"{row['type']}, {size}, used {used}, "
                                         f"priority {row['priority']}")

        for zram in fs.glob("/sys/block/zram*"):
            disksize = fs.read_int(f"{zram}/disksize", 0) or 0
            if disksize <= 0:
                continue
            zram_node = node.add(N_("zram"), f"{zram.rsplit('/', 1)[-1]}: {format_bytes(disksize)}")
            zram_node.add_if(N_("Compression"),
                             bracketed(fs.read_optional(f"{zram}/comp_algorithm")))
            stat = (fs.read_optional(f"{zram}/mm_stat", "") or "").split()
            if len(stat) >= 2 and stat[0].isdigit() and stat[1].isdigit():
                zram_node.add(N_("Stored"), f"{format_bytes(int(stat[0]))} "
                                            f"-> {format_bytes(int(stat[1]))}")

        pages = info.get("HugePages_Total", 0)
        page_size = info.get("Hugepagesize", 0)
        node.add(N_("Huge pages"), f"{pages} x {format_bytes(page_size)}" if pages else "0")
        node.add_if(N_("Transparent huge pages"),
                    bracketed(fs.read_optional("/sys/kernel/mm/transparent_hugepage/enabled")))

        output = ctx.run_optional(["dmidecode", "-t", "memory"])
        modules = parse_dmidecode_memory(output) if output else []
        if modules:
            section = node.add(N_("Memory modules"), len(modules))
            for module in modules:
                description = " ".join(part for part in (
                    module.get("Size", ""), module.get("Type", ""),
                    module.get("Configured Memory Speed") or module.get("Speed", ""),
                    module.get("Manufacturer", ""), module.get("Part Number", ""))
                    if part and part.lower() not in ("unknown", "not specified"))
                section.add(module.get("Locator", "DIMM"), description)
