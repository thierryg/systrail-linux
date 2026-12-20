"""GPU collector: usage, video memory, temperature and power of NVIDIA, AMD and Intel GPUs.

Each vendor is a :class:`GpuSource` strategy; :class:`GpuReader` queries every available
source once per poll and :class:`GpuCollector` combines the readings: the busiest GPU for ``gpu.usage``, the fullest for
``gpu.memory``, the hottest for ``gpu.temperature`` and the sum for ``gpu.power``.

Vendor notes:

* **NVIDIA** (proprietary driver): ``nvidia-smi`` is the only unprivileged source; it is run
  once per poll with a short timeout. When every NVIDIA PCI device is runtime-suspended
  (hybrid laptops, PRIME render offload) the query is skipped and the GPU is reported idle,
  because ``nvidia-smi`` would wake the GPU up and defeat its power management.
* **AMD** (amdgpu): ``gpu_busy_percent``, ``mem_info_vram_used/total`` and the device's hwmon
  ``temp1_input`` / ``power1_average`` (µW) are world-readable.
* **Intel** (i915/xe): the engine busyness is only available through perf events (root or
  ``CAP_PERFMON``) or debugfs, so no usage is reported. Discrete Arc GPUs expose a hwmon
  energy counter (power) and some xe GPUs a temperature: only these are read.
"""

from __future__ import annotations

import abc
import logging
import os
import re
import threading
import weakref
from dataclasses import dataclass
from typing import Dict, List, Optional

from systrail.collectors.base import COLLECTORS, Collector, CommandRunner, RateCounter, SysFS
from systrail.core.clock import Clock
from systrail.core.model import Sample
from systrail.errors import CollectorError, CommandError

log = logging.getLogger(__name__)

DRM_CARD_GLOB = "/sys/class/drm/card*"
PCI_DEVICES_GLOB = "/sys/bus/pci/devices/*"
VENDOR_NVIDIA = "0x10de"
VENDOR_AMD = "0x1002"
VENDOR_INTEL = "0x8086"
NVIDIA_SMI = "nvidia-smi"
NVIDIA_QUERY = (NVIDIA_SMI,
                "--query-gpu=index,name,utilization.gpu,memory.used,memory.total,"
                "temperature.gpu,power.draw",
                "--format=csv,noheader,nounits")
NVIDIA_TIMEOUT_S = 3.0

_CARD = re.compile(r"/card(\d+)$")


@dataclass(frozen=True)
class GpuReading:
    """Readings of one GPU; None means "not reported by this GPU/driver"."""

    ident: str
    name: str
    usage: Optional[float] = None         # percent
    memory: Optional[float] = None        # percent of VRAM in use
    temperature: Optional[float] = None   # °C
    power: Optional[float] = None         # W


class GpuSource(abc.ABC):
    """One way of reading GPUs (Strategy pattern)."""

    vendor: str = ""

    def __init__(self, fs: SysFS, runner: CommandRunner) -> None:
        self.fs = fs
        self.runner = runner

    @abc.abstractmethod
    def available(self) -> bool:
        """Whether this source can report at least one GPU on this machine."""

    @abc.abstractmethod
    def read(self, now: float) -> List[GpuReading]:
        """Return the current readings; raise :class:`CommandError` / ``OSError`` on failure."""

    def drm_cards(self, vendor_id: str) -> List[str]:
        """DRM card device directories (``/sys/class/drm/cardN``) of a PCI vendor."""
        cards = []
        for card in self.fs.glob(DRM_CARD_GLOB):
            if _CARD.search(card) and \
                    (self.fs.read_optional(f"{card}/device/vendor") or "").lower() == vendor_id:
                cards.append(card)
        return cards

    def hwmon_dir(self, card: str) -> Optional[str]:
        """The hwmon directory of a DRM card, if its driver registers one."""
        found = self.fs.glob(f"{card}/device/hwmon/hwmon*")
        return found[0] if found else None


def _optional_float(text: str) -> Optional[float]:
    """Parse an ``nvidia-smi`` CSV field; ``[N/A]``, ``N/A`` and ``[Not Supported]`` -> None."""
    text = text.strip()
    try:
        return float(text)
    except ValueError:
        return None


def parse_nvidia_smi(output: str) -> List[GpuReading]:
    """Parse the CSV output of :data:`NVIDIA_QUERY`.

    Raises:
        ValueError: when a line does not have the 7 requested columns.
    """
    readings: List[GpuReading] = []
    for line in output.splitlines():
        if not line.strip():
            continue
        fields = [field.strip() for field in line.split(",")]
        if len(fields) < 7:
            raise ValueError(f"unexpected nvidia-smi line {line!r}")
        # The name may contain commas: the 5 numeric columns are always the last ones.
        index, name = fields[0], ", ".join(fields[1:-5])
        usage, mem_used, mem_total, temperature, power = (_optional_float(f) for f in fields[-5:])
        memory = None
        if mem_used is not None and mem_total:
            memory = 100.0 * mem_used / mem_total
        readings.append(GpuReading(f"nvidia{index}", name, usage, memory, temperature, power))
    return readings


