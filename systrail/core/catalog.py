"""Catalog of every metric SysTrail knows (single source of truth).

Collectors produce samples for these keys, the configuration derives its defaults from them, the
UI lists them in the settings and the documentation's metric reference is checked against them by
the tests. Adding a metric means: add a :class:`MetricSpec` here, produce it in a collector, and
add its English label/description to the translation catalogs.
"""

from __future__ import annotations

from typing import Dict, List, Tuple

from systrail.core.model import Comparator, Family, MetricSpec, ThresholdDefaults, Unit

_T = ThresholdDefaults

#: Every metric has a default threshold, disabled unless it is a common need, so that enabling
#: one in the settings starts from a meaningful limit in the metric's own unit. An uptime alert
#: rarely makes sense: its default (one year) is only a placeholder.
UPTIME_LIMIT_S = 365 * 86400

CATALOG: Tuple[MetricSpec, ...] = (
    # --- CPU -------------------------------------------------------------------------------
    MetricSpec("cpu.usage", "CPU usage", "CPU", Family.CPU, Unit.PERCENT,
               "Share of CPU time not idle, all cores (from /proc/stat)", "#3b82f6",
               maximum=100, threshold=_T(90, duration_s=30, enabled=True)),
    MetricSpec("cpu.iowait", "CPU I/O wait", "IOW", Family.CPU, Unit.PERCENT,
               "Share of CPU time idle while waiting for I/O", "#0ea5e9",
               maximum=100, threshold=_T(25, duration_s=60), enabled_by_default=False),
    MetricSpec("cpu.steal", "CPU steal time", "STL", Family.CPU, Unit.PERCENT,
               "Share of CPU time taken by the hypervisor (virtual machines)", "#6366f1",
               maximum=100, threshold=_T(10, duration_s=60), enabled_by_default=False),
    MetricSpec("cpu.frequency", "CPU frequency", "MHz", Family.CPU, Unit.MEGAHERTZ,
               "Average current frequency of the online cores (cpufreq)", "#8b5cf6",
               threshold=_T(6000, duration_s=60), enabled_by_default=False),
    MetricSpec("cpu.temperature", "CPU temperature", "TMP", Family.CPU, Unit.CELSIUS,
               "Package or highest core temperature (hwmon coretemp/k10temp, thermal zones)",
               "#ef4444", maximum=110, threshold=_T(90, duration_s=10, enabled=True)),
    MetricSpec("cpu.load1", "Load average (1 min)", "LD1", Family.CPU, Unit.LOAD,
               "Run-queue load average over 1 minute (/proc/loadavg)", "#a855f7",
               threshold=_T(16, duration_s=60)),
    MetricSpec("cpu.load5", "Load average (5 min)", "LD5", Family.CPU, Unit.LOAD,
               "Run-queue load average over 5 minutes", "#c084fc",
               threshold=_T(16, duration_s=60), enabled_by_default=False),
    MetricSpec("cpu.load15", "Load average (15 min)", "L15", Family.CPU, Unit.LOAD,
               "Run-queue load average over 15 minutes", "#d8b4fe",
               threshold=_T(16, duration_s=60), enabled_by_default=False),
    MetricSpec("cpu.throttling", "CPU thermal throttling", "THR", Family.CPU, Unit.PER_SECOND,
               "Thermal throttling events per second, package and cores (thermal_throttle)",
               "#f43f5e", threshold=_T(1, duration_s=30)),
    MetricSpec("cpu.context_switches", "Context switches", "CSW", Family.CPU, Unit.PER_SECOND,
               "Context switches per second", "#64748b", threshold=_T(200_000, duration_s=60),
               enabled_by_default=False),
    MetricSpec("cpu.interrupts", "Interrupts", "IRQ", Family.CPU, Unit.PER_SECOND,
               "Hardware and software interrupts per second", "#94a3b8",
               threshold=_T(100_000, duration_s=60), enabled_by_default=False),
    # --- GPU -------------------------------------------------------------------------------
    MetricSpec("gpu.usage", "GPU usage", "GPU", Family.GPU, Unit.PERCENT,
               "Utilization of the busiest GPU (NVIDIA NVML/nvidia-smi, AMD amdgpu, Intel i915)",
               "#22c55e", maximum=100, threshold=_T(95, duration_s=60)),
    MetricSpec("gpu.memory", "GPU memory", "VRM", Family.GPU, Unit.PERCENT,
               "Video memory in use", "#16a34a", maximum=100, threshold=_T(95, duration_s=30)),
    MetricSpec("gpu.temperature", "GPU temperature", "GTM", Family.GPU, Unit.CELSIUS,
               "Temperature of the hottest GPU", "#dc2626", maximum=110,
               threshold=_T(90, duration_s=10, enabled=True)),
    MetricSpec("gpu.power", "GPU power", "GPW", Family.GPU, Unit.WATTS,
               "Power drawn by the GPUs", "#84cc16", threshold=_T(150, duration_s=60),
               enabled_by_default=False),
    # --- Memory ----------------------------------------------------------------------------
    MetricSpec("memory.usage", "Memory usage", "RAM", Family.MEMORY, Unit.PERCENT,
               "RAM in use, excluding reclaimable cache (MemTotal - MemAvailable)", "#f59e0b",
               maximum=100, threshold=_T(90, duration_s=30, enabled=True)),
    MetricSpec("memory.available", "Memory available", "AVL", Family.MEMORY, Unit.BYTES,
               "Memory available for new applications (MemAvailable)", "#fbbf24",
               threshold=_T(512 * 1024 ** 2, Comparator.BELOW, 30), enabled_by_default=False),
    MetricSpec("memory.swap", "Swap usage", "SWP", Family.MEMORY, Unit.PERCENT,
               "Swap space in use", "#d97706", maximum=100, threshold=_T(50, duration_s=60)),
    MetricSpec("memory.dirty", "Dirty memory", "DRT", Family.MEMORY, Unit.BYTES,
               "Page cache waiting to be written back to disk", "#b45309",
               threshold=_T(1024 ** 3, duration_s=60), enabled_by_default=False),
    # --- Disk I/O --------------------------------------------------------------------------
    MetricSpec("disk.read", "Disk read", "RD", Family.DISK, Unit.BYTES_PER_SECOND,
               "Bytes read per second, all physical disks (/proc/diskstats)", "#14b8a6",
               threshold=_T(500 * 1024 ** 2, duration_s=60)),
    MetricSpec("disk.write", "Disk write", "WR", Family.DISK, Unit.BYTES_PER_SECOND,
               "Bytes written per second, all physical disks", "#f97316",
               threshold=_T(500 * 1024 ** 2, duration_s=60)),
    MetricSpec("disk.iops", "Disk IOPS", "IOP", Family.DISK, Unit.PER_SECOND,
               "Completed read and write operations per second", "#0d9488",
               threshold=_T(20_000, duration_s=60), enabled_by_default=False),
    MetricSpec("disk.busy", "Disk busy time", "BSY", Family.DISK, Unit.PERCENT,
               "Utilization of the busiest disk (time with I/O in flight)", "#0f766e",
               maximum=100, threshold=_T(95, duration_s=60)),
    # --- Network ---------------------------------------------------------------------------
    MetricSpec("network.rx", "Network in", "IN", Family.NETWORK, Unit.BYTES_PER_SECOND,
               "Bytes received per second, all interfaces except loopback (/proc/net/dev)",
               "#06b6d4", threshold=_T(100 * 1024 ** 2, duration_s=60)),
    MetricSpec("network.tx", "Network out", "OUT", Family.NETWORK, Unit.BYTES_PER_SECOND,
               "Bytes sent per second, all interfaces except loopback", "#ec4899",
               threshold=_T(100 * 1024 ** 2, duration_s=60)),
    MetricSpec("network.errors", "Network errors", "ERR", Family.NETWORK, Unit.PER_SECOND,
               "Receive and transmit errors and drops per second", "#e11d48",
               threshold=_T(10, duration_s=30)),
    MetricSpec("network.connections", "TCP connections", "TCP", Family.NETWORK, Unit.COUNT,
               "Established TCP connections, IPv4 and IPv6 (/proc/net/tcp*)", "#0891b2",
               threshold=_T(5000, duration_s=60), enabled_by_default=False),
    # --- Filesystems -----------------------------------------------------------------------
    MetricSpec("filesystem.usage", "Filesystem usage", "FS", Family.FILESYSTEM, Unit.PERCENT,
               "Usage of the fullest local filesystem (statvfs)", "#a16207", maximum=100,
               threshold=_T(90, enabled=True)),
    MetricSpec("filesystem.inodes", "Inode usage", "INO", Family.FILESYSTEM, Unit.PERCENT,
               "Inode usage of the fullest local filesystem", "#854d0e", maximum=100,
               threshold=_T(90)),
    # --- Pressure stall information ----------------------------------------------------------
    MetricSpec("pressure.cpu", "CPU pressure", "PSC", Family.PRESSURE, Unit.PERCENT,
               "Share of time some tasks stalled waiting for CPU, 10 s average (PSI)", "#2563eb",
               maximum=100, threshold=_T(50, duration_s=60), enabled_by_default=False),
    MetricSpec("pressure.memory", "Memory pressure", "PSM", Family.PRESSURE, Unit.PERCENT,
               "Share of time some tasks stalled waiting for memory, 10 s average (PSI)",
               "#ca8a04", maximum=100, threshold=_T(20, duration_s=30), enabled_by_default=False),
    MetricSpec("pressure.io", "I/O pressure", "PSI", Family.PRESSURE, Unit.PERCENT,
               "Share of time some tasks stalled waiting for I/O, 10 s average (PSI)", "#0f766e",
               maximum=100, threshold=_T(40, duration_s=60), enabled_by_default=False),
    # --- Sensors and power -----------------------------------------------------------------
    MetricSpec("sensors.temperature", "Highest temperature", "HOT", Family.SENSORS, Unit.CELSIUS,
               "Highest temperature reported by any hwmon sensor or thermal zone", "#b91c1c",
               maximum=110, threshold=_T(95, duration_s=10)),
    MetricSpec("sensors.disk_temperature", "Disk temperature", "DSK", Family.SENSORS,
               Unit.CELSIUS, "Temperature of the hottest drive (hwmon nvme, drivetemp)",
               "#e879f9", maximum=100, threshold=_T(70, duration_s=60, enabled=True)),
    MetricSpec("sensors.fan", "Fan speed", "FAN", Family.SENSORS, Unit.RPM,
               "Speed of the fastest fan (hwmon)", "#475569", threshold=_T(5000, duration_s=60),
               enabled_by_default=False),
    MetricSpec("power.battery", "Battery level", "BAT", Family.POWER, Unit.PERCENT,
               "Remaining battery capacity (power_supply)", "#65a30d", maximum=100,
               threshold=_T(15, Comparator.BELOW, enabled=True)),
    MetricSpec("power.draw", "Battery discharge", "DIS", Family.POWER, Unit.WATTS,
               "Power drawn from the battery while discharging", "#4d7c0f",
               threshold=_T(60, duration_s=60), enabled_by_default=False),
    MetricSpec("power.cpu", "CPU package power", "CPW", Family.POWER, Unit.WATTS,
               "Power of the CPU packages from the RAPL energy counters (powercap)", "#eab308",
               threshold=_T(100, duration_s=60)),
    MetricSpec("power.platform", "Platform power", "PSY", Family.POWER, Unit.WATTS,
               "Power of the whole platform from the RAPL psys domain (recent Intel laptops)",
               "#ca8a04", threshold=_T(120, duration_s=60), enabled_by_default=False),
    MetricSpec("power.total", "System power", "PWR", Family.POWER, Unit.WATTS,
               "Best estimate of the system power: RAPL psys, else battery discharge, else CPU "
               "package plus GPU power", "#facc15", threshold=_T(150, duration_s=60)),
    MetricSpec("power.energy", "Energy consumed", "NRG", Family.POWER, Unit.WATT_HOURS,
               "Energy consumed since SysTrail started, integrated from the system power",
               "#a3e635", threshold=_T(1000)),
    # --- System ----------------------------------------------------------------------------
    MetricSpec("system.processes", "Processes", "PRC", Family.SYSTEM, Unit.COUNT,
               "Number of processes", "#7c3aed", threshold=_T(5000, duration_s=60),
               enabled_by_default=False),
    MetricSpec("system.threads", "Threads", "THD", Family.SYSTEM, Unit.COUNT,
               "Number of threads, all processes", "#6d28d9", threshold=_T(50_000, duration_s=60),
               enabled_by_default=False),
    MetricSpec("system.zombies", "Zombie processes", "ZMB", Family.SYSTEM, Unit.COUNT,
               "Processes in the zombie state", "#9333ea", threshold=_T(20, duration_s=60),
               enabled_by_default=False),
    MetricSpec("system.file_descriptors", "Open files", "FD", Family.SYSTEM, Unit.PERCENT,
               "Allocated file handles relative to fs.file-max", "#be185d", maximum=100,
               threshold=_T(80), enabled_by_default=False),
    MetricSpec("system.uptime", "Uptime", "UP", Family.SYSTEM, Unit.SECONDS,
               "Time since boot", "#334155", threshold=_T(UPTIME_LIMIT_S),
               enabled_by_default=False),
)

