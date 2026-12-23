#!/usr/bin/env python3
"""Regenerate the reference tables of the architecture documentation from the source code.

The tables live between marker comments in the Markdown chapters::

    <!-- BEGIN GENERATED: metrics -->
    ...
    <!-- END GENERATED: metrics -->

Generated blocks:

``metrics`` (``docs/07-metrics-reference.md``)
    One row per entry of :data:`systrail.core.catalog.CATALOG`: key, tray code, unit, family,
    range, default threshold, enabled by default and the collector that produces it (taken from
    the ``name`` and ``keys`` attributes of the registered collector classes).
``indicators`` (``docs/07-metrics-reference.md``)
    The default tray indicators (:data:`systrail.core.catalog.DEFAULT_INDICATORS`).
``config`` (``docs/13-configuration-reference.md``)
    One row per configuration key: JSON path, type, default (from ``AppConfig()``), accepted
    range or choices (parsed from the ``_get(...)`` validators of :mod:`systrail.config.schema`
    with :mod:`ast`) and a description.
``panels`` (``docs/13-configuration-reference.md``)
    The default dashboard panels.

Usage::

    python3 tools/gen_doc_tables.py           # rewrite the generated blocks in place
    python3 tools/gen_doc_tables.py --check   # exit 1 when a block is out of date (CI)

Exit codes: 0 success, 1 out-of-date block with --check, 2 missing marker.
SPDX-License-Identifier: MIT
"""

from __future__ import annotations

import argparse
import ast
import importlib
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
DOCS = ROOT / "docs"
SCHEMA = ROOT / "systrail" / "config" / "schema.py"

# --------------------------------------------------------------------------------------------
# Metrics
# --------------------------------------------------------------------------------------------

UNIT_SYMBOLS = {
    "percent": "%", "bytes": "B", "bytes_per_second": "B/s", "megahertz": "MHz",
    "celsius": "°C", "watts": "W", "watt_hours": "Wh", "rpm": "RPM", "count": "count",
    "per_second": "/s", "seconds": "s", "load": "load",
}


def _number(value: float) -> str:
    if value >= 1024 ** 3 and value % (1024 ** 3) == 0:
        return f"{int(value // 1024 ** 3)} GiB"
    if value >= 1024 ** 2 and value % (1024 ** 2) == 0:
        return f"{int(value // 1024 ** 2)} MiB"
    return f"{value:g}"


def _limit(value: float, unit: str) -> str:
    """Threshold value in a readable unit (``500 MiB/s``, ``365 d``, ``6000 MHz``)."""
    if unit == "bytes_per_second":
        text = _number(value)
        return text + "/s" if text.endswith("iB") else f"{text} B/s"
    if unit == "bytes":
        text = _number(value)
        return text if text.endswith("iB") else f"{text} B"
    if unit == "seconds" and value >= 86400 and value % 86400 == 0:
        return f"{int(value // 86400)} d"
    symbol = UNIT_SYMBOLS.get(unit, "")
    if symbol in ("", "count", "load"):
        return f"{value:g}"
    return f"{value:g} {symbol}" if symbol not in ("%", "/s") else f"{value:g}{symbol}"


def metric_owners() -> Dict[str, str]:
    """Metric key -> name of the collector that produces it."""
    import systrail.collectors  # noqa: F401 - registers every collector class
    from systrail.collectors.base import COLLECTORS
    owners: Dict[str, str] = {}
    for name, cls in COLLECTORS.items():
        for key in cls.keys:
            owners[key] = getattr(cls, "name", name)
    return owners


def metrics_table() -> str:
    from systrail.core.catalog import CATALOG
    owners = metric_owners()
    rows = ["| Key | Code | Unit | Family | Range | Default threshold | On | Collector |",
            "|---|---|---|---|---|---|:-:|---|"]
    for spec in CATALOG:
        unit = UNIT_SYMBOLS.get(spec.unit.value, spec.unit.value)
        top = "auto" if spec.maximum is None else _number(spec.maximum)
        rng = f"{_number(spec.minimum)}–{top}"
        th = spec.threshold
        if th is None:
            threshold = "—"
        else:
            hold = f" for {th.duration_s:g} s" if th.duration_s else ""
            state = "" if th.enabled else " (off)"
            threshold = f"`{th.comparator.value} {_limit(th.value, spec.unit.value)}`{hold}{state}"
        rows.append(f"| `{spec.key}` | {spec.short} | {unit} | {spec.family.value} | {rng} | "
                    f"{threshold} | {'✓' if spec.enabled_by_default else ''} | "
                    f"`{owners.get(spec.key, '?')}` |")
    rows.append("")
    rows.append(f"*{len(CATALOG)} metrics. Range `auto` means the axis scales to the data.*")
    return "\n".join(rows)


