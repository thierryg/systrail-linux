"""Tests of load-and-start-systrail.sh (installed as systrail-start).

The launcher runs in a fake ``$HOME`` holding a fake installation (a recording ``systrail``
command and a fake virtual environment interpreter whose answers are driven by environment
variables), with stub commands first in ``PATH`` for everything that touches the session:
``setsid``, ``sg``, ``gnome-shell``, ``gnome-extensions``, ``gdbus``, ``pgrep``, ``sudo``,
``modprobe`` and ``id``. Nothing of the real desktop session is ever executed.
"""

from __future__ import annotations

import shutil
import stat
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import pytest

from systrail.i18n import LOCALES_DIR, Translator

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "load-and-start-systrail.sh"
BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")

STUBS = ["setsid", "sg", "gnome-shell", "gdbus", "sudo", "modprobe", "nohup", "pkill"]

#: Fake venv interpreter: import check, Qt check and the single-instance ping.
FAKE_PYTHON = """#!/bin/sh
echo "python $*" >> "{calls}"
case "$*" in
  *send_command*) [ "${{FAKE_RUNNING:-0}}" = 1 ] ;;
  *QApplication*) [ -z "${{FAKE_QT_FAIL:-}}" ] || {{ echo "ImportError: libGL.so.1" >&2; exit 1; }} ;;
  *"import systrail, systrail.cli"*) [ -z "${{FAKE_IMPORT_FAIL:-}}" ] || {{ echo "ModuleNotFoundError" >&2; exit 1; }} ;;
esac
"""


