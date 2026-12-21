"""Typed configuration schema with defaults, validation and (de)serialization.

The on-disk format is JSON (standard library only, comments not needed). Loading is tolerant:
unknown keys are ignored and invalid values are replaced by their default, each problem being
recorded in ``AppConfig.warnings`` so that a hand-edited file never prevents SysTrail from
starting. Defaults come from the metric catalog (:mod:`systrail.core.catalog`).
"""

from __future__ import annotations

import copy
import re
from dataclasses import asdict, dataclass, field, fields
from typing import Any, Callable, Dict, List, Mapping, Optional

from systrail.core import catalog
from systrail.core.engine import MAX_INTERVAL_S, MIN_INTERVAL_S
from systrail.core.model import Comparator, Unit
from systrail.i18n import N_

SCHEMA_VERSION = 1
COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")
INDICATOR_STYLES = ("graph", "bar", "gauge", "text")
PANEL_TYPES = ("timeseries", "gauge", "stat", "bargauge")
VOICE_ENGINES = ("auto", "piper", "kokoro", "espeak")
URGENCIES = ("low", "normal", "critical")
LOG_SOURCES = ("auto", "journal", "files")
LANGUAGES = ("auto", "en", "fr", "de", "nl", "es", "pt", "id", "zh-Hant", "ja", "ru", "ko")


class _Problems:
    """Collects validation warnings while converting a raw mapping."""

    def __init__(self) -> None:
        self.items: List[str] = []

    def add(self, where: str, message: str) -> None:
        self.items.append(f"{where}: {message}")


def _get(raw: Mapping[str, Any], name: str, default: Any, check: Callable[[Any], bool],
         where: str, problems: _Problems, convert: Optional[Callable[[Any], Any]] = None) -> Any:
    if name not in raw:
        return copy.deepcopy(default)
    value = raw[name]
    try:
        if convert is not None and isinstance(value, bool):
            raise TypeError("booleans are not numbers")     # JSON true would become 1.0
        if convert is not None:
            value = convert(value)
        if check(value):
            return value
    except (TypeError, ValueError):
        pass
    problems.add(f"{where}.{name}", f"invalid value {raw[name]!r}, using {default!r}")
    return copy.deepcopy(default)


def _is_bool(v: Any) -> bool:
    return isinstance(v, bool)


def _number(lo: float, hi: float) -> Callable[[Any], bool]:
    return lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and lo <= v <= hi


def _choice(options: tuple) -> Callable[[Any], bool]:
    return lambda v: v in options


def _is_color(v: Any) -> bool:
    return isinstance(v, str) and bool(COLOR_RE.match(v))


def _is_str(v: Any) -> bool:
    return isinstance(v, str)


def _section(raw: Any, where: str, problems: _Problems) -> Mapping[str, Any]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        problems.add(where, "must be an object, using defaults")
        return {}
    return raw


# --- alerting -------------------------------------------------------------------------------
@dataclass
class AlertActions:
    """What happens when a threshold is crossed."""

    notify: bool = True
    beep: bool = False
    voice: bool = False

    @classmethod
    def from_dict(cls, raw: Any, where: str, problems: _Problems,
                  default: Optional["AlertActions"] = None) -> "AlertActions":
        d = default or cls()
        raw = _section(raw, where, problems)
        return cls(notify=_get(raw, "notify", d.notify, _is_bool, where, problems),
                   beep=_get(raw, "beep", d.beep, _is_bool, where, problems),
                   voice=_get(raw, "voice", d.voice, _is_bool, where, problems))


#: Threshold value of a non-percent metric that has neither a catalog default nor a maximum:
#: large enough that no sample reaches it (the threshold is disabled anyway).
NO_LIMIT = 1e15


