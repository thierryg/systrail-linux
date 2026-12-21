"""Text-to-speech alerts: Piper, Kokoro (neural, offline) and espeak-ng.

Engines (Strategy, registered in :data:`TTS_ENGINES`), in the order used by ``engine="auto"``:

``piper``   ``piper`` CLI (text on standard input, WAV output) or the ``piper`` Python module;
            voice model ``<lang>*.onnx`` + ``.onnx.json`` (configured path or
            ``$XDG_DATA_HOME/systrail/voices`` or its ``piper/`` subdirectory), chosen per
            speech language.
``kokoro``  ``kokoro-onnx`` Python package, imported lazily on first use (it pulls numpy and
            onnxruntime, which would slow down the tray start); model ``kokoro-v1.0.onnx`` and
            voices ``voices-v1.0.bin`` (configured paths, else ``voices/`` or ``voices/kokoro/``).
``espeak``  ``espeak-ng`` (formant synthesis, robotic but tiny and available everywhere).

Speech language: ``VoiceConfig.language`` when it is not ``"auto"``, otherwise the interface
language (:func:`speech_language`); it selects the Piper voice file, the Kokoro ``lang`` and
voice and the espeak-ng ``-v`` voice. Changing it in the settings applies to the next utterance
(``configure`` replaces the configuration; no engine restart is needed).

Kokoro language table (speech language -> Kokoro ``lang`` and default voice). Kokoro v1.0 has no
German, Dutch, Indonesian, Russian or Korean voices: those languages fall back to ``en-us`` (the
text is then read with an English voice; choose Piper or espeak-ng for them).

========  ===========  =============
UI        Kokoro lang  Default voice
========  ===========  =============
en        en-us        af_heart
fr        fr-fr        ff_siwis
es        es           ef_dora
pt        pt-br        pf_dora
ja        ja           jf_alpha
zh-Hant   cmn          zf_xiaobei
other     en-us        af_heart
========  ===========  =============

The configured ``kokoro_voice`` is kept when its first letter (Kokoro's language prefix: ``a``
American English, ``b`` British English, ``f`` French, ``e`` Spanish, ``p`` Portuguese, ``j``
Japanese, ``z`` Mandarin) matches the language; otherwise the default voice above is used.

Speech is serialized by :class:`SerializedSpeaker` (one utterance at a time, at most three
pending; further texts are merged into the last pending one instead of building a backlog).
"""

from __future__ import annotations

import abc
import collections
import glob
import importlib
import importlib.util
import json
import logging
import os
import subprocess
import tempfile
import threading
from typing import Any, Callable, ClassVar, Deque, Dict, List, Mapping, Optional, Sequence, Tuple

from systrail.alerting.audio import (AudioPlayer, float_to_pcm16, scale_wav_volume, write_wav)
from systrail.collectors.base import CommandRunner
from systrail.config.paths import data_dir
from systrail.config.schema import VoiceConfig
from systrail.core.registry import Registry
from systrail.errors import AlertError, CommandError, TTSError

log = logging.getLogger(__name__)

#: Module lookup, replaceable in tests (``monkeypatch.setattr(tts, "find_spec", ...)``).
find_spec = importlib.util.find_spec

KOKORO_MODEL = "kokoro-v1.0.onnx"
KOKORO_VOICES = "voices-v1.0.bin"

#: UI language -> (Kokoro lang code, default voice).
KOKORO_LANGUAGES: Dict[str, Tuple[str, str]] = {
    "en": ("en-us", "af_heart"),
    "fr": ("fr-fr", "ff_siwis"),
    "es": ("es", "ef_dora"),
    "pt": ("pt-br", "pf_dora"),
    "ja": ("ja", "jf_alpha"),
    "zh-Hant": ("cmn", "zf_xiaobei"),
}
KOKORO_FALLBACK = ("en-us", "af_heart")
#: Kokoro lang code -> voice name prefixes valid for it (Kokoro's first letter: a/b English
#: US/UK, f French, e Spanish, i Italian, p Brazilian Portuguese, j Japanese, z Mandarin,
#: h Hindi).
KOKORO_VOICE_PREFIXES: Dict[str, Tuple[str, ...]] = {
    "en-us": ("a", "b"), "en-gb": ("b", "a"), "fr-fr": ("f",), "es": ("e",), "pt-br": ("p",),
    "ja": ("j",), "cmn": ("z",), "it": ("i",), "hi": ("h",),
}

