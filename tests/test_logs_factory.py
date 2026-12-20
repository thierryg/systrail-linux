"""Tests of systrail.logs.factory (source selection decisions)."""

from __future__ import annotations

import os

import pytest

from systrail.collectors.base import FakeRunner, SysFS
from systrail.config.schema import LogConfig
from systrail.errors import CommandError
from systrail.logs.factory import LogSetup, SourceList, create_log_sources, setup_log_sources
from systrail.logs.sources import FileTailSource, JournalSource, KmsgSource

PROBE = ("journalctl", "-n", "1", "-q")
READABLE_JOURNAL = {PROBE: "Dec 20 09:00:00 host x[1]: y\n"}


def make_root(tmp_path, files=(), kmsg=False):
    for name in files:
        path = tmp_path / name.lstrip("/")
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("Dec 20 09:00:00 host app: x\n")
    if kmsg:
        (tmp_path / "dev").mkdir(exist_ok=True)
        (tmp_path / "dev" / "kmsg").write_text("")
    return SysFS(str(tmp_path))


def test_auto_uses_journal_when_readable(tmp_path):
    setup = setup_log_sources(LogConfig(), fs=make_root(tmp_path), runner=FakeRunner(READABLE_JOURNAL))
    assert setup.names == ["journal-kernel", "journal-syslog"]
    assert setup.problems == []
    assert all(isinstance(s, JournalSource) for s in setup.sources)
    assert setup.sources[1].exclude_kernel is True


def test_journal_syslog_keeps_kernel_entries_when_kernel_disabled(tmp_path):
    setup = setup_log_sources(LogConfig(kernel=False), fs=make_root(tmp_path),
                              runner=FakeRunner(READABLE_JOURNAL))
    assert setup.names == ["journal-syslog"]
    assert setup.sources[0].exclude_kernel is False


def test_nothing_enabled_returns_empty_setup(tmp_path):
    setup = setup_log_sources(LogConfig(kernel=False, syslog=False), fs=make_root(tmp_path),
                              runner=FakeRunner(READABLE_JOURNAL))
    assert setup == LogSetup()


def test_auto_without_journalctl_uses_files(tmp_path):
    fs = make_root(tmp_path, ["/var/log/kern.log", "/var/log/syslog"])
    setup = setup_log_sources(LogConfig(), fs=fs, runner=FakeRunner({}))
    assert setup.names == ["file:/var/log/kern.log", "file:/var/log/syslog"]
    assert setup.sources[0].kind == "kernel" and setup.sources[1].kind == "syslog"
    assert setup.problems == []


def test_auto_with_unreadable_journal_reports_group_hint_and_falls_back(tmp_path):
    fs = make_root(tmp_path, ["/var/log/messages"], kmsg=True)
    setup = setup_log_sources(LogConfig(), fs=fs, runner=FakeRunner({PROBE: ""}))
    assert setup.names == ["kmsg", "file:/var/log/messages"]
    assert isinstance(setup.sources[0], KmsgSource)
    assert any("systemd-journal" in p for p in setup.problems)


def test_journal_probe_failure_counts_as_unreadable(tmp_path):
    fs = make_root(tmp_path, ["/var/log/kern.log", "/var/log/syslog"])
    setup = setup_log_sources(LogConfig(), fs=fs,
                              runner=FakeRunner({"journalctl": CommandError("denied")}))
    assert [type(s) for s in setup.sources] == [FileTailSource, FileTailSource]
    assert len(setup.problems) == 1


def test_files_mode_ignores_the_journal(tmp_path):
    fs = make_root(tmp_path, ["/var/log/kern.log", "/var/log/syslog"])
    runner = FakeRunner(READABLE_JOURNAL)
    setup = setup_log_sources(LogConfig(source="files"), fs=fs, runner=runner)
    assert setup.names == ["file:/var/log/kern.log", "file:/var/log/syslog"]
    assert runner.calls == []


def test_files_mode_without_anything_readable(tmp_path):
    setup = setup_log_sources(LogConfig(source="files"), fs=make_root(tmp_path),
                              runner=FakeRunner({}))
    assert setup.sources == []
    assert len(setup.problems) == 2
    assert any("No syslog file found" in p for p in setup.problems)


@pytest.mark.skipif(os.geteuid() == 0, reason="root can read everything")
def test_existing_but_unreadable_syslog_is_explained(tmp_path):
    fs = make_root(tmp_path, ["/var/log/syslog"])
    (tmp_path / "var" / "log" / "syslog").chmod(0)
    setup = setup_log_sources(LogConfig(source="files", kernel=False), fs=fs, runner=FakeRunner({}))
    assert setup.sources == []
    assert "/var/log/syslog" in setup.problems[0] and "adm" in setup.problems[0]


def test_journal_mode_unavailable_gives_no_fallback(tmp_path):
    fs = make_root(tmp_path, ["/var/log/syslog"])
    setup = setup_log_sources(LogConfig(source="journal"), fs=fs, runner=FakeRunner({}))
    assert setup.sources == []
    assert setup.problems == ["journalctl is not installed"]


def test_custom_file_lists_are_honored(tmp_path):
    fs = make_root(tmp_path, ["/var/log/custom.log", "/var/log/k.log"])
    config = LogConfig(source="files", files=["/var/log/custom.log"], kernel_files=["/var/log/k.log"])
    setup = setup_log_sources(config, fs=fs, runner=FakeRunner({}))
    assert setup.names == ["file:/var/log/k.log", "file:/var/log/custom.log"]


def test_create_log_sources_returns_a_list_with_problems(tmp_path):
    result = create_log_sources(LogConfig(source="files"), fs=make_root(tmp_path),
                                runner=FakeRunner({}))
    assert isinstance(result, SourceList) and isinstance(result, list)
    assert len(result) == 0 and len(result.problems) == 2
    ok = create_log_sources(LogConfig(), fs=make_root(tmp_path), runner=FakeRunner(READABLE_JOURNAL))
    assert [s.name for s in ok] == ["journal-kernel", "journal-syslog"] and ok.problems == []


def test_popen_factory_is_propagated(tmp_path):
    marker = object()
    setup = setup_log_sources(LogConfig(), fs=make_root(tmp_path), runner=FakeRunner(READABLE_JOURNAL),
                              popen=marker)
    assert all(s.popen is marker for s in setup.sources)
