"""Interactive setup wizard (``systrail wizard``), also run at the end of ``install.sh``.

The wizard walks the user through the settings that matter on first run:

1. the interface language (11 languages, native names), skipped when ``--language`` is given
   (the installer asks it first and passes it on),
2. the indicators drawn in the system tray (the default ones plus any catalog metric),
3. the color of every metric shown in the tray,
4. the alert outputs (desktop notification, soft beep, synthesized voice, its engine and the
   language it speaks, the latter skipped when ``--voice-language`` is given);
   the answers set the global switches and the actions of every enabled threshold (see
   :func:`apply_alert_outputs`), so the defaults accepted as they are take effect,
5. a summary and a confirmation.

Design: :func:`run_wizard` is pure logic. All terminal I/O goes through two injected callables
(``ask(prompt) -> answer`` and ``say(text)``), so every path, including invalid answers that
are asked again, is unit tested without a terminal. The steps are methods of :class:`Wizard`
run in a fixed order by :meth:`Wizard.run` (Template Method), and the non-interactive
command-line flags reuse the same small, pure helpers (:func:`resolve_indicators`,
:func:`parse_color_assignments`, :func:`apply_colors`...), so both modes behave identically.
"""

from __future__ import annotations

import argparse
import logging
import os
import re
import sys
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from systrail.config.schema import (LANGUAGES as CONFIG_LANGUAGES, VOICE_ENGINES, AppConfig,
                                    IndicatorConfig)
from systrail.config.store import ConfigStore
from systrail.core import catalog
from systrail.errors import ConfigError, SysTrailError
from systrail.i18n import LANGUAGES, N_, resolve_language, set_language, tr

log = logging.getLogger(__name__)

Ask = Callable[[str], str]
Say = Callable[[str], None]

#: Simple color names accepted wherever a color is asked, mapped to readable hex values.
COLOR_NAMES: Dict[str, str] = {
    "red": "#ef4444",
    "green": "#22c55e",
    "blue": "#3b82f6",
    "orange": "#f97316",
    "purple": "#a855f7",
    "cyan": "#06b6d4",
    "magenta": "#d946ef",
    "yellow": "#eab308",
    "white": "#ffffff",
    "gray": "#9ca3af",
    "grey": "#9ca3af",
}

#: Alert outputs, in display order (also the tokens accepted by ``--alerts``).
ALERT_OUTPUTS: Tuple[str, ...] = ("notify", "beep", "voice")

#: Accepted answers for yes/no questions (English plus the supported languages' usual words).
_YES = {"y", "yes", "o", "oui", "j", "ja", "s", "si", "sí", "sim", "d", "da", "да", "д", "はい",
        "예", "네", "是", "是的", "ya", "iya"}
_NO = {"n", "no", "non", "nein", "nee", "não", "nao", "нет", "н", "t", "いいえ", "아니요", "아니오", "否",
       "不", "tidak", "nej"}

#: An invalid answer is asked again at most this many times, so that a broken input stream
#: (or a test feeding the same bad answer forever) can never loop endlessly.
MAX_ATTEMPTS = 10

_HEX6 = re.compile(r"^#?([0-9a-fA-F]{6})$")
_HEX3 = re.compile(r"^#?([0-9a-fA-F]{3})$")


class WizardAborted(SysTrailError):
    """The user cancelled the wizard (declined the summary, end of input, too many errors)."""


# --- pure helpers -----------------------------------------------------------------------------
def parse_color(text: str) -> Optional[str]:
    """Normalize a color answer to ``#rrggbb``; return None when it is not a valid color.

    Accepts ``#RRGGBB``, ``RRGGBB``, the short ``#RGB`` form and the names of
    :data:`COLOR_NAMES` (case-insensitive).
    """
    value = text.strip().lower()
    if value in COLOR_NAMES:
        return COLOR_NAMES[value]
    match = _HEX6.match(value)
    if match:
        return "#" + match.group(1).lower()
    match = _HEX3.match(value)
    if match:
        return "#" + "".join(c * 2 for c in match.group(1).lower())
    return None


def parse_yes_no(text: str) -> Optional[bool]:
    """Interpret a yes/no answer; None when it is neither."""
    value = text.strip().lower()
    if value in _YES:
        return True
    if value in _NO:
        return False
    return None


