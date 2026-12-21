"""Tests of systrail.alerting.tts (engines, selection, language mapping, serialization)."""

from __future__ import annotations

import os
import threading
import time
import types
import wave

import pytest

from systrail.alerting import tts
from systrail.alerting.audio import read_wav, synthesize_tone, write_wav
from systrail.alerting.tts import (ESPEAK_VOICES, KOKORO_LANGUAGES, EspeakSpeaker, KokoroSpeaker,
                                   NullSpeaker, PiperSpeaker, SerializedSpeaker, Speaker,
                                   available_tts_engines, create_speaker, kokoro_language,
                                   kokoro_voice, voices_dir)
from systrail.collectors.base import FakeRunner
from systrail.config.schema import VoiceConfig
from systrail.errors import CommandError, TTSError
from systrail.i18n import LANGUAGES


@pytest.fixture
def env(tmp_path):
    return {"XDG_DATA_HOME": str(tmp_path / "data"), "HOME": str(tmp_path)}


@pytest.fixture
def no_modules(monkeypatch):
    monkeypatch.setattr(tts, "find_spec", lambda name: None)


def make_voices(env, *names):
    folder = voices_dir(env)
    os.makedirs(folder, exist_ok=True)
    for name in names:
        with open(os.path.join(folder, name), "w") as handle:
            handle.write("x")
    return folder


class PlayRecorder(FakeRunner):
    """Runner whose audio player records the WAV it was asked to play."""

    def __init__(self, outputs=None):
        super().__init__(outputs or {"pw-play": ""})
        self.played = []

    def run(self, args, timeout=5.0):
        if args[0] == "pw-play":
            self.played.append(read_wav(args[-1])[0])
            assert os.path.exists(args[-1])
        return super().run(args, timeout)


# --- language tables ----------------------------------------------------------------------------
def test_every_ui_language_has_an_espeak_voice():
    assert set(ESPEAK_VOICES) == set(LANGUAGES)


@pytest.mark.parametrize("ui, lang, voice", [
    ("en", "en-us", "af_heart"), ("fr", "fr-fr", "ff_siwis"), ("ja", "ja", "jf_alpha"),
    ("zh-Hant", "cmn", "zf_xiaobei"), ("pt", "pt-br", "pf_dora"), ("es", "es", "ef_dora"),
    ("de", "en-us", "af_heart"), ("ko", "en-us", "af_heart"), ("ru", "en-us", "af_heart"),
])
def test_kokoro_language_table(ui, lang, voice):
    assert kokoro_language(ui) == (lang, voice)


def test_kokoro_voice_selection():
    assert kokoro_voice("en", "bf_emma") == "bf_emma"          # British voice fine for en-us
    assert kokoro_voice("en", "am_adam") == "am_adam"
    assert kokoro_voice("fr", "af_heart") == "ff_siwis"        # mismatched -> default
    assert kokoro_voice("ja", "") == "jf_alpha"
    assert kokoro_voice("id", "ff_siwis") == "af_heart"


def test_kokoro_table_covers_documented_languages():
    assert set(KOKORO_LANGUAGES) == {"en", "fr", "es", "pt", "ja", "zh-Hant"}


# --- espeak -------------------------------------------------------------------------------------
def test_espeak_command():
    speaker = EspeakSpeaker(VoiceConfig(speed=1.2, volume=0.8), FakeRunner())
    assert speaker.command("Hello", "fr") == ["espeak-ng", "-v", "fr", "-s", "210", "-a", "120",
                                              "Hello"]
    assert speaker.command("x", "zh-Hant")[2] == "cmn"
    assert speaker.command("x", "xx")[2] == "en-us"
    assert speaker.command("-5 degrees", "en")[-1] == " -5 degrees"


def test_espeak_say_uses_current_language():
    runner = FakeRunner({"espeak-ng": ""})
    EspeakSpeaker(VoiceConfig(), runner, language=lambda: "ru").say("Привет")
    assert runner.calls[0][:3] == ("espeak-ng", "-v", "ru")
    assert runner.calls[0][-1] == "Привет"


