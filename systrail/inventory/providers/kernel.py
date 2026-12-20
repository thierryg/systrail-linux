"""Kernel section: modules, command line, taint flags, important sysctls, cgroup version."""

from __future__ import annotations

from typing import List, Tuple

from systrail.i18n import N_
from systrail.inventory.base import PROVIDERS, InventoryContext, Provider
from systrail.inventory.node import InventoryNode

#: Bit -> (letter, meaning) of /proc/sys/kernel/tainted (Documentation/admin-guide/tainted-kernels).
TAINT_FLAGS: Tuple[Tuple[str, str], ...] = (
    ("P", "proprietary module"), ("F", "forced module load"), ("S", "out-of-spec system"),
    ("R", "forced module unload"), ("M", "machine check"), ("B", "bad page"),
    ("U", "user request"), ("D", "kernel died (oops)"), ("A", "ACPI table overridden"),
    ("W", "warning"), ("C", "staging driver"), ("I", "firmware workaround"),
    ("O", "out-of-tree module"), ("E", "unsigned module"), ("L", "soft lockup"),
    ("K", "live patched"), ("X", "auxiliary"), ("T", "randstruct build"),
    ("N", "test module"),
)

#: sysctl name -> /proc/sys path.
SYSCTLS: Tuple[str, ...] = (
    "vm.swappiness", "vm.overcommit_memory", "vm.dirty_ratio", "kernel.dmesg_restrict",
    "kernel.kptr_restrict", "kernel.perf_event_paranoid", "kernel.randomize_va_space",
    "kernel.pid_max", "fs.file-max", "fs.inotify.max_user_watches", "net.ipv4.ip_forward",
    "net.core.default_qdisc", "net.ipv4.tcp_congestion_control",
)


def decode_taint(value: int) -> str:
    """``12289`` -> ``"12289: P O E (proprietary module, out-of-tree module, unsigned module)"``."""
    if value <= 0:
        return "0 (not tainted)"
    flags: List[Tuple[str, str]] = [flag for bit, flag in enumerate(TAINT_FLAGS)
                                    if value & (1 << bit)]
    letters = " ".join(letter for letter, _ in flags)
    meanings = ", ".join(meaning for _, meaning in flags)
    return f"{value}: {letters} ({meanings})" if flags else str(value)


def cgroup_version(mounts: str) -> str:
    """``v2 (unified)``, ``hybrid (v1 + v2)``, ``v1`` or ``unknown`` from ``/proc/mounts``."""
    types = {line.split()[2] for line in mounts.splitlines() if len(line.split()) >= 3}
    if "cgroup2" in types and "cgroup" in types:
        return "hybrid (v1 + v2)"
    if "cgroup2" in types:
        return "v2 (unified)"
    if "cgroup" in types:
        return "v1"
    return "unknown"


@PROVIDERS.register("kernel")
class KernelProvider(Provider):
    """Runtime kernel configuration read from ``/proc``."""

    name = "kernel"
    title = N_("Kernel")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        node.add_if(N_("Release"), fs.read_optional("/proc/sys/kernel/osrelease"))
        modules = fs.read_optional("/proc/modules")
        if modules is not None:
            node.add(N_("Loaded modules"), sum(1 for line in modules.splitlines() if line.strip()))
        node.add_if(N_("Command line"), fs.read_optional("/proc/cmdline"))
        tainted = fs.read_int("/proc/sys/kernel/tainted")
        if tainted is not None:
            node.add(N_("Tainted"), decode_taint(tainted))
        node.add(N_("Control groups"), cgroup_version(fs.read_optional("/proc/mounts", "") or ""))
        section = node.section(N_("Sysctl"))
        for name in SYSCTLS:
            value = fs.read_optional("/proc/sys/" + name.replace(".", "/"))
            if value is not None:
                section.add(name, " ".join(value.split()))
        if not section.children:
            node.children.remove(section)
