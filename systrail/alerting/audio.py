"""Audio helpers using the standard library only: tone synthesis, WAV I/O, playback.

* :func:`synthesize_tone` builds a soft beep: a sine wave with a raised-cosine (Hann) fade-in and
  fade-out, which removes the clicks a square or abruptly cut wave produces.
* :func:`write_wav`, :func:`scale_wav_volume` and :func:`float_to_pcm16` handle 16-bit mono PCM.
* :class:`AudioPlayer` plays a WAV file with the first working command-line player among
  ``pw-play`` (PipeWire), ``paplay`` (PulseAudio), ``aplay`` (ALSA) and ``ffplay`` (Chain of
  Responsibility): a player that fails is skipped and the next one is tried; the first working
  one is remembered.
"""

from __future__ import annotations

import array
import logging
import math
import sys
import threading
import wave
from typing import Iterable, List, Optional, Sequence, Tuple

from systrail.collectors.base import CommandRunner
from systrail.errors import AlertError, CommandError

log = logging.getLogger(__name__)

SAMPLE_RATE = 22050
FADE_MS = 15.0
MAX_AMPLITUDE = 32767

#: Player command templates, in order of preference; ``{path}`` is replaced by the WAV file.
PLAYERS: Tuple[Tuple[str, ...], ...] = (
    ("pw-play", "{path}"),
    ("paplay", "{path}"),
    ("aplay", "-q", "{path}"),
    ("ffplay", "-nodisp", "-autoexit", "-loglevel", "quiet", "{path}"),
)