def parse_selection(text: str, count: int, names: Mapping[str, int]) -> List[int]:
    """Parse a selection such as ``1,3,5-7,cpu.temperature`` into 0-based indexes.

    Numbers are 1-based positions in a list of ``count`` items; ranges ``a-b`` are inclusive;
    ``names`` maps identifiers (indicator ids, metric keys) to indexes. Order is preserved and
    duplicates are dropped. Raise :class:`ValueError` with a translated message on bad input.
    """
    result: List[int] = []
    tokens = [t.strip() for t in re.split(r"[,\s]+", text.strip()) if t.strip()]
    if not tokens:
        raise ValueError(tr("Choose at least one item."))
    for token in tokens:
        indexes: Iterable[int]
        range_match = re.match(r"^(\d+)-(\d+)$", token)
        if token.isdigit():
            indexes = [int(token) - 1]
        elif range_match:
            low, high = int(range_match.group(1)), int(range_match.group(2))
            if low > high:
                raise ValueError(tr("Invalid range: {range}", range=token))
            indexes = range(low - 1, high)
        elif token.lower() in names:
            indexes = [names[token.lower()]]
        else:
            raise ValueError(tr("Unknown choice: {choice}", choice=token))
        for index in indexes:
            if not 0 <= index < count:
                raise ValueError(tr("Number out of range: {number}", number=index + 1))
            if index not in result:
                result.append(index)
    return result


@dataclass(frozen=True)
class IndicatorChoice:
    """One selectable tray indicator: a default indicator, a custom one or a single metric."""

    id: str
    label: str
    metrics: Tuple[str, ...]

    def title(self) -> str:
        """Human-readable description (translated metric labels)."""
        return " + ".join(tr(catalog.get_spec(k).label) for k in self.metrics)

    def to_indicator(self, existing: Optional[IndicatorConfig] = None) -> IndicatorConfig:
        """Build the configuration entry, keeping the style of an existing entry."""
        if existing is not None:
            return IndicatorConfig(id=existing.id, label=existing.label,
                                   metrics=list(existing.metrics), enabled=True,
                                   style=existing.style, show_value=existing.show_value)
        return IndicatorConfig(id=self.id, label=self.label[:8] or self.id[:8],
                               metrics=list(self.metrics))


def indicator_choices(config: AppConfig) -> List[IndicatorChoice]:
    """List the selectable indicators: defaults, then custom ones, then every other metric.

    A catalog metric gets its own entry unless an indicator already plots exactly that metric
    alone (``cpu`` already is ``cpu.usage``).
    """
    choices: List[IndicatorChoice] = []
    seen_ids = set()
    for ident, label, keys in catalog.DEFAULT_INDICATORS:
        choices.append(IndicatorChoice(ident, label, tuple(keys)))
        seen_ids.add(ident)
    for ind in config.tray.indicators:
        if ind.id not in seen_ids:
            choices.append(IndicatorChoice(ind.id, ind.label, tuple(ind.metrics)))
            seen_ids.add(ind.id)
    single = {c.metrics[0] for c in choices if len(c.metrics) == 1}
    for key in catalog.keys():
        if key not in single and key not in seen_ids:
            spec = catalog.get_spec(key)
            choices.append(IndicatorChoice(key, spec.short, (key,)))
    return choices


def _choice_names(choices: Sequence[IndicatorChoice]) -> Dict[str, int]:
    names: Dict[str, int] = {}
    for index, choice in enumerate(choices):
        names.setdefault(choice.id.lower(), index)
        if len(choice.metrics) == 1:
            names.setdefault(choice.metrics[0].lower(), index)
    return names


def resolve_indicators(tokens: str, config: AppConfig) -> List[IndicatorChoice]:
    """Resolve a ``--metrics`` list (indicator ids and/or metric keys) to indicator choices.

    Raise :class:`ValueError` (translated message) for an unknown name or an empty list.
    """
    if any(re.match(r"^\d+(-\d+)?$", t.strip()) for t in tokens.split(",")):
        raise ValueError(tr("Use indicator names or metric keys, not numbers."))
    choices = indicator_choices(config)
    indexes = parse_selection(tokens, len(choices), _choice_names(choices))
    return [choices[i] for i in indexes]


