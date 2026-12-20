"""Inventory providers framework: shared context, Provider base class, registry, helpers.

Each section of the inventory is produced by one :class:`Provider` subclass (Strategy). The
base class implements the invariant part of the algorithm (Template Method): create the section
node, call :meth:`Provider.populate`, and isolate failures so that one broken source adds an
``Error`` node instead of aborting the whole inventory.
"""

from __future__ import annotations

import abc
import logging
import os
import re
import shlex
from typing import Any, Callable, ClassVar, Dict, List, Mapping, Optional

from systrail.collectors.base import CommandRunner, SysFS
from systrail.core.registry import Registry
from systrail.errors import CommandError
from systrail.i18n import N_
from systrail.inventory.node import InventoryNode
from systrail.platform import PlatformInfo, detect_platform

log = logging.getLogger(__name__)

ERROR_TITLE = N_("Error")

UnameFunc = Callable[[], Any]           # returns an object with sysname/nodename/release/...
StatvfsFunc = Callable[[str], Any]      # returns an object with f_blocks/f_bfree/f_bavail/f_frsize


class InventoryContext:
    """Everything a provider may read, injected once (Dependency Injection + lazy caches).

    Expensive or shared lookups (platform detection, ``lspci`` names) are computed on first use
    and cached, so several providers can use them for the cost of one call.
    """

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 env: Optional[Mapping[str, str]] = None, uname: Optional[UnameFunc] = None,
                 statvfs: Optional[StatvfsFunc] = None,
                 platform: Optional[PlatformInfo] = None) -> None:
        self.fs = fs or SysFS()
        self.runner = runner or CommandRunner()
        self.env: Mapping[str, str] = os.environ if env is None else env
        self.uname: UnameFunc = uname or os.uname
        self.statvfs: StatvfsFunc = statvfs or self.fs.statvfs
        self._platform = platform
        self._lspci: Optional[Dict[str, Dict[str, str]]] = None

    @property
    def platform(self) -> PlatformInfo:
        """Detected platform (lazy, cached)."""
        if self._platform is None:
            self._platform = detect_platform(self.fs, self.env, self.runner)
        return self._platform

    def run_optional(self, args: List[str], timeout: float = 5.0) -> Optional[str]:
        """Output of an optional tool, or ``None`` when it is missing or fails (never raises)."""
        try:
            if not self.runner.which(args[0]):
                return None
            return self.runner.run(args, timeout=timeout)
        except CommandError as exc:
            log.debug("optional command %s failed: %s", args[0], exc)
            return None

    @property
    def pci_names(self) -> Dict[str, Dict[str, str]]:
        """``lspci -mm -nn`` names by full PCI slot (``0000:00:02.0``); ``{}`` without lspci."""
        if self._lspci is None:
            output = self.run_optional(["lspci", "-mm", "-nn"])
            self._lspci = parse_lspci_mm(output) if output else {}
        return self._lspci


_BRACKET_ID = re.compile(r"^(.*?)\s*\[([0-9a-fA-F]{4})\]$")


def _split_name(field: str) -> Dict[str, str]:
    match = _BRACKET_ID.match(field.strip())
    if match:
        return {"name": match.group(1).strip(), "id": match.group(2).lower()}
    return {"name": field.strip(), "id": ""}


def normalize_pci_slot(slot: str) -> str:
    """``02:00.0`` -> ``0000:02:00.0``; ``00000000:02:00.0`` (nvidia-smi) -> ``0000:02:00.0``."""
    slot = slot.strip().lower()
    parts = slot.split(":")
    if len(parts) == 2:
        return "0000:" + slot
    if len(parts) == 3:
        return f"{parts[0][-4:].zfill(4)}:{parts[1]}:{parts[2]}"
    return slot


