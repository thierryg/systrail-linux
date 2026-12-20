"""Shared helpers for the inventory and platform tests (fixture trees, fakes)."""

from __future__ import annotations

import collections
import os
from pathlib import Path
from typing import Dict, Mapping, Optional, Union

from systrail.collectors.base import FakeRunner, SysFS
from systrail.inventory.base import InventoryContext, Provider
from systrail.inventory.node import InventoryNode
from systrail.platform import PlatformInfo

FIXTURES = Path(__file__).resolve().parent / "fixtures"
INVENTORY_FIXTURES = FIXTURES / "inventory"
PLATFORM_FIXTURES = FIXTURES / "platform"
MACHINES = ("dell-precision", "amd-laptop", "qemu-vm")

FakeUname = collections.namedtuple("FakeUname", "sysname nodename release version machine")
FakeStatvfs = collections.namedtuple("FakeStatvfs", "f_blocks f_bfree f_bavail f_frsize")

GIB = 1024 ** 3


def fake_uname() -> FakeUname:
    return FakeUname("Linux", "uname-host", "0.0.0-uname", "#1 uname", "x86_64")


def fake_statvfs(path: str) -> FakeStatvfs:
    """100 GiB filesystems, 25 % used, 70 GiB available (4 KiB blocks)."""
    blocks = 100 * GIB // 4096
    return FakeStatvfs(blocks, blocks * 3 // 4, 70 * GIB // 4096, 4096)


def machine_fs(machine: str) -> SysFS:
    return SysFS(str(INVENTORY_FIXTURES / machine))


def make_ctx(root: Union[str, Path, SysFS], runner: Optional[FakeRunner] = None,
             env: Optional[Mapping[str, str]] = None,
             platform: Optional[PlatformInfo] = None) -> InventoryContext:
    """Context on a fixture machine name, a directory, or a SysFS."""
    if isinstance(root, SysFS):
        fs = root
    elif isinstance(root, str) and root in MACHINES:
        fs = machine_fs(root)
    else:
        fs = SysFS(str(root))
    return InventoryContext(fs=fs, runner=runner or FakeRunner({}),
                            env=env if env is not None else {}, uname=fake_uname,
                            statvfs=fake_statvfs, platform=platform)


def build(provider: Provider, root: Union[str, Path, SysFS], **kwargs: object) -> InventoryNode:
    return provider.build(make_ctx(root, **kwargs))  # type: ignore[arg-type]


def write_tree(root: Path, files: Dict[str, Union[str, bytes, None]]) -> Path:
    """Create a fake filesystem: ``None`` creates a directory, bytes a binary file."""
    for linux_path, content in files.items():
        target = root / linux_path.lstrip("/")
        if content is None:
            target.mkdir(parents=True, exist_ok=True)
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content)
    return root


def values(node: InventoryNode, title: str) -> list:
    """Values of the direct children titled ``title``."""
    return [child.value for child in node.children if child.title == title]


def is_root() -> bool:
    return hasattr(os, "geteuid") and os.geteuid() == 0
