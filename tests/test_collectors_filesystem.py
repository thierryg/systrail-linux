"""Tests of the filesystem collector (``statvfs`` is injected)."""

from __future__ import annotations

import pytest

from systrail.collectors.filesystem import (FilesystemCollector, MountEntry, inode_percent,
                                            local_mounts, parse_mounts, space_percent,
                                            unescape_mount_field)

from collectors_helpers import (FakeStatvfs, by_key, copy_fixture, fixture_fs, remove,
                                statvfs_result)


def test_unescape_mount_field():
    assert unescape_mount_field(r"/mnt/my\040disk") == "/mnt/my disk"
    assert unescape_mount_field(r"/a\011b\134c") == "/a\tb\\c"
    assert unescape_mount_field(r"/trailing\04") == r"/trailing\04"
    assert unescape_mount_field("/plain") == "/plain"


def test_parse_and_filter_mounts():
    mounts = local_mounts(parse_mounts(fixture_fs("laptop_amd").read_text("/proc/self/mounts")))
    assert [m.mountpoint for m in mounts] == ["/", "/boot/efi", "/mnt/my disk"]
    assert mounts[0] == MountEntry("/dev/nvme0n1p2", "/", "btrfs")


def test_parse_mounts_skips_short_lines():
    assert parse_mounts("garbage\n/dev/sda1 / ext4 rw 0 0\n") == [
        MountEntry("/dev/sda1", "/", "ext4")]


def test_space_percent_like_df():
    # 1000 blocks, 100 free, 50 available to users: used 900 / (900 + 50).
    assert space_percent(statvfs_result(1000, 100, 50)) == pytest.approx(900 / 950 * 100)
    assert space_percent(statvfs_result(0, 0, 0)) is None


def test_inode_percent():
    assert inode_percent(statvfs_result(10, 5, 5, files=200, ffree=50)) == pytest.approx(75.0)
    assert inode_percent(statvfs_result(10, 5, 5, files=0, ffree=0)) is None


def test_fullest_filesystem_and_details():
    fake = FakeStatvfs({
        "/": statvfs_result(1000, 300, 250, files=1000, ffree=100),
        "/boot": statvfs_result(1000, 900, 900, files=100, ffree=99),
        "/boot/efi": statvfs_result(1000, 990, 990, files=0, ffree=0),
    })
    samples = by_key(FilesystemCollector(fs=fixture_fs("workstation"), statvfs=fake).collect(1))
    usage = samples["filesystem.usage"]
    assert usage.value == pytest.approx(700 / 950 * 100)
    assert set(usage.details) == {"/", "/boot", "/boot/efi"}
    inodes = samples["filesystem.inodes"]
    assert inodes.value == pytest.approx(90.0)
    assert set(inodes.details) == {"/", "/boot"}  # vfat has no inode limit
    assert sorted(fake.calls) == ["/", "/boot", "/boot/efi"]  # no tmpfs, fuse, overlay...


def test_btrfs_subvolumes_are_deduplicated():
    fake = FakeStatvfs({"/": statvfs_result(100, 50, 50), "/home": statvfs_result(100, 1, 1),
                        "/boot/efi": statvfs_result(100, 90, 90),
                        "/mnt/my disk": statvfs_result(100, 80, 80)})
    samples = by_key(FilesystemCollector(fs=fixture_fs("laptop_amd"), statvfs=fake).collect(1))
    assert "/home" not in samples["filesystem.usage"].details
    assert "/home" not in fake.calls
    assert samples["filesystem.usage"].value == pytest.approx(50.0)


def test_failing_statvfs_is_skipped():
    fake = FakeStatvfs({"/": PermissionError("denied"), "/boot": statvfs_result(100, 40, 40)})
    samples = by_key(FilesystemCollector(fs=fixture_fs("workstation"), statvfs=fake).collect(1))
    assert set(samples["filesystem.usage"].details) == {"/boot"}


def test_no_queryable_filesystem():
    collector = FilesystemCollector(fs=fixture_fs("workstation"), statvfs=FakeStatvfs({}))
    assert collector.collect(1.0) == []


def test_fallback_to_proc_mounts():
    fake = FakeStatvfs({"/": statvfs_result(100, 25, 25)})
    collector = FilesystemCollector(fs=fixture_fs("vm_old"), statvfs=fake)
    assert collector.available()
    assert by_key(collector.collect(1.0))["filesystem.usage"].value == pytest.approx(75.0)


def test_missing_mount_tables(tmp_path):
    fs = copy_fixture("vm_old", tmp_path)
    remove(fs, "/proc/mounts")
    collector = FilesystemCollector(fs=fs, statvfs=FakeStatvfs({}))
    assert not collector.available()
    from systrail.errors import CollectorError
    with pytest.raises(CollectorError):
        collector.collect(1.0)


def test_default_statvfs_uses_sysfs(tmp_path):
    collector = FilesystemCollector(fs=copy_fixture("vm_old", tmp_path))
    assert collector._statvfs == collector.fs.statvfs