def apply_indicators(config: AppConfig, chosen: Sequence[IndicatorChoice]) -> None:
    """Make ``chosen`` the enabled tray indicators, in that order.

    Existing indicators that were not chosen are kept but disabled, so their style survives
    and they show up unselected the next time the wizard runs.
    """
    existing = {ind.id: ind for ind in config.tray.indicators}
    result: List[IndicatorConfig] = [c.to_indicator(existing.get(c.id)) for c in chosen]
    chosen_ids = {c.id for c in chosen}
    for ind in config.tray.indicators:
        if ind.id not in chosen_ids:
            ind.enabled = False
            result.append(ind)
    config.tray.indicators = result


def tray_metrics(config: AppConfig) -> List[str]:
    """Metric keys plotted by the enabled tray indicators (display order, no duplicates)."""
    keys: List[str] = []
    for ind in config.tray.indicators:
        if ind.enabled:
            for key in ind.metrics:
                if key not in keys:
                    keys.append(key)
    return keys


def parse_color_assignments(text: str) -> Dict[str, str]:
    """Parse ``--colors`` (``cpu=#ff0000,memory=orange``) into ``{name: "#rrggbb"}``.

    Raise :class:`ValueError` (translated message) for a malformed item or an invalid color.
    """
    result: Dict[str, str] = {}
    for item in (part.strip() for part in text.split(",")):
        if not item:
            continue
        name, sep, value = item.partition("=")
        if not sep or not name.strip():
            raise ValueError(tr("Invalid color assignment: {item}", item=item))
        color = parse_color(value)
        if color is None:
            raise ValueError(tr("Invalid color: {color}", color=value.strip()))
        result[name.strip()] = color
    return result


def apply_colors(config: AppConfig, colors: Mapping[str, str]) -> None:
    """Apply colors keyed by metric key or indicator id (an id colors its first metric).

    Raise :class:`ValueError` for a name that is neither a metric nor an indicator.
    """
    indicators = {ind.id: ind for ind in config.tray.indicators}
    defaults = {ident: keys for ident, _label, keys in catalog.DEFAULT_INDICATORS}
    for name, color in colors.items():
        if catalog.has_spec(name):
            key = name
        elif name in indicators:
            key = indicators[name].metrics[0]
        elif name in defaults:
            key = defaults[name][0]
        else:
            raise ValueError(tr("Unknown metric or indicator: {name}", name=name))
        config.metric(key).color = color


def apply_alert_outputs(config: AppConfig, notify: bool, beep: bool, voice: bool,
                        engine: Optional[str] = None) -> None:
    """Set the alert outputs: the global switches and the per-metric actions.

    Semantics (identical in the interactive wizard and with ``--alerts``): the three answers
    set the global switches (``notifications.enabled``, ``beep.enabled``, ``voice.enabled``)
    *and*, always, the threshold actions (notify, beep, voice) of every metric whose threshold
    is enabled. An action runs only when both its global switch and its per-metric switch are
    on, so this makes the answers effective: accepting the defaults with "beep: yes" really
    beeps on every enabled threshold. Metrics whose threshold is disabled keep their actions
    (they cannot fire); finer per-metric choices are made afterwards in the settings dialog.

    Raises:
        ValueError: unknown voice engine.
    """
    if engine is not None and engine not in VOICE_ENGINES:
        raise ValueError(tr("Unknown voice engine: {engine}", engine=engine))
    config.notifications.enabled = notify
    config.beep.enabled = beep
    config.voice.enabled = voice
    if engine is not None:
        config.voice.engine = engine
    for key in catalog.keys():
        threshold = config.metric(key).threshold
        if threshold.enabled:
            threshold.actions.notify = notify
            threshold.actions.beep = beep
            threshold.actions.voice = voice


def parse_alerts(text: str) -> Tuple[bool, bool, bool]:
    """Parse ``--alerts`` (``notify,beep,voice`` or ``none``) into three booleans."""
    tokens = {t.strip().lower() for t in text.split(",") if t.strip()}
    if tokens == {"none"}:
        return False, False, False
    unknown = tokens - set(ALERT_OUTPUTS)
    if unknown or not tokens:
        raise ValueError(tr("Invalid alert outputs: {value}", value=text))
    return "notify" in tokens, "beep" in tokens, "voice" in tokens


