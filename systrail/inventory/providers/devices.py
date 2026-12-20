"""PCI and USB device sections."""

from __future__ import annotations

from typing import Dict

from systrail.i18n import N_
from systrail.inventory.base import PROVIDERS, InventoryContext, Provider, device_driver
from systrail.inventory.node import InventoryNode

#: PCI base classes (first byte of the class code) used when ``lspci`` is not installed.
PCI_CLASSES: Dict[str, str] = {
    "00": "Unclassified device", "01": "Mass storage controller", "02": "Network controller",
    "03": "Display controller", "04": "Multimedia controller", "05": "Memory controller",
    "06": "Bridge", "07": "Communication controller", "08": "Generic system peripheral",
    "09": "Input device controller", "0a": "Docking station", "0b": "Processor",
    "0c": "Serial bus controller", "0d": "Wireless controller", "0e": "Intelligent controller",
    "0f": "Satellite communications controller", "10": "Encryption controller",
    "11": "Signal processing controller", "12": "Processing accelerators",
    "13": "Non-Essential Instrumentation", "40": "Coprocessor",
}


def _hex(value: str) -> str:
    return (value or "").strip().lower().replace("0x", "")


@PROVIDERS.register("pci")
class PciProvider(Provider):
    """PCI devices from ``/sys/bus/pci/devices``, named by ``lspci -mm -nn`` when available."""

    name = "pci"
    title = N_("PCI devices")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        for path in fs.glob("/sys/bus/pci/devices/*"):
            slot = path.rsplit("/", 1)[-1]
            vendor = _hex(fs.read_optional(f"{path}/vendor", "") or "")
            device = _hex(fs.read_optional(f"{path}/device", "") or "")
            class_code = _hex(fs.read_optional(f"{path}/class", "") or "").zfill(6)
            names = ctx.pci_names.get(slot.lower())
            if names:
                cls = names["class"]
                product = names["device"]
                label = names["vendor"] if product.lower() == "device" else \
                    f"{names['vendor']} {product}"
            else:
                cls = PCI_CLASSES.get(class_code[:2], f"Class {class_code[:4]}")
                label = ""
            value = f"{cls}: {label} [{vendor}:{device}]" if label else f"{cls} [{vendor}:{device}]"
            driver = device_driver(fs, path)
            if driver:
                value += f" ({driver})"
            node.add(slot, value)
        node.value = str(len(node.children))


@PROVIDERS.register("usb")
class UsbProvider(Provider):
    """USB devices from ``/sys/bus/usb/devices`` (interfaces are skipped)."""

    name = "usb"
    title = N_("USB devices")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        for path in fs.glob("/sys/bus/usb/devices/*"):
            vendor = fs.read_optional(f"{path}/idVendor")
            product_id = fs.read_optional(f"{path}/idProduct")
            if not vendor or not product_id:
                continue                         # an interface ("1-1:1.0"), not a device
            name = " ".join(part for part in (
                (fs.read_optional(f"{path}/manufacturer", "") or "").strip(),
                (fs.read_optional(f"{path}/product", "") or "").strip()) if part)
            value = f"{name or 'Unknown device'} [{vendor}:{product_id}]"
            speed = fs.read_optional(f"{path}/speed")
            if speed:
                value += f" {speed} Mb/s"
            node.add(path.rsplit("/", 1)[-1], value)
        node.value = str(len(node.children))
