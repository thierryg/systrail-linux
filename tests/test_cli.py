"""Tests of the command-line interface (parser and Qt-free commands)."""

from __future__ import annotations

import json
import sys
import types

import pytest

from systrail import __version__, cli
from systrail.config.store import ConfigStore
from systrail.core.model import Sample
from systrail.errors import SysTrailError


class QtUnavailableError(SysTrailError):
    """Stand-in for systrail.ui.qt.QtUnavailableError (importing it would need Qt)."""


@pytest.fixture
def cfg(tmp_path):
    return str(tmp_path / "config.json")


@pytest.fixture(autouse=True)
def no_running_instance(monkeypatch):
    """Never talk to a SysTrail tray that may run on the test machine."""
    from systrail.ui import ipc
    sent = []
    monkeypatch.setattr(ipc, "send_command", lambda command, *a, **k: sent.append(command)
                        or False)
    return sent


def run(capsys, *argv):
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_version(capsys):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--version"])
    assert exc.value.code == 0 and __version__ in capsys.readouterr().out


def test_help_lists_every_command(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = capsys.readouterr().out
    for command in ("run", "dashboard", "settings", "inventory", "metrics", "logs", "config",
                    "wizard", "doctor"):
        assert command in out


def test_config_path(capsys, cfg):
    assert run(capsys, "--config", cfg, "config", "path")[1].strip() == cfg


def test_config_show_is_json(capsys, cfg):
    code, out, _ = run(capsys, "--config", cfg, "config", "show")
    assert code == 0 and json.loads(out)["interval_s"] == 2.0


@pytest.mark.parametrize("key,expected", [
    ("interval_s", "2.0"), ("beep.enabled", "true"), ("metrics.cpu.usage.color", "#3b82f6"),
    ("metrics.cpu.usage.threshold.value", "90.0"), ("tray.indicators.0.id", "cpu"),
])
def test_config_get(capsys, cfg, key, expected):
    code, out, _ = run(capsys, "--config", cfg, "config", "get", key)
    assert code == 0 and out.strip() == expected


def test_config_set_and_persist(capsys, cfg):
    assert run(capsys, "--config", cfg, "config", "set", "beep.enabled", "false")[0] == 0
    assert run(capsys, "--config", cfg, "config", "set", "metrics.cpu.usage.color", "#ff0000")[0] == 0
    assert run(capsys, "--config", cfg, "config", "set", "language", "fr")[0] == 0
    loaded = ConfigStore(cfg).load()
    assert loaded.beep.enabled is False and loaded.metric("cpu.usage").color == "#ff0000"
    assert loaded.language == "fr"


@pytest.mark.parametrize("argv,fragment", [
    (["set", "interval_s", "-3"], "interval_s"),
    (["set", "metrics.cpu.usage.color", "red"], "color"),
    (["set", "no.such.key", "1"], "no.such.key"),
    (["get", "nothing"], "nothing"),
    (["get"], "beep.enabled"),
    (["set", "beep.enabled"], ""),
])
def test_config_errors_are_usage_errors(capsys, cfg, argv, fragment):
    code, _, err = run(capsys, "--config", cfg, "config", *argv)
    assert code == cli.EXIT_USAGE and fragment in err
    assert not ConfigStore(cfg).exists()


def test_config_reset(capsys, cfg):
    run(capsys, "--config", cfg, "config", "set", "interval_s", "5")
    code, out, _ = run(capsys, "--config", cfg, "config", "reset")
    assert code == 0 and ConfigStore(cfg).load().interval_s == 2.0


def test_language_option_translates_messages(capsys, cfg, monkeypatch):
    import systrail.i18n as i18n
    monkeypatch.setattr(i18n._translator, "_catalogs",
                        {"en": {}, "fr": {"Unknown setting: {key}": "Réglage inconnu : {key}"}})
    code, _, err = run(capsys, "--config", cfg, "--lang", "fr", "config", "get", "zz")
    i18n.set_language("en")
    assert code == 2 and "Réglage inconnu : zz" in err


def test_unknown_metric_in_metrics_command(capsys, cfg):
    code, _, err = run(capsys, "--config", cfg, "metrics", "nope.metric")
    assert code == cli.EXIT_USAGE and "nope.metric" in err


def test_parse_value():
    assert cli._parse_value("true") is True and cli._parse_value("5") == 5
    assert cli._parse_value("#fff") == "#fff" and cli._parse_value("[1]") == [1]


def test_split_metric_path():
    assert cli._split_metric_path("metrics.cpu.usage.color") == ["metrics", "cpu.usage", "color"]
    assert cli._split_metric_path("beep.volume") == ["beep", "volume"]


def test_table_alignment():
    text = cli._table([["a", "bb"], ["ccc", "d"]], ["H1", "H2"])
    lines = text.splitlines()
    assert lines[0].startswith("H1 ") and lines[1].startswith("---") and len(lines) == 4


def test_table_handles_wide_characters():
    lines = cli._table([["値", "x"]], ["ab", "c"]).splitlines()
    column = lambda text, ch: cli._width(text[:text.index(ch)])  # noqa: E731
    assert column(lines[0], "c") == column(lines[2], "x") == 4



# --- config set/reset notify the running tray ----------------------------------------------------
def test_config_set_and_reset_notify_running_instance(capsys, cfg, no_running_instance):
    run(capsys, "--config", cfg, "config", "set", "interval_s", "5")
    run(capsys, "--config", cfg, "config", "reset")
    assert no_running_instance == ["reload-config", "reload-config"]


def test_config_get_does_not_notify(capsys, cfg, no_running_instance):
    run(capsys, "--config", cfg, "config", "get", "interval_s")
    run(capsys, "--config", cfg, "config", "set", "interval_s", "-1")      # rejected
    assert no_running_instance == []


def test_notify_running_instance_survives_errors(monkeypatch):
    from systrail.ui import ipc

    def broken(command, *args, **kwargs):
        raise OSError("socket trouble")

    monkeypatch.setattr(ipc, "send_command", broken)
    assert cli._notify_running_instance() is False
    monkeypatch.setattr(ipc, "send_command", lambda command, *a, **k: True)
    assert cli._notify_running_instance() is True


# --- metrics ------------------------------------------------------------------------------------
class FakeEngine:
    def __init__(self, keys):
        self.keys = keys
        self.polls = 0

    def poll_once(self):
        self.polls += 1
        return {"cpu.usage": Sample("cpu.usage", 97.0, 1000.0, {"cpu0": 97.0}),
                "memory.usage": Sample("memory.usage", 40.0, 1000.0)}


@pytest.fixture
def fake_engine(monkeypatch):
    engines = []

    def build(keys):
        engines.append(FakeEngine(keys))
        return engines[-1]

    monkeypatch.setattr(cli, "_build_engine", build)
    monkeypatch.setattr(cli.time, "sleep", lambda s: None)
    return engines


def test_metrics_table_marks_breached_thresholds(capsys, cfg, fake_engine):
    run(capsys, "--config", cfg, "config", "set", "metrics.cpu.usage.threshold.enabled", "true")
    code, out, _ = run(capsys, "--config", cfg, "metrics")
    assert code == 0 and fake_engine[-1].polls == 2           # rates need two readings
    lines = out.splitlines()
    assert lines[0].split()[:2] == ["Key", "Metric"]
    cpu = next(line for line in lines if line.startswith("cpu.usage"))
    mem = next(line for line in lines if line.startswith("memory.usage"))
    assert "97 %" in cpu and "> 90 %" in cpu and cpu.rstrip().endswith("!")
    assert not mem.rstrip().endswith("!")


def test_metrics_json_and_selected_keys(capsys, cfg, fake_engine):
    code, out, _ = run(capsys, "--config", cfg, "metrics", "--json", "cpu.usage")
    assert code == 0 and fake_engine[-1].keys == ["cpu.usage"]
    payload = json.loads(out)
    assert payload["cpu.usage"] == {"value": 97.0, "timestamp": 1000.0,
                                    "details": {"cpu0": 97.0}}


def test_metrics_watch_until_interrupted(capsys, cfg, monkeypatch, fake_engine):
    calls = []

    def sleep(seconds):
        calls.append(seconds)
        if len(calls) >= 3:
            raise KeyboardInterrupt

    monkeypatch.setattr(cli.time, "sleep", sleep)
    code, out, _ = run(capsys, "--config", cfg, "metrics", "--watch", "-i", "0.5")
    assert code == cli.EXIT_INTERRUPTED and calls == [0.5, 0.5, 0.5]
    assert out.count("\033[H\033[2J") == 2


# --- logs ---------------------------------------------------------------------------------------
def make_record(ts, source, priority, message, pid=None):
    from systrail.logs.model import LogRecord
    return LogRecord(ts, source, priority, "kernel" if source == "kernel" else "sshd", message,
                     pid)


class FakeSource:
    def __init__(self, name, records):
        self.name = name
        self.records = records

    def backlog(self, lines):
        return self.records[-lines:]


@pytest.fixture
def fake_logs(monkeypatch):
    import systrail.logs as logs_pkg
    from systrail.logs.factory import SourceList
    seen = {}

    def create(config):
        seen["config"] = config
        sources = []
        if config.kernel:
            sources.append(FakeSource("kernel", [make_record(10, "kernel", 3, "disk error"),
                                                 make_record(30, "kernel", 7, "debug noise")]))
        if config.syslog:
            sources.append(FakeSource("syslog", [make_record(20, "syslog", 6, "login", 42)]))
        return SourceList(sources, ["journal: permission denied"])

    monkeypatch.setattr(logs_pkg, "create_log_sources", create)
    return seen


def test_logs_backlog_sorted_and_filtered(capsys, cfg, fake_logs):
    code, out, err = run(capsys, "--config", cfg, "logs", "-p", "6")
    assert code == 0 and "journal: permission denied" in err
    lines = out.splitlines()
    assert len(lines) == 2                                   # priority 7 filtered out
    assert "disk error" in lines[0] and "sshd[42]: login" in lines[1]
    assert " kernel " in lines[0] and " err " in lines[0]


def test_logs_kernel_only_and_line_limit(capsys, cfg, fake_logs):
    code, out, _ = run(capsys, "--config", cfg, "logs", "-k", "-n", "1")
    assert code == 0 and fake_logs["config"].syslog is False
    assert out.splitlines() == [line for line in out.splitlines() if "debug noise" in line]


def test_logs_syslog_only(capsys, cfg, fake_logs):
    run(capsys, "--config", cfg, "logs", "-s")
    assert fake_logs["config"].kernel is False


def test_logs_without_source_is_an_error(capsys, cfg, monkeypatch):
    import systrail.logs as logs_pkg
    from systrail.logs.factory import SourceList
    monkeypatch.setattr(logs_pkg, "create_log_sources", lambda config: SourceList([], []))
    code, _, err = run(capsys, "--config", cfg, "logs")
    assert code == cli.EXIT_ERROR and "No readable log source." in err


def test_logs_follow_starts_and_stops_follower(capsys, cfg, monkeypatch, fake_logs):
    import systrail.logs as logs_pkg
    followers = []

    class FakeFollower:
        def __init__(self, sources, on_record, on_error=None, backlog=0):
            self.sources, self.on_record, self.on_error = sources, on_record, on_error
            self.backlog = backlog
            self.stopped = False
            followers.append(self)

        def start(self):
            self.on_record(make_record(40, "kernel", 2, "followed line"))
            self.on_error("journal", "gone")

        def stop(self):
            self.stopped = True

    def sleep(seconds):
        raise KeyboardInterrupt

    monkeypatch.setattr(logs_pkg, "LogFollower", FakeFollower)
    monkeypatch.setattr(cli.time, "sleep", sleep)
    code, out, err = run(capsys, "--config", cfg, "logs", "-f", "-n", "5")
    assert code == cli.EXIT_INTERRUPTED
    assert followers[0].stopped and followers[0].backlog == 5
    assert "followed line" in out and "journal: gone" in err


# --- windows and the tray -------------------------------------------------------------------------
@pytest.fixture
def fake_tray(monkeypatch):
    calls = []
    module = types.ModuleType("systrail.ui.app")

    def run_tray(store, argv=None, open_window=None, language=None):
        calls.append({"store": store, "argv": argv, "window": open_window,
                      "language": language})
        return 0

    module.run_tray = run_tray
    monkeypatch.setitem(sys.modules, "systrail.ui.app", module)
    return calls


@pytest.mark.parametrize("argv, window", [
    ([], None), (["run"], None), (["dashboard"], "dashboard"), (["settings"], "settings"),
    (["inventory", "--window"], "inventory"), (["logs", "--window"], "logs"),
])
def test_window_commands_start_or_forward_to_the_tray(capsys, cfg, fake_tray, argv, window):
    code, _, _ = run(capsys, "--config", cfg, *argv)
    assert code == 0 and fake_tray[-1]["window"] == window
    assert str(fake_tray[-1]["store"].path) == cfg
    assert fake_tray[-1]["language"] is None


def test_lang_is_passed_to_the_tray_as_session_override(capsys, cfg, fake_tray):
    import systrail.i18n as i18n
    try:
        run(capsys, "--config", cfg, "--lang", "fr", "run")
    finally:
        i18n.set_language("en")
    assert fake_tray[-1]["language"] == "fr"
    assert not ConfigStore(cfg).exists()                    # not saved


def test_run_forwards_qt_arguments(capsys, cfg, fake_tray):
    run(capsys, "--config", cfg, "run", "-platform", "offscreen")
    assert fake_tray[-1]["argv"][1:] == ["-platform", "offscreen"]


def test_run_without_qt_explains(capsys, cfg, monkeypatch):
    module = types.ModuleType("systrail.ui.app")

    def __getattr__(name):
        raise QtUnavailableError("no Qt binding found")

    module.__getattr__ = __getattr__
    monkeypatch.setitem(sys.modules, "systrail.ui.app", module)
    for argv in (["run"], ["dashboard"], ["inventory", "--window"]):
        code, _, err = run(capsys, "--config", cfg, *argv)
        assert code == cli.EXIT_ERROR
        assert "no Qt binding found" in err and "PySide6" in err


# --- inventory ------------------------------------------------------------------------------------
@pytest.fixture
def fake_inventory(monkeypatch):
    import systrail.inventory as inventory_pkg
    from systrail.inventory.node import InventoryNode
    root = InventoryNode("Computer")
    monkeypatch.setattr(inventory_pkg, "collect_inventory", lambda: root)
    return root


@pytest.mark.parametrize("fmt", ["text", "json", "markdown", "html"])
def test_inventory_to_file(capsys, cfg, tmp_path, fake_inventory, fmt):
    output = tmp_path / f"inv.{fmt}"
    code, out, _ = run(capsys, "--config", cfg, "inventory", "-f", fmt, "-o", str(output))
    assert code == 0 and out == ""
    text = output.read_text(encoding="utf-8")
    assert text.endswith("\n") and "Computer" in text
    if fmt == "json":
        json.loads(text)


def test_inventory_to_stdout(capsys, cfg, fake_inventory):
    code, out, _ = run(capsys, "--config", cfg, "inventory", "-o", "-")
    assert code == 0 and "Computer" in out


def test_inventory_unwritable_output_is_an_error(capsys, cfg, tmp_path, fake_inventory):
    code, _, err = run(capsys, "--config", cfg, "inventory", "-o",
                       str(tmp_path / "missing" / "dir" / "inv.txt"))
    assert code == cli.EXIT_ERROR and "error" in err


# --- doctor ---------------------------------------------------------------------------------------
@pytest.fixture
def probes(monkeypatch):
    """Healthy environment; tests break one probe at a time through the returned dict."""
    import systrail.alerting as alerting_pkg
    import systrail.collectors.base as collectors_base
    import systrail.logs as logs_pkg
    import systrail.platform as platform_pkg
    from systrail.logs.factory import SourceList

    state = {"tray": True, "qt": True, "collectors": True, "logs": True, "tts": True}
    info = types.SimpleNamespace(distro_name="Debian GNU/Linux 12", distro_family="debian",
                                 package_manager="apt", desktop="xfce", session_type="x11",
                                 init_system="systemd", kernel="6.1.0")
    monkeypatch.setattr(platform_pkg, "detect_platform", lambda: info)
    monkeypatch.setattr(platform_pkg, "tray_support", lambda i: types.SimpleNamespace(
        available=state["tray"], mechanism="xembed",
        advice="" if state["tray"] else "Add a tray plugin"))

    qt = types.ModuleType("systrail.ui.qt")

    def binding_info():
        if not state["qt"]:
            raise QtUnavailableError("no Qt binding found")
        return "PyQt5 5.15"

    qt.binding_info = binding_info
    monkeypatch.setitem(sys.modules, "systrail.ui.qt", qt)

    collector = types.SimpleNamespace(name="power", keys=["power.total", "power.cpu"],
                                      unavailable_reason="RAPL readable by root only")

    def build_collectors():
        if not state["collectors"]:
            raise OSError("cannot read /proc/stat")
        return [collector]

    monkeypatch.setattr(collectors_base, "build_collectors", build_collectors)
    monkeypatch.setattr(logs_pkg, "create_log_sources", lambda config: SourceList(
        [types.SimpleNamespace(name="journal")] if state["logs"] else [],
        [] if state["logs"] else ["dmesg: permission denied"]))
    monkeypatch.setattr(alerting_pkg, "available_tts_engines",
                        lambda *_a, **_k: ["piper", "espeak"] if state["tts"] else [])

    class DBusNotifier:
        pass

    monkeypatch.setattr(alerting_pkg, "create_notifier", lambda cfg: DBusNotifier())
    # Never query the real GNOME session: no GNOME line unless a test enables it.
    from systrail.platform import gnome_extension
    monkeypatch.setattr(gnome_extension, "is_gnome", lambda env=None: state.get("gnome", False))
    monkeypatch.setattr(gnome_extension, "extension_dirs", lambda env=None: [])
    monkeypatch.setattr(gnome_extension, "extension_status", lambda env=None: state["gnome_status"])
    state["gnome_status"] = gnome_extension.ExtensionStatus("", False, "", False)
    return state


def test_doctor_all_ok(capsys, cfg, probes):
    code, out, _ = run(capsys, "--config", cfg, "doctor")
    assert code == cli.EXIT_OK and "[FAIL]" not in out
    assert out.count("[ OK ]") == 7
    assert "Debian GNU/Linux 12" in out and "tray: xembed" in out and "PyQt5 5.15" in out
    assert "1 collectors, 2 metrics available" in out
    assert "RAPL readable by root only" in out
    assert "journal" in out and "piper, espeak" in out and "DBusNotifier" in out
    assert "defaults (no file yet)" in out


@pytest.mark.parametrize("broken, fragment", [
    ("tray", "Add a tray plugin"), ("qt", "no Qt binding found"),
    ("collectors", "cannot read /proc/stat"), ("logs", "dmesg: permission denied"),
    ("tts", "no text-to-speech engine"),
])
def test_doctor_reports_each_failure(capsys, cfg, probes, broken, fragment):
    probes[broken] = False
    code, out, _ = run(capsys, "--config", cfg, "doctor")
    assert code == cli.EXIT_ERROR
    fail_lines = [line for line in out.splitlines() if "[FAIL]" in line]
    assert len(fail_lines) == 1 and fragment in fail_lines[0]


def test_doctor_reports_config_warnings(capsys, cfg, probes):
    with open(cfg, "w", encoding="utf-8") as handle:
        handle.write('{"interval_s": "fast"}')
    code, out, _ = run(capsys, "--config", cfg, "doctor")
    assert code == cli.EXIT_ERROR
    assert "[FAIL] Configuration" in out and "interval_s" in out


@pytest.mark.parametrize("status, ok, fragment", [
    (("/ext", True, "ACTIVE", True), True, "heartbeat fresh"),
    (("", False, "", False), True, "not installed"),
    (("/ext", True, "ERROR", False), False, "journalctl --user -b -g systrail"),
    (("/ext", True, "ACTIVE", False), False, "no heartbeat"),
    (("/ext", False, "", False), True, "disabled"),
])
def test_doctor_gnome_extension_line(capsys, cfg, probes, status, ok, fragment):
    from systrail.platform.gnome_extension import ExtensionStatus
    probes["gnome"] = True
    probes["gnome_status"] = ExtensionStatus(*status)
    code, out, _ = run(capsys, "--config", cfg, "doctor")
    line = next(line for line in out.splitlines() if "GNOME extension" in line)
    assert fragment in line and ("[ OK ]" in line) is ok
    assert code == (cli.EXIT_OK if ok else cli.EXIT_ERROR)


# --- main error handling --------------------------------------------------------------------------
@pytest.mark.parametrize("exc, expected", [
    (BrokenPipeError(), cli.EXIT_OK), (OSError("disk full"), cli.EXIT_ERROR),
    (KeyboardInterrupt(), cli.EXIT_INTERRUPTED),
])
def test_main_maps_exceptions_to_exit_codes(capsys, cfg, monkeypatch, exc, expected):
    def boom(args):
        raise exc

    monkeypatch.setattr(cli, "cmd_doctor", boom)
    assert run(capsys, "--config", cfg, "doctor")[0] == expected


def test_wizard_command_passes_config(monkeypatch, cfg):
    from systrail import wizard
    seen = []
    monkeypatch.setattr(wizard, "main", lambda argv: seen.append(argv) or 0)
    assert cli.main(["--config", cfg, "wizard", "--non-interactive"]) == 0
    assert seen == [["--non-interactive", "--config", cfg]]


@pytest.mark.parametrize("argv, expected", [
    (["wizard", "--non-interactive", "--metrics", "cpu"],
     (["wizard"], "wizard", ["--non-interactive", "--metrics", "cpu"])),
    (["--config", "run", "dashboard", "-x"], (["--config", "run", "dashboard"], "dashboard",
                                               ["-x"])),
    (["-v", "--lang", "fr", "run"], (["-v", "--lang", "fr", "run"], "run", [])),
    (["config", "set", "run", "1"], (["config", "set", "run", "1"], None, [])),
    ([], ([], None, [])),
])
def test_split_passthrough(argv, expected):
    assert cli._split_passthrough(argv) == expected