def test_espeak_falls_back_to_legacy_program_and_errors():
    runner = FakeRunner({"espeak": ""})
    EspeakSpeaker(VoiceConfig(), runner, language=lambda: "en").say("hi")
    assert runner.calls[0][0] == "espeak"
    with pytest.raises(TTSError):
        EspeakSpeaker(VoiceConfig(), FakeRunner({}), language=lambda: "en").say("hi")
    with pytest.raises(TTSError):
        EspeakSpeaker(VoiceConfig(), FakeRunner({"espeak-ng": CommandError("x")}),
                      language=lambda: "en").say("hi")


# --- piper --------------------------------------------------------------------------------------
def test_piper_find_model_per_language(env):
    make_voices(env, "fr_FR-siwis-medium.onnx", "fr_FR-siwis-medium.onnx.json",
                "en_US-lessac-medium.onnx", "en_US-lessac-medium.onnx.json",
                "de_DE-broken.onnx")                     # no .json: ignored
    cfg = VoiceConfig()
    assert PiperSpeaker.find_model(cfg, "fr", env).endswith("fr_FR-siwis-medium.onnx")
    assert PiperSpeaker.find_model(cfg, "de", env).endswith("en_US-lessac-medium.onnx")
    assert PiperSpeaker.find_model(cfg, "en", env).endswith("en_US-lessac-medium.onnx")


def test_piper_find_model_in_subfolder_and_none(env):
    assert PiperSpeaker.find_model(VoiceConfig(), "en", env) is None
    folder = os.path.join(voices_dir(env), "piper")
    os.makedirs(folder)
    for name in ("ja_JP-x.onnx", "ja_JP-x.onnx.json"):
        open(os.path.join(folder, name), "w").close()
    assert PiperSpeaker.find_model(VoiceConfig(), "ja", env).endswith("ja_JP-x.onnx")


def test_piper_configured_model(tmp_path, env):
    model = tmp_path / "voice.onnx"
    cfg = VoiceConfig(piper_model=str(model))
    assert PiperSpeaker.find_model(cfg, "en", env) is None
    model.write_text("x")
    assert PiperSpeaker.find_model(cfg, "fr", env) == str(model)


def test_piper_command_uses_inverse_speed():
    speaker = PiperSpeaker(VoiceConfig(speed=2.0), FakeRunner())
    assert speaker.command("/m.onnx", "/o.wav") == [
        "piper", "--model", "/m.onnx", "--output_file", "/o.wav", "--length_scale", "0.500"]


def test_piper_cli_say(env, no_modules):
    make_voices(env, "en_US-a.onnx", "en_US-a.onnx.json")
    calls = []

    def run_input(args, text, timeout):
        calls.append((list(args), text, timeout))
        write_wav(args[4], synthesize_tone(440, 100, 1.0))

    runner = PlayRecorder({"piper": "", "pw-play": ""})
    speaker = PiperSpeaker(VoiceConfig(volume=0.5), runner, env=env, language=lambda: "en",
                           run_input=run_input)
    speaker.say("CPU is hot")
    (args, text, timeout), = calls
    assert args[:3] == ["piper", "--model", os.path.join(voices_dir(env), "en_US-a.onnx")]
    assert text == "CPU is hot" and timeout == 60.0
    assert max(abs(s) for s in runner.played[0]) <= 0.5 * 32767 + 1        # volume applied
    assert not os.path.exists(args[4])                                     # temp file removed


def test_piper_cli_failure_and_empty_output(env, no_modules):
    make_voices(env, "en_US-a.onnx", "en_US-a.onnx.json")

    def failing(args, text, timeout):
        raise TTSError("piper: exit status 1")

    speaker = PiperSpeaker(VoiceConfig(), FakeRunner({"piper": "", "pw-play": ""}), env=env,
                           language=lambda: "en", run_input=failing)
    with pytest.raises(TTSError):
        speaker.say("x")
    silent = PiperSpeaker(VoiceConfig(), FakeRunner({"piper": "", "pw-play": ""}), env=env,
                          language=lambda: "en", run_input=lambda a, t, s: None)
    with pytest.raises(TTSError, match="no audio"):
        silent.say("x")