@dataclass
class ThresholdConfig:
    """Threshold of one metric.

    The alert fires when the value stays beyond ``value`` (in the ``comparator`` direction) for
    ``duration_s`` seconds, then stays silent for ``cooldown_s`` seconds (repeat reminder), and
    resolves when the value comes back by more than ``hysteresis`` (same unit as the metric).
    ``message`` is an optional template; ``{label}``, ``{value}`` and ``{limit}`` are replaced.
    """

    enabled: bool = False
    comparator: str = Comparator.ABOVE.value
    value: float = 90.0
    duration_s: float = 0.0
    cooldown_s: float = 300.0
    hysteresis: float = 0.0
    message: str = ""
    actions: AlertActions = field(default_factory=AlertActions)

    @property
    def direction(self) -> Comparator:
        return Comparator(self.comparator)

    @classmethod
    def from_dict(cls, raw: Any, where: str, problems: _Problems,
                  default: "ThresholdConfig") -> "ThresholdConfig":
        raw = _section(raw, where, problems)
        d = default
        return cls(
            enabled=_get(raw, "enabled", d.enabled, _is_bool, where, problems),
            comparator=_get(raw, "comparator", d.comparator, _choice((">", "<")), where, problems),
            value=_get(raw, "value", d.value, _number(-1e18, 1e18), where, problems),
            duration_s=_get(raw, "duration_s", d.duration_s, _number(0, 86400), where, problems),
            cooldown_s=_get(raw, "cooldown_s", d.cooldown_s, _number(0, 86400 * 7), where, problems),
            hysteresis=_get(raw, "hysteresis", d.hysteresis, _number(0, 1e18), where, problems),
            message=_get(raw, "message", d.message, _is_str, where, problems),
            actions=AlertActions.from_dict(raw.get("actions"), f"{where}.actions", problems,
                                           d.actions),
        )


@dataclass
class MetricConfig:
    """Per-metric settings: collected or not, color, threshold."""

    enabled: bool = True
    color: str = "#3b82f6"
    threshold: ThresholdConfig = field(default_factory=ThresholdConfig)

    @classmethod
    def default_for(cls, key: str) -> "MetricConfig":
        spec = catalog.get_spec(key)
        if spec.unit is Unit.PERCENT:
            threshold = ThresholdConfig()               # 90 %, disabled
        else:
            # Never a percentage limit in another unit (90 MHz, 90 B/s): without a catalog
            # default, use the metric's maximum (or a value no sample reaches), disabled.
            threshold = ThresholdConfig(value=float(spec.maximum) if spec.maximum
                                        else NO_LIMIT)
        if spec.threshold is not None:
            t = spec.threshold
            hysteresis = 0.0
            if spec.maximum == 100:
                hysteresis = 5.0                       # percent metrics: 5 points
            threshold = ThresholdConfig(enabled=t.enabled, comparator=t.comparator.value,
                                        value=float(t.value), duration_s=float(t.duration_s),
                                        hysteresis=hysteresis)
        return cls(enabled=spec.enabled_by_default, color=spec.color, threshold=threshold)

    @classmethod
    def from_dict(cls, key: str, raw: Any, problems: _Problems) -> "MetricConfig":
        where = f"metrics.{key}"
        d = cls.default_for(key)
        raw = _section(raw, where, problems)
        return cls(enabled=_get(raw, "enabled", d.enabled, _is_bool, where, problems),
                   color=_get(raw, "color", d.color, _is_color, where, problems),
                   threshold=ThresholdConfig.from_dict(raw.get("threshold"), f"{where}.threshold",
                                                       problems, d.threshold))