#: UI language -> espeak-ng voice.
ESPEAK_VOICES: Dict[str, str] = {
    "en": "en-us", "fr": "fr", "de": "de", "nl": "nl", "es": "es", "pt": "pt", "id": "id",
    "zh-Hant": "cmn", "ja": "ja", "ru": "ru", "ko": "ko",
}

#: UI language -> Piper voice file prefixes (``fr_FR-siwis-medium.onnx``), most specific first.
#: Kept consistent with the voices downloaded by the installer (``scripts/lib/voices.sh``):
#:
#: * ``pt``: Brazilian Portuguese first, because the user interface is Brazilian Portuguese
#:   (the installer downloads ``pt_BR-faber-medium``);
#: * ``zh-Hant``: Piper has no Taiwanese voice; ``zh_CN-huayan`` (Mandarin, the only Piper
#:   Chinese voice) reads Traditional Chinese text with a Mainland accent, so it is accepted.
PIPER_PREFIXES: Dict[str, Tuple[str, ...]] = {
    "en": ("en_US", "en_GB", "en"), "fr": ("fr_FR", "fr"), "de": ("de_DE", "de"),
    "nl": ("nl_NL", "nl_BE", "nl"), "es": ("es_ES", "es_MX", "es"), "pt": ("pt_BR", "pt_PT", "pt"),
    "id": ("id",), "zh-Hant": ("zh_TW", "zh_CN", "zh"), "ja": ("ja",), "ru": ("ru_RU", "ru"),
    "ko": ("ko",),
}


def current_language() -> str:
    """UI language currently selected in :mod:`systrail.i18n`."""
    from systrail.i18n import translator

    return translator().language


def voices_dir(env: Optional[Mapping[str, str]] = None) -> str:
    """Default directory of downloaded voice models (``$XDG_DATA_HOME/systrail/voices``)."""
    return str(data_dir(env) / "voices")


def voice_search_dirs(engine: str, env: Optional[Mapping[str, str]] = None) -> List[str]:
    """Directories searched for an engine's default voice files: the voices directory itself
    and its ``<engine>/`` subdirectory, where the installer stores them."""
    base = voices_dir(env)
    return [base, os.path.join(base, engine)]


def model_language(path: str) -> str:
    """Locale of a Piper voice model (``"fr_FR"``): its ``.onnx.json`` ``language.code`` (or
    ``espeak.voice``), else the file name prefix before the first ``-``; "" when unknown."""
    try:
        with open(path + ".json", encoding="utf-8") as handle:
            data = json.load(handle)
        language = data.get("language") or {}
        code = language.get("code") if isinstance(language, dict) else None
        if not code:
            espeak = data.get("espeak") or {}
            code = espeak.get("voice") if isinstance(espeak, dict) else None
        if isinstance(code, str) and code:
            return code.replace("-", "_")
    except (OSError, ValueError, AttributeError):
        pass
    name = os.path.basename(path)
    return name.split("-", 1)[0] if "-" in name else ""


def model_matches(locale: str, language: str) -> bool:
    """True when a Piper model locale suits a SysTrail language (same primary language: so
    ``pt`` accepts pt_BR and pt_PT, ``zh-Hant`` accepts zh_TW and zh_CN)."""
    if not locale:
        return False
    return locale.split("_")[0].lower() == language.split("-")[0].lower()


def speech_language(cfg: VoiceConfig, interface_language: str) -> str:
    """Language spoken: ``cfg.language`` unless ``"auto"`` (or unknown), else the interface's."""
    if cfg.language and cfg.language != "auto" and cfg.language in ESPEAK_VOICES:
        return cfg.language
    return interface_language


def kokoro_language(language: str) -> Tuple[str, str]:
    """Return ``(kokoro_lang, default_voice)`` for a UI language (fallback ``en-us``)."""
    return KOKORO_LANGUAGES.get(language, KOKORO_FALLBACK)


def kokoro_voice(language: str, configured: str) -> str:
    """Voice to use for ``language``: ``configured`` when it suits the language, else default."""
    lang, default = kokoro_language(language)
    prefixes = KOKORO_VOICE_PREFIXES.get(lang, ())
    if configured and configured[:1] in prefixes:
        return configured
    return default