_BY_KEY: Dict[str, MetricSpec] = {spec.key: spec for spec in CATALOG}
if len(_BY_KEY) != len(CATALOG):  # pragma: no cover - guarded by the tests too
    raise RuntimeError("duplicate metric key in the catalog")

#: Default tray indicators: (id, short label, metric keys). Each indicator is one tray icon;
#: an indicator may plot two metrics (disk read/write, network in/out) as two series.
DEFAULT_INDICATORS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("cpu", "CPU", ("cpu.usage",)),
    ("gpu", "GPU", ("gpu.usage",)),
    ("memory", "RAM", ("memory.usage",)),
    ("disk", "I/O", ("disk.read", "disk.write")),
    ("network", "NET", ("network.rx", "network.tx")),
    ("temperature", "TMP", ("cpu.temperature", "gpu.temperature")),
    ("power", "PWR", ("power.total",)),
)


def get_spec(key: str) -> MetricSpec:
    """Return the spec of ``key``; raise :class:`KeyError` for an unknown metric."""
    try:
        return _BY_KEY[key]
    except KeyError:
        raise KeyError(f"unknown metric: {key!r}") from None


def has_spec(key: str) -> bool:
    return key in _BY_KEY


def keys() -> List[str]:
    return [spec.key for spec in CATALOG]


def by_family() -> Dict[Family, List[MetricSpec]]:
    groups: Dict[Family, List[MetricSpec]] = {}
    for spec in CATALOG:
        groups.setdefault(spec.family, []).append(spec)
    return groups
