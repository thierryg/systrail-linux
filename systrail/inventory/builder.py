"""Inventory assembly (Builder pattern) and the ``collect_inventory`` entry point."""

from __future__ import annotations

import logging
from typing import List, Mapping, Optional, Sequence

from systrail.collectors.base import CommandRunner, SysFS
from systrail.i18n import N_
from systrail.inventory.base import (ERROR_TITLE, PROVIDERS, InventoryContext, Provider,
                                     StatvfsFunc, UnameFunc)
from systrail.inventory.node import InventoryNode
from systrail.platform import PlatformInfo

log = logging.getLogger(__name__)

ROOT_TITLE = N_("System")

#: Section order of the default inventory (registry names).
DEFAULT_SECTIONS: Sequence[str] = ("os", "machine", "processor", "memory", "graphics", "storage",
                                   "network", "pci", "usb", "sensors", "power", "kernel")


class InventoryBuilder:
    """Assembles the inventory tree step by step from :class:`Provider` objects (Builder).

    Each provider is isolated twice: :meth:`Provider.build` turns read errors into an ``Error``
    node, and the builder also guards against a provider whose ``build`` itself misbehaves.
    """

    def __init__(self, ctx: InventoryContext, root_title: str = ROOT_TITLE) -> None:
        self.ctx = ctx
        self._root = InventoryNode(root_title)
        self._providers: List[Provider] = []

    def add_provider(self, provider: Provider) -> "InventoryBuilder":
        """Queue a provider; returns ``self`` for chaining."""
        self._providers.append(provider)
        return self

    def add_sections(self, names: Sequence[str]) -> "InventoryBuilder":
        """Queue the registered providers ``names`` in that order (Factory via the registry)."""
        import systrail.inventory.providers  # noqa: F401  - registers the providers
        for name in names:
            self.add_provider(PROVIDERS.create(name))
        return self

    def build(self) -> InventoryNode:
        """Run every queued provider and return the root node."""
        for provider in self._providers:
            try:
                section = provider.build(self.ctx)
            except Exception as exc:  # noqa: BLE001 - isolation boundary per section
                log.exception("inventory section %s failed", provider.name)
                section = InventoryNode(provider.title or provider.name)
                section.add(ERROR_TITLE, f"{type(exc).__name__}: {exc}")
            self._root.children.append(section)
        return self._root


def collect_inventory(fs: Optional[SysFS] = None, runner: Optional[CommandRunner] = None,
                      env: Optional[Mapping[str, str]] = None, *,
                      uname: Optional[UnameFunc] = None, statvfs: Optional[StatvfsFunc] = None,
                      platform: Optional[PlatformInfo] = None,
                      sections: Optional[Sequence[str]] = None) -> InventoryNode:
    """Build the full hardware/OS inventory (root title ``"System"``). Never raises for
    unreadable sources: failing sections contain an ``Error`` node."""
    ctx = InventoryContext(fs=fs, runner=runner, env=env, uname=uname, statvfs=statvfs,
                           platform=platform)
    builder = InventoryBuilder(ctx)
    builder.add_sections(DEFAULT_SECTIONS if sections is None else sections)
    return builder.build()