def language_name(code: str) -> str:
    """Native name of a configured language (``auto`` = system language)."""
    if code == "auto":
        return tr("System default ({language})", language=LANGUAGES[resolve_language("auto")])
    return LANGUAGES.get(code, code)


def voice_language_name(code: str) -> str:
    """Native name of a voice language (``auto`` = same as the interface)."""
    if code == "auto":
        return tr("Same as interface")
    return LANGUAGES.get(code, code)


def summarize(config: AppConfig) -> List[str]:
    """Lines of the configuration summary shown before saving."""
    yes, no = tr("yes"), tr("no")
    lines = [tr("Language: {language}", language=language_name(config.language)),
             tr("Tray indicators:")]
    for ind in config.tray.indicators:
        if not ind.enabled:
            continue
        parts = [f"{tr(catalog.get_spec(k).label)} {config.metric(k).color}" for k in ind.metrics]
        lines.append(f"  [{ind.label}] " + ", ".join(parts))
    lines.append(tr("Notifications: {value}", value=yes if config.notifications.enabled else no))
    lines.append(tr("Soft beep: {value}", value=yes if config.beep.enabled else no))
    if config.voice.enabled:
        lines.append(tr("Voice: {value}", value=f"{yes} ({config.voice.engine})"))
        lines.append(tr("Voice language: {language}",
                        language=voice_language_name(config.voice.language)))
    else:
        lines.append(tr("Voice: {value}", value=no))
    return lines


# --- platform ------------------------------------------------------------------------------------
@dataclass(frozen=True)
class FallbackPlatform:
    """Minimal platform description used when :mod:`systrail.platform` is unavailable.

    Null Object: same attribute names as ``PlatformInfo``, filled from the environment and
    ``/etc/os-release`` only, so the wizard never depends on the full detection.
    """

    distro_id: str = "unknown"
    distro_name: str = "Linux"
    distro_version: str = ""
    distro_family: str = "unknown"
    package_manager: str = ""
    desktop: str = "unknown"
    desktop_raw: str = ""
    session_type: str = "unknown"
    init_system: str = "unknown"
    kernel: str = ""


def fallback_platform(env: Optional[Mapping[str, str]] = None,
                      os_release: str = "/etc/os-release") -> FallbackPlatform:
    """Build a :class:`FallbackPlatform` from environment variables and os-release."""
    env = env if env is not None else os.environ
    fields: Dict[str, str] = {}
    try:
        with open(os_release, encoding="utf-8") as handle:
            for line in handle:
                key, sep, value = line.strip().partition("=")
                if sep:
                    fields[key] = value.strip().strip("\"'")
    except OSError:
        pass
    raw = env.get("XDG_CURRENT_DESKTOP", "")
    low = raw.lower()
    desktop = "unknown"
    for name, marker in (("gnome", "gnome"), ("kde", "kde"), ("xfce", "xfce"), ("lxde", "lxde")):
        if marker in low:
            desktop = name
            break
    else:
        if low:
            desktop = "other"
    session = env.get("XDG_SESSION_TYPE", "").lower()
    if session not in ("x11", "wayland", "tty"):
        session = "wayland" if env.get("WAYLAND_DISPLAY") else "x11" if env.get("DISPLAY") else "unknown"
    return FallbackPlatform(distro_id=fields.get("ID", "unknown"),
                            distro_name=fields.get("PRETTY_NAME", "Linux"),
                            distro_version=fields.get("VERSION_ID", ""),
                            desktop=desktop, desktop_raw=raw, session_type=session)


def detect_platform_safe() -> Any:
    """Detect the platform with :mod:`systrail.platform`, or fall back to a minimal detection."""
    try:
        from systrail.platform import detect_platform
    except ImportError:
        return fallback_platform()
    try:
        return detect_platform()
    except Exception:  # noqa: BLE001 - isolation boundary: the wizard must work regardless
        log.exception("platform detection failed; using the fallback")
        return fallback_platform()


# --- the wizard ----------------------------------------------------------------------------------
_STEP_TITLES = (N_("Language"), N_("Tray indicators"), N_("Colors"), N_("Alerts"),
                N_("Summary"))