def _run_with_input(args: Sequence[str], text: str, timeout: float) -> None:
    """Run ``args`` with ``text`` on standard input; raise :class:`TTSError` on failure."""
    try:
        completed = subprocess.run(list(args), input=text, capture_output=True, text=True,
                                   timeout=timeout, check=False)
    except subprocess.TimeoutExpired:
        raise TTSError(f"{args[0]}: timed out after {timeout:g} s") from None
    except OSError as exc:
        raise TTSError(f"{args[0]}: {exc.strerror or exc}") from None
    if completed.returncode != 0:
        detail = (completed.stderr or "").strip().splitlines()[-1:]
        raise TTSError(f"{args[0]}: exit status {completed.returncode}"
                       + (f" ({detail[0]})" if detail else ""))


class Speaker(abc.ABC):
    """Speaks a text (Strategy)."""

    name: ClassVar[str] = "speaker"

    @abc.abstractmethod
    def say(self, text: str) -> None:
        """Speak ``text`` (blocking until done for engine implementations).

        Raises:
            TTSError: synthesis or playback failed.
        """

    def configure(self, cfg: VoiceConfig) -> None:
        """Apply new settings (default: nothing to do)."""

    def close(self) -> None:
        """Release resources (default: nothing to do)."""


class NullSpeaker(Speaker):
    """Null Object used when no TTS engine is available."""

    name = "null"

    def __init__(self) -> None:
        self.spoken: List[str] = []

    def say(self, text: str) -> None:
        log.debug("speech dropped (no TTS engine): %s", text)
        self.spoken.append(text)


class EngineSpeaker(Speaker):
    """Common base of the real engines: configuration, language and temporary WAV files."""

    def __init__(self, cfg: Optional[VoiceConfig] = None, runner: Optional[CommandRunner] = None,
                 player: Optional[AudioPlayer] = None, env: Optional[Mapping[str, str]] = None,
                 language: Callable[[], str] = current_language) -> None:
        self.cfg = cfg or VoiceConfig()
        self.runner = runner or CommandRunner()
        self.player = player or AudioPlayer(self.runner)
        self.env = env
        self.language = language

    @classmethod
    @abc.abstractmethod
    def probe(cls, cfg: VoiceConfig, runner: CommandRunner,
              env: Optional[Mapping[str, str]] = None) -> bool:
        """True when the engine and its model files are available."""

    def configure(self, cfg: VoiceConfig) -> None:
        self.cfg = cfg

    def speech_language(self) -> str:
        """Language of the next utterance (see :func:`speech_language`)."""
        return speech_language(self.cfg, self.language())

    def _play_wav(self, render: Callable[[str], None]) -> None:
        """Create a temporary WAV with ``render(path)``, apply the volume, play it, delete it."""
        handle, path = tempfile.mkstemp(prefix="systrail-tts-", suffix=".wav")
        os.close(handle)
        try:
            render(path)
            if os.path.getsize(path) == 0:
                raise TTSError(f"{self.name}: no audio produced")
            scale_wav_volume(path, self.cfg.volume)
            self.player.play(path)
        except TTSError:
            raise
        except AlertError as exc:
            raise TTSError(f"{self.name}: {exc}") from None
        except OSError as exc:
            raise TTSError(f"{self.name}: {exc}") from None
        finally:
            try:
                os.unlink(path)
            except OSError:
                pass


TTS_ENGINES: "Registry[EngineSpeaker]" = Registry("tts engine")


