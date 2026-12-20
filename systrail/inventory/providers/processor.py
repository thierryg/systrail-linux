"""Processor section: model, topology, frequencies, caches, features, vulnerabilities."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Set, Tuple

from systrail.collectors.base import SysFS
from systrail.core.units import format_bytes
from systrail.i18n import N_
from systrail.inventory.base import (PROVIDERS, InventoryContext, Provider, format_frequency_khz)
from systrail.inventory.node import InventoryNode

CPU_DIR = "/sys/devices/system/cpu"

#: CPU flags worth showing, in display order.
FLAGS_OF_INTEREST: Tuple[str, ...] = ("vmx", "svm", "aes", "avx", "avx2", "avx512f", "sha_ni",
                                      "rdrand", "hypervisor")

_CACHE_TYPES = {"Data": "d", "Instruction": "i", "Unified": ""}


def parse_cpuinfo(text: str) -> List[Dict[str, str]]:
    """Split ``/proc/cpuinfo`` into one ``key -> value`` mapping per block (blank-line separated).

    The trailing global block of ARM kernels (``Hardware``, ``Revision``) is kept as a block.
    """
    blocks: List[Dict[str, str]] = []
    current: Dict[str, str] = {}
    for line in text.splitlines():
        if not line.strip():
            if current:
                blocks.append(current)
                current = {}
            continue
        key, sep, value = line.partition(":")
        if sep:
            current[key.strip()] = value.strip()
    if current:
        blocks.append(current)
    return blocks


def parse_size(text: str) -> Optional[int]:
    """sysfs cache size (``48K``, ``18432K``, ``2M``) in bytes."""
    match = re.match(r"^\s*(\d+)\s*([KMG]?)", text or "")
    if not match:
        return None
    factor = {"": 1, "K": 1024, "M": 1024 ** 2, "G": 1024 ** 3}[match.group(2)]
    return int(match.group(1)) * factor


def cpu_topology(fs: SysFS, blocks: List[Dict[str, str]]) -> Tuple[int, int, int]:
    """Return ``(sockets, cores, threads)``.

    ``/proc/cpuinfo`` (``physical id``/``core id``) is used when present (x86); otherwise the
    per-CPU ``topology`` directories in sysfs (ARM, some VMs).
    """
    processors = [b for b in blocks if "processor" in b]
    threads = len(processors)
    packages: Set[str] = set()
    cores: Set[Tuple[str, str]] = set()
    if processors and all("physical id" in b and "core id" in b for b in processors):
        for block in processors:
            packages.add(block["physical id"])
            cores.add((block["physical id"], block["core id"]))
    else:
        cpu_dirs = [p for p in fs.glob(f"{CPU_DIR}/cpu[0-9]*") if re.search(r"/cpu\d+$", p)]
        threads = threads or len(cpu_dirs)
        for cpu in cpu_dirs:
            package = fs.read_optional(f"{cpu}/topology/physical_package_id")
            core = fs.read_optional(f"{cpu}/topology/core_id")
            if package is not None and core is not None:
                packages.add(package)
                cores.add((package, core))
    sockets = len(packages) or (1 if threads else 0)
    return sockets, len(cores) or threads, threads


def cache_entries(fs: SysFS) -> List[Tuple[str, str]]:
    """``[("L1d", "48 KiB"), ...]`` from cpu0's cache indexes (per-core view)."""
    entries: List[Tuple[str, str]] = []
    for index in fs.glob(f"{CPU_DIR}/cpu0/cache/index*"):
        level = fs.read_optional(f"{index}/level")
        kind = fs.read_optional(f"{index}/type", "") or ""
        size = parse_size(fs.read_optional(f"{index}/size", "") or "")
        if not level or size is None:
            continue
        label = f"L{level}{_CACHE_TYPES.get(kind, '')}"
        entries.append((label, format_bytes(size, precision=0)))
    return entries


@PROVIDERS.register("processor")
class ProcessorProvider(Provider):
    """CPU identity and capabilities from ``/proc/cpuinfo`` and ``/sys/devices/system/cpu``."""

    name = "processor"
    title = N_("Processor")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        blocks = parse_cpuinfo(fs.read_text("/proc/cpuinfo"))
        first = next((b for b in blocks if "processor" in b), blocks[0] if blocks else {})
        merged: Dict[str, str] = {}
        for block in blocks:                       # global ARM keys live in their own block
            for key, value in block.items():
                merged.setdefault(key, value)

        model = (first.get("model name") or merged.get("Model") or merged.get("Hardware")
                 or merged.get("cpu") or "")
        node.add_if(N_("Model"), model)
        node.add_if(N_("Vendor"), first.get("vendor_id") or merged.get("CPU implementer"))
        node.add_if(N_("Architecture"), getattr(ctx.uname(), "machine", ""))
        if "cpu family" in first:
            node.add(N_("Family / model / stepping"), "{} / {} / {}".format(
                first.get("cpu family", "?"), first.get("model", "?"), first.get("stepping", "?")))

        sockets, cores, threads = cpu_topology(fs, blocks)
        node.add(N_("Sockets"), sockets)
        node.add(N_("Cores"), cores)
        node.add(N_("Threads"), threads)

        freq_dir = f"{CPU_DIR}/cpu0/cpufreq"
        low = fs.read_int(f"{freq_dir}/cpuinfo_min_freq")
        high = fs.read_int(f"{freq_dir}/cpuinfo_max_freq")
        if low and high:
            node.add(N_("Frequency"), f"{format_frequency_khz(low)} - {format_frequency_khz(high)}")
        elif high:
            node.add(N_("Frequency"), format_frequency_khz(high))
        node.add_if(N_("Scaling driver"), fs.read_optional(f"{freq_dir}/scaling_driver"))
        node.add_if(N_("Governor"), fs.read_optional(f"{freq_dir}/scaling_governor"))

        caches = cache_entries(fs)
        if caches:
            cache = node.add(N_("Cache"), "cpu0")
            for label, value in caches:
                cache.add(label, value)

        flags = set((first.get("flags") or first.get("Features") or "").split())
        if "vmx" in flags:
            node.add(N_("Hardware virtualization"), "VT-x")
        elif "svm" in flags:
            node.add(N_("Hardware virtualization"), "AMD-V")
        present = [flag for flag in FLAGS_OF_INTEREST if flag in flags]
        if present:
            node.add(N_("Notable flags"), " ".join(present))
        node.add_if(N_("Microcode"), first.get("microcode"))
        node.add_if(N_("Address sizes"), first.get("address sizes"))

        vulnerabilities = fs.glob(f"{CPU_DIR}/vulnerabilities/*")
        if vulnerabilities:
            section = node.section(N_("Vulnerabilities"))
            vulnerable = 0
            for path in vulnerabilities:
                status = fs.read_optional(path, "") or ""
                if status.lower().startswith("vulnerable"):
                    vulnerable += 1
                section.add(path.rsplit("/", 1)[-1], status)
            section.value = f"{vulnerable} vulnerable / {len(vulnerabilities)}"
