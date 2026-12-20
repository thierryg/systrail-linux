"""Filesystem collector: space and inode usage of the local filesystems (``statvfs``)."""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional

from systrail.collectors.base import COLLECTORS, Collector, CommandRunner, SysFS
from systrail.core.clock import Clock
from systrail.core.model import Sample

log = logging.getLogger(__name__)

MOUNT_TABLES = ("/proc/self/mounts", "/proc/mounts")
#: Filesystem types backed by local storage. Everything else (tmpfs, overlay, squashfs, proc,
#: network and FUSE filesystems...) is ignored: either it is not a disk, or ``statvfs`` could
#: block for a long time on an unreachable server.
LOCAL_FILESYSTEMS = frozenset({
    "ext2", "ext3", "ext4", "xfs", "btrfs", "f2fs", "vfat", "exfat", "ntfs", "ntfs3",
    "zfs", "jfs", "reiserfs", "bcachefs", "nilfs2", "hfsplus",
})

#: Signature of the ``statvfs`` function (injectable for the tests).
StatvfsFunc = Callable[[str], os.statvfs_result]


@dataclass(frozen=True)
class MountEntry:
    """One line of the mount table."""

    device: str
    mountpoint: str
    fstype: str


def unescape_mount_field(value: str) -> str:
    r"""Decode the octal escapes the kernel uses in mount tables (``\040`` for a space)."""
    if "\\" not in value:
        return value
    out: List[str] = []
    index = 0
    while index < len(value):
        chunk = value[index:index + 4]
        if len(chunk) == 4 and chunk[0] == "\\" and chunk[1:].isdigit():
            out.append(chr(int(chunk[1:], 8)))
            index += 4
        else:
            out.append(value[index])
            index += 1
    return "".join(out)


def parse_mounts(text: str) -> List[MountEntry]:
    """Parse a ``/proc/mounts`` table; lines with fewer than 3 fields are skipped."""
    entries: List[MountEntry] = []
    for line in text.splitlines():
        fields = line.split()
        if len(fields) < 3:
            continue
        entries.append(MountEntry(unescape_mount_field(fields[0]),
                                  unescape_mount_field(fields[1]), fields[2]))
    return entries


def local_mounts(entries: List[MountEntry]) -> List[MountEntry]:
    """Keep local filesystems, one mountpoint per device (the first, usually the shortest).

    De-duplicating by device removes btrfs subvolumes and bind mounts, which share the same
    space and would otherwise appear several times.
    """
    seen: Dict[str, MountEntry] = {}
    for entry in entries:
        if entry.fstype in LOCAL_FILESYSTEMS and entry.device not in seen:
            seen[entry.device] = entry
    return list(seen.values())


def space_percent(result: os.statvfs_result) -> Optional[float]:
    """Used space in percent, computed like ``df``: used / (used + available to users).

    Blocks reserved for root are excluded from the denominator, so a filesystem shown at
    100 % is full for regular users. Returns None for a filesystem without blocks.
    """
    used = result.f_blocks - result.f_bfree
    denominator = used + result.f_bavail
    if result.f_blocks <= 0 or denominator <= 0:
        return None
    return 100.0 * used / denominator


def inode_percent(result: os.statvfs_result) -> Optional[float]:
    """Used inodes in percent, or None for filesystems without inode limits (btrfs, vfat)."""
    if result.f_files <= 0:
        return None
    return 100.0 * (result.f_files - result.f_ffree) / result.f_files


@COLLECTORS.register("filesystem")
class FilesystemCollector(Collector):
    """Reports the usage of the fullest local filesystem, in space and in inodes.

    Each metric carries one detail per mountpoint. ``statvfs`` is injectable (Strategy) because
    the tests describe filesystems that do not exist on the test machine. A mountpoint that
    cannot be queried (permission denied, removed in the meantime) is skipped.
    """

    name = "filesystem"
    keys = ("filesystem.usage", "filesystem.inodes")

    def __init__(self, fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                 clock: Optional[Clock] = None, statvfs: Optional[StatvfsFunc] = None) -> None:
        super().__init__(fs, runner, clock)
        self._statvfs: StatvfsFunc = statvfs or self.fs.statvfs

    def available(self) -> bool:
        return any(self.fs.exists(path) for path in MOUNT_TABLES)

    def mounts(self) -> List[MountEntry]:
        """The local filesystems currently mounted."""
        for path in MOUNT_TABLES:
            text = self.fs.read_optional(path)
            if text is not None:
                return local_mounts(parse_mounts(text))
        raise OSError(f"no mount table ({', '.join(MOUNT_TABLES)})")

    def _collect(self, now: float) -> List[Sample]:
        space: Dict[str, float] = {}
        inodes: Dict[str, float] = {}
        for entry in self.mounts():
            try:
                result = self._statvfs(entry.mountpoint)
            except OSError as exc:
                log.debug("statvfs(%s) failed: %s", entry.mountpoint, exc)
                continue
            percent = space_percent(result)
            if percent is not None:
                space[entry.mountpoint] = percent
            percent = inode_percent(result)
            if percent is not None:
                inodes[entry.mountpoint] = percent
        samples: List[Sample] = []
        if space:
            samples.append(self.sample("filesystem.usage", max(space.values()), now, space))
        if inodes:
            samples.append(self.sample("filesystem.inodes", max(inodes.values()), now, inodes))
        return samples
