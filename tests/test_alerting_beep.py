"""Tests of systrail.alerting.beep (SoftBeeper, WAV cache, factory)."""

from __future__ import annotations

import os
import wave

import pytest

from systrail.alerting.audio import AudioPlayer, read_wav
from systrail.alerting.beep import NullBeeper, SoftBeeper, create_beeper
from systrail.collectors.base import FakeRunner
from systrail.config.schema import BeepConfig
from systrail.errors import AlertError, CommandError


def beeper(tmp_path, runner=None, **cfg):
    runner = runner or FakeRunner({"pw-play": ""})
    return SoftBeeper(BeepConfig(**cfg), player=AudioPlayer(runner), directory=str(tmp_path)), runner


def test_wav_matches_settings(tmp_path):
    b, _ = beeper(tmp_path, frequency_hz=660, duration_ms=200, volume=0.2, repeat=2)
    path = b.wav_path()
    with wave.open(path) as wav:
        assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate()) == (1, 2, 22050)
        expected = 2 * int(22050 * 0.2) + int(22050 * 0.11)
        assert wav.getnframes() == expected
    samples, _, _ = read_wav(path)
    assert max(abs(s) for s in samples) <= 0.2 * 32767 + 1
    assert abs(samples[0]) == 0 and abs(samples[-1]) < 300


def test_wav_is_cached_and_regenerated_on_change(tmp_path):
    b, _ = beeper(tmp_path)
    first = b.wav_path()
    mtime = os.stat(first).st_mtime_ns
    assert b.wav_path() == first and os.stat(first).st_mtime_ns == mtime
    b.configure(BeepConfig(frequency_hz=440))
    second = b.wav_path()
    assert second != first
    assert not os.path.exists(first)
    os.unlink(second)
    assert os.path.exists(b.wav_path())                   # recreated if deleted externally


def test_beep_plays_the_file_with_timeout(tmp_path):
    seen = []

    class Runner(FakeRunner):
        def run(self, args, timeout=5.0):
            seen.append((tuple(args), timeout))
            return ""

    b, _ = beeper(tmp_path, Runner({"pw-play": ""}), duration_ms=500, repeat=2)
    b.beep()
    (args, timeout), = seen
    assert args == ("pw-play", b.wav_path())
    assert timeout == pytest.approx(5.0 + 1.11)
    assert b.duration_s() == pytest.approx(1.11)


def test_beep_failure_raises_alert_error(tmp_path):
    b, _ = beeper(tmp_path, FakeRunner({"pw-play": CommandError("busy")}))
    with pytest.raises(AlertError):
        b.beep()


def test_close_removes_private_directory():
    b = SoftBeeper(BeepConfig(), player=AudioPlayer(FakeRunner({"aplay": ""})))
    path = b.wav_path()
    directory = os.path.dirname(path)
    assert os.path.isdir(directory)
    b.close()
    assert not os.path.exists(directory)


def test_close_keeps_injected_directory(tmp_path):
    b, _ = beeper(tmp_path)
    b.wav_path()
    b.close()
    assert tmp_path.is_dir()


def test_factory():
    assert isinstance(create_beeper(BeepConfig(), FakeRunner({"aplay": ""})), SoftBeeper)
    null = create_beeper(BeepConfig(), FakeRunner({}))
    assert isinstance(null, NullBeeper)
    null.beep()
    assert null.count == 1
    assert isinstance(create_beeper(BeepConfig(), FakeRunner({"x": ""}), players=[("x", "{path}")]),
                      SoftBeeper)