# --- presentation -----------------------------------------------------------------------------
@dataclass
class IndicatorConfig:
    """One tray icon: a live mini panel plotting one or two metrics.

    ``style``: ``graph`` (time series with area fill), ``bar`` (vertical level bar),
    ``gauge`` (ring) or ``text`` (value only). ``show_value`` overlays the current value.
    """

    id: str
    label: str
    metrics: List[str]
    enabled: bool = True
    style: str = "graph"
    show_value: bool = True

    @classmethod
    def from_dict(cls, raw: Any, index: int, problems: _Problems) -> Optional["IndicatorConfig"]:
        where = f"tray.indicators[{index}]"
        if not isinstance(raw, Mapping):
            problems.add(where, "must be an object, ignored")
            return None
        metrics = raw.get("metrics")
        if (not isinstance(metrics, list) or not 1 <= len(metrics) <= 2
                or not all(isinstance(m, str) and catalog.has_spec(m) for m in metrics)):
            problems.add(where, "metrics must list 1 or 2 known metric keys, ignored")
            return None
        ident = raw.get("id")
        if not isinstance(ident, str) or not ident:
            problems.add(where, "id must be a non-empty string, ignored")
            return None
        return cls(id=ident,
                   label=_get(raw, "label", catalog.get_spec(metrics[0]).short,
                              lambda v: isinstance(v, str) and 0 < len(v) <= 8, where, problems),
                   metrics=list(metrics),
                   enabled=_get(raw, "enabled", True, _is_bool, where, problems),
                   style=_get(raw, "style", "graph", _choice(INDICATOR_STYLES), where, problems),
                   show_value=_get(raw, "show_value", True, _is_bool, where, problems))


@dataclass
class TrayConfig:
    """System tray settings."""

    indicators: List[IndicatorConfig] = field(default_factory=list)
    icon_size: int = 64                     # rendering resolution of the icons, in pixels
    window_s: int = 60                      # time span plotted inside a tray icon
    show_threshold: bool = True             # draw the threshold line in the icons
    blink_on_alert: bool = True
    # Optional "metric curves" popup opened from the tray (one sparkline per metric).
    click_action: str = "dashboard"         # left click on a tray icon: dashboard | curves
    curves_metrics: List[str] = field(default_factory=list)   # empty = every collected metric
    curves_window_s: int = 300              # time span of the popup sparklines
    # Native panel applets (GNOME extension, Plasma widget, XFCE genmon) drawing live curves.
    native_applet: str = "auto"             # auto | always | never (see NATIVE_APPLET_MODES)
    applet_width: int = 56                  # width of each mini panel in the applets, in px

    @staticmethod
    def default_indicators() -> List[IndicatorConfig]:
        return [IndicatorConfig(id=i, label=label, metrics=list(keys))
                for i, label, keys in catalog.DEFAULT_INDICATORS]

    @classmethod
    def from_dict(cls, raw: Any, problems: _Problems) -> "TrayConfig":
        raw = _section(raw, "tray", problems)
        if "indicators" in raw and isinstance(raw["indicators"], list):
            indicators: List[IndicatorConfig] = []
            seen = set()
            for i, item in enumerate(raw["indicators"]):
                ind = IndicatorConfig.from_dict(item, i, problems)
                if ind is not None and ind.id in seen:
                    problems.add(f"tray.indicators[{i}]", f"duplicate id {ind.id!r}, ignored")
                elif ind is not None:
                    seen.add(ind.id)
                    indicators.append(ind)
        else:
            if "indicators" in raw:
                problems.add("tray.indicators", "must be a list, using defaults")
            indicators = cls.default_indicators()
        return cls(indicators=indicators,
                   icon_size=_get(raw, "icon_size", 64, _number(16, 256), "tray", problems, int),
                   window_s=_get(raw, "window_s", 60, _number(10, 3600), "tray", problems, int),
                   show_threshold=_get(raw, "show_threshold", True, _is_bool, "tray", problems),
                   blink_on_alert=_get(raw, "blink_on_alert", True, _is_bool, "tray", problems),
                   click_action=_get(raw, "click_action", "dashboard", _choice(CLICK_ACTIONS),
                                     "tray", problems),
                   curves_metrics=_metric_list(raw.get("curves_metrics", []),
                                               "tray.curves_metrics", problems),
                   curves_window_s=_get(raw, "curves_window_s", 300, _number(30, 3600), "tray",
                                        problems, int),
                   native_applet=_get(raw, "native_applet", "auto",
                                      _choice(NATIVE_APPLET_MODES), "tray", problems),
                   applet_width=_get(raw, "applet_width", 56, _number(24, 200), "tray",
                                     problems, int))


#: Left-click actions of a tray icon.
CLICK_ACTIONS = ("dashboard", "curves")