class Wizard:
    """Interactive setup flow (Template Method: :meth:`run` calls the steps in order).

    The wizard edits a copy of the configuration; the caller's object is never modified, and
    nothing is persisted here (``main`` saves the returned configuration).
    """

    def __init__(self, config: AppConfig, platform: Any, ask: Ask, say: Say,
                 ask_language: bool = True, ask_voice_language: bool = True) -> None:
        self.original = config
        self.platform = platform
        self._ask_raw = ask
        self.say = say
        self.config = config.copy()
        #: False when the value was already chosen (command-line option, installer question).
        self.ask_language = ask_language
        self.ask_voice_language = ask_voice_language

    # -- prompt primitives ---------------------------------------------------------------------
    def ask(self, prompt: str) -> str:
        """Ask a question; end of input or a closed stream cancels the wizard."""
        try:
            answer = self._ask_raw(prompt)
        except EOFError:
            raise WizardAborted(tr("End of input")) from None
        return "" if answer is None else str(answer).strip()

    def ask_yes_no(self, question: str, default: bool) -> bool:
        hint = tr("[Y/n]") if default else tr("[y/N]")
        for _attempt in range(MAX_ATTEMPTS):
            answer = self.ask(f"{question} {hint} ")
            if not answer:
                return default
            value = parse_yes_no(answer)
            if value is not None:
                return value
            self.say(tr("Please answer yes or no."))
        raise WizardAborted(tr("Too many invalid answers"))

    def heading(self, index: int) -> None:
        self.say("")
        self.say(f"[{index + 1}/{len(_STEP_TITLES)}] {tr(_STEP_TITLES[index])}")

    # -- template method -------------------------------------------------------------------------
    def run(self) -> AppConfig:
        """Run every step until the user confirms the summary; return the new configuration."""
        self.intro()
        while True:
            self.config = self.original.copy()
            self.step_language()
            self.step_indicators()
            self.step_colors()
            self.step_alerts()
            if self.step_summary():
                return self.config
            if not self.ask_yes_no(tr("Start again?"), True):
                raise WizardAborted(tr("Setup cancelled"))

    def intro(self) -> None:
        p = self.platform
        self.say(tr("SysTrail setup"))
        self.say(tr("Detected: {distro} - desktop {desktop} ({session})",
                    distro=getattr(p, "distro_name", "Linux") or "Linux",
                    desktop=getattr(p, "desktop", "unknown") or "unknown",
                    session=getattr(p, "session_type", "unknown") or "unknown"))
        if getattr(p, "desktop", "") == "gnome":
            self.say(tr("GNOME needs the AppIndicator extension to show tray icons."))
        self.say(tr("Press Enter to keep the value shown in brackets."))

    # -- steps -----------------------------------------------------------------------------------
    def step_language(self) -> None:
        self.heading(0)
        if not self.ask_language:
            self.say(tr("Language: {language}", language=language_name(self.config.language)))
            return
        codes = ["auto"] + list(LANGUAGES)
        for number, code in enumerate(codes, start=1):
            self.say(f"  {number:2d}. {language_name(code)}" + (f"  ({code})" if code != "auto" else ""))
        current = self.config.language if self.config.language in codes else "auto"
        lookup = {c.lower(): c for c in codes}
        for _attempt in range(MAX_ATTEMPTS):
            answer = self.ask(tr("Language [{current}]: ", current=current))
            if not answer:
                code = current
            elif answer.isdigit() and 1 <= int(answer) <= len(codes):
                code = codes[int(answer) - 1]
            elif answer.lower() in lookup:
                code = lookup[answer.lower()]
            else:
                self.say(tr("Unknown choice: {choice}", choice=answer))
                continue
            self.config.language = code
            set_language(code)
            return
        raise WizardAborted(tr("Too many invalid answers"))

    def step_indicators(self) -> None:
        self.heading(1)
        choices = indicator_choices(self.config)
        enabled = {ind.id for ind in self.config.tray.indicators if ind.enabled}
        current = [i for i, c in enumerate(choices) if c.id in enabled]
        for number, choice in enumerate(choices, start=1):
            mark = "x" if number - 1 in current else " "
            self.say(f"  [{mark}] {number:2d}. {choice.label:<5} {choice.title()}")
        default_text = ",".join(str(i + 1) for i in current)
        names = _choice_names(choices)
        for _attempt in range(MAX_ATTEMPTS):
            answer = self.ask(tr("Indicators, comma-separated (e.g. 1,2,5-7) [{current}]: ",
                                 current=default_text))
            if not answer:
                if current:
                    return
                self.say(tr("Choose at least one item."))
                continue
            try:
                indexes = parse_selection(answer, len(choices), names)
            except ValueError as exc:
                self.say(str(exc))
                continue
            apply_indicators(self.config, [choices[i] for i in indexes])
            return
        raise WizardAborted(tr("Too many invalid answers"))

    def step_colors(self) -> None:
        self.heading(2)
        self.say(tr("Colors: #RRGGBB or a name ({names}).",
                    names=", ".join(n for n in COLOR_NAMES if n != "grey")))
        for key in tray_metrics(self.config):
            metric = self.config.metric(key)
            label = tr(catalog.get_spec(key).label)
            for _attempt in range(MAX_ATTEMPTS):
                answer = self.ask(tr("Color of {metric} [{color}]: ", metric=label,
                                     color=metric.color))
                if not answer:
                    break
                color = parse_color(answer)
                if color is not None:
                    metric.color = color
                    break
                self.say(tr("Invalid color: {color}", color=answer))
            else:
                raise WizardAborted(tr("Too many invalid answers"))

    def step_alerts(self) -> None:
        self.heading(3)
        cfg = self.config
        notify = self.ask_yes_no(tr("Show a desktop notification when a threshold is crossed?"),
                                 cfg.notifications.enabled)
        beep = self.ask_yes_no(tr("Play a soft beep on alerts?"), cfg.beep.enabled)
        voice = self.ask_yes_no(tr("Speak alerts with a synthesized voice?"), cfg.voice.enabled)
        engine = cfg.voice.engine
        if voice:
            for number, name in enumerate(VOICE_ENGINES, start=1):
                self.say(f"  {number}. {name}")
            for _attempt in range(MAX_ATTEMPTS):
                answer = self.ask(tr("Voice engine [{engine}]: ", engine=engine)).lower()
                if not answer:
                    break
                if answer.isdigit() and 1 <= int(answer) <= len(VOICE_ENGINES):
                    engine = VOICE_ENGINES[int(answer) - 1]
                    break
                if answer in VOICE_ENGINES:
                    engine = answer
                    break
                self.say(tr("Unknown choice: {choice}", choice=answer))
            else:
                raise WizardAborted(tr("Too many invalid answers"))
            if self.ask_voice_language:
                cfg.voice.language = self.choose_voice_language(cfg.voice.language)
        apply_alert_outputs(cfg, notify, beep, voice, engine)

    def choose_voice_language(self, current: str) -> str:
        """Ask the language of spoken alerts; ``auto`` (same as the interface) is the first
        choice and the default for a new configuration."""
        codes = ["auto"] + list(LANGUAGES)
        current = current if current in codes else "auto"
        for number, code in enumerate(codes, start=1):
            self.say(f"  {number:2d}. {voice_language_name(code)}"
                     + (f"  ({code})" if code != "auto" else ""))
        lookup = {c.lower(): c for c in codes}
        for _attempt in range(MAX_ATTEMPTS):
            answer = self.ask(tr("Voice language [{current}]: ",
                                 current=voice_language_name(current)))
            if not answer:
                return current
            if answer.isdigit() and 1 <= int(answer) <= len(codes):
                return codes[int(answer) - 1]
            if answer.lower() in lookup:
                return lookup[answer.lower()]
            self.say(tr("Unknown choice: {choice}", choice=answer))
        raise WizardAborted(tr("Too many invalid answers"))

    def step_summary(self) -> bool:
        self.heading(4)
        for line in summarize(self.config):
            self.say(line)
        return self.ask_yes_no(tr("Save this configuration?"), True)


