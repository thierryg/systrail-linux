"""Shared helpers of the collector tests (fixture trees, sample lookup, fake statvfs)."""

from __future__ import annotations

import os
import shutil
from typing import Dict, Iterable, List, Mapping

from systrail.collectors.base import SysFS
from systrail.core.model import Sample

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "collectors")
SCENARIOS = ("workstation", "laptop_amd", "vm_old")

#: Recorded ``nvidia-smi`` output of an NVIDIA RTX A500 laptop GPU (index 0).
NVIDIA_OUTPUT = "0, NVIDIA RTX A500 Laptop GPU, 12, 1024, 4096, 55, 3.90\n"


def fixture_fs(scenario: str) -> SysFS:
    """A read-only :class:`SysFS` on a committed fixture tree."""
    return SysFS(os.path.join(FIXTURES, scenario))


def copy_fixture(scenario: str, tmp_path: object) -> SysFS:
    """Copy a fixture tree to ``tmp_path`` so that the test can modify files."""
    target = os.path.join(str(tmp_path), scenario)
    shutil.copytree(os.path.join(FIXTURES, scenario), target, symlinks=True)
    return SysFS(target)


def write(fs: SysFS, linux_path: str, content: str) -> None:
    """Create or replace a file of a writable fixture tree."""
    path = fs.path(linux_path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as handle:
        handle.write(content)


def remove(fs: SysFS, linux_path: str) -> None:
    """Delete a file or a directory tree of a writable fixture tree."""
    path = fs.path(linux_path)
    if os.path.isdir(path) and not os.path.islink(path):
        shutil.rmtree(path)
    else:
        os.remove(path)


def by_key(samples: Iterable[Sample]) -> Dict[str, Sample]:
    """Index samples by metric key (asserting there is no duplicate)."""
    result: Dict[str, Sample] = {}
    for sample in samples:
        assert sample.key not in result, f"duplicate sample {sample.key}"
        result[sample.key] = sample
    return result


def statvfs_result(blocks: int, bfree: int, bavail: int, files: int = 1000,
                   ffree: int = 900, frsize: int = 4096) -> os.statvfs_result:
    """Build an ``os.statvfs_result`` with the interesting fields set."""
    return os.statvfs_result((frsize, frsize, blocks, bfree, bavail, files, ffree, ffree,
                              0, 255))


class FakeStatvfs:
    """``statvfs`` replacement returning canned results per mountpoint (records the calls)."""

    def __init__(self, results: Mapping[str, object]) -> None:
        self.results = dict(results)
        self.calls: List[str] = []

    def __call__(self, path: str) -> os.statvfs_result:
        self.calls.append(path)
        value = self.results.get(path)
        if value is None:
            raise FileNotFoundError(path)
        if isinstance(value, BaseException):
            raise value
        return value  # type: ignore[return-value]