#: ``tray.native_applet``: ``auto`` hides the Qt tray icons while a native panel applet sends
#: heartbeats, ``always`` never shows them (applet only), ``never`` always shows them.
NATIVE_APPLET_MODES = ("auto", "always", "never")


def _metric_list(raw: Any, path: str, problems: _Problems) -> List[str]:
    """Known metric keys of ``raw`` (unknown or non-string entries reported and dropped)."""
    if not isinstance(raw, list):
        problems.add(path, "must be a list of metric keys, ignored")
        return []
    result: List[str] = []
    for item in raw:
        if isinstance(item, str) and catalog.has_spec(item):
            if item not in result:
                result.append(item)
        else:
            problems.add(path, f"unknown metric {item!r}, ignored")
    return result


@dataclass
class PanelConfig:
    """One panel of the Grafana-like dashboard window.

    ``type``: ``timeseries`` (lines with area fill and threshold line), ``gauge`` (arc with
    threshold color), ``stat`` (big value with sparkline) or ``bargauge`` (horizontal bars).
    ``width`` is a number of grid columns (1-4). ``tab`` is the id of the dashboard tab showing
    the panel (an empty or unknown id means the first tab).
    """

    id: str
    title: str
    type: str
    metrics: List[str]
    width: int = 2
    tab: str = ""

    @classmethod
    def from_dict(cls, raw: Any, index: int, problems: _Problems) -> Optional["PanelConfig"]:
        where = f"dashboard.panels[{index}]"
        if not isinstance(raw, Mapping):
            problems.add(where, "must be an object, ignored")
            return None
        metrics = raw.get("metrics")
        if (not isinstance(metrics, list) or not 1 <= len(metrics) <= 8
                or not all(isinstance(m, str) and catalog.has_spec(m) for m in metrics)):
            problems.add(where, "metrics must list 1 to 8 known metric keys, ignored")
            return None
        ident = raw.get("id")
        if not isinstance(ident, str) or not ident:
            problems.add(where, "id must be a non-empty string, ignored")
            return None
        return cls(id=ident,
                   title=_get(raw, "title", catalog.get_spec(metrics[0]).label, _is_str, where,
                              problems),
                   type=_get(raw, "type", "timeseries", _choice(PANEL_TYPES), where, problems),
                   metrics=list(metrics),
                   width=_get(raw, "width", 2, _number(1, 4), where, problems, int),
                   tab=_get(raw, "tab", "", _is_str, where, problems))


@dataclass
class DashboardTab:
    """One tab (page) of the dashboard; panels refer to it by ``id``."""

    id: str
    title: str

    @classmethod
    def from_dict(cls, raw: Any, index: int, problems: _Problems) -> Optional["DashboardTab"]:
        where = f"dashboard.tabs[{index}]"
        if not isinstance(raw, Mapping):
            problems.add(where, "must be an object, ignored")
            return None
        ident, title = raw.get("id"), raw.get("title")
        if not isinstance(ident, str) or not ident:
            problems.add(where, "id must be a non-empty string, ignored")
            return None
        if not isinstance(title, str) or not title.strip():
            problems.add(where, "title must be a non-empty string, using the id")
            title = ident
        return cls(id=ident, title=title)


def _default_tabs() -> List[DashboardTab]:
    return [DashboardTab("overview", N_("Overview")),
            DashboardTab("cpu-memory", N_("CPU and memory")),
            DashboardTab("storage-network", N_("Storage and network")),
            DashboardTab("thermal-power", N_("Temperature and power")),
            DashboardTab("system", N_("System"))]