def run_wizard(config: AppConfig, platform: Any, ask: Ask, say: Say,
               ask_language: bool = True, ask_voice_language: bool = True) -> AppConfig:
    """Run the interactive wizard and return the configuration chosen by the user.

    ``config`` is not modified. ``ask_language`` / ``ask_voice_language`` False skip those
    questions (the values were given on the command line). Raise :class:`WizardAborted` when
    the user cancels.
    """
    return Wizard(config, platform, ask, say, ask_language, ask_voice_language).run()


# --- command line --------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="systrail wizard",
        description="Choose the tray indicators, their colors, the language and the alert "
                    "outputs, then save the configuration.")
    parser.add_argument("--non-interactive", action="store_true",
                        help="apply the options below without asking anything")
    parser.add_argument("--metrics", metavar="LIST",
                        help="tray indicators: ids (cpu,gpu,memory,disk,network,temperature,"
                             "power) and/or metric keys (cpu.temperature)")
    parser.add_argument("--colors", metavar="LIST",
                        help="colors, e.g. cpu=#ff0000,memory=orange,network.tx=magenta")
    parser.add_argument("--language", metavar="CODE",
                        help="auto or a language code (not asked again)")
    parser.add_argument("--voice-language", metavar="CODE",
                        help="language of spoken alerts: auto (same as the interface) or a "
                             "language code (not asked again)")
    parser.add_argument("--alerts", metavar="LIST",
                        help="alert outputs: any of notify,beep,voice, or none")
    parser.add_argument("--voice-engine", choices=VOICE_ENGINES, help="text-to-speech engine")
    parser.add_argument("--piper-model", metavar="PATH", help="Piper voice model (.onnx)")
    parser.add_argument("--kokoro-model", metavar="PATH", help="Kokoro model (.onnx)")
    parser.add_argument("--kokoro-voices", metavar="PATH", help="Kokoro voices file (.bin)")
    parser.add_argument("--kokoro-voice", metavar="NAME",
                        help="Kokoro voice name, e.g. ff_siwis (French), jf_alpha (Japanese)")
    parser.add_argument("--config", metavar="PATH", help="configuration file to edit")
    return parser