class Env:
    """Fake home with an installation, stub commands and a call log."""

    def __init__(self, tmp: Path, installed: bool = True) -> None:
        self.tmp = tmp
        self.home = tmp / "home"
        self.bin = tmp / "bin"
        self.calls = tmp / "calls.log"
        self.root = tmp / "root"
        for d in (self.home, self.bin, self.root):
            d.mkdir()
        for name in STUBS:
            self.stub(name, f'echo "{name} $*" >> "{self.calls}"\nexit 0\n')
        self.stub("pgrep", f'echo "pgrep $*" >> "{self.calls}"\n'
                           '[ -n "${FAKE_PIDS:-}" ] || exit 1\necho "$FAKE_PIDS"\n')
        self.stub("gnome-extensions",
                  f'echo "gnome-extensions $*" >> "{self.calls}"\n'
                  'if [ "$1" = info ]; then\n'
                  '  [ -n "${FAKE_GNOME_EXT_STATE:-}" ] || exit 2\n'
                  '  echo "  State: $FAKE_GNOME_EXT_STATE"\n'
                  'fi\nexit 0\n')
        self.stub("id", 'if [ "$1" = "-nG" ]; then\n'
                        '  if [ -n "$2" ]; then echo "${FAKE_DB_GROUPS:-users}"; '
                        'else echo "${FAKE_GROUPS:-users}"; fi\n'
                        'else exec /usr/bin/id "$@"; fi\n')
        if installed:
            self.install()

    def stub(self, name: str, body: str, folder: Optional[Path] = None) -> Path:
        path = (folder or self.bin) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("#!/bin/sh\n" + body if not body.startswith("#!") else body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
        return path

    @property
    def venv(self) -> Path:
        return self.home / ".local/share/systrail/venv"

    def install(self) -> None:
        self.stub("python", FAKE_PYTHON.format(calls=self.calls), self.venv / "bin")
        self.stub("systrail", f'echo "systrail $*" >> "{self.calls}"\n', self.home / ".local/bin")

    def environ(self, extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        env = {"HOME": str(self.home), "PATH": f"{self.bin}:/usr/bin:/bin", "LANG": "C.UTF-8",
               "TERM": "dumb", "DISPLAY": ":0", "XDG_SESSION_TYPE": "x11",
               "XDG_CURRENT_DESKTOP": "GNOME", "XDG_RUNTIME_DIR": str(self.tmp / "run"),
               "SYSTRAIL_ROOT": str(self.root), "SYSTRAIL_START_CHECK_DELAY": "0",
               "SYSTRAIL_GNOME_RELOAD_DELAY": "0", "SYSTRAIL_GNOME_RELOAD_TIMEOUT": "2"}
        env.update(extra or {})
        return env

    def run(self, *args: str, extra: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
        return subprocess.run([BASH, str(LAUNCHER), *args], env=self.environ(extra),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)

    def source(self, snippet: str, extra: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
        script = f"source '{LAUNCHER}'; LANG_ARGS=(); locate_installation; SESSION=x11; {snippet}"
        return subprocess.run([BASH, "-c", script], env=self.environ(extra), capture_output=True,
                              text=True, timeout=60)

    def recorded(self) -> List[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def extension(self) -> None:
        (self.home / ".local/share/gnome-shell/extensions/systrail@systrail.local").mkdir(parents=True)


@pytest.fixture
def env(tmp_path) -> Env:
    return Env(tmp_path)


def dry(result: subprocess.CompletedProcess) -> List[str]:
    return [line[len("[dry-run] "):] for line in result.stdout.splitlines()
            if line.startswith("[dry-run] ")]


def session_calls(env: Env) -> List[str]:
    """Calls that would act on the session (must never happen in a dry run)."""
    return [c for c in env.recorded() if c.startswith(("setsid", "sg ", "gnome-shell", "sudo",
                                                       "modprobe", "systrail "))
            or c.startswith("gnome-extensions enable")]


# --- static checks ---------------------------------------------------------------------------------
def test_syntax_strict_mode_and_executable():
    assert subprocess.run([BASH, "-n", str(LAUNCHER)]).returncode == 0
    assert LAUNCHER.stat().st_mode & stat.S_IXUSR
    assert "set -Eeuo pipefail" in LAUNCHER.read_text()


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_shellcheck_clean():
    result = subprocess.run(["shellcheck", "-x", str(LAUNCHER)], cwd=ROOT, capture_output=True, text=True)
    assert result.returncode == 0, result.stdout


def test_help_and_bad_options(env):
    result = env.run("--help")
    assert result.returncode == 0 and "--restart" in result.stdout and "systrail-start" in result.stdout
    assert env.run("--bogus").returncode == 2
    assert env.run("--language", "xx").returncode == 2


# --- steps 1-3 ---------------------------------------------------------------------------------------
def test_not_installed_gives_the_install_hint(tmp_path):
    env = Env(tmp_path, installed=False)
    result = env.run("--dry-run")
    assert result.returncode == 1
    assert "not installed" in result.stderr and "./install.sh" in result.stdout


def test_installation_found_through_the_manifest_prefix(env, tmp_path):
    prefix = tmp_path / "opt"
    (prefix / "bin").mkdir(parents=True)
    env.stub("systrail", f'echo "systrail $*" >> "{env.calls}"\n', prefix / "bin")
    env.stub("python", FAKE_PYTHON.format(calls=env.calls), prefix / "share/systrail/venv/bin")
    manifest = env.home / ".local/share/systrail/install-manifest"
    manifest.parent.mkdir(parents=True, exist_ok=True)
    manifest.write_text(f"# SysTrail install manifest v1\n# mode: user prefix={prefix}\n")
    result = env.run("--dry-run")
    assert result.returncode == 0, result.stderr
    assert any(str(prefix / "bin/systrail") in line for line in dry(result))


def test_broken_import_is_reported(env):
    result = env.run("--dry-run", extra={"FAKE_IMPORT_FAIL": "1"})
    assert result.returncode == 1
    assert "cannot be imported" in result.stderr and "install.sh again" in result.stdout


def test_broken_qt_is_reported_with_the_libraries(env):
    result = env.run("--dry-run", extra={"FAKE_QT_FAIL": "1"})
    assert result.returncode == 1
    assert "no working Qt binding" in result.stderr and "libGL.so.1" in result.stderr
    assert "libgl1" in result.stdout and "mesa-libGL" in result.stdout
    assert session_calls(env) == []


def test_no_graphical_session_is_refused(env):
    result = env.run("--dry-run", extra={"DISPLAY": "", "WAYLAND_DISPLAY": ""})
    assert result.returncode == 1 and "no graphical session" in result.stderr


# --- step 4: GNOME ---------------------------------------------------------------------------------------
def test_x11_extension_not_loaded_plans_a_shell_reload(env):
    env.extension()
    result = env.run("--dry-run")
    lines = dry(result)
    assert result.returncode == 0, result.stderr
    reload_at = lines.index("setsid gnome-shell --replace >/dev/null 2>&1 </dev/null &")
    start_at = next(i for i, line in enumerate(lines) if line.startswith("setsid -f "))
    assert reload_at < start_at
    assert "gnome-extensions enable systrail@systrail.local" in lines
    assert "gnome-extensions enable appindicatorsupport@rgcjonas.gmail.com" in lines
    assert session_calls(env) == []


def test_wayland_only_prints_the_logout_note(env):
    env.extension()
    result = env.run("--dry-run", extra={"XDG_SESSION_TYPE": "wayland", "WAYLAND_DISPLAY": "w-0"})
    assert not any("--replace" in line for line in dry(result))
    assert "log out and back in" in result.stdout


def test_no_shell_reload_option(env):
    env.extension()
    result = env.run("--dry-run", "--no-shell-reload")
    assert not any("--replace" in line for line in dry(result))
    assert "--no-shell-reload" in result.stdout and "Alt+F2" in result.stdout


def test_active_extension_needs_nothing(env):
    env.extension()
    result = env.run("--dry-run", extra={"FAKE_GNOME_EXT_STATE": "ACTIVE"})
    assert "already active" in result.stdout
    assert not any("--replace" in line or "gnome-extensions enable" in line for line in dry(result))


def test_no_extension_or_other_desktop_skips_the_step(env):
    result = env.run("--dry-run")
    assert not any("gnome" in line for line in dry(result))
    env.extension()
    result = env.run("--dry-run", extra={"XDG_CURRENT_DESKTOP": "KDE"})
    assert not any("gnome" in line for line in dry(result))


def test_real_reload_waits_for_the_bus_and_enables(env):
    env.extension()
    result = env.source("reload_gnome_shell && echo RELOADED", extra={"FAKE_GNOME_EXT_STATE": "ACTIVE"})
    assert "RELOADED" in result.stdout, result.stderr
    calls = env.recorded()
    assert "setsid gnome-shell --replace" in calls
    assert any(c.startswith("gdbus call --session --dest org.gnome.Shell") for c in calls)
    assert "gnome-extensions enable systrail@systrail.local" in calls


def test_real_reload_timeout_falls_back_to_the_note(env):
    env.extension()
    env.stub("gdbus", "exit 1\n")
    result = env.source("load_gnome_extension")
    assert "could not reload GNOME Shell" in result.stderr and "Alt+F2" in result.stdout


def test_known_but_disabled_extension_is_only_enabled(env):
    env.extension()
    env.stub("gnome-extensions", f'echo "gnome-extensions $*" >> "{env.calls}"\n'
                                 'if [ "$1" = info ]; then\n'
                                 '  if [ -f "{flag}" ]; then echo "State: ACTIVE"; else echo "State: INACTIVE"; fi\n'
                                 'fi\n'
                                 'if [ "$1" = enable ]; then touch "{flag}"; fi\n'
                                 .replace("{flag}", str(env.tmp / "enabled")))
    result = env.source("load_gnome_extension")
    assert "enabled" in result.stdout
    assert not any("--replace" in c for c in env.recorded())


# --- step 5: drivetemp -------------------------------------------------------------------------------------
def make_drivetemp_conf(env: Env) -> None:
    conf = env.root / "etc/modules-load.d/systrail-drivetemp.conf"
    conf.parent.mkdir(parents=True)
    conf.write_text("drivetemp\n")


def test_drivetemp_configured_but_not_loaded_hint(env):
    make_drivetemp_conf(env)
    result = env.run("--dry-run")
    assert "sudo modprobe drivetemp" in result.stdout
    assert not any("modprobe" in line for line in dry(result))


def test_drivetemp_with_sudo_option(env):
    make_drivetemp_conf(env)
    assert "sudo modprobe drivetemp" in dry(env.run("--dry-run", "--sudo"))


def test_drivetemp_loaded_needs_nothing(env):
    make_drivetemp_conf(env)
    (env.root / "sys/module/drivetemp").mkdir(parents=True)
    assert "modprobe" not in env.run("--dry-run").stdout


# --- step 6: running instance --------------------------------------------------------------------------------
def test_already_running_opens_the_dashboard(env):
    result = env.run("--dry-run", extra={"FAKE_RUNNING": "1"})
    assert result.returncode == 0
    assert "already running" in result.stdout
    assert f"{env.home}/.local/bin/systrail dashboard" in dry(result)
    assert not any(line.startswith(("setsid -f", "sg ")) for line in dry(result))


def test_already_running_quiet_does_nothing(env):
    result = env.run("--dry-run", "--quiet", extra={"FAKE_RUNNING": "1"})
    assert not any("dashboard" in line or line.startswith("setsid -f") for line in dry(result))


def test_already_running_settings_option(env):
    result = env.run("--dry-run", "--settings", extra={"FAKE_RUNNING": "1"})
    assert f"{env.home}/.local/bin/systrail settings" in dry(result)


def test_restart_stops_then_starts(env):
    result = env.run("--dry-run", "--restart", extra={"FAKE_RUNNING": "1", "FAKE_PIDS": "4242\n4243"})
    lines = dry(result)
    kill = lines.index("kill -TERM 4242 4243")
    start = next(i for i, line in enumerate(lines) if line.startswith("setsid -f"))
    assert kill < start
    assert any(c.startswith("pgrep -u ") and "venv/bin/python" in c for c in env.recorded())


# --- step 7: start ---------------------------------------------------------------------------------------------
def test_direct_start_detached_with_log_rotation(env):
    log = env.home / ".local/state/systrail/systrail.log"
    log.parent.mkdir(parents=True)
    log.write_text("previous run\n")
    lines = dry(env.run("--dry-run"))
    assert f"mv -f -- {log} {log}.1" in lines
    assert any(line.startswith(f"setsid -f {env.home}/.local/bin/systrail run >>{log}") for line in lines)
    assert "check that SysTrail still runs after 3 s" in lines or any("still runs" in l for l in lines)


def test_group_granted_but_not_effective_uses_sg(env):
    result = env.run("--dry-run", extra={"FAKE_DB_GROUPS": "users systrail"})
    sg = [line for line in dry(result) if line.startswith("sg systrail -c ")]
    assert sg and "setsid -f" in sg[0] and "systrail run" in sg[0]
    assert "RAPL counters are readable now" in result.stdout


def test_group_effective_starts_directly(env):
    result = env.run("--dry-run", extra={"FAKE_DB_GROUPS": "users systrail",
                                         "FAKE_GROUPS": "users systrail"})
    assert not any(line.startswith("sg ") for line in dry(result))
    assert any(line.startswith("setsid -f") for line in dry(result))


def test_foreground_option(env):
    lines = dry(env.run("--dry-run", "--foreground"))
    assert f"{env.home}/.local/bin/systrail run" in lines
    assert not any(line.startswith("setsid -f") for line in lines)


def test_language_option_is_a_session_override(env):
    result = env.run("--dry-run", "--language", "fr", "--dashboard")
    lines = dry(result)
    assert any(line.startswith(f"setsid -f {env.home}/.local/bin/systrail --lang fr run") for line in lines)
    assert f"{env.home}/.local/bin/systrail --lang fr dashboard" in lines
    assert Translator(LOCALES_DIR, "fr").tr("Starting SysTrail") in result.stdout


def test_messages_follow_the_configured_language(env):
    config = env.home / ".config/systrail/config.json"
    config.parent.mkdir(parents=True)
    config.write_text('{"language": "de"}')
    result = env.run("--dry-run")
    assert Translator(LOCALES_DIR, "de").tr("Starting SysTrail") in result.stdout


def test_dry_run_executes_nothing(env):
    env.extension()
    make_drivetemp_conf(env)
    result = env.run("--dry-run", "--restart", extra={"FAKE_DB_GROUPS": "users systrail",
                                                     "FAKE_RUNNING": "1", "FAKE_PIDS": "1"})
    assert result.returncode == 0, result.stderr
    assert session_calls(env) == []
    assert not (env.home / ".local/state").exists()


# Real (non dry-run) start paths, with stubs only.
def test_real_start_through_sg_and_liveness(env):
    result = env.source("start_tray", extra={"FAKE_DB_GROUPS": "users systrail", "FAKE_RUNNING": "1"})
    assert result.returncode == 0, result.stderr
    calls = env.recorded()
    assert any(c.startswith("sg systrail -c setsid -f ") for c in calls), calls
    assert "SysTrail started" in result.stdout and "next login" in result.stdout


def test_real_sg_failure_falls_back(env):
    env.stub("sg", f'echo "sg $*" >> "{env.calls}"\nexit 1\n')
    result = env.source("start_tray", extra={"FAKE_DB_GROUPS": "users systrail", "FAKE_RUNNING": "1"})
    calls = env.recorded()
    assert any(c.startswith("sg ") for c in calls) and any(c.startswith("setsid -f") for c in calls)
    assert "sg failed" in result.stderr


def test_real_start_that_dies_shows_the_log(env):
    log = env.home / ".local/state/systrail/systrail.log"
    log.parent.mkdir(parents=True)
    log.write_text("Traceback: boom\n")
    env.stub("setsid", f'echo "Traceback: boom" >> "{log}"\n')
    result = env.source("start_tray")
    assert result.returncode == 1
    assert "exited right after starting" in result.stderr and "boom" in result.stderr
    assert (log.parent / "systrail.log.1").exists()                 # previous log kept


def test_quiet_mode_writes_to_the_launcher_log(env):
    result = env.run("--quiet", extra={"FAKE_RUNNING": "1"})
    assert result.returncode == 0
    assert result.stdout == "" and result.stderr == ""
    assert "already running" in (env.home / ".local/state/systrail/launcher.log").read_text()


# --- integration with the installer ----------------------------------------------------------------------------
def test_autostart_entry_execs_the_launcher_with_fallback():
    text = (ROOT / "packaging" / "systrail-autostart.desktop.in").read_text()
    exec_line = next(line for line in text.splitlines() if line.startswith("Exec="))
    assert "@BINDIR@/systrail-start --quiet" in exec_line
    assert "exec @BINDIR@/systrail run" in exec_line
    assert "'" not in exec_line                     # desktop entries quote with double quotes only


def test_installer_plans_the_launcher_from_the_source_tree():
    text = (ROOT / "install.sh").read_text()
    assert '"${SOURCE_DIR}/load-and-start-systrail.sh" "${args[@]}"' in text
    assert "setsid gnome-shell" not in text                          # one source of truth
