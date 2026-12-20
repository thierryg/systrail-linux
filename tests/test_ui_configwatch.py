"""Tests of systrail.ui.configwatch (external configuration changes)."""

from __future__ import annotations

import os
import time

from ui_helpers import process_events, require_qt

require_qt()

import pytest  # noqa: E402

from systrail.ui.configwatch import ConfigWatcher, file_signature  # noqa: E402
from ui_helpers import qapp  # noqa: E402,F401

pytestmark = pytest.mark.usefixtures("qapp")


def wait_for(predicate, timeout=5.0):
    deadline = time.time() + timeout
    while not predicate() and time.time() < deadline:
        process_events()
        time.sleep(0.02)
    return predicate()


def atomic_write(path, text):
    tmp = path.with_name(".tmp-" + path.name)
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def test_file_signature(tmp_path):
    path = tmp_path / "c.json"
    assert file_signature(path) is None
    path.write_text("{}")
    sig = file_signature(path)
    assert sig is not None and sig[1] == 2


def test_detects_in_place_and_atomic_changes(tmp_path):
    path = tmp_path / "c.json"
    path.write_text("{}")
    calls = []
    watcher = ConfigWatcher(path, lambda: calls.append(1), debounce_ms=20)
    assert watcher.start() and watcher.active
    path.write_text('{"a": 1}')
    assert wait_for(lambda: len(calls) == 1)
    atomic_write(path, '{"a": 22}')
    assert wait_for(lambda: len(calls) == 2)
    atomic_write(path, '{"a": 333}')                        # the file is watched again
    assert wait_for(lambda: len(calls) == 3)
    watcher.stop()
    assert not watcher.active


def test_file_created_later_and_missing_directory_created(tmp_path):
    path = tmp_path / "sub" / "c.json"
    calls = []
    watcher = ConfigWatcher(path, lambda: calls.append(1), debounce_ms=20)
    assert watcher.start() and path.parent.is_dir()
    atomic_write(path, "{}")
    assert wait_for(lambda: calls == [1])
    watcher.stop()


def test_unchanged_signature_and_deletion_do_not_call(tmp_path):
    path = tmp_path / "c.json"
    path.write_text("{}")
    calls = []
    watcher = ConfigWatcher(path, lambda: calls.append(1), debounce_ms=10)
    watcher.start()
    watcher.check_now()
    assert calls == []                                       # nothing changed
    (tmp_path / "other.txt").write_text("x")                 # unrelated directory change
    time.sleep(0.1)
    process_events()
    assert calls == []
    path.unlink()
    watcher.check_now()
    assert calls == []                                       # deleted: keep running config
    watcher.stop()


def test_callback_failure_is_contained(tmp_path):
    path = tmp_path / "c.json"
    path.write_text("{}")

    def boom():
        raise RuntimeError("bad reload")

    watcher = ConfigWatcher(path, boom, debounce_ms=10)
    watcher.start()
    path.write_text('{"b": 2}')
    watcher.check_now()                                      # no exception escapes
    watcher.stop()


def test_start_fails_when_directory_cannot_be_created(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("")
    watcher = ConfigWatcher(blocker / "c.json", lambda: None)
    assert watcher.start() is False and not watcher.active
