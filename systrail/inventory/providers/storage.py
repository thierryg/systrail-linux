"""Storage section: block devices (disks, partitions, device mapper) and local filesystems."""

from __future__ import annotations

import logging
import re
from typing import List, Tuple

from systrail.core.units import format_bytes
from systrail.i18n import N_
from systrail.inventory.base import PROVIDERS, InventoryContext, Provider, bracketed, yes_no
from systrail.inventory.node import InventoryNode

log = logging.getLogger(__name__)

SECTOR = 512                                  # /sys/block/*/size is always in 512-byte units

#: Filesystem types considered local (network, pseudo and squashfs snaps are excluded).
LOCAL_FS_TYPES = frozenset({
    "ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "vfat", "exfat", "ntfs", "ntfs3", "fuseblk",
    "zfs", "jfs", "reiserfs", "nilfs2", "bcachefs", "hfsplus", "udf", "iso9660",
})

#: Mount point prefixes skipped (bind mounts of the same filesystem made by snapd).
_SKIPPED_MOUNT_PREFIXES = ("/snap/", "/var/snap/", "/var/lib/snapd/")

_VIRTUAL_PREFIXES = ("loop", "ram", "zram")


def decode_mount_path(path: str) -> str:
    """Decode the octal escapes of ``/proc/mounts`` (``\\040`` -> space)."""
    return re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), path)


def parse_mounts(text: str) -> List[Tuple[str, str, str]]:
    """Local filesystems of ``/proc/mounts`` as ``(device, mount point, type)``, deduplicated."""
    seen = set()
    result: List[Tuple[str, str, str]] = []
    for line in text.splitlines():
        parts = line.split()
        if len(parts) < 3:
            continue
        device, mount, fstype = decode_mount_path(parts[0]), decode_mount_path(parts[1]), parts[2]
        if fstype not in LOCAL_FS_TYPES or mount in seen:
            continue
        if any(mount.startswith(prefix) for prefix in _SKIPPED_MOUNT_PREFIXES):
            continue
        seen.add(mount)
        result.append((device, mount, fstype))
    return result


def disk_kind(name: str, rotational: str, removable: bool = False) -> str:
    """Media type of a block device from its name, ``queue/rotational`` and ``removable``.

    Removable media (card readers, USB sticks) often claim to be rotational: report them as
    removable instead of HDD.
    """
    if name.startswith("nvme"):
        return "NVMe SSD"
    if name.startswith("dm-"):
        return "device mapper"
    if name.startswith("md"):
        return "software RAID"
    if name.startswith("mmcblk"):
        return "eMMC/SD"
    if name.startswith(("vd", "xvd")):
        return "virtual disk"
    if name.startswith("sr"):
        return "optical"
    if removable:
        return "removable"
    return "HDD" if rotational == "1" else "SSD"


@PROVIDERS.register("storage")
class StorageProvider(Provider):
    """Block devices from ``/sys/block`` and filesystem usage from ``/proc/mounts`` + statvfs."""

    name = "storage"
    title = N_("Storage")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        self._block_devices(node.section(N_("Block devices")), ctx)
        self._filesystems(node.section(N_("Filesystems")), ctx)

    def _block_devices(self, section: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        loops = 0
        for path in fs.glob("/sys/block/*"):
            name = path.rsplit("/", 1)[-1]
            sectors = fs.read_int(f"{path}/size", 0) or 0
            if name.startswith(_VIRTUAL_PREFIXES):
                # zram is reported by the memory section; loop devices are summarized.
                if name.startswith("loop") and sectors > 0:
                    loops += 1
                continue
            model = " ".join(part for part in (
                (fs.read_optional(f"{path}/device/vendor", "") or "").strip(),
                (fs.read_optional(f"{path}/device/model", "") or "").strip()) if part)
            dm_name = fs.read_optional(f"{path}/dm/name")
            label = model or dm_name
            disk = section.add(N_("Disk"), f"{name}: {label}" if label else name)
            disk.add(N_("Size"), format_bytes(sectors * SECTOR) if sectors else "no medium")
            removable = fs.read_optional(f"{path}/removable") == "1"
            disk.add(N_("Type"), disk_kind(name, fs.read_optional(f"{path}/queue/rotational", "")
                                            or "", removable))
            if dm_name:
                disk.add(N_("Mapping"), dm_name)
            if removable:
                disk.add(N_("Removable"), yes_no(True))
            disk.add_if(N_("Firmware"), fs.read_optional(f"{path}/device/firmware_rev")
                        or fs.read_optional(f"{path}/device/rev"))
            disk.add_if(N_("Scheduler"), bracketed(fs.read_optional(f"{path}/queue/scheduler")))
            for part in fs.glob(f"{path}/{name}*"):
                part_name = part.rsplit("/", 1)[-1]
                part_size = fs.read_int(f"{part}/size", 0) or 0
                disk.add(N_("Partition"), f"{part_name}: {format_bytes(part_size * SECTOR)}")
        if loops:
            section.add(N_("Loop devices"), f"{loops} attached")
        section.value = str(sum(1 for c in section.children if c.title == "Disk"))

    def _filesystems(self, section: InventoryNode, ctx: InventoryContext) -> None:
        text = ctx.fs.read_optional("/proc/mounts", "") or ""
        for device, mount, fstype in parse_mounts(text):
            entry = section.add(N_("Filesystem"), mount)
            entry.add(N_("Type"), fstype)
            entry.add(N_("Device"), device)
            try:
                st = ctx.statvfs(mount)
            except OSError as exc:
                log.debug("statvfs(%s) failed: %s", mount, exc)
                continue
            total = st.f_blocks * st.f_frsize
            used = (st.f_blocks - st.f_bfree) * st.f_frsize
            if total <= 0:
                continue
            entry.add(N_("Size"), format_bytes(total))
            entry.add(N_("Used"), f"{format_bytes(used)} ({100.0 * used / total:.0f} %)")
            entry.add(N_("Available"), format_bytes(st.f_bavail * st.f_frsize))
        section.value = str(len(section.children))