def indicators_table() -> str:
    from systrail.core.catalog import DEFAULT_INDICATORS
    rows = ["| Indicator id | Label | Metrics |", "|---|---|---|"]
    for item in DEFAULT_INDICATORS:
        ident, label, keys = item[0], item[1], item[2]
        rows.append(f"| `{ident}` | {label} | {', '.join(f'`{k}`' for k in keys)} |")
    return "\n".join(rows)


# --------------------------------------------------------------------------------------------
# Configuration
# --------------------------------------------------------------------------------------------

#: schema class -> JSON path prefix of its fields.
SECTIONS = {
    "AppConfig": "", "MetricConfig": "metrics.<key>.", "ThresholdConfig": "metrics.<key>.threshold.",
    "AlertActions": "metrics.<key>.threshold.actions.", "TrayConfig": "tray.",
    "IndicatorConfig": "tray.indicators[].", "DashboardConfig": "dashboard.",
    "PanelConfig": "dashboard.panels[].", "DashboardTab": "dashboard.tabs[].",
    "NotificationConfig": "notifications.",
    "BeepConfig": "beep.", "VoiceConfig": "voice.", "LogConfig": "logs.",
}

DESCRIPTIONS: Dict[str, str] = {
    "version": "Schema version (written by SysTrail; used for future migrations).",
    "language": "User interface language; `auto` follows `LANGUAGE`/`LC_ALL`/`LC_MESSAGES`/`LANG`.",
    "theme": "Window theme (dashboard, settings, logs, inventory). Tray icons always use the dark palette.",
    "interval_s": "Polling period of the monitor engine, in seconds.",
    "history_size": "Number of polls kept in memory per metric (ring buffer). `interval_s × history_size` is the longest dashboard range.",
    "state_file": "Write `$XDG_RUNTIME_DIR/systrail/state.json` after every poll for the desktop applets.",
    "metrics.<key>.enabled": "Collect the metric (a metric is also collected when an indicator or a panel shows it).",
    "metrics.<key>.color": "Color of the metric in icons, charts and legends (`#rrggbb`).",
    "metrics.<key>.threshold.enabled": "Evaluate the alert rule of the metric.",
    "metrics.<key>.threshold.comparator": "`>` fires above the limit, `<` fires below it.",
    "metrics.<key>.threshold.value": "Limit, in the base unit of the metric (bytes, B/s, °C, W, …).",
    "metrics.<key>.threshold.duration_s": "The breach must last this long before the alert fires (pending state).",
    "metrics.<key>.threshold.cooldown_s": "Reminder period while the alert stays firing; `0` disables reminders.",
    "metrics.<key>.threshold.hysteresis": "Recovery margin: an alert above `value` resolves at `value − hysteresis`.",
    "metrics.<key>.threshold.message": "Custom message; placeholders `{label}`, `{value}`, `{limit}`. Empty means the default message.",
    "metrics.<key>.threshold.actions.notify": "Show a desktop notification for this metric.",
    "metrics.<key>.threshold.actions.beep": "Play the soft beep for this metric.",
    "metrics.<key>.threshold.actions.voice": "Speak the message for this metric.",
    "tray.indicators": "Ordered list of tray icons (one `QSystemTrayIcon` each).",
    "tray.indicators[].id": "Unique identifier (stable across renames; used by `toggle_indicator`).",
    "tray.indicators[].label": "Caption drawn in the icon (at most 8 characters).",
    "tray.indicators[].metrics": "One or two metric keys (two series share the icon, e.g. read + write).",
    "tray.indicators[].enabled": "Show the icon in the tray.",
    "tray.indicators[].style": "Icon style.",
    "tray.indicators[].show_value": "Overlay the current value.",
    "tray.icon_size": "Rendering size of the icons in pixels (the panel scales them down).",
    "tray.window_s": "Time window plotted by the `graph` style, in seconds.",
    "tray.show_threshold": "Draw the threshold as a thin red line in the icon.",
    "tray.blink_on_alert": "Blink the red border of an icon while one of its metrics is firing.",
    "tray.click_action": "Left click on a tray icon: open the dashboard, or toggle the metric curves popup.",
    "tray.curves_metrics": "Metrics of the curves popup, in catalog order; empty = every collected metric. Listed metrics are always collected.",
    "tray.curves_window_s": "Time span of the curves popup sparklines, in seconds.",
    "tray.native_applet": "Native panel applet (GNOME extension, Plasma widget, XFCE genmon) and tray icons: `auto` hides the Qt tray icons while an applet heartbeat is fresh, `always` never shows them (applet only), `never` always shows them.",
    "tray.applet_width": "Width of each live mini panel drawn by the native panel applets, in pixels (exported in the state file as `applet.width`).",
    "dashboard.panels": "Ordered list of dashboard panels.",
    "dashboard.panels[].id": "Unique identifier of the panel.",
    "dashboard.panels[].title": "Panel title.",
    "dashboard.panels[].type": "Panel visualization.",
    "dashboard.panels[].metrics": "One to eight metric keys.",
    "dashboard.panels[].width": "Width in grid columns.",
    "dashboard.panels[].tab": "Id of the tab showing the panel (empty or unknown = first tab).",
    "dashboard.columns": "Maximum number of grid columns (fewer on narrow windows).",
    "dashboard.range_s": "Displayed time range in seconds (clamped to the history span).",
    "dashboard.tabs": "Ordered list of dashboard tabs. Missing in older files: the default tabs are added and known panels placed in their default tab.",
    "dashboard.tabs[].id": "Unique identifier of the tab, referenced by `panels[].tab`.",
    "dashboard.tabs[].title": "Tab title (default titles are translated).",
    "dashboard.current_tab": "Tab shown when the dashboard opens (the last one used).",
    "notifications.enabled": "Global switch of desktop notifications.",
    "notifications.timeout_ms": "Display time requested from the notification server (`expire_timeout`); `0` asks to keep the notification until it is dismissed.",
    "notifications.urgency": "Urgency hint of the FIRING/REMINDER notifications (RESOLVED is always `low`).",
    "beep.enabled": "Global switch of the soft beep.",
    "beep.frequency_hz": "Tone frequency.",
    "beep.duration_ms": "Length of one tone (15 ms Hann fade-in and fade-out included).",
    "beep.volume": "Linear amplitude (0–1).",
    "beep.repeat": "Number of tones (110 ms gap).",
    "voice.enabled": "Global switch of text-to-speech.",
    "voice.engine": "TTS engine; `auto` tries Piper, then Kokoro, then eSpeak NG.",
    "voice.piper_model": "Path of a Piper `.onnx` voice; empty searches the voices directory for the UI language.",
    "voice.kokoro_model": "Path of `kokoro-v1.0.onnx`; empty uses the default location.",
    "voice.kokoro_voices": "Path of `voices-v1.0.bin`; empty uses the default location.",
    "voice.kokoro_voice": "Kokoro voice name.",
    "voice.speed": "Speech rate multiplier.",
    "voice.volume": "Speech volume (0–1).",
    "logs.kernel": "Follow the kernel log.",
    "logs.syslog": "Follow the system log.",
    "logs.source": "`auto` prefers the systemd journal, `journal` forces it, `files` reads classic log files.",
    "logs.files": "Syslog files tried in order when reading files.",
    "logs.kernel_files": "Kernel log files tried before `/dev/kmsg` when reading files.",
    "logs.max_lines": "Capacity of the log viewer (oldest lines are dropped).",
    "logs.min_priority": "Least severe priority kept by default (0 emerg … 7 debug).",
    "logs.backlog": "Number of past lines loaded per source when the log viewer opens.",
}