def _default_panels() -> List[PanelConfig]:
    p = PanelConfig
    return [
        # Overview
        p("cpu", N_("CPU usage"), "timeseries", ["cpu.usage", "cpu.iowait"], 2, "overview"),
        p("memory", N_("Memory usage"), "timeseries", ["memory.usage", "memory.swap"], 2,
          "overview"),
        p("cpu-gauge", N_("CPU usage"), "gauge", ["cpu.usage"], 1, "overview"),
        p("ram-gauge", N_("Memory usage"), "gauge", ["memory.usage"], 1, "overview"),
        p("gpu-gauge", N_("GPU usage"), "gauge", ["gpu.usage"], 1, "overview"),
        p("power-stat", N_("System power"), "stat", ["power.total", "power.energy"], 1,
          "overview"),
        p("disk", N_("Disk I/O"), "timeseries", ["disk.read", "disk.write"], 2, "overview"),
        p("network", N_("Network traffic"), "timeseries", ["network.rx", "network.tx"], 2,
          "overview"),
        # CPU and memory
        p("cpu-detail", N_("CPU time"), "timeseries", ["cpu.usage", "cpu.iowait", "cpu.steal"], 2,
          "cpu-memory"),
        p("cpu-frequency", N_("CPU frequency"), "timeseries", ["cpu.frequency"], 2, "cpu-memory"),
        p("load", N_("Load average"), "timeseries", ["cpu.load1", "cpu.load5", "cpu.load15"], 2,
          "cpu-memory"),
        p("pressure", N_("Pressure stall (PSI)"), "timeseries",
          ["pressure.cpu", "pressure.memory", "pressure.io"], 2, "cpu-memory"),
        p("memory-detail", N_("Memory"), "timeseries",
          ["memory.usage", "memory.swap", "memory.dirty"], 2, "cpu-memory"),
        p("gpu", N_("GPU"), "timeseries", ["gpu.usage", "gpu.memory"], 2, "cpu-memory"),
        # Storage and network
        p("disk-detail", N_("Disk throughput"), "timeseries", ["disk.read", "disk.write"], 2,
          "storage-network"),
        p("disk-activity", N_("Disk activity"), "timeseries", ["disk.iops", "disk.busy"], 2,
          "storage-network"),
        p("network-detail", N_("Network throughput"), "timeseries",
          ["network.rx", "network.tx"], 2, "storage-network"),
        p("network-health", N_("Network errors and connections"), "timeseries",
          ["network.errors", "network.connections"], 2, "storage-network"),
        p("filesystems", N_("Filesystems"), "bargauge", ["filesystem.usage", "filesystem.inodes"],
          4, "storage-network"),
        # Temperature and power
        p("temperatures", N_("Temperatures"), "timeseries",
          ["cpu.temperature", "gpu.temperature", "sensors.disk_temperature",
           "sensors.temperature"], 2, "thermal-power"),
        p("power", N_("Power consumption"), "timeseries", ["power.total", "power.cpu", "gpu.power"],
          2, "thermal-power"),
        p("cpu-temp-gauge", N_("CPU temperature"), "gauge", ["cpu.temperature"], 1,
          "thermal-power"),
        p("energy-stat", N_("Energy consumed"), "stat", ["power.energy", "power.platform"], 1,
          "thermal-power"),
        p("fans", N_("Fans"), "timeseries", ["sensors.fan"], 2, "thermal-power"),
        p("throttling", N_("CPU throttling"), "timeseries", ["cpu.throttling"], 2,
          "thermal-power"),
        # System
        p("processes", N_("Processes and threads"), "timeseries",
          ["system.processes", "system.threads"], 2, "system"),
        p("kernel-activity", N_("Context switches and interrupts"), "timeseries",
          ["cpu.context_switches", "cpu.interrupts"], 2, "system"),
        p("uptime-stat", N_("Uptime"), "stat", ["system.uptime"], 1, "system"),
        p("zombies-stat", N_("Zombie processes"), "stat", ["system.zombies"], 1, "system"),
        p("fd", N_("Open files"), "timeseries", ["system.file_descriptors"], 2, "system"),
    ]


def _migrate_panels(panels: List[PanelConfig]) -> List[PanelConfig]:
    """Configurations written before dashboard tabs: place known panels in their default tab
    and add the default panels of the new tabs (one-time migration)."""
    defaults = _default_panels()
    default_tab = {p.id: p.tab for p in defaults}
    present = {p.id for p in panels}
    for panel in panels:
        if not panel.tab:
            panel.tab = default_tab.get(panel.id, "overview")
    for panel in defaults:
        if panel.id not in present and panel.tab != "overview":
            panels.append(panel)
    return panels


