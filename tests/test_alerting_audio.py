"""Tests of systrail.alerting.audio (tone synthesis, WAV I/O, player chain)."""

from __future__ import annotations

import struct
import wave

import pytest

from systrail.alerting.audio import (MAX_AMPLITUDE, PLAYERS, SAMPLE_RATE, AudioPlayer,
                                     float_to_pcm16, read_wav, scale_wav_volume,
                                     synthesize_tone, wav_duration, write_wav)
from systrail.collectors.base import FakeRunner
from systrail.errors import AlertError, CommandError


def test_tone_length_and_amplitude_bounds():
    samples = synthesize_tone(880, 200, 0.25)
    assert len(samples) == int(SAMPLE_RATE * 0.2)
    peak = max(abs(s) for s in samples)
    assert peak <= 0.25 * MAX_AMPLITUDE + 1
    assert peak > 0.2 * MAX_AMPLITUDE


def test_tone_fades_in_and_out():
    samples = synthesize_tone(880, 200, 1.0)
    assert abs(samples[0]) == 0
    assert abs(samples[-1]) < 0.01 * MAX_AMPLITUDE
    fade = int(SAMPLE_RATE * 0.015)
    early = max(abs(s) for s in samples[:fade // 4])
    middle = max(abs(s) for s in samples[len(samples) // 2 - 50:len(samples) // 2 + 50])
    assert early < middle * 0.3


def test_tone_frequency_by_zero_crossings():
    samples = synthesize_tone(1000, 1000, 0.5)
    crossings = sum(1 for a, b in zip(samples, samples[1:]) if a < 0 <= b)
    assert 990 <= crossings <= 1010


def test_tone_repeat_and_gap():
    one = len(synthesize_tone(440, 100, 0.5))
    samples = synthesize_tone(440, 100, 0.5, repeat=3, gap_ms=50)
    gap = int(SAMPLE_RATE * 0.05)
    assert len(samples) == 3 * one + 2 * gap
    assert all(s == 0 for s in samples[one:one + gap])


def test_zero_volume_is_silent_and_volume_is_clamped():
    assert max(abs(s) for s in synthesize_tone(440, 50, 0.0)) == 0
    assert max(abs(s) for s in synthesize_tone(440, 50, 5.0)) <= MAX_AMPLITUDE


def test_short_tone_fade_is_capped():
    samples = synthesize_tone(440, 1, 1.0)
    assert len(samples) >= 1


@pytest.mark.parametrize("args", [(0, 100, 0.5), (440, 0, 0.5), (440, 100, 0.5, 0)])
def test_invalid_tone_parameters(args):
    with pytest.raises(ValueError):
        synthesize_tone(*args)


def test_write_wav_header(tmp_path):
    path = str(tmp_path / "t.wav")
    write_wav(path, synthesize_tone(880, 220, 0.25))
    with open(path, "rb") as handle:
        header = handle.read(44)
    assert header[:4] == b"RIFF" and header[8:16] == b"WAVEfmt "
    channels, rate = struct.unpack("<HI", header[22:28])
    bits = struct.unpack("<H", header[34:36])[0]
    assert (channels, rate, bits) == (1, 22050, 16)
    with wave.open(path) as wav:
        assert wav.getnframes() == int(22050 * 0.22)
    assert wav_duration(path) == pytest.approx(0.22, abs=0.001)


def test_write_wav_error(tmp_path):
    with pytest.raises(AlertError):
        write_wav(str(tmp_path / "missing" / "t.wav"), synthesize_tone(440, 10, 0.1))


def test_read_and_scale_wav(tmp_path):
    path = str(tmp_path / "t.wav")
    write_wav(path, synthesize_tone(440, 100, 1.0))
    before, rate, channels = read_wav(path)
    scale_wav_volume(path, 0.5)
    after, _, _ = read_wav(path)
    assert (rate, channels) == (22050, 1)
    assert max(abs(s) for s in after) == pytest.approx(max(abs(s) for s in before) / 2, abs=2)
    scale_wav_volume(path, 1.0)                            # no-op
    assert read_wav(path)[0] == after


def test_read_wav_errors(tmp_path):
    bad = tmp_path / "bad.wav"
    bad.write_bytes(b"not a wav")
    with pytest.raises(AlertError):
        read_wav(str(bad))
    eight = str(tmp_path / "8bit.wav")
    with wave.open(eight, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(1)
        wav.setframerate(8000)
        wav.writeframes(b"\x80" * 10)
    with pytest.raises(AlertError):
        read_wav(eight)
    assert wav_duration(str(bad)) == 0.0


def test_float_to_pcm16_pure_python_and_clipping():
    result = float_to_pcm16([0.0, 0.5, -1.0, 2.0, -3.0], volume=1.0)
    assert list(result) == [0, 16384, -32767, 32767, -32767]
    assert list(float_to_pcm16([1.0], volume=0.5)) == [16384]


def test_float_to_pcm16_numpy_path():
    numpy = pytest.importorskip("numpy")
    result = float_to_pcm16(numpy.array([0.0, 1.0, -1.5], dtype=numpy.float32), volume=1.0)
    assert list(result) == [0, 32767, -32767]


# --- player chain -------------------------------------------------------------------------------
def test_players_order():
    assert [p[0] for p in PLAYERS] == ["pw-play", "paplay", "aplay", "ffplay"]
    assert PLAYERS[3][1:3] == ("-nodisp", "-autoexit")


def test_player_uses_first_installed():
    runner = FakeRunner({"paplay": "", "aplay": ""})
    player = AudioPlayer(runner)
    assert player.installed() == ["paplay", "aplay"]
    assert player.play("/tmp/x.wav", 1.0) == "paplay"
    assert runner.calls == [("paplay", "/tmp/x.wav")]


def test_player_falls_back_and_remembers_working_one():
    runner = FakeRunner({"pw-play": CommandError("pw-play: exit status 1"), "aplay": ""})
    player = AudioPlayer(runner)
    assert player.play("/tmp/x.wav", 0.5) == "aplay"
    assert runner.calls == [("pw-play", "/tmp/x.wav"), ("aplay", "-q", "/tmp/x.wav")]
    runner.calls.clear()
    player.play("/tmp/x.wav", 0.5)
    assert runner.calls == [("aplay", "-q", "/tmp/x.wav")]


def test_player_timeout_derives_from_duration():
    seen = []

    class Runner(FakeRunner):
        def run(self, args, timeout=5.0):
            seen.append(timeout)
            return ""

    AudioPlayer(Runner({"pw-play": ""})).play("/tmp/x.wav", 2.0)
    assert seen == [7.0]


def test_player_errors():
    with pytest.raises(AlertError, match="no audio player"):
        AudioPlayer(FakeRunner({})).play("/tmp/x.wav", 1)
    failing = FakeRunner({"pw-play": CommandError("a"), "ffplay": CommandError("b")})
    with pytest.raises(AlertError, match="playback failed"):
        AudioPlayer(failing).play("/tmp/x.wav", 1)
    assert not AudioPlayer(FakeRunner({})).available()


def test_ffplay_last_resort_command():
    runner = FakeRunner({"ffplay": ""})
    AudioPlayer(runner).play("/tmp/x.wav", 1)
    assert runner.calls[0][:3] == ("ffplay", "-nodisp", "-autoexit")
    assert runner.calls[0][-1] == "/tmp/x.wav"
