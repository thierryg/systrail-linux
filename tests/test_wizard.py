"""Tests of the setup wizard (:mod:`systrail.wizard`): pure helpers, interactive flow with
scripted answers, and the ``main`` entry point in non-interactive mode."""

from __future__ import annotations

import json
from typing import List, Optional, Sequence

import pytest

from systrail import wizard
from systrail.config.schema import AppConfig, IndicatorConfig
from systrail.core import catalog
from systrail.i18n import LANGUAGES, set_language
from systrail.wizard import (COLOR_NAMES, FallbackPlatform, IndicatorChoice, WizardAborted,
                             apply_alert_outputs, apply_colors, apply_indicators,
                             fallback_platform, indicator_choices, parse_alerts, parse_color,
                             parse_color_assignments, parse_selection, parse_yes_no,
                             resolve_indicators, run_wizard, summarize, tray_metrics)


@pytest.fixture(autouse=True)
def english():
    """The wizard switches the process-wide language: always restore English."""
    set_language("en")
    yield
    set_language("en")


class Script:
    """Scripted terminal: returns the given answers in order, then Enter (empty answer)."""

    def __init__(self, answers: Sequence[str] = (), eof_after: Optional[int] = None) -> None:
        self.answers = list(answers)
        self.prompts: List[str] = []
        self.output: List[str] = []
        self.eof_after = eof_after

    def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if self.eof_after is not None and len(self.prompts) > self.eof_after:
            raise EOFError
        return self.answers.pop(0) if self.answers else ""

    def say(self, text: str) -> None:
        self.output.append(text)

    @property
    def text(self) -> str:
        return "\n".join(self.output)


PLATFORM = FallbackPlatform(distro_name="Debian GNU/Linux 12", desktop="gnome",
                            session_type="wayland")
DEFAULT_TRAY_METRICS = [k for _i, _l, keys in catalog.DEFAULT_INDICATORS for k in keys]


def run(answers: Sequence[str] = (), config: Optional[AppConfig] = None, ask_language=True,
        ask_voice_language=True, **kw) -> tuple:
    script = Script(answers, **kw)
    cfg = config or AppConfig()
    result = run_wizard(cfg, PLATFORM, script.ask, script.say, ask_language=ask_language,
                        ask_voice_language=ask_voice_language)
    return result, script


def choice_number(config: AppConfig, ident: str) -> str:
    ids = [c.id for c in indicator_choices(config)]
    return str(ids.index(ident) + 1)


# --- parse_color ------------------------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [
    ("#FF0000", "#ff0000"), ("ff8800", "#ff8800"), ("#abc", "#aabbcc"), ("ABC", "#aabbcc"),
    ("  #00ff00  ", "#00ff00"), ("Red", COLOR_NAMES["red"]), ("gray", COLOR_NAMES["gray"]),
    ("grey", COLOR_NAMES["gray"]),
])
def test_parse_color_valid(text, expected):
    assert parse_color(text) == expected


@pytest.mark.parametrize("text", ["", "#12345", "#ggg000", "chartreuse-ish", "#1234567", "rgb(1,2,3)"])
def test_parse_color_invalid(text):
    assert parse_color(text) is None


def test_all_named_colors_are_valid_hex():
    for value in COLOR_NAMES.values():
        assert parse_color(value) == value


def test_required_color_names_present():
    for name in ("red", "green", "blue", "orange", "purple", "cyan", "magenta", "yellow",
                 "white", "gray"):
        assert name in COLOR_NAMES


# --- parse_yes_no / parse_selection -------------------------------------------------------------
@pytest.mark.parametrize("text,expected", [("y", True), ("YES", True), ("oui", True),
                                           ("ja", True), ("n", False), ("non", False),
                                           ("nein", False), ("maybe", None), ("", None)])
def test_parse_yes_no(text, expected):
    assert parse_yes_no(text) is expected


def test_parse_selection_numbers_ranges_names():
    names = {"cpu": 0, "memory": 2}
    assert parse_selection("1, 3", 5, names) == [0, 2]
    assert parse_selection("2-4", 5, names) == [1, 2, 3]
    assert parse_selection("memory,cpu", 5, names) == [2, 0]
    assert parse_selection("1 1 1", 5, names) == [0]


@pytest.mark.parametrize("text", ["", "0", "6", "3-1", "foo", "1,,x"])
def test_parse_selection_errors(text):
    with pytest.raises(ValueError):
        parse_selection(text, 5, {"cpu": 0})