class NvidiaSmiSource(GpuSource):
    """NVIDIA GPUs through ``nvidia-smi`` (one invocation per poll)."""

    vendor = "nvidia"

    def __init__(self, fs: SysFS, runner: CommandRunner) -> None:
        super().__init__(fs, runner)
        self._installed: Optional[bool] = None  # cached: which() walks $PATH

    def available(self) -> bool:
        if self._installed is None:
            self._installed = self.runner.which(NVIDIA_SMI) is not None
            if not self._installed:
                log.debug("nvidia-smi is not installed: NVIDIA GPUs are not monitored")
        return self._installed

    def nvidia_pci_devices(self) -> List[str]:
        """PCI display controllers (class 0x03xxxx) made by NVIDIA."""
        devices = []
        for device in self.fs.glob(PCI_DEVICES_GLOB):
            vendor = (self.fs.read_optional(f"{device}/vendor") or "").lower()
            pci_class = (self.fs.read_optional(f"{device}/class") or "").lower()
            if vendor == VENDOR_NVIDIA and pci_class.startswith("0x03"):
                devices.append(device)
        return devices

    def all_suspended(self) -> bool:
        """True when every NVIDIA GPU is runtime-suspended (querying it would wake it up)."""
        devices = self.nvidia_pci_devices()
        return bool(devices) and all(
            self.fs.read_optional(f"{d}/power/runtime_status") == "suspended" for d in devices)

    def read(self, now: float) -> List[GpuReading]:
        if self.all_suspended():
            return [GpuReading(f"nvidia{i}", os.path.basename(d), usage=0.0)
                    for i, d in enumerate(self.nvidia_pci_devices())]
        output = self.runner.run(NVIDIA_QUERY, timeout=NVIDIA_TIMEOUT_S)
        return parse_nvidia_smi(output)


class AmdgpuSource(GpuSource):
    """AMD GPUs through the amdgpu sysfs interface."""

    vendor = "amd"

    def available(self) -> bool:
        return any(self.fs.exists(f"{card}/device/gpu_busy_percent")
                   for card in self.drm_cards(VENDOR_AMD))

    def read(self, now: float) -> List[GpuReading]:
        readings = []
        for card in self.drm_cards(VENDOR_AMD):
            device = f"{card}/device"
            busy = self.fs.read_int(f"{device}/gpu_busy_percent")
            if busy is None:
                continue  # not an amdgpu device (radeon) or GPU powered down
            used = self.fs.read_int(f"{device}/mem_info_vram_used")
            total = self.fs.read_int(f"{device}/mem_info_vram_total")
            memory = 100.0 * used / total if used is not None and total else None
            temperature = power = None
            hwmon = self.hwmon_dir(card)
            if hwmon:
                millideg = self.fs.read_int(f"{hwmon}/temp1_input")
                temperature = None if millideg is None else millideg / 1000.0
                microwatts = self.fs.read_int(f"{hwmon}/power1_average")
                if microwatts is None:
                    microwatts = self.fs.read_int(f"{hwmon}/power1_input")
                power = None if microwatts is None else microwatts / 1e6
            name = os.path.basename(card)
            readings.append(GpuReading(f"amd:{name}", name, float(busy), memory,
                                       temperature, power))
        return readings


class IntelSource(GpuSource):
    """Intel GPUs: only the hwmon power (energy counter) and temperature, when exposed."""

    vendor = "intel"

    def __init__(self, fs: SysFS, runner: CommandRunner) -> None:
        super().__init__(fs, runner)
        self._rates = RateCounter()

    def _hwmons(self) -> Dict[str, str]:
        result = {}
        for card in self.drm_cards(VENDOR_INTEL):
            hwmon = self.hwmon_dir(card)
            if hwmon and (self.fs.exists(f"{hwmon}/energy1_input")
                          or self.fs.exists(f"{hwmon}/temp1_input")):
                result[os.path.basename(card)] = hwmon
        return result

    def available(self) -> bool:
        return bool(self._hwmons())

    def read(self, now: float) -> List[GpuReading]:
        readings = []
        for name, hwmon in self._hwmons().items():
            power = None
            energy_uj = self.fs.read_int(f"{hwmon}/energy1_input")
            if energy_uj is not None:
                rate = self._rates.update(name, energy_uj, now)  # µJ/s = µW
                power = None if rate is None else rate / 1e6
            millideg = self.fs.read_int(f"{hwmon}/temp1_input")
            temperature = None if millideg is None else millideg / 1000.0
            readings.append(GpuReading(f"intel:{name}", name, temperature=temperature,
                                       power=power))
        return readings


