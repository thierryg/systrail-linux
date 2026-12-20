"""Hardware and operating-system inventory ("map of the Linux machine").

* :class:`InventoryNode` — the tree (Composite);
* :class:`Provider` subclasses — one per section (Strategy + Template Method), registered in
  :data:`PROVIDERS`;
* :class:`InventoryBuilder` / :func:`collect_inventory` — assembly (Builder);
* exporters — JSON, Markdown, HTML, text (Visitor), via :func:`export_inventory`.
"""

from __future__ import annotations

from systrail.inventory.base import PROVIDERS, InventoryContext, Provider
from systrail.inventory.builder import (DEFAULT_SECTIONS, ROOT_TITLE, InventoryBuilder,
                                        collect_inventory)
from systrail.inventory.exporters import (EXPORTERS, EXTENSIONS, FORMATS, Exporter,
                                          export_inventory)
from systrail.inventory.node import InventoryNode, NodeVisitor

__all__ = [
    "InventoryNode", "NodeVisitor", "Provider", "PROVIDERS", "InventoryContext",
    "InventoryBuilder", "collect_inventory", "export_inventory", "Exporter", "EXPORTERS",
    "EXTENSIONS", "FORMATS", "DEFAULT_SECTIONS", "ROOT_TITLE",
]