# --- indicator helpers -----------------------------------------------------------------------------
def test_indicator_choices_start_with_all_defaults():
    choices = indicator_choices(AppConfig())
    ids = [c.id for c in choices]
    assert ids[:len(catalog.DEFAULT_INDICATORS)] == [i for i, _l, _k in catalog.DEFAULT_INDICATORS]


def test_indicator_choices_cover_every_metric_once_as_single():
    choices = indicator_choices(AppConfig())
    singles = [c.metrics[0] for c in choices if len(c.metrics) == 1]
    assert len(singles) == len(set(singles))
    covered = {k for c in choices for k in c.metrics}
    assert covered == set(catalog.keys())
    assert "cpu.usage" not in [c.id for c in choices]      # already the "cpu" indicator


def test_indicator_choices_include_custom_indicator():
    cfg = AppConfig()
    cfg.tray.indicators.append(IndicatorConfig("mine", "MINE", ["cpu.load1", "cpu.load5"]))
    ids = [c.id for c in indicator_choices(cfg)]
    assert "mine" in ids


def test_resolve_indicators_ids_and_keys():
    chosen = resolve_indicators("cpu,memory,cpu.frequency", AppConfig())
    assert [c.id for c in chosen] == ["cpu", "memory", "cpu.frequency"]
    assert chosen[2].metrics == ("cpu.frequency",)


def test_resolve_indicators_key_of_default_maps_to_default():
    assert [c.id for c in resolve_indicators("memory.usage", AppConfig())] == ["memory"]


@pytest.mark.parametrize("text", ["cpu,bogus", "1,2", "", "3-4"])
def test_resolve_indicators_errors(text):
    with pytest.raises(ValueError):
        resolve_indicators(text, AppConfig())


def test_apply_indicators_order_and_disables_others():
    cfg = AppConfig()
    apply_indicators(cfg, resolve_indicators("network,cpu", cfg))
    enabled = [i.id for i in cfg.tray.indicators if i.enabled]
    assert enabled == ["network", "cpu"]
    disabled = {i.id for i in cfg.tray.indicators if not i.enabled}
    assert {"gpu", "memory", "disk"} <= disabled


def test_apply_indicators_keeps_existing_style():
    cfg = AppConfig()
    cfg.tray.indicators[0].style = "gauge"
    apply_indicators(cfg, resolve_indicators("cpu", cfg))
    assert cfg.tray.indicators[0].style == "gauge" and cfg.tray.indicators[0].enabled


def test_indicator_choice_label_truncated():
    ind = IndicatorChoice("x", "VERYLONGLABEL", ("cpu.usage",)).to_indicator()
    assert len(ind.label) <= 8


def test_tray_metrics_default():
    assert tray_metrics(AppConfig()) == DEFAULT_TRAY_METRICS


# --- colors / alerts helpers ----------------------------------------------------------------------
def test_parse_color_assignments():
    assert parse_color_assignments("cpu=#FF0000, memory=orange,") == {
        "cpu": "#ff0000", "memory": COLOR_NAMES["orange"]}


@pytest.mark.parametrize("text", ["cpu", "=red", "cpu=notacolor"])
def test_parse_color_assignments_errors(text):
    with pytest.raises(ValueError):
        parse_color_assignments(text)


def test_apply_colors_by_key_and_indicator():
    cfg = AppConfig()
    apply_colors(cfg, {"disk": "#111111", "network.tx": "#222222", "cpu.temperature": "#333333"})
    assert cfg.metric("disk.read").color == "#111111"
    assert cfg.metric("network.tx").color == "#222222"
    assert cfg.metric("cpu.temperature").color == "#333333"


def test_apply_colors_unknown_name():
    with pytest.raises(ValueError):
        apply_colors(AppConfig(), {"nope": "#000000"})


def test_apply_alert_outputs_sets_actions_of_enabled_thresholds():
    cfg = AppConfig()
    cfg.metric("cpu.usage").threshold.enabled = True
    cfg.metric("system.uptime").threshold.enabled = False
    before_disabled = AppConfig().metric("system.uptime").threshold.actions
    apply_alert_outputs(cfg, notify=False, beep=True, voice=True, engine="piper")
    assert not cfg.notifications.enabled and cfg.beep.enabled and cfg.voice.enabled
    assert cfg.voice.engine == "piper"
    for key in catalog.keys():
        threshold = cfg.metric(key).threshold
        if threshold.enabled:
            actions = threshold.actions
            assert (actions.notify, actions.beep, actions.voice) == (False, True, True), key
    assert cfg.metric("system.uptime").threshold.actions == before_disabled