def test_piper_without_model_or_backend(env, no_modules):
    with pytest.raises(TTSError, match="model"):
        PiperSpeaker(VoiceConfig(), FakeRunner({"piper": ""}), env=env,
                     language=lambda: "en").say("x")
    make_voices(env, "en_US-a.onnx", "en_US-a.onnx.json")
    with pytest.raises(TTSError, match="installed"):
        PiperSpeaker(VoiceConfig(), FakeRunner({}), env=env, language=lambda: "en").say("x")


def test_piper_python_module_backend(env, monkeypatch):
    make_voices(env, "en_US-a.onnx", "en_US-a.onnx.json")
    monkeypatch.setattr(tts, "find_spec", lambda name: object() if name == "piper" else None)
    loads = []

    class Voice:
        def synthesize_wav(self, text, wav):
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(22050)
            wav.writeframes(b"\x10\x00" * 1000)

    fake_piper = types.SimpleNamespace(PiperVoice=types.SimpleNamespace(
        load=lambda model: (loads.append(model), Voice())[1]))
    runner = PlayRecorder()
    speaker = PiperSpeaker(VoiceConfig(volume=1.0), runner, env=env, language=lambda: "en",
                           module_loader=lambda name: fake_piper)
    assert PiperSpeaker.backend(runner) == "module"
    speaker.say("one")
    speaker.say("two")
    assert len(loads) == 1 and len(runner.played) == 2


def _wav_voice(record):
    class Voice:
        def _write(self, wav):
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(22050)
            wav.writeframes(b"\x10\x00" * 1000)

        def synthesize_wav(self, text, wav, syn_config=None):
            record.append(("wav", syn_config))
            self._write(wav)

    return Voice()


def test_piper_module_13_passes_length_scale_via_synthesis_config(env, monkeypatch):
    make_voices(env, "en_US-a.onnx", "en_US-a.onnx.json")
    monkeypatch.setattr(tts, "find_spec", lambda name: object() if name == "piper" else None)
    record = []

    class SynthesisConfig:
        def __init__(self, length_scale=None):
            self.length_scale = length_scale

    fake_piper = types.SimpleNamespace(
        PiperVoice=types.SimpleNamespace(load=lambda model: _wav_voice(record)),
        SynthesisConfig=SynthesisConfig)
    speaker = PiperSpeaker(VoiceConfig(speed=1.25), PlayRecorder(), env=env,
                           language=lambda: "en", module_loader=lambda name: fake_piper)
    speaker.say("fast")
    (kind, config), = record
    assert kind == "wav" and config.length_scale == pytest.approx(0.8)


def test_piper_module_13_without_synthesis_config(env, monkeypatch):
    make_voices(env, "en_US-a.onnx", "en_US-a.onnx.json")
    monkeypatch.setattr(tts, "find_spec", lambda name: object() if name == "piper" else None)
    record = []
    fake_piper = types.SimpleNamespace(
        PiperVoice=types.SimpleNamespace(load=lambda model: _wav_voice(record)))
    PiperSpeaker(VoiceConfig(speed=2.0), PlayRecorder(), env=env, language=lambda: "en",
                 module_loader=lambda name: fake_piper).say("x")
    assert record == [("wav", None)]


def test_piper_module_12_length_scale(env, monkeypatch):
    make_voices(env, "en_US-a.onnx", "en_US-a.onnx.json")
    monkeypatch.setattr(tts, "find_spec", lambda name: object() if name == "piper" else None)
    seen = []

    class Voice:
        def synthesize(self, text, wav, length_scale=1.0):
            seen.append(length_scale)
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(22050)
            wav.writeframes(b"\x10\x00" * 1000)

    fake_piper = types.SimpleNamespace(PiperVoice=types.SimpleNamespace(load=lambda m: Voice()))
    PiperSpeaker(VoiceConfig(speed=0.5), PlayRecorder(), env=env, language=lambda: "en",
                 module_loader=lambda name: fake_piper).say("slow")
    assert seen == [2.0]