VALIDATOR_TYPES = {"_is_bool": "bool", "_is_color": "color", "_is_str": "string", "is_paths": "list of paths"}


def _literal(node: ast.AST, constants: Dict[str, Any]) -> Any:
    """Value of a validator argument: a literal, a module constant or constant arithmetic
    such as ``86400 * 7`` (only numbers, names of constants and operators are allowed)."""
    if isinstance(node, ast.Name) and node.id in constants:
        return constants[node.id]
    try:
        return ast.literal_eval(node)
    except ValueError:
        allowed = (ast.Expression, ast.BinOp, ast.UnaryOp, ast.Constant, ast.Name, ast.Load,
                   ast.operator, ast.unaryop)
        if not all(isinstance(n, allowed) for n in ast.walk(node)):
            raise
        code = compile(ast.Expression(node), "<schema>", "eval")
        return eval(code, {"__builtins__": {}}, dict(constants))  # noqa: S307 - checked AST


def parse_validators() -> Dict[str, Tuple[str, str]]:
    """JSON path -> (type, range) for every ``_get`` call of the schema."""
    tree = ast.parse(SCHEMA.read_text(encoding="utf-8"))
    constants: Dict[str, Any] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 \
                and isinstance(node.targets[0], ast.Name):
            try:
                constants[node.targets[0].id] = ast.literal_eval(node.value)
            except ValueError:
                pass
        elif isinstance(node, ast.ImportFrom) and (node.module or "").startswith("systrail."):
            # Numeric constants imported from another SysTrail module (MIN_INTERVAL_S...).
            module = importlib.import_module(node.module)
            for alias in node.names:
                value = getattr(module, alias.name, None)
                if isinstance(value, (int, float, str, tuple)) and not isinstance(value, bool):
                    constants[alias.asname or alias.name] = value
    found: Dict[str, Tuple[str, str]] = {}
    for cls in (n for n in tree.body if isinstance(n, ast.ClassDef) and n.name in SECTIONS):
        prefix = SECTIONS[cls.name]
        for call in (n for n in ast.walk(cls) if isinstance(n, ast.Call)):
            if not (isinstance(call.func, ast.Name) and call.func.id == "_get") or len(call.args) < 4:
                continue
            name = call.args[1].value  # type: ignore[attr-defined]
            check = call.args[3]
            cast = call.args[6].id if len(call.args) > 6 and isinstance(call.args[6], ast.Name) else ""
            if isinstance(check, ast.Call) and isinstance(check.func, ast.Name):
                args = [_literal(a, constants) for a in check.args]
                if check.func.id == "_number":
                    kind = "int" if cast == "int" else "number"
                    found[prefix + name] = (kind, f"{args[0]:g} … {args[1]:g}")
                elif check.func.id == "_choice":
                    found[prefix + name] = ("enum", ", ".join(f"`{c}`" for c in args[0]))
            elif isinstance(check, ast.Name):
                found[prefix + name] = (VALIDATOR_TYPES.get(check.id, check.id), "")
    return found


