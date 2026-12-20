"""Power section: batteries, AC/USB-C sources, RAPL power capping and CPU power management."""

from __future__ import annotations

import re
from typing import Optional

from systrail.collectors.base import SysFS
from systrail.i18n import N_
from systrail.inventory.base import PROVIDERS, InventoryContext, Provider, bracketed
from systrail.inventory.node import InventoryNode
from systrail.inventory.providers.sensors import format_microwatts

RAPL_ROOT = "/sys/class/powercap"
RAPL_HINT = "root only (CVE-2020-8694)"


def battery_health(fs: SysFS, path: str) -> Optional[str]:
    """``"79 % (37.4 Wh / 47.4 Wh)"`` from energy_* (µWh) or charge_* (µAh) attributes."""
    for kind, unit in (("energy", "Wh"), ("charge", "Ah")):
        full = fs.read_int(f"{path}/{kind}_full")
        design = fs.read_int(f"{path}/{kind}_full_design")
        if full and design:
            return f"{100.0 * full / design:.0f} % ({full / 1e6:.1f} {unit} / {design / 1e6:.1f} {unit})"
    return None


def energy_readable(fs: SysFS, path: str) -> str:
    """Whether the current user may read a RAPL ``energy_uj`` counter."""
    if not fs.exists(path):
        return "not available"
    try:
        with open(fs.path(path), "r", encoding="ascii") as handle:
            handle.read(32)
        return "readable"
    except OSError:
        return RAPL_HINT


def format_window(microseconds: int) -> str:
    """RAPL time window: ``27983872`` -> ``"28.0 s"``, ``2440`` -> ``"2.44 ms"``."""
    if microseconds >= 1_000_000:
        return f"{microseconds / 1e6:.1f} s"
    return f"{microseconds / 1e3:.3g} ms"


def _rapl_sort_key(path: str):
    return [int(n) for n in re.findall(r"\d+", path.rsplit("/", 1)[-1])]


@PROVIDERS.register("power")
class PowerProvider(Provider):
    """Power supplies (``/sys/class/power_supply``), RAPL domains and CPU power policy."""

    name = "power"
    title = N_("Power")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        batteries = 0
        for path in fs.glob("/sys/class/power_supply/*"):
            kind = fs.read_optional(f"{path}/type", "")
            name = path.rsplit("/", 1)[-1]
            if kind == "Battery":
                batteries += 1
                self._battery(node, fs, path, name)
            elif kind in ("Mains", "USB"):
                online = fs.read_optional(f"{path}/online")
                state = "online" if online == "1" else "offline" if online == "0" else "unknown"
                title = N_("AC adapter") if kind == "Mains" else N_("USB power source")
                source = node.add(title, f"{name}: {state}")
                if kind == "USB":
                    source.add_if(N_("USB type"), bracketed(fs.read_optional(f"{path}/usb_type")))
                    volts = fs.read_int(f"{path}/voltage_now")
                    amps = fs.read_int(f"{path}/current_max")
                    if volts and amps:
                        source.add(N_("Maximum power"), f"{volts * amps / 1e12:.1f} W")
        if not batteries:
            node.add(N_("Battery"), "none")
        self._rapl(node, ctx)
        self._cpu_power(node, ctx)

    def _battery(self, node: InventoryNode, fs: SysFS, path: str, name: str) -> None:
        model = " ".join(part for part in (
            (fs.read_optional(f"{path}/manufacturer", "") or "").strip(),
            (fs.read_optional(f"{path}/model_name", "") or "").strip()) if part)
        battery = node.add(N_("Battery"), f"{name}: {model}" if model else name)
        if fs.read_optional(f"{path}/scope") == "Device":
            battery.add(N_("Scope"), "peripheral")
        battery.add_if(N_("Technology"), fs.read_optional(f"{path}/technology"))
        battery.add_if(N_("Status"), fs.read_optional(f"{path}/status"))
        capacity = fs.read_int(f"{path}/capacity")
        if capacity is not None:
            battery.add(N_("Charge"), f"{capacity} %")
        battery.add_if(N_("Health"), battery_health(fs, path))
        cycles = fs.read_int(f"{path}/cycle_count")
        if cycles:
            battery.add(N_("Cycle count"), cycles)
        power = fs.read_int(f"{path}/power_now")
        if power:
            battery.add(N_("Power draw"), format_microwatts(power))

    def _rapl(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        domains = [p for p in fs.glob(f"{RAPL_ROOT}/*:*") if fs.exists(f"{p}/name")]
        if not domains:
            return
        section = node.add(N_("RAPL domains"), len(domains))
        for path in sorted(domains, key=lambda p: (p.rsplit("/", 1)[-1].split(":")[0],
                                                   _rapl_sort_key(p))):
            domain_id = path.rsplit("/", 1)[-1]
            domain = section.add(N_("Domain"), f"{domain_id}: {fs.read_optional(f'{path}/name', '?')}")
            enabled = fs.read_optional(f"{path}/enabled")
            if enabled is not None:
                domain.add(N_("Enabled"), "yes" if enabled == "1" else "no")
            for limit in fs.glob(f"{path}/constraint_*_power_limit_uw"):
                prefix = limit[: -len("_power_limit_uw")]
                label = fs.read_optional(f"{prefix}_name") or prefix.rsplit("/", 1)[-1]
                value = format_microwatts(fs.read_int(limit))
                window = fs.read_int(f"{prefix}_time_window_us")
                if window:
                    value += f" over {format_window(window)}"
                domain.add(N_("Power limit"), f"{label}: {value}")
            domain.add(N_("Energy counter"), energy_readable(fs, f"{path}/energy_uj"))

    def _cpu_power(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        section = node.section(N_("CPU power management"))
        freq = "/sys/devices/system/cpu/cpu0/cpufreq"
        section.add_if(N_("Scaling driver"), fs.read_optional(f"{freq}/scaling_driver"))
        section.add_if(N_("Governor"), fs.read_optional(f"{freq}/scaling_governor"))
        section.add_if(N_("Energy performance preference"),
                       fs.read_optional(f"{freq}/energy_performance_preference"))
        pstate = "/sys/devices/system/cpu/intel_pstate"
        if fs.isdir(pstate):
            section.add_if(N_("intel_pstate"), fs.read_optional(f"{pstate}/status"))
            no_turbo = fs.read_optional(f"{pstate}/no_turbo")
            if no_turbo is not None:
                section.add(N_("Turbo boost"), "disabled" if no_turbo == "1" else "enabled")
        amd = "/sys/devices/system/cpu/amd_pstate"
        if fs.isdir(amd):
            section.add_if(N_("amd_pstate"), fs.read_optional(f"{amd}/status"))
        boost = fs.read_optional("/sys/devices/system/cpu/cpufreq/boost")
        if boost is not None and not fs.isdir(pstate):
            section.add(N_("Turbo boost"), "enabled" if boost == "1" else "disabled")
        profile = fs.read_optional("/sys/firmware/acpi/platform_profile")
        if profile:
            entry = section.add(N_("Platform profile"), profile)
            entry.add_if(N_("Choices"), fs.read_optional("/sys/firmware/acpi/platform_profile_choices"))
        section.add_if(N_("PCIe ASPM policy"),
                       bracketed(fs.read_optional("/sys/module/pcie_aspm/parameters/policy")))
        if not section.children:
            node.children.remove(section)