def test_apply_alert_outputs_unchanged_answers_still_propagate():
    """Accepting the defaults (global beep already on) must still make thresholds beep."""
    cfg = AppConfig()
    cfg.metric("cpu.usage").threshold.enabled = True
    assert cfg.metric("cpu.usage").threshold.actions.beep is False
    apply_alert_outputs(cfg, notify=cfg.notifications.enabled, beep=True, voice=True)
    actions = cfg.metric("cpu.usage").threshold.actions
    assert actions.beep is True and actions.voice is True
    apply_alert_outputs(cfg, notify=True, beep=True, voice=False)
    assert cfg.metric("cpu.usage").threshold.actions.voice is False


def test_wizard_defaults_make_enabled_thresholds_beep():
    n_colors = len(DEFAULT_TRAY_METRICS)
    result, _ = run(["", ""] + [""] * n_colors + ["", "y", ""])
    assert result.beep.enabled
    enabled = [k for k in catalog.keys() if result.metric(k).threshold.enabled]
    assert enabled
    assert all(result.metric(k).threshold.actions.beep for k in enabled)


def test_apply_alert_outputs_rejects_unknown_engine():
    with pytest.raises(ValueError):
        apply_alert_outputs(AppConfig(), True, True, True, engine="sam")


@pytest.mark.parametrize("text,expected", [("notify", (True, False, False)),
                                           ("beep,voice", (False, True, True)),
                                           ("none", (False, False, False))])
def test_parse_alerts(text, expected):
    assert parse_alerts(text) == expected


@pytest.mark.parametrize("text", ["", "shout", "notify,shout"])
def test_parse_alerts_errors(text):
    with pytest.raises(ValueError):
        parse_alerts(text)


# --- interactive flow -----------------------------------------------------------------------------
def test_defaults_accepted_with_enter_everywhere():
    original = AppConfig()
    result, script = run([], original)
    assert [i.id for i in result.tray.indicators if i.enabled] == \
        [i for i, _l, _k in catalog.DEFAULT_INDICATORS]
    expected = original.copy()
    apply_alert_outputs(expected, original.notifications.enabled, original.beep.enabled,
                        original.voice.enabled)        # the answers always reach thresholds
    assert result.to_dict() == expected.to_dict()
    assert "Save this configuration?" in script.prompts[-1]


def test_input_config_not_modified():
    original = AppConfig()
    before = original.to_dict()
    result, _ = run(["fr", "1", "red"], original)
    assert original.to_dict() == before
    assert result.language == "fr"


def test_intro_shows_platform_and_gnome_hint():
    _result, script = run([])
    assert "Debian GNU/Linux 12" in script.text
    assert "wayland" in script.text
    assert "AppIndicator" in script.text


def test_language_list_shows_native_names():
    _result, script = run([])
    for name in LANGUAGES.values():
        assert name in script.text


@pytest.mark.parametrize("answer,code", [("2", "en"), ("fr", "fr"), ("ZH-HANT", "zh-Hant"),
                                         ("12", "ko"), ("1", "auto")])
def test_language_choice(answer, code):
    result, _ = run([answer])
    assert result.language == code


def test_language_invalid_is_asked_again():
    result, script = run(["klingon", "99", "de"])
    assert result.language == "de"
    assert script.text.count("Unknown choice") == 2


def test_custom_indicators_and_colors():
    cfg = AppConfig()
    cpu, net, freq = (choice_number(cfg, i) for i in ("cpu", "network", "cpu.frequency"))
    answers = ["", f"{cpu},{net},{freq}", "red", "", "#00ff00", "purple"]
    result, _ = run(answers, cfg)
    assert [i.id for i in result.tray.indicators if i.enabled] == ["cpu", "network", "cpu.frequency"]
    assert result.metric("cpu.usage").color == COLOR_NAMES["red"]
    assert result.metric("network.rx").color == AppConfig().metric("network.rx").color
    assert result.metric("network.tx").color == "#00ff00"
    assert result.metric("cpu.frequency").color == COLOR_NAMES["purple"]


def test_indicators_by_name_and_range():
    result, _ = run(["", "1-2,memory.dirty"])
    assert [i.id for i in result.tray.indicators if i.enabled] == ["cpu", "gpu", "memory.dirty"]