def test_piper_voices_match_the_installer_downloads(env):
    """pt -> pt_BR and zh-Hant -> zh_CN, the voices that install.sh downloads."""
    make_voices(env, "pt_BR-faber-medium.onnx", "pt_BR-faber-medium.onnx.json",
                "pt_PT-tugao-medium.onnx", "pt_PT-tugao-medium.onnx.json",
                "zh_CN-huayan-medium.onnx", "zh_CN-huayan-medium.onnx.json",
                "en_US-lessac-medium.onnx", "en_US-lessac-medium.onnx.json")
    cfg = VoiceConfig()
    assert PiperSpeaker.find_model(cfg, "pt", env).endswith("pt_BR-faber-medium.onnx")
    assert PiperSpeaker.find_model(cfg, "zh-Hant", env).endswith("zh_CN-huayan-medium.onnx")
    assert tts.PIPER_PREFIXES["pt"][0] == "pt_BR"
    assert "zh_CN" in tts.PIPER_PREFIXES["zh-Hant"]


def test_piper_prefixes_cover_installer_voice_table():
    import re
    import subprocess
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script = os.path.join(root, "scripts", "lib", "voices.sh")
    out = subprocess.run(["bash", "-c", f'source "{script}"; for k in "${{!PIPER_VOICES[@]}}"; '
                          'do printf "%s=%s\n" "$k" "${PIPER_VOICES[$k]}"; done'],
                         capture_output=True, text=True, check=True).stdout
    table = dict(line.split("=", 1) for line in out.split())
    for lang, spec in table.items():
        if not spec:
            continue
        locale = spec.split("/")[1]
        assert re.match(r"[a-z]{2}_[A-Z]{2}$", locale)
        prefixes = tts.PIPER_PREFIXES[lang]
        assert locale in prefixes, (lang, locale)
        # The downloaded voice wins over any other variant of the language.
        assert all(not p.startswith(locale[:2] + "_") or p == locale
                   for p in prefixes[:prefixes.index(locale)]) or lang == "zh-Hant", lang


def test_piper_probe(env, no_modules):
    assert not PiperSpeaker.probe(VoiceConfig(), FakeRunner({"piper": ""}), env)
    make_voices(env, "nl_NL-x.onnx", "nl_NL-x.onnx.json")
    assert PiperSpeaker.probe(VoiceConfig(), FakeRunner({"piper": ""}), env)
    assert not PiperSpeaker.probe(VoiceConfig(), FakeRunner({}), env)


# --- kokoro -------------------------------------------------------------------------------------
class FakeKokoroModule:
    def __init__(self, fail_load=False, fail_create=False):
        self.instances = []
        self.calls = []
        module = self

        class Kokoro:
            def __init__(self, model, voices):
                if fail_load:
                    raise RuntimeError("bad model")
                module.instances.append((model, voices))

            def create(self, text, voice, speed, lang):
                if fail_create:
                    raise ValueError("bad voice")
                module.calls.append((text, voice, speed, lang))
                return [0.0, 0.5, -0.5, 1.0] * 100, 24000

        self.Kokoro = Kokoro


@pytest.fixture
def kokoro_files(env, monkeypatch):
    make_voices(env, "kokoro-v1.0.onnx", "voices-v1.0.bin")
    monkeypatch.setattr(tts, "find_spec", lambda name: object() if name == "kokoro_onnx" else None)
    return env