def _default(path: str, defaults: Dict[str, Any]) -> str:
    def walk(node: Any, parts: List[str]) -> Any:
        if not parts:
            return node
        head, rest = parts[0], parts[1:]
        if head == "<key>":
            return walk(node["cpu.usage"], rest)
        if head.endswith("[]"):
            return walk(node[head[:-2]][0], rest)
        return walk(node[head], rest)
    try:
        value = walk(defaults, path.split("."))
    except (KeyError, IndexError):
        return "—"
    if isinstance(value, bool):
        return "`true`" if value else "`false`"
    if isinstance(value, list):
        if value and all(isinstance(v, dict) and "id" in v for v in value):
            return "<br>".join(f"`{v['id']}`" for v in value)      # tabs: list their ids
        return "<br>".join(f"`{v}`" for v in value) if value else "`[]`"
    if isinstance(value, str):
        return f'`"{value}"`'
    return f"`{value:g}`" if isinstance(value, float) else f"`{value}`"


def config_table() -> str:
    from systrail.config.schema import AppConfig
    defaults = AppConfig().to_dict()
    validators = parse_validators()
    extra = {"version": ("int", "1"),
             "tray.indicators": ("list", "≥ 1 item"), "dashboard.panels": ("list", "≥ 1 item"),
             "tray.indicators[].id": ("string", "unique"), "dashboard.panels[].id": ("string", "unique"),
             "dashboard.tabs": ("list", "≥ 1 item"), "dashboard.tabs[].id": ("string", "unique"),
             "dashboard.tabs[].title": ("string", "non-empty"),
             "tray.indicators[].metrics": ("list of keys", "1–2 catalog keys"),
             "dashboard.panels[].metrics": ("list of keys", "1–8 catalog keys"),
             "tray.curves_metrics": ("list of keys", "catalog keys"),
             "tray.indicators[].label": ("string", "≤ 8 characters")}
    order = list(DESCRIPTIONS)
    rows = ["| Key | Type | Default | Range / choices | Description |", "|---|---|---|---|---|"]
    missing = [p for p in validators if p not in DESCRIPTIONS]
    for path in order + missing:
        kind, rng = validators.get(path) or extra.get(path) or ("?", "")
        if path in extra and path not in validators:
            kind, rng = extra[path]
        elif path in extra:
            rng = rng or extra[path][1]
        default = "per metric" if path.startswith("metrics.<key>.") and path.split(".")[-1] in \
            ("enabled", "color", "value", "duration_s", "comparator", "hysteresis") \
            and ".actions." not in path else _default(path, defaults)
        if path in ("tray.indicators", "dashboard.panels"):
            default = "see below"
        elif path.endswith("[].id") or path.endswith("[].metrics") or path.endswith("[].title") \
                or path.endswith("[].label"):
            default = "—"
        rows.append(f"| `{path}` | {kind} | {default} | {rng} | "
                    f"{DESCRIPTIONS.get(path, '')} |")
    rows.append("")
    rows.append("*`per metric`: the default comes from the metric catalog (see the metrics "
                "reference); `metrics.<key>.threshold.hysteresis` defaults to 5 for percentage "
                "metrics and 0 otherwise.*")
    return "\n".join(rows)