def test_invalid_indicator_selection_is_asked_again():
    result, script = run(["", "0", "abc", "999", "3"])
    assert [i.id for i in result.tray.indicators if i.enabled] == ["memory"]
    indicator_prompts = [p for p in script.prompts if p.startswith("Indicators")]
    assert len(indicator_prompts) == 4


def test_invalid_color_is_asked_again():
    result, script = run(["", "1", "pink-ish", "#12", "blue"])
    assert result.metric("cpu.usage").color == COLOR_NAMES["blue"]
    assert script.text.count("Invalid color") == 2


def test_color_prompts_one_per_tray_metric():
    _result, script = run([])
    color_prompts = [p for p in script.prompts if p.startswith("Color of")]
    assert len(color_prompts) == len(DEFAULT_TRAY_METRICS)


def test_alerts_voice_engine_by_number_and_name():
    n_colors = len(DEFAULT_TRAY_METRICS)
    answers = ["", ""] + [""] * n_colors + ["n", "y", "y", "kokoro"]
    result, _ = run(answers)
    assert not result.notifications.enabled
    assert result.beep.enabled and result.voice.enabled
    assert result.voice.engine == "kokoro"
    answers = ["", ""] + [""] * n_colors + ["", "", "yes", "2"]
    result, _ = run(answers)
    assert result.voice.engine == "piper"


def test_invalid_yes_no_is_asked_again():
    n_colors = len(DEFAULT_TRAY_METRICS)
    answers = ["", ""] + [""] * n_colors + ["perhaps", "n"]
    result, script = run(answers)
    assert not result.notifications.enabled
    assert "Please answer yes or no." in script.text


def test_invalid_voice_engine_is_asked_again():
    n_colors = len(DEFAULT_TRAY_METRICS)
    answers = ["", ""] + [""] * n_colors + ["", "", "y", "sam", "espeak"]
    result, script = run(answers)
    assert result.voice.engine == "espeak"
    assert "Unknown choice: sam" in script.text


def test_summary_content():
    answers = ["fr", "1", "red", "y", "n", "n"]
    result, script = run(answers)
    text = script.text
    assert "Français" in text
    assert COLOR_NAMES["red"] in text
    assert result.language == "fr"


def test_summary_lines():
    cfg = AppConfig()
    cfg.voice.enabled = True
    cfg.voice.engine = "piper"
    lines = summarize(cfg)
    assert any("piper" in line for line in lines)
    assert any("[CPU]" in line for line in lines)
    assert sum(1 for line in lines if line.startswith("  [")) == len(catalog.DEFAULT_INDICATORS)


def test_decline_then_restart():
    n_colors = 1
    first = ["", "1"] + ["red"] * n_colors + ["", "", ""] + ["n", "y"]
    second = ["", "2"] + ["green"] + ["", "", "", ""]
    result, _ = run(first + second)
    assert [i.id for i in result.tray.indicators if i.enabled] == ["gpu"]
    assert result.metric("gpu.usage").color == COLOR_NAMES["green"]
    # The first pass was discarded entirely.
    assert result.metric("cpu.usage").color == AppConfig().metric("cpu.usage").color


def test_decline_and_quit_aborts():
    with pytest.raises(WizardAborted):
        run(["", "1", "", "", "", "", "n", "n"])


def test_end_of_input_aborts():
    with pytest.raises(WizardAborted):
        run([], eof_after=1)


def test_endless_invalid_answers_abort():
    with pytest.raises(WizardAborted):
        run(["bad"] * 50)


def test_disabled_custom_indicator_shown_unselected():
    cfg = AppConfig()
    apply_indicators(cfg, resolve_indicators("cpu", cfg))
    _result, script = run([], cfg)
    assert any("[x]" in line and "CPU" in line for line in script.output)
    assert any("[ ]" in line and "RAM" in line for line in script.output)


# --- fallback platform ---------------------------------------------------------------------------
def test_fallback_platform_reads_env_and_os_release(tmp_path):
    osr = tmp_path / "os-release"
    osr.write_text('ID=fedora\nVERSION_ID=40\nPRETTY_NAME="Fedora Linux 40"\n')
    p = fallback_platform({"XDG_CURRENT_DESKTOP": "KDE", "WAYLAND_DISPLAY": "wayland-0"}, str(osr))
    assert (p.distro_id, p.distro_version, p.distro_name) == ("fedora", "40", "Fedora Linux 40")
    assert p.desktop == "kde" and p.session_type == "wayland"