def test_kokoro_paths_and_probe(env, monkeypatch, tmp_path):
    model, voices = KokoroSpeaker.model_paths(VoiceConfig(), env)
    # Nothing downloaded yet: the installer's location (voices/kokoro/) is reported.
    assert model.endswith("voices/kokoro/kokoro-v1.0.onnx")
    assert voices.endswith("voices/kokoro/voices-v1.0.bin")
    custom = VoiceConfig(kokoro_model=str(tmp_path / "m.onnx"), kokoro_voices=str(tmp_path / "v"))
    assert KokoroSpeaker.model_paths(custom, env) == (str(tmp_path / "m.onnx"), str(tmp_path / "v"))
    monkeypatch.setattr(tts, "find_spec", lambda name: object())
    assert not KokoroSpeaker.probe(VoiceConfig(), FakeRunner(), env)          # files missing
    make_voices(env, "kokoro-v1.0.onnx", "voices-v1.0.bin")
    assert KokoroSpeaker.probe(VoiceConfig(), FakeRunner(), env)
    monkeypatch.setattr(tts, "find_spec", lambda name: None)
    assert not KokoroSpeaker.probe(VoiceConfig(), FakeRunner(), env)          # package missing


def test_kokoro_say_maps_language_and_loads_lazily(kokoro_files):
    module = FakeKokoroModule()
    runner = PlayRecorder()
    language = {"value": "fr"}
    speaker = KokoroSpeaker(VoiceConfig(kokoro_voice="af_heart", speed=1.1), runner,
                            env=kokoro_files, language=lambda: language["value"],
                            module_loader=lambda name: module)
    assert module.instances == []                         # nothing loaded at construction
    speaker.say("Bonjour")
    language["value"] = "en"
    speaker.say("Hello")
    assert len(module.instances) == 1
    assert module.calls == [("Bonjour", "ff_siwis", 1.1, "fr-fr"),
                            ("Hello", "af_heart", 1.1, "en-us")]
    samples = runner.played[0]
    assert max(samples) <= 32767 * 0.8 + 1 and min(samples) >= -32767 * 0.8 - 1


def test_kokoro_wav_sample_rate(kokoro_files, monkeypatch):
    rates = []

    class Runner(FakeRunner):
        def run(self, args, timeout=5.0):
            with wave.open(args[-1]) as wav:
                rates.append(wav.getframerate())
            return ""

    KokoroSpeaker(VoiceConfig(), Runner({"pw-play": ""}), env=kokoro_files, language=lambda: "ja",
                  module_loader=lambda name: FakeKokoroModule()).say("こんにちは")
    assert rates == [24000]


def test_kokoro_errors(kokoro_files):
    with pytest.raises(TTSError, match="cannot load"):
        KokoroSpeaker(VoiceConfig(), PlayRecorder(), env=kokoro_files, language=lambda: "en",
                      module_loader=lambda n: FakeKokoroModule(fail_load=True)).say("x")
    with pytest.raises(TTSError, match="bad voice"):
        KokoroSpeaker(VoiceConfig(), PlayRecorder(), env=kokoro_files, language=lambda: "en",
                      module_loader=lambda n: FakeKokoroModule(fail_create=True)).say("x")

    def missing(name):
        raise ImportError(name)

    with pytest.raises(TTSError):
        KokoroSpeaker(VoiceConfig(), PlayRecorder(), env=kokoro_files, language=lambda: "en",
                      module_loader=missing).say("x")


def test_playback_failure_becomes_tts_error(kokoro_files):
    with pytest.raises(TTSError):
        KokoroSpeaker(VoiceConfig(), FakeRunner({}), env=kokoro_files, language=lambda: "en",
                      module_loader=lambda n: FakeKokoroModule()).say("x")


# --- selection ----------------------------------------------------------------------------------
def test_available_engines_in_auto_order(env, monkeypatch):
    monkeypatch.setattr(tts, "find_spec", lambda name: object() if name == "kokoro_onnx" else None)
    runner = FakeRunner({"piper": "", "espeak-ng": ""})
    assert available_tts_engines(runner, VoiceConfig(), env) == ["espeak"]
    make_voices(env, "kokoro-v1.0.onnx", "voices-v1.0.bin", "en_US-a.onnx", "en_US-a.onnx.json")
    assert available_tts_engines(runner, VoiceConfig(), env) == ["piper", "kokoro", "espeak"]