@dataclass
class DashboardConfig:
    """Grafana-like dashboard window: grid of panels and the plotted time range."""

    panels: List[PanelConfig] = field(default_factory=_default_panels)
    columns: int = 4
    range_s: int = 300
    tabs: List[DashboardTab] = field(default_factory=_default_tabs)
    current_tab: str = "overview"           # tab shown when the dashboard opens (last used)

    def tab_of(self, panel: PanelConfig) -> str:
        """Effective tab id of ``panel`` (the first tab when its tab id is empty or unknown)."""
        ids = [t.id for t in self.tabs]
        return panel.tab if panel.tab in ids else (ids[0] if ids else "")

    def panels_of(self, tab_id: str) -> List[PanelConfig]:
        """Panels shown in tab ``tab_id``, in order."""
        return [p for p in self.panels if self.tab_of(p) == tab_id]

    @classmethod
    def from_dict(cls, raw: Any, problems: _Problems) -> "DashboardConfig":
        raw = _section(raw, "dashboard", problems)
        panels = _default_panels()
        if "panels" in raw:
            if isinstance(raw["panels"], list):
                parsed = [PanelConfig.from_dict(x, i, problems) for i, x in enumerate(raw["panels"])]
                panels = [x for x in parsed if x is not None]
            else:
                problems.add("dashboard.panels", "must be a list, using defaults")
        tabs = _default_tabs()
        if "tabs" in raw:
            if isinstance(raw["tabs"], list):
                parsed_tabs = [DashboardTab.from_dict(x, i, problems)
                               for i, x in enumerate(raw["tabs"])]
                unique: List[DashboardTab] = []
                for tab in parsed_tabs:
                    if tab is not None and all(t.id != tab.id for t in unique):
                        unique.append(tab)
                    elif tab is not None:
                        problems.add("dashboard.tabs", f"duplicate id {tab.id!r}, ignored")
                tabs = unique or _default_tabs()
                if not unique:
                    problems.add("dashboard.tabs", "no valid tab, using defaults")
            else:
                problems.add("dashboard.tabs", "must be a list, using defaults")
        elif "panels" in raw and isinstance(raw["panels"], list):
            panels = _migrate_panels(panels)
        current = _get(raw, "current_tab", tabs[0].id, _is_str, "dashboard", problems)
        if current not in {t.id for t in tabs}:
            current = tabs[0].id
        return cls(panels=panels,
                   columns=_get(raw, "columns", 4, _number(1, 8), "dashboard", problems, int),
                   range_s=_get(raw, "range_s", 300, _number(30, 86400), "dashboard", problems,
                                int),
                   tabs=tabs, current_tab=current)


# --- alert outputs ----------------------------------------------------------------------------
@dataclass
class NotificationConfig:
    enabled: bool = True
    timeout_ms: int = 8000
    urgency: str = "normal"

    @classmethod
    def from_dict(cls, raw: Any, problems: _Problems) -> "NotificationConfig":
        raw = _section(raw, "notifications", problems)
        w = "notifications"
        return cls(enabled=_get(raw, "enabled", True, _is_bool, w, problems),
                   timeout_ms=_get(raw, "timeout_ms", 8000, _number(0, 600000), w, problems, int),
                   urgency=_get(raw, "urgency", "normal", _choice(URGENCIES), w, problems))


@dataclass
class BeepConfig:
    """Soft beep: a short sine tone with fade-in/fade-out envelope (no harsh square wave)."""

    enabled: bool = True
    frequency_hz: float = 880.0
    duration_ms: int = 220
    volume: float = 0.25
    repeat: int = 2

    @classmethod
    def from_dict(cls, raw: Any, problems: _Problems) -> "BeepConfig":
        raw = _section(raw, "beep", problems)
        w = "beep"
        return cls(enabled=_get(raw, "enabled", True, _is_bool, w, problems),
                   frequency_hz=_get(raw, "frequency_hz", 880.0, _number(100, 4000), w, problems,
                                     float),
                   duration_ms=_get(raw, "duration_ms", 220, _number(30, 3000), w, problems, int),
                   volume=_get(raw, "volume", 0.25, _number(0, 1), w, problems, float),
                   repeat=_get(raw, "repeat", 2, _number(1, 5), w, problems, int))


