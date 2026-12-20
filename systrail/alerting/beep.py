"""Soft audible alert: a synthesized sine "ding" played with the system audio player.

The tone is generated with the standard library (:func:`~systrail.alerting.audio.synthesize_tone`)
from :class:`~systrail.config.schema.BeepConfig` (frequency, duration, volume, repeat), written
once as a 16-bit mono 22 050 Hz WAV file in a private temporary directory and regenerated only
when the settings change.
"""

from __future__ import annotations

import abc
import logging
import os
import shutil
import tempfile
import threading
from typing import List, Optional, Tuple

from systrail.alerting.audio import SAMPLE_RATE, AudioPlayer, synthesize_tone, write_wav
from systrail.collectors.base import CommandRunner
from systrail.config.schema import BeepConfig

log = logging.getLogger(__name__)

#: Silence between two repeated tones, in milliseconds.
DEFAULT_GAP_MS = 110.0


class Beeper(abc.ABC):
    """Plays a short alert sound (Strategy)."""

    name = "beeper"

    @abc.abstractmethod
    def beep(self) -> None:
        """Play the sound (blocking for at most a few seconds).

        Raises:
            AlertError: the sound could not be played.
        """

    def configure(self, cfg: BeepConfig) -> None:
        """Apply new settings (default: nothing to do)."""

    def close(self) -> None:
        """Release resources (default: nothing to do)."""


class NullBeeper(Beeper):
    """Null Object used when no audio player is installed."""

    name = "null"

    def __init__(self) -> None:
        self.count = 0

    def beep(self) -> None:
        self.count += 1
        log.debug("beep dropped (no audio player)")


class SoftBeeper(Beeper):
    """Beeper synthesizing a faded sine tone and playing it with :class:`AudioPlayer`.

    Args:
        cfg: Beep settings.
        runner: Command runner for the players.
        player: Audio player (default: built from ``runner``).
        directory: Where the WAV cache lives (default: a private ``mkdtemp`` directory, removed
            by :meth:`close`).
        gap_ms: Silence between repeated tones.
    """

    name = "soft"

    def __init__(self, cfg: Optional[BeepConfig] = None, runner: Optional[CommandRunner] = None,
                 player: Optional[AudioPlayer] = None, directory: Optional[str] = None,
                 gap_ms: float = DEFAULT_GAP_MS) -> None:
        self.cfg = cfg or BeepConfig()
        self.player = player or AudioPlayer(runner)
        self.gap_ms = gap_ms
        self._directory = directory
        self._owns_directory = directory is None
        self._cache: Optional[Tuple[Tuple[float, int, float, int, float], str]] = None
        self._lock = threading.Lock()

    def _settings(self) -> Tuple[float, int, float, int, float]:
        c = self.cfg
        return (float(c.frequency_hz), int(c.duration_ms), round(float(c.volume), 4),
                int(c.repeat), float(self.gap_ms))

    def configure(self, cfg: BeepConfig) -> None:
        with self._lock:
            self.cfg = cfg

    def wav_path(self) -> str:
        """Return the path of the WAV file for the current settings, creating it if needed.

        Raises:
            AlertError: the file cannot be written.
        """
        with self._lock:
            settings = self._settings()
            if self._cache is not None and self._cache[0] == settings \
                    and os.path.exists(self._cache[1]):
                return self._cache[1]
            if self._directory is None:
                self._directory = tempfile.mkdtemp(prefix="systrail-beep-")
            frequency, duration, volume, repeat, gap = settings
            samples = synthesize_tone(frequency, duration, volume, SAMPLE_RATE,
                                      repeat=repeat, gap_ms=gap)
            path = os.path.join(self._directory,
                                f"beep-{int(frequency)}-{duration}-{int(volume * 1000)}-{repeat}.wav")
            write_wav(path, samples, SAMPLE_RATE)
            if self._cache is not None and self._cache[1] != path:
                try:
                    os.unlink(self._cache[1])
                except OSError:
                    pass
            self._cache = (settings, path)
            return path

    def duration_s(self) -> float:
        """Total length of the sound for the current settings."""
        c = self.cfg
        return (c.duration_ms * c.repeat + self.gap_ms * (c.repeat - 1)) / 1000.0

    def beep(self) -> None:
        self.player.play(self.wav_path(), self.duration_s())

    def close(self) -> None:
        with self._lock:
            if self._owns_directory and self._directory and os.path.isdir(self._directory):
                shutil.rmtree(self._directory, ignore_errors=True)
                self._directory = None
            self._cache = None


def create_beeper(cfg: Optional[BeepConfig] = None, runner: Optional[CommandRunner] = None,
                  players: Optional[List[Tuple[str, ...]]] = None) -> Beeper:
    """Return a :class:`SoftBeeper` when an audio player is installed, else a :class:`NullBeeper`.

    The ``enabled`` switch is honored by the dispatcher (so that the settings' "test" button
    still works while beeps are disabled).
    """
    player = AudioPlayer(runner) if players is None else AudioPlayer(runner, players)
    if not player.available():
        log.info("no audio player found (pw-play, paplay, aplay, ffplay); beeps are disabled")
        return NullBeeper()
    return SoftBeeper(cfg, player=player)