def synthesize_tone(frequency_hz: float, duration_ms: float, volume: float,
                    sample_rate: int = SAMPLE_RATE, fade_ms: float = FADE_MS,
                    repeat: int = 1, gap_ms: float = 0.0) -> "array.array[int]":
    """Return 16-bit samples of a soft sine beep.

    Args:
        frequency_hz: Tone frequency.
        duration_ms: Length of one tone.
        volume: Linear amplitude between 0 and 1.
        sample_rate: Samples per second.
        fade_ms: Length of the raised-cosine fade at each end (capped at half the tone).
        repeat: Number of tones.
        gap_ms: Silence between two tones.

    Raises:
        ValueError: non-positive frequency, duration or sample rate.
    """
    if frequency_hz <= 0 or duration_ms <= 0 or sample_rate <= 0:
        raise ValueError("frequency, duration and sample rate must be positive")
    volume = min(max(volume, 0.0), 1.0)
    count = max(1, int(sample_rate * duration_ms / 1000.0))
    fade = min(int(sample_rate * fade_ms / 1000.0), count // 2)
    amplitude = volume * MAX_AMPLITUDE
    step = 2.0 * math.pi * frequency_hz / sample_rate
    tone = array.array("h", bytes(2 * count))
    for i in range(count):
        envelope = 1.0
        if fade > 0:
            if i < fade:
                envelope = 0.5 - 0.5 * math.cos(math.pi * i / fade)
            elif i >= count - fade:
                envelope = 0.5 - 0.5 * math.cos(math.pi * (count - 1 - i) / fade)
        tone[i] = int(round(amplitude * envelope * math.sin(step * i)))
    gap = array.array("h", bytes(2 * max(0, int(sample_rate * gap_ms / 1000.0))))
    result = array.array("h")
    for index in range(max(1, repeat)):
        if index:
            result.extend(gap)
        result.extend(tone)
    return result


def _little_endian(samples: "array.array[int]") -> bytes:
    if sys.byteorder == "big":
        samples = array.array("h", samples)
        samples.byteswap()
    return samples.tobytes()


def write_wav(path: str, samples: "array.array[int]", sample_rate: int = SAMPLE_RATE) -> None:
    """Write 16-bit mono samples to a WAV file.

    Raises:
        AlertError: the file cannot be written.
    """
    _write_pcm(path, _little_endian(samples), sample_rate, 1)


def _write_pcm(path: str, frames: bytes, sample_rate: int, channels: int) -> None:
    # The file is opened first: wave.open(path) leaks a half-built object when open() fails.
    try:
        with open(path, "wb") as handle, wave.open(handle, "wb") as out:
            out.setnchannels(channels)
            out.setsampwidth(2)
            out.setframerate(sample_rate)
            out.writeframes(frames)
    except (OSError, wave.Error) as exc:
        raise AlertError(f"cannot write {path}: {exc}") from None


def read_wav(path: str) -> Tuple["array.array[int]", int, int]:
    """Read a 16-bit WAV file; return ``(samples, sample_rate, channels)``.

    Raises:
        AlertError: unreadable file or not 16-bit PCM.
    """
    try:
        with open(path, "rb") as handle, wave.open(handle, "rb") as source:
            if source.getsampwidth() != 2:
                raise AlertError(f"{path}: only 16-bit PCM is supported")
            frames = source.readframes(source.getnframes())
            rate, channels = source.getframerate(), source.getnchannels()
    except (OSError, EOFError, wave.Error) as exc:
        raise AlertError(f"cannot read {path}: {exc}") from None
    samples = array.array("h")
    samples.frombytes(frames)
    if sys.byteorder == "big":
        samples.byteswap()
    return samples, rate, channels


def scale_wav_volume(path: str, volume: float) -> None:
    """Multiply the samples of a 16-bit WAV file by ``volume`` (0..1), in place.

    Used for synthesized speech so that every player honors the configured volume, even
    ``aplay`` which has no volume option. ``volume >= 1`` leaves the file untouched.
    """
    if volume >= 1.0:
        return
    samples, rate, channels = read_wav(path)
    factor = max(volume, 0.0)
    scaled = array.array("h", (int(s * factor) for s in samples))
    _write_pcm(path, _little_endian(scaled), rate, channels)


def float_to_pcm16(samples: Iterable[float], volume: float = 1.0) -> "array.array[int]":
    """Convert float samples in [-1, 1] (Kokoro output) to clipped 16-bit integers.

    Uses numpy when the input is a numpy array (fast path), plain Python otherwise.
    """
    factor = min(max(volume, 0.0), 1.0) * MAX_AMPLITUDE
    tobytes = getattr(samples, "astype", None)
    if tobytes is not None:
        try:
            import numpy  # optional dependency, already loaded by kokoro-onnx

            ints = (numpy.clip(samples, -1.0, 1.0) * factor).astype("<i2")
            result = array.array("h")
            result.frombytes(ints.tobytes())
            if sys.byteorder == "big":
                result.byteswap()
            return result
        except ImportError:
            pass
    return array.array("h", (int(round(min(max(float(s), -1.0), 1.0) * factor))
                             for s in samples))


def wav_duration(path: str) -> float:
    """Duration of a WAV file in seconds (0 when unreadable)."""
    try:
        with open(path, "rb") as handle, wave.open(handle, "rb") as source:
            return source.getnframes() / float(source.getframerate() or 1)
    except (OSError, EOFError, wave.Error):
        return 0.0


class AudioPlayer:
    """Plays WAV files with the first working command-line player (Chain of Responsibility).

    Args:
        runner: Command runner (each call has a timeout, so a stuck player never blocks forever).
        players: Command templates to try, in order (default :data:`PLAYERS`).
    """

    def __init__(self, runner: Optional[CommandRunner] = None,
                 players: Sequence[Sequence[str]] = PLAYERS) -> None:
        self.runner = runner or CommandRunner()
        self.players: List[Tuple[str, ...]] = [tuple(p) for p in players]
        self._preferred: Optional[Tuple[str, ...]] = None
        self._lock = threading.Lock()

    def installed(self) -> List[str]:
        """Names of the installed players, in order of preference."""
        return [p[0] for p in self.players if self.runner.which(p[0])]

    def available(self) -> bool:
        """True when at least one player is installed."""
        return bool(self.installed())

    def play(self, path: str, duration_s: Optional[float] = None) -> str:
        """Play ``path``; return the name of the player used.

        Raises:
            AlertError: no player is installed or all of them failed.
        """
        if duration_s is None:
            duration_s = wav_duration(path)
        timeout = max(duration_s, 0.0) + 5.0
        with self._lock:
            order = list(self.players)
            if self._preferred in order:
                order.remove(self._preferred)
                order.insert(0, self._preferred)
            errors: List[str] = []
            for template in order:
                if self.runner.which(template[0]) is None:
                    continue
                args = [part.replace("{path}", path) for part in template]
                try:
                    self.runner.run(args, timeout=timeout)
                except CommandError as exc:
                    errors.append(str(exc))
                    if self._preferred == template:
                        self._preferred = None
                    continue
                self._preferred = template
                return template[0]
        if not errors:
            raise AlertError("no audio player found (install pipewire, pulseaudio-utils or alsa-utils)")
        raise AlertError("audio playback failed: " + "; ".join(errors))