@dataclass
class VoiceConfig:
    """Text-to-speech alerts: Piper or Kokoro (neural, offline), espeak-ng as a fallback.

    ``engine = "auto"`` picks the first available of piper, kokoro, espeak. Model paths are
    voice files downloaded by the installer (empty = the installer's default location).
    ``language`` is the language spoken: ``auto`` follows the interface language, otherwise
    one of the interface language codes (alerts are then spoken in that language's voice;
    the message text itself stays in the interface language).
    """

    enabled: bool = False
    engine: str = "auto"
    language: str = "auto"
    piper_model: str = ""
    kokoro_model: str = ""
    kokoro_voices: str = ""
    kokoro_voice: str = "af_heart"
    speed: float = 1.0
    volume: float = 0.8

    @classmethod
    def from_dict(cls, raw: Any, problems: _Problems) -> "VoiceConfig":
        raw = _section(raw, "voice", problems)
        w = "voice"
        return cls(enabled=_get(raw, "enabled", False, _is_bool, w, problems),
                   engine=_get(raw, "engine", "auto", _choice(VOICE_ENGINES), w, problems),
                   language=_get(raw, "language", "auto", _choice(LANGUAGES), w, problems),
                   piper_model=_get(raw, "piper_model", "", _is_str, w, problems),
                   kokoro_model=_get(raw, "kokoro_model", "", _is_str, w, problems),
                   kokoro_voices=_get(raw, "kokoro_voices", "", _is_str, w, problems),
                   kokoro_voice=_get(raw, "kokoro_voice", "af_heart", _is_str, w, problems),
                   speed=_get(raw, "speed", 1.0, _number(0.5, 2.0), w, problems, float),
                   volume=_get(raw, "volume", 0.8, _number(0, 1), w, problems, float))


@dataclass
class LogConfig:
    """Kernel log and syslog viewer.

    ``source``: ``auto`` (journald when available, else files), ``journal`` or ``files``.
    ``files`` lists the syslog files tried in order when reading files.
    ``min_priority``: syslog level shown (0 emerg ... 7 debug).
    """

    kernel: bool = True
    syslog: bool = True
    source: str = "auto"
    files: List[str] = field(default_factory=lambda: ["/var/log/syslog", "/var/log/messages"])
    kernel_files: List[str] = field(default_factory=lambda: ["/var/log/kern.log"])
    max_lines: int = 5000
    min_priority: int = 7
    backlog: int = 200

    @classmethod
    def from_dict(cls, raw: Any, problems: _Problems) -> "LogConfig":
        raw = _section(raw, "logs", problems)
        w = "logs"
        d = cls()
        is_paths = lambda v: isinstance(v, list) and all(isinstance(x, str) for x in v)  # noqa: E731
        return cls(kernel=_get(raw, "kernel", True, _is_bool, w, problems),
                   syslog=_get(raw, "syslog", True, _is_bool, w, problems),
                   source=_get(raw, "source", "auto", _choice(LOG_SOURCES), w, problems),
                   files=_get(raw, "files", d.files, is_paths, w, problems),
                   kernel_files=_get(raw, "kernel_files", d.kernel_files, is_paths, w, problems),
                   max_lines=_get(raw, "max_lines", 5000, _number(100, 1000000), w, problems,
                                  int),
                   min_priority=_get(raw, "min_priority", 7, _number(0, 7), w, problems, int),
                   backlog=_get(raw, "backlog", 200, _number(0, 100000), w, problems, int))