@TTS_ENGINES.register("piper")
class PiperSpeaker(EngineSpeaker):
    """Piper neural TTS (CLI preferred, Python module otherwise).

    Args:
        run_input: Runs a command with text on standard input (tests inject a fake).
        module_loader: Imports a module by name (tests inject a fake ``piper``).
    """

    name = "piper"

    def __init__(self, cfg: Optional[VoiceConfig] = None, runner: Optional[CommandRunner] = None,
                 player: Optional[AudioPlayer] = None, env: Optional[Mapping[str, str]] = None,
                 language: Callable[[], str] = current_language,
                 run_input: Callable[[Sequence[str], str, float], None] = _run_with_input,
                 module_loader: Callable[[str], Any] = importlib.import_module) -> None:
        super().__init__(cfg, runner, player, env, language)
        self.run_input = run_input
        self.module_loader = module_loader
        self._voices: Dict[str, Any] = {}

    @staticmethod
    def language_model(language: str, env: Optional[Mapping[str, str]] = None) -> Optional[str]:
        """A downloaded model of ``language`` in the voices directories (no fallback)."""
        for prefix in PIPER_PREFIXES.get(language, (language.split("-")[0],)):
            for folder in voice_search_dirs("piper", env):
                for path in sorted(glob.glob(os.path.join(folder, f"{prefix}*.onnx"))):
                    if os.path.isfile(path + ".json"):
                        return path
        return None

    @staticmethod
    def find_model(cfg: VoiceConfig, language: str,
                   env: Optional[Mapping[str, str]] = None) -> Optional[str]:
        """Voice model for ``language``.

        The configured model when it speaks the language; otherwise a downloaded model of the
        language (``voices/`` or ``voices/piper/``), which replaces a configured model of
        another language (an English voice would read French text); otherwise the configured
        model anyway, else an English voice; ``None`` when nothing is found.
        """
        configured = os.path.expanduser(cfg.piper_model) if cfg.piper_model else ""
        if configured and os.path.isfile(configured) \
                and model_matches(model_language(configured), language):
            return configured
        found = PiperSpeaker.language_model(language, env)
        if found is not None:
            if configured:
                log.info("piper: %s does not speak %s; using %s", configured, language, found)
            return found
        if configured:
            return configured if os.path.isfile(configured) else None
        return PiperSpeaker.language_model("en", env)

    @classmethod
    def backend(cls, runner: CommandRunner) -> Optional[str]:
        """``"cli"``, ``"module"`` or ``None``."""
        if runner.which("piper"):
            return "cli"
        if find_spec("piper") is not None:
            return "module"
        return None

    @classmethod
    def probe(cls, cfg: VoiceConfig, runner: CommandRunner,
              env: Optional[Mapping[str, str]] = None) -> bool:
        if cls.backend(runner) is None:
            return False
        return cls.find_model(cfg, "en", env) is not None or any(
            cls.find_model(cfg, lang, env) for lang in PIPER_PREFIXES)

    def command(self, model: str, output: str) -> List[str]:
        """``piper`` CLI arguments (``length_scale`` is the inverse of the speed)."""
        speed = self.cfg.speed if self.cfg.speed > 0 else 1.0
        return ["piper", "--model", model, "--output_file", output,
                "--length_scale", f"{1.0 / speed:.3f}"]

    def _render_module(self, model: str, text: str, output: str) -> None:
        import wave

        piper = self.module_loader("piper")
        voice = self._voices.get(model)
        if voice is None:
            voice = self._voices[model] = piper.PiperVoice.load(model)
        length_scale = 1.0 / (self.cfg.speed if self.cfg.speed > 0 else 1.0)
        with wave.open(output, "wb") as wav:
            if hasattr(voice, "synthesize_wav"):          # piper-tts >= 1.3
                config_cls = getattr(piper, "SynthesisConfig", None)
                if config_cls is not None:
                    voice.synthesize_wav(text, wav,
                                         syn_config=config_cls(length_scale=length_scale))
                else:                                     # no way to pass the speed
                    voice.synthesize_wav(text, wav)
            else:                                         # piper-tts 1.2
                voice.synthesize(text, wav, length_scale=length_scale)

    def say(self, text: str) -> None:
        model = self.find_model(self.cfg, self.speech_language(), self.env)
        if model is None:
            raise TTSError("piper: no voice model found")
        backend = self.backend(self.runner)
        if backend is None:
            raise TTSError("piper: neither the piper command nor the piper module is installed")

        def render(path: str) -> None:
            if backend == "cli":
                self.run_input(self.command(model, path), text, 60.0)
            else:
                try:
                    self._render_module(model, text, path)
                except Exception as exc:  # noqa: BLE001 - third-party module boundary
                    raise TTSError(f"piper: {type(exc).__name__}: {exc}") from None

        self._play_wav(render)


