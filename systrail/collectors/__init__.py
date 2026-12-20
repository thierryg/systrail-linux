"""Metric collectors, one module per metric family.

Importing this package imports every collector module, which registers each collector class in
:data:`systrail.collectors.base.COLLECTORS` through the ``@COLLECTORS.register`` decorator
(Registry pattern). :func:`systrail.collectors.base.build_collectors` relies on this side effect.

Every key of :data:`systrail.core.catalog.CATALOG` is produced by exactly one registered
collector; ``tests/test_collectors_registry.py`` enforces it.
"""

from __future__ import annotations

from systrail.collectors import (  # noqa: F401  - imported for their registration side effect
    cpu,
    disk,
    energy,
    filesystem,
    gpu,
    load,
    memory,
    network,
    power,
    pressure,
    system,
    thermal,
)
from systrail.collectors.base import (
    COLLECTORS,
    Collector,
    CommandRunner,
    FakeRunner,
    RateCounter,
    SysFS,
    build_collectors,
)

__all__ = [
    "COLLECTORS",
    "Collector",
    "CommandRunner",
    "FakeRunner",
    "RateCounter",
    "SysFS",
    "build_collectors",
]