# --- root -------------------------------------------------------------------------------------
@dataclass
class AppConfig:
    """Root of the configuration (``~/.config/systrail/config.json``)."""

    version: int = SCHEMA_VERSION
    language: str = "auto"
    theme: str = "auto"
    interval_s: float = 2.0
    history_size: int = 900
    state_file: bool = True
    metrics: Dict[str, MetricConfig] = field(
        default_factory=lambda: {k: MetricConfig.default_for(k) for k in catalog.keys()})
    tray: TrayConfig = field(default_factory=lambda: TrayConfig(TrayConfig.default_indicators()))
    dashboard: DashboardConfig = field(default_factory=DashboardConfig)
    notifications: NotificationConfig = field(default_factory=NotificationConfig)
    beep: BeepConfig = field(default_factory=BeepConfig)
    voice: VoiceConfig = field(default_factory=VoiceConfig)
    logs: LogConfig = field(default_factory=LogConfig)
    warnings: List[str] = field(default_factory=list, compare=False, repr=False)

    # -- helpers used everywhere --------------------------------------------------------------
    def metric(self, key: str) -> MetricConfig:
        """Settings of ``key`` (catalog default if absent)."""
        cfg = self.metrics.get(key)
        if cfg is None:
            cfg = self.metrics[key] = MetricConfig.default_for(key)
        return cfg

    def needed_keys(self) -> List[str]:
        """Metrics to collect: enabled ones plus those shown by tray indicators and panels."""
        wanted = {k for k, m in self.metrics.items() if m.enabled}
        for ind in self.tray.indicators:
            if ind.enabled:
                wanted.update(ind.metrics)
        for panel in self.dashboard.panels:
            wanted.update(panel.metrics)
        wanted.update(self.tray.curves_metrics)
        return [k for k in catalog.keys() if k in wanted]

    def copy(self) -> "AppConfig":
        return copy.deepcopy(self)

    # -- serialization -------------------------------------------------------------------------
    def to_dict(self) -> Dict[str, Any]:
        data = asdict(self)
        data.pop("warnings", None)
        return data

    @classmethod
    def from_dict(cls, raw: Any) -> "AppConfig":
        problems = _Problems()
        if not isinstance(raw, Mapping):
            problems.add("config", "the root must be a JSON object, using defaults")
            raw = {}
        version = raw.get("version", SCHEMA_VERSION)
        if version != SCHEMA_VERSION:
            problems.add("version", f"unsupported schema version {version!r}, reading anyway")
        known = {f.name for f in fields(cls)}
        for key in raw:
            if key not in known or key == "warnings":
                problems.add(str(key), "unknown setting, ignored")
        metrics_raw = _section(raw.get("metrics"), "metrics", problems)
        for key in metrics_raw:
            if not catalog.has_spec(key):
                problems.add(f"metrics.{key}", "unknown metric, ignored")
        metrics = {k: MetricConfig.from_dict(k, metrics_raw.get(k), problems)
                   if k in metrics_raw else MetricConfig.default_for(k) for k in catalog.keys()}
        config = cls(
            version=SCHEMA_VERSION,
            language=_get(raw, "language", "auto", _choice(LANGUAGES), "config", problems),
            theme=_get(raw, "theme", "auto", _choice(("auto", "light", "dark")), "config",
                       problems),
            interval_s=_get(raw, "interval_s", 2.0, _number(MIN_INTERVAL_S, MAX_INTERVAL_S),
                            "config", problems, float),
            history_size=_get(raw, "history_size", 900, _number(10, 86400), "config", problems,
                              int),
            state_file=_get(raw, "state_file", True, _is_bool, "config", problems),
            metrics=metrics,
            tray=TrayConfig.from_dict(raw.get("tray"), problems),
            dashboard=DashboardConfig.from_dict(raw.get("dashboard"), problems),
            notifications=NotificationConfig.from_dict(raw.get("notifications"), problems),
            beep=BeepConfig.from_dict(raw.get("beep"), problems),
            voice=VoiceConfig.from_dict(raw.get("voice"), problems),
            logs=LogConfig.from_dict(raw.get("logs"), problems),
        )
        config.warnings = problems.items
        return config