def panels_table() -> str:
    from systrail.config.schema import AppConfig
    dashboard = AppConfig().dashboard
    titles = {t.id: t.title for t in dashboard.tabs}
    rows = ["| Tab | Panel id | Title | Type | Width | Metrics |", "|---|---|---|---|:-:|---|"]
    for panel in dashboard.panels:
        rows.append(f"| {titles.get(panel.tab, panel.tab)} | `{panel.id}` | {panel.title} | "
                    f"`{panel.type}` | {panel.width} | "
                    f"{', '.join(f'`{k}`' for k in panel.metrics)} |")
    return "\n".join(rows)


# --------------------------------------------------------------------------------------------
# Injection
# --------------------------------------------------------------------------------------------

BLOCKS = {
    "metrics": ("07-metrics-reference.md", metrics_table),
    "indicators": ("07-metrics-reference.md", indicators_table),
    "config": ("13-configuration-reference.md", config_table),
    "panels": ("13-configuration-reference.md", panels_table),
}


def inject(text: str, name: str, content: str) -> Optional[str]:
    pattern = re.compile(rf"(<!-- BEGIN GENERATED: {name} -->\n)(?:.*?\n)?(<!-- END GENERATED: {name} -->)",
                         re.S)
    if not pattern.search(text):
        return None
    return pattern.sub(lambda m: m.group(1) + content + "\n" + m.group(2), text)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--check", action="store_true", help="fail when a block is out of date")
    args = parser.parse_args(argv)
    stale = 0
    for name, (chapter, build) in BLOCKS.items():
        path = DOCS / chapter
        text = path.read_text(encoding="utf-8")
        new = inject(text, name, build())
        if new is None:
            print(f"error: {chapter}: marker '{name}' not found", file=sys.stderr)
            return 2
        if new != text:
            stale += 1
            if args.check:
                print(f"{chapter}: block '{name}' is out of date")
            else:
                path.write_text(new, encoding="utf-8")
                print(f"{chapter}: block '{name}' updated")
    return 1 if args.check and stale else 0


if __name__ == "__main__":
    sys.exit(main())