def test_create_speaker_auto_and_explicit(env, monkeypatch):
    monkeypatch.setattr(tts, "find_spec", lambda name: object() if name == "kokoro_onnx" else None)
    make_voices(env, "kokoro-v1.0.onnx", "voices-v1.0.bin", "en_US-a.onnx", "en_US-a.onnx.json")
    runner = FakeRunner({"piper": "", "espeak-ng": ""})
    assert isinstance(create_speaker(VoiceConfig(), runner, env), PiperSpeaker)
    assert isinstance(create_speaker(VoiceConfig(engine="kokoro"), runner, env), KokoroSpeaker)
    assert isinstance(create_speaker(VoiceConfig(engine="espeak"), runner, env), EspeakSpeaker)


def test_create_speaker_fallbacks(env, no_modules):
    espeak_only = FakeRunner({"espeak-ng": ""})
    assert isinstance(create_speaker(VoiceConfig(engine="piper"), espeak_only, env), EspeakSpeaker)
    assert isinstance(create_speaker(VoiceConfig(), FakeRunner({}), env), NullSpeaker)


def test_null_speaker():
    speaker = NullSpeaker()
    speaker.say("hello")
    assert speaker.spoken == ["hello"]


# --- serialization ------------------------------------------------------------------------------
class BlockingSpeaker(Speaker):
    def __init__(self):
        self.release = threading.Event()
        self.started = threading.Event()
        self.spoken = []
        self.closed = False

    def say(self, text):
        self.started.set()
        self.release.wait(5)
        if text == "fail":
            raise TTSError("engine failed")
        if text == "crash":
            raise RuntimeError("bug")
        self.spoken.append(text)

    def close(self):
        self.closed = True


def test_serialized_speaker_bounds_and_merges_backlog():
    inner = BlockingSpeaker()
    speaker = SerializedSpeaker(inner, max_pending=3)
    speaker.say("first")
    assert inner.started.wait(2)
    for text in ("a", "b", "c", "d", "e"):
        speaker.say(text)
    assert speaker.pending == ["a", "b", "c d e"]
    inner.release.set()
    assert speaker.wait_idle(3)
    assert inner.spoken == ["first", "a", "b", "c d e"]
    speaker.close()
    assert inner.closed


def test_serialized_speaker_survives_failures():
    inner = BlockingSpeaker()
    inner.release.set()
    speaker = SerializedSpeaker(inner)
    for text in ("fail", "crash", "ok", "   "):
        speaker.say(text)
    assert speaker.wait_idle(3)
    assert inner.spoken == ["ok"]
    assert speaker.errors == ["engine failed"]
    speaker.close()
    speaker.say("after close")
    assert inner.spoken == ["ok"]


def test_serialized_speaker_one_at_a_time():
    active = []
    overlap = []

    class Slow(Speaker):
        def say(self, text):
            active.append(text)
            if len(active) > 1:
                overlap.append(text)
            time.sleep(0.02)
            active.remove(text)

    speaker = SerializedSpeaker(Slow(), max_pending=10)
    for i in range(5):
        speaker.say(str(i))
    assert speaker.wait_idle(3)
    assert overlap == []
    speaker.close()


# --- speech language (VoiceConfig.language) and installer voice folders ---------------------------
@pytest.mark.parametrize("configured, ui, expected", [
    ("auto", "fr", "fr"), ("ja", "fr", "ja"), ("", "de", "de"), ("xx", "ru", "ru"),
    ("zh-Hant", "en", "zh-Hant"),
])
def test_speech_language(configured, ui, expected):
    assert tts.speech_language(VoiceConfig(language=configured), ui) == expected


def test_espeak_uses_voice_language_over_ui_language():
    runner = FakeRunner({"espeak-ng": ""})
    EspeakSpeaker(VoiceConfig(language="ko"), runner, language=lambda: "fr").say("x")
    assert runner.calls[0][:3] == ("espeak-ng", "-v", "ko")


def test_voice_language_change_applies_live_through_configure():
    runner = FakeRunner({"espeak-ng": ""})
    speaker = SerializedSpeaker(EspeakSpeaker(VoiceConfig(), runner, language=lambda: "fr"))
    try:
        speaker.say("un")
        assert speaker.wait_idle()
        speaker.configure(VoiceConfig(language="ja"))
        speaker.say("ni")
        assert speaker.wait_idle()
        speaker.configure(VoiceConfig(language="auto"))
        speaker.say("trois")
        assert speaker.wait_idle()
    finally:
        speaker.close()
    assert [call[2] for call in runner.calls] == ["fr", "ja", "fr"]