#: Source classes tried by :class:`GpuReader`, in reporting order.
DEFAULT_SOURCES = (NvidiaSmiSource, AmdgpuSource, IntelSource)


class GpuReader:
    """Queries every available :class:`GpuSource` at most once per poll (Composite + memo).

    Both :class:`GpuCollector` and the energy collector (GPU power is a component of
    ``power.total``) need the GPU readings; :meth:`shared` hands them the same reader for a
    given runner and filesystem root, and :meth:`read` caches the result of the last ``now``
    so that ``nvidia-smi`` runs once per poll whatever the number of consumers.

    A failing source (``nvidia-smi`` timing out, a driver error) is logged and ignored as long
    as another source produced readings; when every source fails, :class:`CollectorError` is
    raised.
    """

    _shared: "weakref.WeakKeyDictionary[CommandRunner, Dict[str, GpuReader]]" = \
        weakref.WeakKeyDictionary()
    _shared_lock = threading.Lock()

    def __init__(self, fs: SysFS, runner: CommandRunner,
                 sources: Optional[List[GpuSource]] = None) -> None:
        self.fs = fs
        self.runner = runner
        self.sources: List[GpuSource] = sources if sources is not None else \
            [cls(fs, runner) for cls in DEFAULT_SOURCES]
        self._lock = threading.Lock()
        self._last_now: Optional[float] = None
        self._last: List[GpuReading] = []
        self._last_error: Optional[CollectorError] = None

    @classmethod
    def shared(cls, fs: SysFS, runner: CommandRunner) -> "GpuReader":
        """The reader shared by every consumer using this ``runner`` and ``fs`` root."""
        with cls._shared_lock:
            per_root = cls._shared.setdefault(runner, {})
            reader = per_root.get(fs.root)
            if reader is None:
                reader = per_root[fs.root] = cls(fs, runner)
            return reader

    def active_sources(self) -> List[GpuSource]:
        return [source for source in self.sources if source.available()]

    def available(self) -> bool:
        return bool(self.active_sources())

    def read(self, now: float) -> List[GpuReading]:
        """Readings of every available source at ``now`` (cached for repeated ``now``)."""
        with self._lock:
            if self._last_now is not None and now == self._last_now:
                if self._last_error is not None:
                    raise self._last_error
                return list(self._last)
            self._last_now = now
            self._last, self._last_error = [], None
            readings: List[GpuReading] = []
            errors: List[str] = []
            sources = self.active_sources()
            for source in sources:
                try:
                    readings.extend(source.read(now))
                except (CommandError, OSError, ValueError) as exc:
                    log.warning("GPU source %s failed: %s", source.vendor, exc)
                    errors.append(f"{source.vendor}: {exc}")
            if errors and len(errors) == len(sources):
                self._last_error = CollectorError("gpu", "; ".join(errors))
                raise self._last_error
            self._last = readings
            return list(readings)


@COLLECTORS.register("gpu")
class GpuCollector(Collector):
    """Reports the combined readings of every GPU (see :class:`GpuReader`).

    The busiest GPU gives ``gpu.usage``, the fullest ``gpu.memory``, the hottest
    ``gpu.temperature``, and ``gpu.power`` is the sum. Details carry one value per GPU
    identifier (``nvidia0``, ``amd:card0``...). ``sources`` replaces the default strategies
    (tests, or a user wanting to disable one vendor); the reader is then private.
    """

    name = "gpu"
    keys = ("gpu.usage", "gpu.memory", "gpu.temperature", "gpu.power")

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 clock: Optional[Clock] = None,
                 sources: Optional[List[GpuSource]] = None) -> None:
        super().__init__(fs, runner, clock)
        self.reader = GpuReader(self.fs, self.runner, sources) if sources is not None \
            else GpuReader.shared(self.fs, self.runner)

    @property
    def sources(self) -> List[GpuSource]:
        return self.reader.sources

    def available(self) -> bool:
        return self.reader.available()

    def _collect(self, now: float) -> List[Sample]:
        readings = self.reader.read(now)
        samples: List[Sample] = []
        for key, attribute, combine in (("gpu.usage", "usage", max),
                                        ("gpu.memory", "memory", max),
                                        ("gpu.temperature", "temperature", max),
                                        ("gpu.power", "power", sum)):
            details = {r.ident: getattr(r, attribute) for r in readings
                       if getattr(r, attribute) is not None}
            if details:
                samples.append(self.sample(key, combine(details.values()), now, details))
        return samples