def test_fallback_platform_missing_file(tmp_path):
    p = fallback_platform({"XDG_CURRENT_DESKTOP": "Sway", "DISPLAY": ":0"}, str(tmp_path / "none"))
    assert p.distro_id == "unknown" and p.desktop == "other" and p.session_type == "x11"


def test_detect_platform_safe_returns_object():
    p = wizard.detect_platform_safe()
    assert hasattr(p, "desktop") and hasattr(p, "distro_name")


# --- main (non-interactive) ------------------------------------------------------------------------
def read_config(path):
    return AppConfig.from_dict(json.loads(path.read_text(encoding="utf-8")))


def test_main_non_interactive_defaults(tmp_path, capsys):
    path = tmp_path / "config.json"
    assert wizard.main(["--non-interactive", "--config", str(path)]) == 0
    assert read_config(path).to_dict() == AppConfig().to_dict()
    assert "Configuration saved" in capsys.readouterr().out


def test_main_non_interactive_flags(tmp_path):
    path = tmp_path / "config.json"
    status = wizard.main(["--non-interactive", "--config", str(path),
                          "--metrics", "cpu,temperature,power,cpu.frequency",
                          "--colors", "cpu=#ff0000,power=yellow,gpu.temperature=cyan",
                          "--language", "ja", "--alerts", "notify,voice",
                          "--voice-engine", "espeak", "--piper-model", "/v/fr.onnx"])
    assert status == 0
    cfg = read_config(path)
    assert [i.id for i in cfg.tray.indicators if i.enabled] == \
        ["cpu", "temperature", "power", "cpu.frequency"]
    assert cfg.metric("cpu.usage").color == "#ff0000"
    assert cfg.metric("power.total").color == COLOR_NAMES["yellow"]
    assert cfg.metric("gpu.temperature").color == COLOR_NAMES["cyan"]
    assert cfg.language == "ja"
    assert cfg.notifications.enabled and cfg.voice.enabled and not cfg.beep.enabled
    assert cfg.voice.engine == "espeak" and cfg.voice.piper_model == "/v/fr.onnx"


def test_main_kokoro_paths(tmp_path):
    path = tmp_path / "config.json"
    assert wizard.main(["--non-interactive", "--config", str(path),
                        "--kokoro-model", "/k/m.onnx", "--kokoro-voices", "/k/v.bin"]) == 0
    cfg = read_config(path)
    assert (cfg.voice.kokoro_model, cfg.voice.kokoro_voices) == ("/k/m.onnx", "/k/v.bin")


def test_main_preserves_existing_settings(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"interval_s": 5.0, "language": "de"}))
    assert wizard.main(["--non-interactive", "--config", str(path), "--metrics", "memory"]) == 0
    cfg = read_config(path)
    assert cfg.interval_s == 5.0 and cfg.language == "de"


@pytest.mark.parametrize("args", [["--metrics", "cpu,warp-drive"], ["--colors", "cpu=plaid"],
                                  ["--language", "tlh"], ["--alerts", "fireworks"],
                                  ["--colors", "nothing=red"]])
def test_main_invalid_flags_return_2(tmp_path, capsys, args):
    path = tmp_path / "config.json"
    assert wizard.main(["--non-interactive", "--config", str(path)] + args) == 2
    assert not path.exists()
    assert "Error" in capsys.readouterr().err


def test_main_interactive_without_tty_returns_2(tmp_path, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False, raising=False)
    path = tmp_path / "config.json"
    assert wizard.main(["--config", str(path)]) == 2
    assert not path.exists()


def test_main_interactive_with_scripted_input(tmp_path, monkeypatch):
    class FakeStdin:
        def isatty(self):
            return True
    monkeypatch.setattr("sys.stdin", FakeStdin())
    answers = iter(["nl", "1"] + [""] * 10)
    monkeypatch.setattr(wizard, "_input", lambda prompt: next(answers))
    path = tmp_path / "config.json"
    assert wizard.main(["--config", str(path)]) == 0
    cfg = read_config(path)
    assert cfg.language == "nl"
    assert [i.id for i in cfg.tray.indicators if i.enabled] == ["cpu"]


def test_main_interactive_cancel_returns_1(tmp_path, monkeypatch):
    class FakeStdin:
        def isatty(self):
            return True
    monkeypatch.setattr("sys.stdin", FakeStdin())

    def eof(prompt):
        raise EOFError
    monkeypatch.setattr(wizard, "_input", eof)
    path = tmp_path / "config.json"
    assert wizard.main(["--config", str(path)]) == 1
    assert not path.exists()