def test_piper_say_uses_voice_language_model(env, no_modules):
    make_voices(env, "fr_FR-siwis-medium.onnx", "fr_FR-siwis-medium.onnx.json",
                "de_DE-thorsten-medium.onnx", "de_DE-thorsten-medium.onnx.json")
    commands = []

    def run_input(args, text, timeout):
        commands.append(list(args))
        with open(args[args.index("--output_file") + 1], "wb") as handle:
            handle.write(b"")
        raise TTSError("stop after recording the command")

    speaker = PiperSpeaker(VoiceConfig(language="de"), FakeRunner({"piper": ""}), env=env,
                           language=lambda: "fr", run_input=run_input)
    with pytest.raises(TTSError):
        speaker.say("Hallo")
    assert commands[0][2].endswith("de_DE-thorsten-medium.onnx")


def test_kokoro_uses_voice_language(kokoro_files):
    module = FakeKokoroModule()
    speaker = KokoroSpeaker(VoiceConfig(language="ja"), PlayRecorder(), env=kokoro_files,
                            language=lambda: "fr", module_loader=lambda name: module)
    speaker.say("こんにちは")
    assert module.calls[0][1:] == ("jf_alpha", 1.0, "ja")


def test_voice_search_dirs(env):
    base = voices_dir(env)
    assert tts.voice_search_dirs("kokoro", env) == [base, os.path.join(base, "kokoro")]


def test_kokoro_files_found_in_installer_subfolder(env, monkeypatch):
    folder = os.path.join(voices_dir(env), "kokoro")
    os.makedirs(folder)
    for name in ("kokoro-v1.0.onnx", "voices-v1.0.bin"):
        open(os.path.join(folder, name), "w").close()
    model, voices = KokoroSpeaker.model_paths(VoiceConfig(), env)
    assert model == os.path.join(folder, "kokoro-v1.0.onnx")
    assert voices == os.path.join(folder, "voices-v1.0.bin")
    monkeypatch.setattr(tts, "find_spec", lambda name: object() if name == "kokoro_onnx" else None)
    assert KokoroSpeaker.probe(VoiceConfig(), FakeRunner(), env)


def test_kokoro_flat_layout_still_preferred(env):
    make_voices(env, "kokoro-v1.0.onnx", "voices-v1.0.bin")
    model, _voices = KokoroSpeaker.model_paths(VoiceConfig(), env)
    assert model == os.path.join(voices_dir(env), "kokoro-v1.0.onnx")


def test_available_engines_find_installer_layout_without_config(env, monkeypatch):
    """Default lookup (empty model paths) finds voices/piper/ and voices/kokoro/."""
    monkeypatch.setattr(tts, "find_spec", lambda name: object() if name == "kokoro_onnx" else None)
    base = voices_dir(env)
    for sub, names in (("piper", ("fr_FR-siwis-medium.onnx", "fr_FR-siwis-medium.onnx.json")),
                       ("kokoro", ("kokoro-v1.0.onnx", "voices-v1.0.bin"))):
        os.makedirs(os.path.join(base, sub))
        for name in names:
            open(os.path.join(base, sub, name), "w").close()
    runner = FakeRunner({"piper": "", "espeak-ng": ""})
    assert available_tts_engines(runner, VoiceConfig(), env) == ["piper", "kokoro", "espeak"]


# --- voice / language consistency -------------------------------------------------------------------
def write_model(folder, name, code=None):
    os.makedirs(folder, exist_ok=True)
    path = os.path.join(folder, name)
    open(path, "w").close()
    with open(path + ".json", "w") as handle:
        handle.write('{"language": {"code": "%s"}}' % code if code else "{}")
    return path