@TTS_ENGINES.register("kokoro")
class KokoroSpeaker(EngineSpeaker):
    """Kokoro-82M through the ``kokoro-onnx`` package (lazy import, model kept in memory)."""

    name = "kokoro"

    def __init__(self, cfg: Optional[VoiceConfig] = None, runner: Optional[CommandRunner] = None,
                 player: Optional[AudioPlayer] = None, env: Optional[Mapping[str, str]] = None,
                 language: Callable[[], str] = current_language,
                 module_loader: Callable[[str], Any] = importlib.import_module) -> None:
        super().__init__(cfg, runner, player, env, language)
        self.module_loader = module_loader
        self._engine: Any = None
        self._engine_key: Optional[Tuple[str, str]] = None
        self._lock = threading.Lock()

    @staticmethod
    def default_path(name: str, env: Optional[Mapping[str, str]] = None) -> str:
        """``name`` in the first voice directory holding it (``voices/``, ``voices/kokoro/``);
        the installer's location ``voices/kokoro/<name>`` when none does."""
        folders = voice_search_dirs("kokoro", env)
        for folder in folders:
            path = os.path.join(folder, name)
            if os.path.isfile(path):
                return path
        return os.path.join(folders[-1], name)

    @staticmethod
    def model_paths(cfg: VoiceConfig, env: Optional[Mapping[str, str]] = None) -> Tuple[str, str]:
        """``(model, voices)`` paths: configured values or the defaults in the voices dirs."""
        model = os.path.expanduser(cfg.kokoro_model) if cfg.kokoro_model else \
            KokoroSpeaker.default_path(KOKORO_MODEL, env)
        voices = os.path.expanduser(cfg.kokoro_voices) if cfg.kokoro_voices else \
            KokoroSpeaker.default_path(KOKORO_VOICES, env)
        return model, voices

    @classmethod
    def probe(cls, cfg: VoiceConfig, runner: CommandRunner,
              env: Optional[Mapping[str, str]] = None) -> bool:
        if find_spec("kokoro_onnx") is None:
            return False
        model, voices = cls.model_paths(cfg, env)
        return os.path.isfile(model) and os.path.isfile(voices)

    def engine(self) -> Any:
        """The ``kokoro_onnx.Kokoro`` instance, created on first use (slow: loads the model)."""
        with self._lock:
            key = self.model_paths(self.cfg, self.env)
            if self._engine is None or self._engine_key != key:
                try:
                    module = self.module_loader("kokoro_onnx")
                    self._engine = module.Kokoro(key[0], key[1])
                except Exception as exc:  # noqa: BLE001 - third-party module boundary
                    raise TTSError(f"kokoro: cannot load the model: {type(exc).__name__}: {exc}") \
                        from None
                self._engine_key = key
            return self._engine

    def say(self, text: str) -> None:
        language = self.speech_language()
        lang, _ = kokoro_language(language)
        voice = kokoro_voice(language, self.cfg.kokoro_voice)
        engine = self.engine()

        def render(path: str) -> None:
            try:
                samples, rate = engine.create(text, voice=voice, speed=float(self.cfg.speed),
                                              lang=lang)
            except Exception as exc:  # noqa: BLE001 - third-party module boundary
                raise TTSError(f"kokoro: {type(exc).__name__}: {exc}") from None
            # Full scale here; the configured volume is applied by _play_wav.
            write_wav(path, float_to_pcm16(samples, 1.0), int(rate))

        self._play_wav(render)


@TTS_ENGINES.register("espeak")
class EspeakSpeaker(EngineSpeaker):
    """espeak-ng (or the older espeak), playing directly through the default audio output."""

    name = "espeak"
    PROGRAMS = ("espeak-ng", "espeak")

    @classmethod
    def program(cls, runner: CommandRunner) -> Optional[str]:
        """Installed program name, or ``None``."""
        for name in cls.PROGRAMS:
            if runner.which(name):
                return name
        return None

    @classmethod
    def probe(cls, cfg: VoiceConfig, runner: CommandRunner,
              env: Optional[Mapping[str, str]] = None) -> bool:
        return cls.program(runner) is not None

    def command(self, text: str, language: str, program: str = "espeak-ng") -> List[str]:
        """espeak arguments: voice, speed (words per minute), amplitude (0..200), text."""
        voice = ESPEAK_VOICES.get(language, "en-us")
        words_per_minute = int(round(175 * self.cfg.speed))
        amplitude = int(round(max(0.0, min(self.cfg.volume, 1.0)) * 150))
        if text.startswith("-"):
            text = " " + text                              # never parsed as an option
        return [program, "-v", voice, "-s", str(words_per_minute), "-a", str(amplitude), text]

    def say(self, text: str) -> None:
        program = self.program(self.runner)
        if program is None:
            raise TTSError("espeak-ng is not installed")
        timeout = 10.0 + len(text) / 8.0
        try:
            self.runner.run(self.command(text, self.speech_language(), program), timeout=timeout)
        except CommandError as exc:
            raise TTSError(f"espeak: {exc}") from None