def apply_options(config: AppConfig, args: argparse.Namespace) -> None:
    """Apply the command-line options to ``config``; raise ValueError on invalid values."""
    if args.language:
        if args.language not in CONFIG_LANGUAGES:
            raise ValueError(tr("Unknown language: {language}", language=args.language))
        config.language = args.language
    if args.voice_language:
        if args.voice_language not in CONFIG_LANGUAGES:
            raise ValueError(tr("Unknown language: {language}", language=args.voice_language))
        config.voice.language = args.voice_language
    if args.metrics:
        apply_indicators(config, resolve_indicators(args.metrics, config))
    if args.colors:
        apply_colors(config, parse_color_assignments(args.colors))
    if args.alerts:
        notify, beep, voice = parse_alerts(args.alerts)
        apply_alert_outputs(config, notify, beep, voice, args.voice_engine)
    elif args.voice_engine:
        config.voice.engine = args.voice_engine
    if args.piper_model:
        config.voice.piper_model = args.piper_model
    if args.kokoro_model:
        config.voice.kokoro_model = args.kokoro_model
    if args.kokoro_voices:
        config.voice.kokoro_voices = args.kokoro_voices
    if args.kokoro_voice:
        config.voice.kokoro_voice = args.kokoro_voice


def _input(prompt: str) -> str:
    return input(prompt)


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Entry point of ``systrail wizard``; return a process exit status.

    0 saved, 1 cancelled (nothing saved), 2 invalid option or configuration error,
    130 interrupted.
    """
    args = build_parser().parse_args(list(argv) if argv is not None else None)
    store = ConfigStore(args.config) if args.config else ConfigStore()
    try:
        config = store.load()
        set_language(config.language)
        apply_options(config, args)
        set_language(config.language)
        if not args.non_interactive:
            if not sys.stdin.isatty():
                print(tr("No terminal: use --non-interactive."), file=sys.stderr)
                return 2
            config = run_wizard(config, detect_platform_safe(), _input, print,
                                ask_language=not args.language,
                                ask_voice_language=not args.voice_language)
        store.save(config)
    except ValueError as exc:
        print(tr("Error: {message}", message=exc), file=sys.stderr)
        return 2
    except WizardAborted as exc:
        print(tr("Setup cancelled; nothing was saved ({reason}).", reason=exc), file=sys.stderr)
        return 1
    except ConfigError as exc:
        print(tr("Error: {message}", message=exc), file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print(file=sys.stderr)
        print(tr("Setup cancelled; nothing was saved ({reason}).", reason=tr("interrupted")),
              file=sys.stderr)
        return 130
    print(tr("Configuration saved: {path}", path=store.path))
    if args.non_interactive:
        for line in summarize(config):
            print(line)
    return 0


if __name__ == "__main__":  # pragma: no cover - exercised through the CLI
    sys.exit(main())
