"""Machine section: DMI/SMBIOS identity (vendor, product, board, firmware, chassis)."""

from __future__ import annotations

from typing import Dict, Optional

from systrail.i18n import N_
from systrail.inventory.base import PROVIDERS, InventoryContext, Provider
from systrail.inventory.node import InventoryNode

DMI_DIR = "/sys/class/dmi/id"

#: SMBIOS 3.x chassis types (System Enclosure, type 3).
CHASSIS_TYPES: Dict[int, str] = {
    1: "Other", 2: "Unknown", 3: "Desktop", 4: "Low Profile Desktop", 5: "Pizza Box",
    6: "Mini Tower", 7: "Tower", 8: "Portable", 9: "Laptop", 10: "Notebook", 11: "Hand Held",
    12: "Docking Station", 13: "All in One", 14: "Sub Notebook", 15: "Space-saving",
    16: "Lunch Box", 17: "Main Server Chassis", 18: "Expansion Chassis", 19: "SubChassis",
    20: "Bus Expansion Chassis", 21: "Peripheral Chassis", 22: "RAID Chassis",
    23: "Rack Mount Chassis", 24: "Sealed-case PC", 25: "Multi-system Chassis",
    26: "Compact PCI", 27: "Advanced TCA", 28: "Blade", 29: "Blade Enclosure", 30: "Tablet",
    31: "Convertible", 32: "Detachable", 33: "IoT Gateway", 34: "Embedded PC", 35: "Mini PC",
    36: "Stick PC",
}

#: Placeholder strings left by firmware vendors; treated as "no value".
_PLACEHOLDERS = frozenset({
    "", "to be filled by o.e.m.", "to be filled by oem", "default string", "not specified",
    "not applicable", "system product name", "system version", "system manufacturer",
    "none", "n/a", "0", "unknown", "123456789", "o.e.m.", "oem",
})


def chassis_name(code: Optional[int]) -> str:
    """Human name of an SMBIOS chassis type code (``10`` -> ``Notebook``)."""
    if code is None:
        return ""
    return CHASSIS_TYPES.get(code, f"Type {code}")


def clean(value: Optional[str]) -> str:
    """Strip a DMI string and drop firmware placeholders."""
    value = (value or "").strip()
    return "" if value.lower() in _PLACEHOLDERS else value


@PROVIDERS.register("machine")
class MachineProvider(Provider):
    """System, board and firmware identity from ``/sys/class/dmi/id``.

    Serial numbers and UUID are readable by root only; they are shown when readable and
    silently skipped otherwise. Device-tree machines (ARM boards) expose only a model string.
    """

    name = "machine"
    title = N_("Machine")

    def _dmi(self, ctx: InventoryContext, field: str) -> str:
        return clean(ctx.fs.read_optional(f"{DMI_DIR}/{field}"))

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        if not fs.isdir(DMI_DIR):
            model = (fs.read_optional("/proc/device-tree/model")
                     or fs.read_optional("/sys/firmware/devicetree/base/model"))
            if model:
                node.add(N_("Model"), model.rstrip("\x00"))
            else:
                node.add(N_("DMI"), "not available")
            return
        node.add_if(N_("Vendor"), self._dmi(ctx, "sys_vendor"))
        node.add_if(N_("Product"), self._dmi(ctx, "product_name"))
        node.add_if(N_("Version"), self._dmi(ctx, "product_version"))
        node.add_if(N_("Family"), self._dmi(ctx, "product_family"))
        node.add_if(N_("SKU"), self._dmi(ctx, "product_sku"))
        node.add_if(N_("Chassis"), chassis_name(fs.read_int(f"{DMI_DIR}/chassis_type")))
        node.add_if(N_("Serial number"), self._dmi(ctx, "product_serial"))
        node.add_if(N_("UUID"), self._dmi(ctx, "product_uuid"))

        board_name = " ".join(part for part in (self._dmi(ctx, "board_vendor"),
                                                self._dmi(ctx, "board_name")) if part)
        if board_name:
            board = node.add(N_("Board"), board_name)
            board.add_if(N_("Version"), self._dmi(ctx, "board_version"))

        firmware_vendor = self._dmi(ctx, "bios_vendor")
        firmware_version = self._dmi(ctx, "bios_version")
        if firmware_vendor or firmware_version:
            firmware = node.add(N_("Firmware"), " ".join(
                part for part in (firmware_vendor, firmware_version) if part))
            firmware.add_if(N_("Date"), self._dmi(ctx, "bios_date"))
            firmware.add_if(N_("Release"), self._dmi(ctx, "bios_release"))
            firmware.add_if(N_("Embedded controller"), self._dmi(ctx, "ec_firmware_release"))
