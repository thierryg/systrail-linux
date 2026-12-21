"""Command-line interface: ``systrail [command] [options]``.

Commands
--------
``run`` (default)   start the system tray (Qt)
``dashboard``       open the dashboard (in the running instance if there is one)
``curves``          open the tray metric curves popup (same forwarding)
``settings``        open the settings dialog (in the running instance if there is one)
``inventory``       print or export the hardware/OS map (text, json, markdown, html);
                    ``--window`` opens the inventory window instead
``metrics``         print the current metrics once, or continuously with ``--watch``
``logs``            print the kernel log / syslog, optionally following it (``-f``);
                    ``--window`` opens the log viewer window instead
``config``          show, get, set or reset settings (``systrail config set beep.enabled false``);
                    a running tray applies the change at once
``wizard``          interactive first-run setup (metrics shown in the tray, colors, alerts)
``doctor``          diagnose the environment (Qt binding, tray support, sources, TTS engines)
``applet-heartbeat`` refresh (or ``--remove``) the native panel applet heartbeat (no Qt)
``render-panel``    render the live mini panels of the state file to a PNG (XFCE genmon)

Everything except ``run``, ``dashboard``, ``settings`` and the ``--window`` options works without
Qt, over SSH or in a terminal. ``--lang`` applies to the whole session, including the tray started
by ``run``, without changing the saved ``language`` setting.
Exit codes: 0 success, 1 runtime error, 2 usage error, 130 interrupted.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import sys
import threading
import time
import unicodedata
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from systrail import APP_NAME, __version__
from systrail.config.schema import AppConfig
from systrail.config.store import ConfigStore
from systrail.core import catalog
from systrail.core.units import format_value
from systrail.errors import SysTrailError
from systrail.i18n import set_language, tr

log = logging.getLogger("systrail")

EXIT_OK, EXIT_ERROR, EXIT_USAGE, EXIT_INTERRUPTED = 0, 1, 2, 130


# --- helpers ----------------------------------------------------------------------------------
def _store(args: argparse.Namespace) -> ConfigStore:
    return ConfigStore(args.config) if getattr(args, "config", None) else ConfigStore()


def _write(text: str, output: Optional[str]) -> None:
    if output and output != "-":
        with open(output, "w", encoding="utf-8") as handle:
            handle.write(text if text.endswith("\n") else text + "\n")
    else:
        sys.stdout.write(text if text.endswith("\n") else text + "\n")


def _split_metric_path(path: str) -> List[str]:
    """Split a dotted path, keeping metric keys (``cpu.usage``) as one component."""
    parts = path.split(".")
    if len(parts) >= 3 and parts[0] == "metrics" and catalog.has_spec(f"{parts[1]}.{parts[2]}"):
        return ["metrics", f"{parts[1]}.{parts[2]}"] + parts[3:]
    return parts


def _resolve(data: Dict[str, Any], path: str):
    parts = _split_metric_path(path)
    node: Any = data
    for part in parts[:-1]:
        if isinstance(node, dict) and part in node:
            node = node[part]
        elif isinstance(node, list) and part.isdigit() and int(part) < len(node):
            node = node[int(part)]
        else:
            raise KeyError(path)
    last = parts[-1]
    if isinstance(node, dict) and last in node:
        return node, last
    if isinstance(node, list) and last.isdigit() and int(last) < len(node):
        return node, int(last)
    raise KeyError(path)


def _parse_value(text: str) -> Any:
    """Interpret a command-line value as JSON when possible (``true``, ``5``, ``[..]``)."""
    try:
        return json.loads(text)
    except ValueError:
        return text


# --- commands ---------------------------------------------------------------------------------
def _notify_running_instance() -> bool:
    """Ask a running tray to re-read its configuration file (best effort, no Qt needed).

    The tray also watches the file; the message makes the change immediate and covers file
    systems where change notifications are not delivered (NFS, sshfs).
    """
    try:
        from systrail.ui.ipc import send_command
        sent = send_command("reload-config")
    except (ImportError, OSError, ValueError) as exc:
        log.debug("cannot notify the running instance: %s", exc)
        return False
    if sent:
        log.info("running instance asked to reload its configuration")
    return sent


def cmd_run(args: argparse.Namespace, window: Optional[str] = None) -> int:
    try:
        from systrail.ui.app import run_tray
    except SysTrailError as exc:                      # QtUnavailableError
        print(tr("Cannot start the tray: {error}", error=exc), file=sys.stderr)
        print(tr("Install a Qt binding (PySide6, PyQt6 or PyQt5) or run the installer."),
              file=sys.stderr)
        return EXIT_ERROR
    return run_tray(_store(args), sys.argv[:1] + list(getattr(args, "qt_args", None) or []),
                    open_window=window, language=getattr(args, "lang", None) or None)


def cmd_inventory(args: argparse.Namespace) -> int:
    if getattr(args, "window", False):
        return cmd_run(args, window="inventory")
    from systrail.inventory import collect_inventory, export_inventory
    _write(export_inventory(collect_inventory(), args.format), args.output)
    return EXIT_OK


def _build_engine(keys: Optional[Sequence[str]]):
    from systrail.collectors.base import build_collectors
    from systrail.core.bus import EventBus
    from systrail.core.engine import MonitorEngine
    engine = MonitorEngine(build_collectors(), EventBus(), interval_s=1.0)
    engine.set_active_keys(keys)
    return engine


def _metric_rows(samples: Dict[str, Any], config: AppConfig) -> List[List[str]]:
    rows = []
    for key in catalog.keys():
        sample = samples.get(key)
        if sample is None:
            continue
        spec = catalog.get_spec(key)
        threshold = config.metric(key).threshold
        limit = (f"{threshold.comparator} {format_value(threshold.value, spec.unit)}"
                 if threshold.enabled else "")
        breached = threshold.enabled and threshold.direction.breached(sample.value, threshold.value)
        rows.append([key, tr(spec.label), format_value(sample.value, spec.unit), limit,
                     "!" if breached else ""])
    return rows


def _width(text: str) -> int:
    """Terminal display width: East Asian wide/full-width characters take two columns."""
    return sum(2 if unicodedata.east_asian_width(c) in ("W", "F") else 1 for c in text)


def _table(rows: List[List[str]], header: List[str]) -> str:
    widths = [max(_width(str(r[i])) for r in rows + [header]) for i in range(len(header))]

    def line(row: List[str]) -> str:
        return "  ".join(str(c) + " " * (w - _width(str(c))) for c, w in zip(row, widths)).rstrip()

    return "\n".join([line(header), line(["-" * w for w in widths])] + [line(r) for r in rows])


def cmd_metrics(args: argparse.Namespace) -> int:
    config = _store(args).load()
    keys = args.keys or None
    if keys:
        unknown = [k for k in keys if not catalog.has_spec(k)]
        if unknown:
            print(tr("Unknown metric: {key}", key=", ".join(unknown)), file=sys.stderr)
            return EXIT_USAGE
    engine = _build_engine(keys)
    engine.poll_once()                                   # rates need two readings
    time.sleep(args.interval)
    header = [tr("Key"), tr("Metric"), tr("Value"), tr("Threshold"), ""]
    while True:
        samples = engine.poll_once()
        if args.json:
            payload = {k: {"value": s.value, "timestamp": s.timestamp, "details": dict(s.details)}
                       for k, s in samples.items()}
            print(json.dumps(payload, ensure_ascii=False), flush=True)
        else:
            if args.watch:
                sys.stdout.write("\033[H\033[2J")
            print(_table(_metric_rows(samples, config), header), flush=True)
        if not args.watch:
            return EXIT_OK
        time.sleep(args.interval)


def cmd_logs(args: argparse.Namespace) -> int:
    if getattr(args, "window", False):
        return cmd_run(args, window="logs")
    from systrail.logs import PRIORITY_NAMES, LogFollower, create_log_sources
    config = _store(args).load()
    logs = config.logs
    if args.kernel and not args.syslog:
        logs.syslog = False
    if args.syslog and not args.kernel:
        logs.kernel = False
    setup = create_log_sources(logs)
    sources = getattr(setup, "sources", setup)
    for problem in getattr(setup, "problems", []):
        print(tr("warning: {message}", message=problem), file=sys.stderr)
    if not sources:
        print(tr("No readable log source."), file=sys.stderr)
        return EXIT_ERROR

    def show(record: Any) -> None:
        if record.priority > args.priority:
            return
        stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(record.timestamp))
        pid = f"[{record.pid}]" if record.pid else ""
        print(f"{stamp} {record.source:<6} {PRIORITY_NAMES[record.priority]:<7} "
              f"{record.identifier}{pid}: {record.message}", flush=True)

    if not args.follow:
        records = []
        for source in sources:
            records.extend(source.backlog(args.lines))
        for record in sorted(records, key=lambda r: r.timestamp)[-args.lines:]:
            show(record)
        return EXIT_OK
    lock = threading.Lock()

    def safe_show(record: Any) -> None:
        with lock:
            show(record)

    follower = LogFollower(sources, safe_show,
                           on_error=lambda name, msg: print(f"{name}: {msg}", file=sys.stderr),
                           backlog=args.lines)
    follower.start()
    try:
        while True:
            time.sleep(0.5)
    finally:
        follower.stop()


def cmd_config(args: argparse.Namespace) -> int:
    store = _store(args)
    action = args.action
    if action == "path":
        print(store.path)
        return EXIT_OK
    if action == "reset":
        store.reset()
        _notify_running_instance()
        print(tr("Configuration reset to defaults: {path}", path=store.path))
        return EXIT_OK
    config = store.load()
    for warning in config.warnings:
        print(tr("warning: {message}", message=warning), file=sys.stderr)
    data = config.to_dict()
    if action == "show":
        print(json.dumps(data, indent=2, ensure_ascii=False))
        return EXIT_OK
    if not args.key:
        print(tr("A setting name is required, e.g. beep.enabled"), file=sys.stderr)
        return EXIT_USAGE
    try:
        container, last = _resolve(data, args.key)
    except KeyError:
        print(tr("Unknown setting: {key}", key=args.key), file=sys.stderr)
        return EXIT_USAGE
    if action == "get":
        value = container[last]
        print(json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value)
        return EXIT_OK
    if args.value is None:
        print(tr("A value is required."), file=sys.stderr)
        return EXIT_USAGE
    container[last] = _parse_value(args.value)
    updated = AppConfig.from_dict(data)
    if updated.warnings:
        for warning in updated.warnings:
            print(tr("error: {message}", message=warning), file=sys.stderr)
        return EXIT_USAGE
    store.save(updated)
    _notify_running_instance()
    print(tr("{key} = {value}", key=args.key, value=args.value))
    return EXIT_OK


def cmd_wizard(args: argparse.Namespace) -> int:
    from systrail import wizard
    return wizard.main(list(args.wizard_args or []) + (["--config", args.config]
                                                       if args.config else []))


def _check(label: str, probe: Callable[[], str]) -> bool:
    try:
        detail = probe()
        print(f"  [ OK ] {label}: {detail}")
        return True
    except Exception as exc:  # noqa: BLE001 - a diagnostic reports every kind of failure
        print(f"  [FAIL] {label}: {exc}")
        return False


def cmd_doctor(args: argparse.Namespace) -> int:
    print(f"{APP_NAME} {__version__} — {tr('environment diagnosis')}")
    results = []

    def platform_probe() -> str:
        from systrail.platform import detect_platform, tray_support
        info = detect_platform()
        tray = tray_support(info)
        desc = (f"{info.distro_name} ({info.distro_family}, {info.package_manager or '?'}), "
                f"{info.desktop} on {info.session_type}, init {info.init_system}, "
                f"kernel {info.kernel}")
        if not tray.available:
            raise SysTrailError(desc + " — " + tr(tray.advice))
        return desc + f" — tray: {tray.mechanism}" + (f" ({tr(tray.advice)})" if tray.advice else "")

    def qt_probe() -> str:
        from systrail.ui.qt import binding_info
        return binding_info()

    def collectors_probe() -> str:
        from systrail.collectors.base import build_collectors
        found = build_collectors()
        keys = sum(len(c.keys) for c in found)
        text = tr("{count} collectors, {keys} metrics available", count=len(found), keys=keys)
        notes = [f"{c.name}: {tr(c.unavailable_reason)}" for c in found
                 if getattr(c, "unavailable_reason", "")]
        return text + "".join(f"\n         - {note}" for note in notes)

    def logs_probe() -> str:
        from systrail.logs import create_log_sources
        setup = create_log_sources(_store(args).load().logs)
        sources = getattr(setup, "sources", setup)
        problems = getattr(setup, "problems", [])
        if not sources:
            raise SysTrailError("; ".join(problems) or tr("No readable log source."))
        return ", ".join(s.name for s in sources) + (f" ({'; '.join(problems)})" if problems else "")

    def tts_probe() -> str:
        from systrail.alerting import available_tts_engines
        engines = available_tts_engines(cfg=_store(args).load().voice)
        if not engines:
            raise SysTrailError(tr("no text-to-speech engine (install Piper, Kokoro or espeak-ng)"))
        return ", ".join(engines)

    def notify_probe() -> str:
        from systrail.alerting import create_notifier
        return type(create_notifier(_store(args).load().notifications)).__name__

    def config_probe() -> str:
        store = _store(args)
        config = store.load()
        state = tr("found") if store.exists() else tr("defaults (no file yet)")
        if config.warnings:
            raise SysTrailError(f"{store.path}: " + "; ".join(config.warnings))
        return f"{store.path} — {state}"

    results.append(_check(tr("Platform"), platform_probe))
    results.append(_check(tr("Qt binding"), qt_probe))
    results.append(_check(tr("Collectors"), collectors_probe))
    results.append(_check(tr("Log sources"), logs_probe))
    results.append(_check(tr("Notifications"), notify_probe))
    results.append(_check(tr("Text-to-speech"), tts_probe))
    results.append(_check(tr("Configuration"), config_probe))
    from systrail.platform import gnome_extension
    if gnome_extension.is_gnome() or any(os.path.isdir(d) for d in gnome_extension.extension_dirs()):
        results.append(_check(tr("GNOME extension"), lambda: gnome_extension.describe(
            gnome_extension.extension_status())))
    return EXIT_OK if all(results) else EXIT_ERROR


def cmd_applet_heartbeat(args: argparse.Namespace) -> int:
    """Write the heartbeat of a native panel applet (Plasma widget, scripts); no Qt needed."""
    from systrail.ui.heartbeat import (HeartbeatError, remove_heartbeat, valid_applet_name,
                                       write_heartbeat)
    if not valid_applet_name(args.name):
        print(tr("Invalid applet name: {name}", name=args.name), file=sys.stderr)
        return EXIT_USAGE
    if args.remove:
        remove_heartbeat()
        return EXIT_OK
    try:
        write_heartbeat(args.name, pid=args.pid)
    except HeartbeatError as exc:
        print(tr("error: {message}", message=exc), file=sys.stderr)
        return EXIT_ERROR
    return EXIT_OK


def cmd_render_panel(args: argparse.Namespace) -> int:
    """Render the mini panels of the state file into a PNG (offscreen Qt, no engine)."""
    import os
    import tempfile
    os.environ["QT_QPA_PLATFORM"] = "offscreen"        # headless: never touch the display
    try:
        from systrail.ui.panelstrip import render_state
        from systrail.ui.qt import QtGui
    except SysTrailError as exc:                       # QtUnavailableError
        print(tr("error: {message}", message=exc), file=sys.stderr)
        return EXIT_ERROR
    from systrail.config import paths
    state_path = args.state or str(paths.state_file())
    try:
        with open(state_path, encoding="utf-8") as handle:
            state = json.load(handle)
    except (OSError, ValueError):
        state = None                                   # not running: greyed panels
    app = QtGui.QGuiApplication.instance() or QtGui.QGuiApplication(sys.argv[:1])
    image = render_state(state, args.width, args.height)
    directory = os.path.dirname(os.path.abspath(args.output))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".panel-", suffix=".png", dir=directory)
    os.close(fd)
    try:
        if not image.save(tmp, "PNG"):
            print(tr("error: {message}", message=f"cannot write {args.output}"), file=sys.stderr)
            return EXIT_ERROR
        os.replace(tmp, args.output)                   # genmon never reads a partial image
        tmp = ""
    finally:
        if tmp and os.path.exists(tmp):
            os.unlink(tmp)
    del app
    return EXIT_OK


# --- parser -----------------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="systrail",
        description="Linux system tray monitor: hardware/OS map, live metrics with thresholds "
                    "and alerts, kernel log and syslog viewer.")
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    parser.add_argument("-v", "--verbose", action="count", default=0,
                        help="more logging (-vv for debug)")
    parser.add_argument("--config", help="configuration file (default: "
                                         "~/.config/systrail/config.json)")
    parser.add_argument("--lang", help="interface language for this session, not saved (en, fr, "
                                       "de, nl, es, pt, id, zh-Hant, ja, ru, ko)")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    run = sub.add_parser("run", help="start the system tray (default)")
    run.add_argument("qt_args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    dash = sub.add_parser("dashboard", help="open the dashboard window")
    dash.add_argument("qt_args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    curv = sub.add_parser("curves", help="open the tray metric curves popup")
    curv.add_argument("qt_args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)
    sett = sub.add_parser("settings", help="open the settings dialog (live configuration)")
    sett.add_argument("qt_args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)

    inv = sub.add_parser("inventory", help="print or export the hardware/OS map")
    inv.add_argument("-f", "--format", default="text",
                     choices=("text", "json", "markdown", "html"))
    inv.add_argument("-o", "--output", help="write to a file instead of stdout")
    inv.add_argument("--window", action="store_true",
                     help="open the inventory window (in the running tray if there is one)")

    met = sub.add_parser("metrics", help="print current metrics")
    met.add_argument("keys", nargs="*", help="metric keys (default: all available)")
    met.add_argument("-w", "--watch", action="store_true", help="refresh continuously")
    met.add_argument("-i", "--interval", type=float, default=1.0, help="seconds between polls")
    met.add_argument("--json", action="store_true", help="JSON lines output")

    lg = sub.add_parser("logs", help="print the kernel log and syslog")
    lg.add_argument("-f", "--follow", action="store_true", help="follow new lines")
    lg.add_argument("-n", "--lines", type=int, default=50, help="number of past lines")
    lg.add_argument("-k", "--kernel", action="store_true", help="kernel log only")
    lg.add_argument("-s", "--syslog", action="store_true", help="syslog only")
    lg.add_argument("-p", "--priority", type=int, default=7, choices=range(8),
                    help="maximum priority shown (0 emerg ... 7 debug)")
    lg.add_argument("--window", action="store_true",
                    help="open the log viewer window (in the running tray if there is one)")

    cfg = sub.add_parser("config", help="show or change settings")
    cfg.add_argument("action", choices=("show", "path", "get", "set", "reset"))
    cfg.add_argument("key", nargs="?", help="dotted setting name, e.g. metrics.cpu.usage.color")
    cfg.add_argument("value", nargs="?", help="new value (JSON syntax accepted)")

    wiz = sub.add_parser("wizard", help="interactive setup")
    wiz.add_argument("wizard_args", nargs=argparse.REMAINDER, help=argparse.SUPPRESS)

    sub.add_parser("doctor", help="diagnose the environment")

    beat = sub.add_parser("applet-heartbeat",
                          help="refresh the native panel applet heartbeat (hides the tray icons)")
    beat.add_argument("name", help="applet name: gnome, kde, xfce, ...")
    beat.add_argument("--pid", type=int, help="process id of the applet host (optional)")
    beat.add_argument("--remove", action="store_true", help="delete the heartbeat (applet off)")

    rp = sub.add_parser("render-panel", help="render the live mini panels to a PNG image")
    rp.add_argument("-o", "--output", required=True, help="PNG file to write")
    rp.add_argument("--width", type=int, choices=range(16, 401), metavar="W",
                    help="width of each mini panel in pixels (default: tray.applet_width)")
    rp.add_argument("--height", type=int, default=24, choices=range(12, 201), metavar="H",
                    help="height in pixels (default: 24)")
    rp.add_argument("--state", help="state file to read (default: the live state file)")
    return parser


#: Commands whose remaining arguments are passed through untouched (to Qt or to the wizard).
_PASSTHROUGH = {"run": "qt_args", "dashboard": "qt_args", "curves": "qt_args",
                "settings": "qt_args",
                "wizard": "wizard_args"}
#: Global options that take a value (needed to find the command word in ``argv``).
_VALUE_OPTIONS = ("--config", "--lang")


def _split_passthrough(argv: Sequence[str]) -> Tuple[List[str], Optional[str], List[str]]:
    """Split ``argv`` into ``(head, command, tail)`` for the pass-through commands.

    ``argparse.REMAINDER`` cannot capture a first argument that starts with ``-`` in a
    subparser (``systrail wizard --non-interactive`` would be rejected), so everything after a
    pass-through command word is removed before parsing and attached afterwards.
    """
    argv = list(argv)
    skip = False
    for index, token in enumerate(argv):
        if skip:
            skip = False
            continue
        if token in _VALUE_OPTIONS:
            skip = True
            continue
        if token == "--" or token.startswith("-"):
            continue
        if token in _PASSTHROUGH:
            return argv[:index + 1], token, argv[index + 1:]
        break
    return argv, None, []


def _setup_logging(verbosity: int) -> None:
    level = logging.WARNING if verbosity == 0 else logging.INFO if verbosity == 1 else logging.DEBUG
    logging.basicConfig(level=level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = build_parser()
    head, passthrough, tail = _split_passthrough(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(head)
    if passthrough is not None:
        setattr(args, _PASSTHROUGH[passthrough], tail)
    _setup_logging(args.verbose)
    try:
        set_language(args.lang or _store(args).load().language)
    except SysTrailError:
        set_language(args.lang or "auto")
    command = args.command or "run"
    if command == "run" and not hasattr(args, "qt_args"):
        args.qt_args = []
    handlers: Dict[str, Callable[[argparse.Namespace], int]] = {
        "run": cmd_run,
        "dashboard": lambda a: cmd_run(a, window="dashboard"),
        "curves": lambda a: cmd_run(a, window="curves"),
        "settings": lambda a: cmd_run(a, window="settings"),
        "inventory": cmd_inventory,
        "metrics": cmd_metrics,
        "logs": cmd_logs,
        "config": cmd_config,
        "wizard": cmd_wizard,
        "doctor": cmd_doctor,
        "applet-heartbeat": cmd_applet_heartbeat,
        "render-panel": cmd_render_panel,
    }
    try:
        return handlers[command](args)
    except KeyboardInterrupt:
        return EXIT_INTERRUPTED
    except BrokenPipeError:
        return EXIT_OK
    except SysTrailError as exc:
        print(tr("error: {message}", message=exc), file=sys.stderr)
        return EXIT_ERROR
    except OSError as exc:
        print(tr("error: {message}", message=exc), file=sys.stderr)
        return EXIT_ERROR


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
