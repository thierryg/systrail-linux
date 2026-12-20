"""Graphics section: GPUs (DRM cards), NVIDIA details and connected displays."""

from __future__ import annotations

import re
from typing import Dict, List

from systrail.core.units import format_bytes
from systrail.i18n import N_
from systrail.inventory.base import (PROVIDERS, InventoryContext, Provider, device_driver,
                                     link_name, normalize_pci_slot, read_uevent)
from systrail.inventory.node import InventoryNode

#: PCI vendor IDs of common GPU vendors (used when ``lspci`` is not installed).
GPU_VENDORS: Dict[str, str] = {
    "10de": "NVIDIA", "8086": "Intel", "1002": "AMD", "1af4": "Red Hat (virtio)",
    "15ad": "VMware", "1234": "QEMU/Bochs", "80ee": "VirtualBox", "1414": "Microsoft",
    "1a03": "ASPEED", "102b": "Matrox", "5143": "Qualcomm",
}

_CARD = re.compile(r"/card\d+$")


def parse_nvidia_smi(output: str) -> List[Dict[str, str]]:
    """Rows of ``nvidia-smi --query-gpu=name,driver_version,memory.total,pci.bus_id
    --format=csv,noheader``."""
    rows: List[Dict[str, str]] = []
    for line in output.splitlines():
        parts = [part.strip() for part in line.split(",")]
        if len(parts) >= 4:
            rows.append({"name": parts[0], "driver": parts[1], "memory": parts[2],
                         "slot": normalize_pci_slot(parts[3])})
    return rows


def gpu_name(ctx: InventoryContext, slot: str, vendor_id: str, device_id: str) -> str:
    """Best available name: lspci names, else the vendor name and numeric IDs."""
    names = ctx.pci_names.get(slot)
    ids = f"[{vendor_id}:{device_id}]"
    if names:
        device = names["device"]
        if device and device.lower() != "device":
            return f"{names['vendor']} {device}"
        return f"{names['vendor']} {ids}"
    return f"{GPU_VENDORS.get(vendor_id, 'Unknown vendor')} {ids}"


@PROVIDERS.register("graphics")
class GraphicsProvider(Provider):
    """GPUs from ``/sys/class/drm/card*``, enriched by ``lspci`` and ``nvidia-smi``."""

    name = "graphics"
    title = N_("Graphics")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        nvidia: Dict[str, Dict[str, str]] = {}
        cards = [c for c in fs.glob("/sys/class/drm/card*") if _CARD.search(c)]
        if any(device_driver(fs, f"{c}/device") == "nvidia" for c in cards):
            output = ctx.run_optional(["nvidia-smi",
                                       "--query-gpu=name,driver_version,memory.total,pci.bus_id",
                                       "--format=csv,noheader"])
            nvidia = {row["slot"]: row for row in parse_nvidia_smi(output or "")}

        for card in cards:
            device = f"{card}/device"
            vendor_id = (fs.read_optional(f"{device}/vendor", "") or "").lower().replace("0x", "")
            device_id = (fs.read_optional(f"{device}/device", "") or "").lower().replace("0x", "")
            if not vendor_id:
                continue                               # not a PCI GPU (e.g. simple framebuffer)
            uevent = read_uevent(fs, device)
            slot = normalize_pci_slot(uevent.get("PCI_SLOT_NAME") or link_name(fs, device))
            details = nvidia.get(slot)
            name = details["name"] if details else gpu_name(ctx, slot, vendor_id, device_id)
            gpu = node.add(N_("GPU"), name)
            gpu.add(N_("Card"), card.rsplit("/", 1)[-1])
            gpu.add(N_("PCI ID"), f"{vendor_id}:{device_id}")
            gpu.add_if(N_("PCI slot"), slot)
            gpu.add_if(N_("Driver"), device_driver(fs, device))
            if details:
                gpu.add_if(N_("Driver version"), details["driver"])
                gpu.add_if(N_("Video memory"), details["memory"])
            vram = fs.read_int(f"{device}/mem_info_vram_total")
            if vram:
                gpu.add(N_("Video memory"), format_bytes(vram))
            if fs.read_optional(f"{device}/boot_vga") == "1":
                gpu.add(N_("Primary"), "yes")

        displays = node.section(N_("Displays"))
        for connector in fs.glob("/sys/class/drm/card*-*"):
            if fs.read_optional(f"{connector}/status") != "connected":
                continue
            modes = (fs.read_optional(f"{connector}/modes", "") or "").splitlines()
            name = connector.rsplit("/", 1)[-1]
            displays.add(name.split("-", 1)[1] if "-" in name else name,
                         (modes[0] if modes else "connected") + f" ({name.split('-', 1)[0]})")
        displays.value = str(len(displays.children))
        if not node.find(N_("GPU")):
            node.children.insert(0, InventoryNode(N_("GPU"), "none detected"))