class SerializedSpeaker(Speaker):
    """Decorator serializing speech in a background thread with a bounded backlog.

    :meth:`say` returns immediately. At most ``max_pending`` texts wait; when the backlog is
    full the new text is appended to the last pending one ("merge") so that a burst of alerts
    produces one longer utterance instead of minutes of speech.
    """

    name = "serialized"

    def __init__(self, inner: Speaker, max_pending: int = 3) -> None:
        self.inner = inner
        self.max_pending = max(1, max_pending)
        self._pending: Deque[str] = collections.deque()
        self._cond = threading.Condition()
        self._busy = False
        self._closed = False
        self._thread: Optional[threading.Thread] = None
        self.errors: List[str] = []

    @property
    def pending(self) -> List[str]:
        """Texts waiting to be spoken."""
        with self._cond:
            return list(self._pending)

    def say(self, text: str) -> None:
        text = text.strip()
        if not text:
            return
        with self._cond:
            if self._closed:
                return
            if len(self._pending) >= self.max_pending:
                self._pending[-1] = f"{self._pending[-1]} {text}"
            else:
                self._pending.append(text)
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="systrail-speech",
                                                daemon=True)
                self._thread.start()
            self._cond.notify_all()

    def _run(self) -> None:
        while True:
            with self._cond:
                while not self._pending and not self._closed:
                    self._cond.wait()
                if self._closed and not self._pending:
                    return
                text = self._pending.popleft()
                self._busy = True
            try:
                self.inner.say(text)
            except AlertError as exc:
                log.warning("speech failed: %s", exc)
                self.errors.append(str(exc))
            except Exception:  # noqa: BLE001 - isolation boundary of the speech thread
                log.exception("speech engine crashed")
            finally:
                with self._cond:
                    self._busy = False
                    self._cond.notify_all()

    def wait_idle(self, timeout: float = 5.0) -> bool:
        """Block until nothing is pending or being spoken; return False on timeout."""
        with self._cond:
            return self._cond.wait_for(lambda: not self._pending and not self._busy, timeout)

    def configure(self, cfg: VoiceConfig) -> None:
        self.inner.configure(cfg)

    def close(self, timeout: float = 5.0) -> None:
        with self._cond:
            self._closed = True
            self._pending.clear()
            self._cond.notify_all()
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
        self.inner.close()


def voice_mismatch(cfg: VoiceConfig, language: str, engine: str,
                   env: Optional[Mapping[str, str]] = None) -> str:
    """Translated hint when ``engine`` cannot speak ``language`` with the voices available
    ("" when it can). espeak-ng speaks every supported language."""
    from systrail.i18n import LANGUAGES, tr

    name = LANGUAGES.get(language, language)
    if engine == "piper":
        model = PiperSpeaker.find_model(cfg, language, env)
        if model is None or not model_matches(model_language(model), language):
            return tr("No Piper voice for {language}: download one (Settings > Alerts) or use "
                      "another engine", language=name)
    elif engine == "kokoro" and language not in KOKORO_LANGUAGES:
        return tr("Kokoro has no voice for {language}: use Piper or espeak-ng", language=name)
    return ""


def available_tts_engines(runner: Optional[CommandRunner] = None,
                          cfg: Optional[VoiceConfig] = None,
                          env: Optional[Mapping[str, str]] = None) -> List[str]:
    """Names of the engines usable here, in ``auto`` preference order (piper, kokoro, espeak)."""
    runner = runner or CommandRunner()
    cfg = cfg or VoiceConfig()
    result = []
    for name, cls in TTS_ENGINES.items():
        try:
            if cls.probe(cfg, runner, env):
                result.append(name)
        except (OSError, ValueError, ImportError) as exc:
            log.debug("tts engine %s probe failed: %s", name, exc)
    return result


def create_speaker(cfg: Optional[VoiceConfig] = None, runner: Optional[CommandRunner] = None,
                   env: Optional[Mapping[str, str]] = None, player: Optional[AudioPlayer] = None,
                   language: Callable[[], str] = current_language) -> Speaker:
    """Build the configured TTS engine (Factory).

    ``engine="auto"`` takes the first available of piper, kokoro, espeak. An explicitly chosen
    engine that is not available falls back to ``auto`` (with a warning); :class:`NullSpeaker`
    is returned when nothing is available. The ``enabled`` switch is applied by the dispatcher.
    """
    cfg = cfg or VoiceConfig()
    runner = runner or CommandRunner()
    available = available_tts_engines(runner, cfg, env)
    choice: Optional[str] = None
    if cfg.engine != "auto":
        if cfg.engine in available:
            choice = cfg.engine
        else:
            log.warning("tts engine %s is not available, trying the others", cfg.engine)
    if choice is None and available:
        choice = available[0]
    if choice is None:
        log.info("no text-to-speech engine found; voice alerts are disabled")
        return NullSpeaker()
    return TTS_ENGINES.create(choice, cfg, runner, player, env, language)