def parse_lspci_mm(output: str) -> Dict[str, Dict[str, str]]:
    """Parse ``lspci -mm -nn`` (machine-readable, numeric+names) output.

    Line format: ``slot "class [cccc]" "vendor [vvvv]" "device [dddd]" [-rXX] [-pXX]
    "subvendor" "subdevice"``. Returns ``slot -> {class, class_id, vendor, vendor_id, device,
    device_id}``; malformed lines are skipped.
    """
    result: Dict[str, Dict[str, str]] = {}
    for line in output.splitlines():
        try:
            fields = shlex.split(line)
        except ValueError:
            continue
        fields = [f for f in fields if not re.match(r"^-[rp][0-9a-fA-F]+$", f)]
        if len(fields) < 4:
            continue
        cls, vendor, device = (_split_name(f) for f in fields[1:4])
        result[normalize_pci_slot(fields[0])] = {
            "class": cls["name"], "class_id": cls["id"],
            "vendor": vendor["name"], "vendor_id": vendor["id"],
            "device": device["name"], "device_id": device["id"],
        }
    return result


def read_uevent(fs: SysFS, linux_dir: str) -> Dict[str, str]:
    """Parse ``<dir>/uevent`` (``KEY=value`` lines) into a mapping; ``{}`` when unreadable."""
    text = fs.read_optional(linux_dir.rstrip("/") + "/uevent", "") or ""
    result: Dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            result[key.strip()] = value.strip()
    return result


def link_name(fs: SysFS, linux_path: str) -> str:
    """Basename of the target of a sysfs symlink (``.../driver`` -> ``i915``); ``""`` if absent."""
    if not fs.exists(linux_path) and not os.path.islink(fs.path(linux_path)):
        return ""
    return os.path.basename(fs.realpath(linux_path).rstrip("/"))


def device_driver(fs: SysFS, device_dir: str) -> str:
    """Kernel driver bound to a sysfs device directory (uevent ``DRIVER=``, else the symlink)."""
    driver = read_uevent(fs, device_dir).get("DRIVER", "")
    return driver or link_name(fs, device_dir.rstrip("/") + "/driver")


def bracketed(text: Optional[str]) -> str:
    """Selected value of a sysfs choice list: ``"none [mq-deadline] kyber"`` -> ``mq-deadline``."""
    if not text:
        return ""
    match = re.search(r"\[([^\]]+)\]", text)
    return match.group(1) if match else text.strip()


def format_frequency_khz(khz: float) -> str:
    """``400000`` -> ``"400 MHz"``, ``5000000`` -> ``"5.00 GHz"``."""
    mhz = khz / 1000.0
    if mhz >= 1000:
        return f"{mhz / 1000.0:.2f} GHz"
    return f"{mhz:.0f} MHz"


def natural_key(text: str) -> List[object]:
    """Sort key ordering embedded numbers numerically (``zone2`` before ``zone10``)."""
    return [int(part) if part.isdigit() else part for part in re.split(r"(\d+)", text)]


def natural_sorted(items: List[str]) -> List[str]:
    """``sorted(items)`` with :func:`natural_key`."""
    return sorted(items, key=natural_key)


def yes_no(flag: bool) -> str:
    """Data value for booleans (kept in English like every inventory value)."""
    return "yes" if flag else "no"


class Provider(abc.ABC):
    """One inventory section (Strategy), built by a fixed algorithm (Template Method).

    Subclasses set ``name`` (registry key) and ``title`` (English, marked with ``N_``) and
    implement :meth:`populate`. Low-level errors raised by ``populate`` never escape
    :meth:`build`: they become an ``Error`` child of the section.
    """

    name: ClassVar[str] = ""
    title: ClassVar[str] = ""

    def build(self, ctx: InventoryContext) -> InventoryNode:
        """Create the section node and fill it, isolating any failure."""
        node = InventoryNode(self.title)
        try:
            self.populate(node, ctx)
        except Exception as exc:  # noqa: BLE001 - isolation boundary: keep the other sections
            log.exception("inventory provider %s failed", self.name)
            node.add(ERROR_TITLE, f"{type(exc).__name__}: {exc}")
        return node

    @abc.abstractmethod
    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        """Read the sources through ``ctx`` and add children to ``node``."""


PROVIDERS: "Registry[Provider]" = Registry("inventory provider")
