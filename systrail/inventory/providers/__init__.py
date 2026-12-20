"""Inventory providers, one module per section (importing the package registers them)."""

from __future__ import annotations

from systrail.inventory.providers import (  # noqa: F401  - registration side effect
    system, machine, processor, memory, graphics, storage, network, devices, sensors, power,
    kernel,
)