def test_main_unwritable_config_returns_2(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("x")
    assert wizard.main(["--non-interactive", "--config", str(blocker / "config.json")]) == 2


# --- language given beforehand, voice language ----------------------------------------------------
def test_language_question_skipped_when_given():
    cfg = AppConfig()
    cfg.language = "fr"
    result, script = run(["1"], cfg, ask_language=False)
    assert not any("Language [" in p or "Langue [" in p for p in script.prompts)
    assert result.language == "fr"
    assert [i.id for i in result.tray.indicators if i.enabled] == ["cpu"]   # "1" = indicators


def test_voice_language_asked_when_voice_enabled():
    n_colors = len(DEFAULT_TRAY_METRICS)
    answers = ["", ""] + [""] * n_colors + ["", "", "y", "", "ja"]
    result, script = run(answers)
    assert result.voice.enabled and result.voice.language == "ja"
    assert "Same as interface" in script.text and "日本語" in script.text
    assert any(p.startswith("Voice language [Same as interface]") for p in script.prompts)


def test_voice_language_by_number_default_and_invalid():
    n_colors = len(DEFAULT_TRAY_METRICS)
    base = ["", ""] + [""] * n_colors + ["", "", "y", ""]
    result, _ = run(base + ["3"])                            # 1 auto, 2 en, 3 fr
    assert result.voice.language == "fr"
    result, _ = run(base + [""])
    assert result.voice.language == "auto"
    result, script = run(base + ["klingon", "KO"])
    assert result.voice.language == "ko" and "Unknown choice: klingon" in script.text


def test_voice_language_not_asked_without_voice_or_when_given():
    n_colors = len(DEFAULT_TRAY_METRICS)
    result, script = run(["", ""] + [""] * n_colors + ["", "", "n"])
    assert not any(p.startswith("Voice language") for p in script.prompts)
    cfg = AppConfig()
    cfg.voice.language = "de"
    result, script = run(["", ""] + [""] * n_colors + ["", "", "y", ""], cfg,
                         ask_voice_language=False)
    assert not any(p.startswith("Voice language") for p in script.prompts)
    assert result.voice.language == "de"


def test_summary_shows_voice_language():
    cfg = AppConfig()
    cfg.voice.enabled = True
    assert "Voice language: Same as interface" in summarize(cfg)
    cfg.voice.language = "ru"
    assert "Voice language: Русский" in summarize(cfg)
    cfg.voice.enabled = False
    assert not any(line.startswith("Voice language") for line in summarize(cfg))


def test_main_voice_language_flag(tmp_path):
    path = tmp_path / "config.json"
    assert wizard.main(["--non-interactive", "--config", str(path), "--language", "fr",
                        "--voice-language", "ja"]) == 0
    cfg = read_config(path)
    assert cfg.language == "fr" and cfg.voice.language == "ja"
    assert wizard.main(["--non-interactive", "--config", str(path),
                        "--voice-language", "auto"]) == 0
    assert read_config(path).voice.language == "auto"


def test_main_invalid_voice_language_returns_2(tmp_path, capsys):
    path = tmp_path / "config.json"
    assert wizard.main(["--non-interactive", "--config", str(path), "--voice-language", "xx"]) == 2
    assert not path.exists()


def test_main_interactive_skips_questions_given_on_command_line(tmp_path, monkeypatch):
    class FakeStdin:
        def isatty(self):
            return True
    monkeypatch.setattr("sys.stdin", FakeStdin())
    prompts = []
    n_colors = len(DEFAULT_TRAY_METRICS)
    answers = iter([""] + [""] * n_colors + ["", "", "y", ""] + [""] * 5)

    def ask(prompt):
        prompts.append(prompt)
        return next(answers)
    monkeypatch.setattr(wizard, "_input", ask)
    path = tmp_path / "config.json"
    assert wizard.main(["--config", str(path), "--language", "de", "--voice-language", "ko"]) == 0
    cfg = read_config(path)
    assert cfg.language == "de" and cfg.voice.language == "ko" and cfg.voice.enabled
    assert not any("Sprache [" in p or "Language [" in p for p in prompts)
    assert not any(p.startswith(("Voice language", "Sprachausgabe")) for p in prompts)


def test_main_kokoro_voice_flag(tmp_path):
    path = tmp_path / "config.json"
    assert wizard.main(["--non-interactive", "--config", str(path), "--kokoro-voice", "ff_siwis"]) == 0
    assert read_config(path).voice.kokoro_voice == "ff_siwis"