@pytest.mark.parametrize("locale, language, ok", [
    ("fr_FR", "fr", True), ("en_US", "fr", False), ("pt_PT", "pt", True), ("pt_BR", "pt", True),
    ("zh_CN", "zh-Hant", True), ("zh_TW", "zh-Hant", True), ("", "en", False), ("ja_JP", "ko", False),
])
def test_model_matches(locale, language, ok):
    assert tts.model_matches(locale, language) is ok


def test_model_language_from_json_then_name(tmp_path):
    assert tts.model_language(write_model(str(tmp_path), "voice.onnx", "de_DE")) == "de_DE"
    assert tts.model_language(write_model(str(tmp_path), "fr_FR-siwis-medium.onnx")) == "fr_FR"
    assert tts.model_language(str(tmp_path / "plain.onnx")) == ""


def test_configured_english_model_replaced_by_downloaded_language_model(env):
    english = write_model(os.path.join(voices_dir(env), "piper"), "en_US-lessac-medium.onnx", "en_US")
    french = write_model(os.path.join(voices_dir(env), "piper"), "fr_FR-siwis-medium.onnx", "fr_FR")
    cfg = VoiceConfig(piper_model=english)
    assert PiperSpeaker.find_model(cfg, "fr", env) == french
    assert PiperSpeaker.find_model(cfg, "en", env) == english
    assert tts.voice_mismatch(cfg, "fr", "piper", env) == ""


def test_configured_model_kept_with_hint_when_no_language_model(env):
    english = write_model(os.path.join(voices_dir(env), "piper"), "en_US-lessac-medium.onnx", "en_US")
    cfg = VoiceConfig(piper_model=english)
    assert PiperSpeaker.find_model(cfg, "ru", env) == english
    hint = tts.voice_mismatch(cfg, "ru", "piper", env)
    assert "Русский" in hint and "Piper" in hint


def test_zh_hant_and_pt_accept_regional_models(env):
    folder = os.path.join(voices_dir(env), "piper")
    zh = write_model(folder, "zh_CN-huayan-medium.onnx", "zh_CN")
    pt = write_model(folder, "pt_PT-tugao-medium.onnx", "pt_PT")
    assert PiperSpeaker.find_model(VoiceConfig(piper_model=zh), "zh-Hant", env) == zh
    assert PiperSpeaker.find_model(VoiceConfig(piper_model=pt), "pt", env) == pt
    assert tts.voice_mismatch(VoiceConfig(piper_model=pt), "pt", "piper", env) == ""


def test_kokoro_and_espeak_mismatch_hints(env):
    assert "Kokoro" in tts.voice_mismatch(VoiceConfig(), "ko", "kokoro", env)
    assert tts.voice_mismatch(VoiceConfig(), "ja", "kokoro", env) == ""
    assert tts.voice_mismatch(VoiceConfig(), "ko", "espeak", env) == ""
    assert tts.voice_mismatch(VoiceConfig(), "fr", "piper", env) != ""     # nothing downloaded


@pytest.mark.parametrize("language, configured, expected", [
    ("fr", "af_heart", "ff_siwis"), ("en", "bf_emma", "bf_emma"), ("ja", "ff_siwis", "jf_alpha"),
    ("es", "", "ef_dora"), ("de", "ff_siwis", "af_heart"),
])
def test_kokoro_voice_follows_language(language, configured, expected):
    assert kokoro_voice(language, configured) == expected


def test_piper_language_change_live_switches_model(env, no_modules):
    folder = os.path.join(voices_dir(env), "piper")
    english = write_model(folder, "en_US-lessac-medium.onnx", "en_US")
    write_model(folder, "fr_FR-siwis-medium.onnx", "fr_FR")
    language = {"value": "en"}
    speaker = PiperSpeaker(VoiceConfig(piper_model=english), FakeRunner(), env=env,
                           language=lambda: language["value"])
    assert PiperSpeaker.find_model(speaker.cfg, speaker.speech_language(), env) == english
    language["value"] = "fr"
    assert PiperSpeaker.find_model(speaker.cfg, speaker.speech_language(), env).endswith("fr_FR-siwis-medium.onnx")
