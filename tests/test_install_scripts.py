"""Tests of install.sh, uninstall.sh and their shell library (scripts/lib/*.sh).

The installer always runs with ``--dry-run`` here, in a fake ``$HOME``, with a directory of fake
commands first in ``PATH``: every state-changing tool (sudo, pip, curl, apt-get, dnf, emerge,
gnome-extensions, kpackagetool, systemctl, udevadm...) is replaced by a stub that records its
invocation. The tests check the planned actions printed by the script and that nothing was
actually executed or written. The uninstaller is also run for real inside the fake ``$HOME``
(its destructive commands are stubs too) to check removal and idempotence.
"""

from __future__ import annotations

import json

import os
import shutil
import stat
import subprocess
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import pytest

ROOT = Path(__file__).resolve().parents[1]
INSTALL = ROOT / "install.sh"
UNINSTALL = ROOT / "uninstall.sh"
LIB = ROOT / "scripts" / "lib"
FIXTURES = ROOT / "tests" / "fixtures" / "install"
OS_RELEASE = FIXTURES / "os-release"
APPLETS = FIXTURES / "applets"
SCRIPTS = [INSTALL, UNINSTALL] + sorted(LIB.glob("*.sh"))

#: Commands that change the system; a dry run must never execute any of them.
MUTATING = ["sudo", "pip", "pip3", "curl", "wget", "apt-get", "apt", "dnf", "yum", "emerge",
            "gnome-extensions", "gsettings", "kpackagetool5", "kpackagetool6", "systemctl",
            "udevadm", "groupadd", "groupdel", "usermod", "gpasswd", "modprobe", "pkill",
            "setsid", "nohup", "update-desktop-database", "gtk-update-icon-cache",
            "subscription-manager", "sg", "gdbus"]

BASH = shutil.which("bash")
pytestmark = pytest.mark.skipif(BASH is None, reason="bash is required")


# --- harness ---------------------------------------------------------------------------------------
class Env:
    """A fake home, a fake root and a directory of recording stub commands."""

    def __init__(self, tmp: Path) -> None:
        self.tmp = tmp
        self.home = tmp / "home"
        self.root = tmp / "root"
        self.bin = tmp / "bin"
        self.calls = tmp / "calls.log"
        for d in (self.home, self.root, self.bin):
            d.mkdir()
        for name in MUTATING:
            self._stub(name, f'echo "{name} $*" >> "{self.calls}"\nexit 0\n')
        self._stub("gnome-shell", 'echo "GNOME Shell ${FAKE_GNOME_VERSION:-46.0}"\n')
        # id -nG: groups of the session (FAKE_GROUPS) and, with a user name, of the group
        # database (FAKE_DB_GROUPS), so that the real machine's groups never leak in.
        self._stub("id", 'if [ "$1" = "-nG" ]; then\n'
                         '  if [ -n "$2" ]; then echo "${FAKE_DB_GROUPS:-users}"; '
                         'else echo "${FAKE_GROUPS:-users}"; fi\n'
                         'else exec /usr/bin/id "$@"; fi\n')
        # gnome-extensions: records the call; "info" reports FAKE_GNOME_EXT_STATE when set
        # (else fails like an extension unknown to the running shell).
        self._stub("gnome-extensions",
                   f'echo "gnome-extensions $*" >> "{self.calls}"\n'
                   'if [ "$1" = info ]; then\n'
                   '  [ -n "${FAKE_GNOME_EXT_STATE:-}" ] || exit 2\n'
                   '  echo "  State: $FAKE_GNOME_EXT_STATE"\n'
                   'fi\nexit 0\n')

    def _stub(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body)
        path.chmod(path.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)

    def environ(self, distro: Optional[str] = "debian-12", desktop: str = "GNOME",
                installed: Optional[str] = "", extra: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        env = {
            "HOME": str(self.home),
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "LANG": "C.UTF-8",
            "TERM": "dumb",
            "SYSTRAIL_ROOT": str(self.root),
            "SYSTRAIL_APPLETS_DIR": str(APPLETS),
            "XDG_CURRENT_DESKTOP": desktop,
            "XDG_SESSION_TYPE": "x11",
        }
        if distro is not None:
            env["SYSTRAIL_OS_RELEASE"] = str(OS_RELEASE / distro)
        if installed is not None:
            env["SYSTRAIL_INSTALLED_PACKAGES"] = installed
        env.update(extra or {})
        return env

    def run(self, script: Path, args: Sequence[str], **kw) -> subprocess.CompletedProcess:
        return subprocess.run([BASH, str(script), *args], env=self.environ(**kw),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=60)

    def interactive(self, args: Sequence[str], answers: str = "", script: Path = INSTALL,
                    **kw) -> subprocess.CompletedProcess:
        """Run with prompts enabled (SYSTRAIL_FORCE_PROMPTS=1), ``answers`` on stdin."""
        extra = dict(kw.pop("extra", None) or {})
        extra.setdefault("SYSTRAIL_FORCE_PROMPTS", "1")
        return subprocess.run([BASH, str(script), *args], env=self.environ(extra=extra, **kw),
                              input=answers, capture_output=True, text=True, timeout=60)

    def install(self, *args: str, **kw) -> subprocess.CompletedProcess:
        base = ["--dry-run", "--yes", "--non-interactive", "--no-voices"]
        return self.run(INSTALL, base + list(args), **kw)

    def recorded(self) -> List[str]:
        return self.calls.read_text().splitlines() if self.calls.exists() else []

    def home_files(self) -> List[Path]:
        return [p for p in self.home.rglob("*")]


@pytest.fixture
def env(tmp_path) -> Env:
    return Env(tmp_path)


def dry_lines(result: subprocess.CompletedProcess) -> List[str]:
    return [line[len("[dry-run] "):] for line in result.stdout.splitlines()
            if line.startswith("[dry-run] ")]


def manifest_lines(result: subprocess.CompletedProcess) -> List[str]:
    return [line for line in dry_lines(result) if line.startswith("manifest += ")]


def install_command(result: subprocess.CompletedProcess) -> str:
    for line in dry_lines(result):
        if line.startswith(("sudo apt-get install", "sudo dnf install -y python3",
                            "sudo emerge")):
            return line
    raise AssertionError("no package installation planned:\n" + result.stdout)


def assert_nothing_done(env: Env, result: subprocess.CompletedProcess) -> None:
    assert env.recorded() == [], f"commands executed during a dry run: {env.recorded()}"
    assert env.home_files() == [], f"files written during a dry run: {env.home_files()}"


def bash_lib(snippet: str, env: Optional[Dict[str, str]] = None) -> subprocess.CompletedProcess:
    """Run a snippet after sourcing the shell library."""
    script = (f"set -Eeuo pipefail; source '{LIB}/common.sh'; source '{LIB}/packages.sh'; "
              f"source '{LIB}/voices.sh'; source '{LIB}/sensors.sh'; {snippet}")
    full_env = {"PATH": "/usr/bin:/bin", "HOME": "/nonexistent", "TERM": "dumb"}
    full_env.update(env or {})
    return subprocess.run([BASH, "-c", script], capture_output=True, text=True, env=full_env,
                          timeout=30)


# --- static checks ---------------------------------------------------------------------------------
@pytest.mark.parametrize("script", SCRIPTS, ids=lambda p: p.name)
def test_bash_syntax(script):
    result = subprocess.run([BASH, "-n", str(script)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("script", [INSTALL, UNINSTALL], ids=lambda p: p.name)
def test_scripts_are_executable_with_strict_mode(script):
    assert os.access(script, os.X_OK)
    text = script.read_text()
    assert text.startswith("#!/usr/bin/env bash")
    assert "set -Eeuo pipefail" in text
    assert "trap " in text


@pytest.mark.skipif(shutil.which("shellcheck") is None, reason="shellcheck not installed")
def test_shellcheck_clean():
    result = subprocess.run(["shellcheck", "-x", *map(str, SCRIPTS)], capture_output=True,
                            text=True, cwd=ROOT)
    assert result.returncode == 0, result.stdout + result.stderr


# --- command line ----------------------------------------------------------------------------------
def test_install_help(env):
    result = env.run(INSTALL, ["--help"])
    assert result.returncode == 0
    for option in ("--dry-run", "--yes", "--prefix", "--system", "--distro", "--no-voices",
                   "--metrics", "--colors", "--autostart", "--start", "--rapl-access",
                   "--drivetemp", "--non-interactive"):
        assert option in result.stdout
    assert env.recorded() == []


def test_uninstall_help(env):
    result = env.run(UNINSTALL, ["--help"])
    assert result.returncode == 0
    for option in ("--dry-run", "--yes", "--purge", "--keep-config", "--remove-packages"):
        assert option in result.stdout


@pytest.mark.parametrize("script", [INSTALL, UNINSTALL], ids=lambda p: p.name)
def test_unknown_option_exit_2(env, script):
    result = env.run(script, ["--frobnicate"])
    assert result.returncode == 2
    assert "unknown option" in result.stderr


def test_option_missing_value(env):
    result = env.run(INSTALL, ["--prefix"])
    assert result.returncode == 2
    assert "requires a value" in result.stderr


def test_install_output_has_no_color_codes_without_tty(env):
    result = env.install()
    assert "\x1b[" not in result.stdout + result.stderr


# --- distributions -----------------------------------------------------------------------------------
DISTROS = [
    ("debian-12", "apt", ["python3", "python3-venv", "python3-pyqt5", "libnotify-bin",
                          "pulseaudio-utils", "alsa-utils", "espeak-ng", "pciutils", "usbutils",
                          "iproute2"]),
    ("debian-13", "apt", ["python3-pyside6.qtwidgets", "libnotify-bin"]),
    ("ubuntu-22.04", "apt", ["python3-pyqt5", "python3-venv"]),
    ("ubuntu-24.04", "apt", ["python3-pyside6.qtcore", "python3-pyside6.qtwidgets"]),
    ("linuxmint-21", "apt", ["python3-pyqt5", "libnotify-bin"]),
    ("pop-22.04", "apt", ["python3-pyqt5"]),
    ("fedora-40", "dnf", ["python3", "python3-pyside6", "libnotify", "pipewire-utils",
                          "espeak-ng", "iproute"]),
    ("rhel-9", "dnf", ["python3-qt5", "libnotify", "espeak-ng"]),
    ("rocky-9", "dnf", ["python3-qt5", "libnotify"]),
    ("gentoo", "emerge", ["dev-lang/python", "dev-python/pyqt5", "x11-libs/libnotify",
                          "app-accessibility/espeak-ng", "sys-apps/pciutils"]),
]


@pytest.mark.parametrize("distro,manager,packages", DISTROS, ids=[d[0] for d in DISTROS])
def test_install_plans_distribution_packages(env, distro, manager, packages):
    result = env.install(distro=distro, desktop="LXDE")
    assert result.returncode == 0, result.stdout + result.stderr
    command = install_command(result)
    expected_prefix = {"apt": "sudo apt-get install -y ", "dnf": "sudo dnf install -y ",
                       "emerge": "sudo emerge --ask=n --noreplace "}[manager]
    assert command.startswith(expected_prefix)
    planned = command[len(expected_prefix):].split()
    for pkg in packages:
        assert pkg in planned, f"{pkg} missing from: {command}"
    assert len(planned) == len(set(planned)), "duplicate packages"
    for pkg in planned:
        assert f"manifest += pkg:{manager}:{pkg}" in manifest_lines(result)
    assert_nothing_done(env, result)


@pytest.mark.parametrize("distro", ["debian-12", "ubuntu-22.04"])
def test_apt_update_before_install(env, distro):
    lines = dry_lines(env.install(distro=distro))
    assert lines.index("sudo apt-get update") < lines.index(install_command(env.install(distro=distro)))


def test_old_releases_use_pyqt5_new_ones_pyside6(env):
    assert "python3-pyside6" not in install_command(env.install(distro="debian-12"))
    assert "python3-pyqt5" not in install_command(env.install(distro="debian-13"))


def test_summary_shows_detected_platform(env):
    result = env.install(distro="linuxmint-21", desktop="X-Cinnamon")
    assert "Linux Mint 21.3 (linuxmint, debian family, apt)" in result.stdout
    assert "Desktop:" in result.stdout and "other" in result.stdout
    assert "Display:" in result.stdout and "x11" in result.stdout


def test_rhel_offers_epel_and_codeready(env):
    lines = dry_lines(env.install(distro="rhel-9"))
    assert "sudo dnf install -y https://dl.fedoraproject.org/pub/epel/epel-release-latest-9.noarch.rpm" in lines
    assert any(line.startswith("sudo subscription-manager repos --enable codeready-builder-for-rhel-9-")
               for line in lines)
    assert "manifest += pkg:dnf:epel-release" in lines


def test_rocky_enables_epel_and_crb(env):
    lines = dry_lines(env.install(distro="rocky-9"))
    assert "sudo dnf install -y epel-release" in lines
    assert "sudo dnf config-manager --set-enabled crb" in lines


def test_alma8_enables_powertools(env):
    lines = dry_lines(env.install(distro="almalinux-8"))
    assert "sudo dnf config-manager --set-enabled powertools" in lines


def test_rhel_with_epel_already_installed(env):
    lines = dry_lines(env.install(distro="rocky-9", installed="epel-release"))
    assert "sudo dnf install -y epel-release" not in lines
    assert "python3-qt5" in install_command(env.install(distro="rocky-9", installed="epel-release"))


@pytest.mark.parametrize("distro", ["arch", "opensuse-tumbleweed"])
def test_unsupported_distribution_refused(env, distro):
    result = env.install(distro=distro)
    assert result.returncode == 3
    assert "unsupported distribution" in result.stderr
    assert "--distro" in result.stdout + result.stderr
    assert_nothing_done(env, result)


def test_distro_override(env):
    result = env.install("--distro", "fedora", distro="arch")
    assert result.returncode == 0
    assert install_command(result).startswith("sudo dnf install -y")


def test_invalid_distro_override(env):
    result = env.install("--distro", "slackware")
    assert result.returncode == 2
    assert "unsupported --distro" in result.stderr


def test_missing_os_release_refused(env):
    result = env.install(extra={"SYSTRAIL_OS_RELEASE": str(env.tmp / "missing")})
    assert result.returncode == 3


def test_already_installed_packages_are_skipped_and_not_recorded(env):
    result = env.install(distro="debian-12", desktop="LXDE", installed="python3 pciutils espeak-ng")
    command = install_command(result)
    for pkg in ("python3", "pciutils", "espeak-ng"):
        assert f" {pkg} " not in f" {command.split('-y', 1)[1]} "
        assert f"manifest += pkg:apt:{pkg}" not in manifest_lines(result)
    assert "already installed" in result.stdout


def test_everything_installed_means_no_package_manager(env):
    from_list = ("python3 python3-venv python3-pip python3-pyqt5 python3-pyqt5.qtsvg qttranslations5-l10n libnotify-bin "
                 "pulseaudio-utils alsa-utils espeak-ng pciutils usbutils iproute2 baobab ncdu bleachbit")
    result = env.install(distro="debian-12", desktop="LXDE", installed=from_list)
    assert not any("apt-get" in line for line in dry_lines(result))
    assert "already installed" in result.stdout
    assert not any(line.startswith("manifest += pkg:") for line in manifest_lines(result))


def test_no_packages_option(env):
    result = env.install("--no-packages")
    assert not any("apt-get" in line for line in dry_lines(result))
    assert "skipped (--no-packages)" in result.stdout


# --- desktops ---------------------------------------------------------------------------------------
def test_gnome_45_plus_uses_esm_extension(env):
    result = env.install(desktop="ubuntu:GNOME", extra={"FAKE_GNOME_VERSION": "46.2"})
    lines = dry_lines(result)
    assert "gnome-shell-extension-appindicator" in install_command(result)
    src = APPLETS / "gnome" / "systrail@systrail.local"
    dest = env.home / ".local/share/gnome-shell/extensions/systrail@systrail.local"
    assert f"cp -R {src} {dest}" in lines
    assert "gnome-extensions enable systrail@systrail.local" in lines
    assert "gnome-extensions enable appindicatorsupport@rgcjonas.gmail.com" in lines
    assert "manifest += gnome-ext:systrail@systrail.local" in lines
    assert "manifest += gnome-ext-enable:appindicatorsupport@rgcjonas.gmail.com" in lines
    assert_nothing_done(env, result)


def test_gnome_49_uses_esm_extension_without_warning(env):
    result = env.install(desktop="GNOME", extra={"FAKE_GNOME_VERSION": "49.1"})
    src = APPLETS / "gnome" / "systrail@systrail.local"
    assert any(line.startswith(f"cp -R {src} ") for line in dry_lines(result))
    assert "GNOME Shell 49: ES module extension" in result.stdout
    assert "newer than the versions declared" not in result.stderr


def test_gnome_newer_than_declared_warns(env):
    result = env.install(desktop="GNOME", extra={"FAKE_GNOME_VERSION": "50.0"})
    src = APPLETS / "gnome" / "systrail@systrail.local"
    assert any(line.startswith(f"cp -R {src} ") for line in dry_lines(result))
    assert "✗ GNOME Shell 50 is not listed in shell-version (45 46 47 48 49)" in result.stdout
    assert "disable-extension-version-validation" in result.stdout


def test_gnome_legacy_extension_for_42(env):
    result = env.install(desktop="GNOME", extra={"FAKE_GNOME_VERSION": "42.9"})
    src = APPLETS / "gnome" / "legacy" / "systrail@systrail.local"
    assert any(line.startswith(f"cp -R {src} ") for line in dry_lines(result))
    assert "legacy extension" in result.stdout


def test_gnome_too_old_is_skipped(env):
    result = env.install(desktop="GNOME", extra={"FAKE_GNOME_VERSION": "3.38.4"})
    assert result.returncode == 0
    assert "too old" in result.stderr
    assert not any(line.startswith("cp -R") for line in dry_lines(result))


def test_gnome_wayland_relogin_note(env):
    result = env.install(desktop="GNOME", extra={"XDG_SESSION_TYPE": "wayland"})
    assert "log out and back in" in result.stdout


def test_kde_installs_plasmoid(env):
    result = env.install(desktop="KDE")
    lines = dry_lines(result)
    src = APPLETS / "kde" / "org.systrail.monitor"
    assert f"kpackagetool6 --type Plasma/Applet --install {src}" in lines
    assert "manifest += plasmoid:org.systrail.monitor" in lines
    assert "gnome-shell-extension-appindicator" not in install_command(result)
    assert_nothing_done(env, result)


def test_kde_plasma5_skips_plasmoid(env):
    env._stub("plasmashell", 'echo "plasmashell 5.27.11"\n')
    result = env.install(desktop="KDE")
    assert result.returncode == 0
    assert "requires Plasma 6" in result.stderr and "tray icons work on Plasma 5" in result.stderr
    assert not any("kpackagetool" in line for line in dry_lines(result))
    assert "manifest += plasmoid:org.systrail.monitor" not in dry_lines(result)


def test_kde_plasma6_detected_from_plasmashell(env):
    env._stub("plasmashell", 'echo "plasmashell 6.2.4"\n')
    result = env.install(desktop="KDE")
    src = APPLETS / "kde" / "org.systrail.monitor"
    assert f"kpackagetool6 --type Plasma/Applet --install {src}" in dry_lines(result)


def test_kde_only_old_package_tool_means_plasma5(env):
    (env.bin / "kpackagetool6").unlink()
    result = env.install(desktop="KDE")
    assert "requires Plasma 6" in result.stderr
    assert not any("kpackagetool" in line for line in dry_lines(result))


@pytest.mark.parametrize("output, expected", [("plasmashell 6.0.5", "6"),
                                               ("plasmashell 5.27.11", "5")])
def test_plasma_major_parses_plasmashell(env, output, expected):
    env._stub("plasmashell", f'echo "{output}"\n')
    script = (f"set -Eeuo pipefail; source '{LIB}/common.sh'; "
              f"source <(sed -n '/^plasma_major()/,/^}}/p' '{INSTALL}'); plasma_major")
    result = subprocess.run([BASH, "-c", script], capture_output=True, text=True,
                            env={"PATH": f"{env.bin}:/usr/bin:/bin", "HOME": str(env.home)},
                            timeout=30)
    assert result.stdout.strip() == expected


def test_xfce_installs_genmon_script_and_plugin(env):
    result = env.install(desktop="XFCE")
    lines = dry_lines(result)
    assert "xfce4-genmon-plugin" in install_command(result)
    target = env.home / ".local/bin/systrail-genmon"
    assert f"install -D -m 0755 {APPLETS / 'xfce' / 'systrail-genmon'} {target}" in lines
    assert f"manifest += file:{target}" in lines
    assert "Generic Monitor" in result.stdout


def test_lxde_needs_nothing_extra(env):
    result = env.install(desktop="LXDE")
    command = install_command(result)
    assert "appindicator" not in command and "genmon" not in command
    assert "lxpanel" in result.stdout


def test_no_applet_option(env):
    result = env.install("--no-applet", desktop="KDE")
    assert not any("kpackagetool" in line for line in dry_lines(result))


def test_missing_applet_sources_warn_and_continue(env):
    result = env.install(desktop="KDE", extra={"SYSTRAIL_APPLETS_DIR": str(env.tmp / "none")})
    assert result.returncode == 0
    assert "not found" in result.stderr


def test_desktop_override(env):
    result = env.install("--desktop", "xfce", desktop="GNOME")
    assert "xfce4-genmon-plugin" in install_command(result)


# --- application, wizard, autostart, start -------------------------------------------------------------
def test_application_steps_in_user_space(env):
    result = env.install()
    lines = dry_lines(result)
    venv = env.home / ".local/share/systrail/venv"
    assert f"/usr/bin/python3 -m venv --system-site-packages {venv}" in lines
    assert any(line.startswith(f"{venv}/bin/python -m pip install --upgrade {ROOT}") for line in lines)
    assert f"ln -sfn {venv}/bin/systrail {env.home}/.local/bin/systrail" in lines
    assert any(line.endswith(f"{env.home}/.local/share/applications/systrail.desktop") for line in lines)
    assert any(line.endswith(f"{env.home}/.local/share/icons/hicolor/scalable/apps/systrail.svg")
               for line in lines)
    assert f"manifest += venv:{venv}" in lines
    assert not any(line.startswith(("sudo python3 -m venv", f"sudo {venv}")) for line in lines)


def test_wizard_receives_flags(env):
    result = env.install("--metrics", "cpu,power,cpu.temperature", "--colors", "cpu=red",
                         "--language", "fr")
    wizard = [line for line in dry_lines(result) if "-m systrail.wizard" in line]
    assert wizard, result.stdout
    assert "--non-interactive --metrics cpu,power,cpu.temperature --colors cpu=red --language fr" in wizard[0]
    assert f"manifest += config:{env.home}/.config/systrail" in dry_lines(result)


def test_autostart_default_yes(env):
    lines = dry_lines(env.install())
    path = env.home / ".config/autostart/systrail.desktop"
    assert f"install -D -m 0644 <generated> {path}" in lines
    assert f"manifest += autostart:{path}" in lines


def test_no_autostart(env):
    result = env.install("--no-autostart")
    assert not any(line.endswith("/autostart/systrail.desktop") for line in dry_lines(result))
    assert "autostart not configured" in result.stdout


def test_systemd_unit_alternative(env):
    lines = dry_lines(env.install("--systemd"))
    unit = env.home / ".config/systemd/user/systrail.service"
    assert f"manifest += systemd-unit:{unit}" in lines
    assert "systemctl --user enable systrail.service" in lines
    assert not any(line.startswith("manifest += autostart:") for line in lines)


def test_start_without_display_warns(env):
    result = env.install()
    assert "no graphical session" in result.stderr
    assert not any(line.startswith("setsid") for line in dry_lines(result))


def test_start_with_display_launches_detached(env):
    result = env.install(extra={"DISPLAY": ":0"})
    log = env.home / ".local/state/systrail/systrail.log"
    assert any(line.startswith("setsid -f") and str(log) in line for line in dry_lines(result))


def test_no_start(env):
    result = env.install("--no-start", extra={"DISPLAY": ":0"})
    assert not any(line.startswith("setsid") for line in dry_lines(result))


def test_system_mode_uses_sudo_and_usr_local(env):
    result = env.install("--system")
    lines = dry_lines(result)
    assert "sudo /usr/bin/python3 -m venv --system-site-packages /usr/local/share/systrail/venv" in lines
    assert "sudo ln -sfn /usr/local/share/systrail/venv/bin/systrail /usr/local/bin/systrail" in lines
    assert f"manifest {env.home}/.local/share/systrail/install-manifest-system" in lines
    # The autostart entry and the wizard stay per-user, without sudo.
    assert f"install -D -m 0644 <generated> {env.home}/.config/autostart/systrail.desktop" in lines
    assert not any(line.startswith("sudo") and "systrail.wizard" in line for line in lines)
    assert_nothing_done(env, result)


def test_custom_prefix(env):
    prefix = env.tmp / "opt"
    lines = dry_lines(env.install("--prefix", str(prefix)))
    assert f"/usr/bin/python3 -m venv --system-site-packages {prefix}/share/systrail/venv" in lines
    assert f"manifest {prefix}/share/systrail/install-manifest" in lines


def test_prefix_equals_syntax(env):
    prefix = env.tmp / "opt2"
    lines = dry_lines(env.install(f"--prefix={prefix}"))
    assert f"manifest {prefix}/share/systrail/install-manifest" in lines


# --- voices ---------------------------------------------------------------------------------------
def test_no_voices_skips_network(env):
    result = env.install()
    assert "skipped (--no-voices)" in result.stdout
    assert not any(line.startswith("download") for line in dry_lines(result))


def test_piper_and_kokoro_planned_without_network(env):
    result = env.run(INSTALL, ["--dry-run", "--yes", "--non-interactive", "--piper", "--kokoro",
                               "--language", "fr"])
    lines = dry_lines(result)
    base = "https://huggingface.co/rhasspy/piper-voices/resolve/main/fr/fr_FR/siwis/medium/"
    voices = env.home / ".local/share/systrail/voices"
    assert f"download {base}fr_FR-siwis-medium.onnx -> {voices}/piper/fr_FR-siwis-medium.onnx" in lines
    assert f"download {base}fr_FR-siwis-medium.onnx.json -> {voices}/piper/fr_FR-siwis-medium.onnx.json" in lines
    kokoro = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
    assert any(line.startswith(f"download {kokoro}kokoro-v1.0.onnx") for line in lines)
    assert any(line.startswith(f"download {kokoro}voices-v1.0.bin") for line in lines)
    assert any("pip install piper-tts" in line for line in lines)
    assert any("pip install kokoro-onnx" in line for line in lines)
    wizard = [line for line in lines if "-m systrail.wizard" in line][0]
    assert f"--piper-model {voices}/piper/fr_FR-siwis-medium.onnx" in wizard
    assert f"--kokoro-model {voices}/kokoro/kokoro-v1.0.onnx" in wizard
    assert_nothing_done(env, result)


def test_kokoro_default_is_no(env):
    result = env.run(INSTALL, ["--dry-run", "--yes", "--non-interactive", "--language", "de"])
    lines = dry_lines(result)
    assert any("de_DE-thorsten-medium.onnx" in line for line in lines)       # Piper: default yes
    assert not any("kokoro-onnx/releases" in line for line in lines)
    assert not any("pip install kokoro-onnx" in line for line in lines)


def test_language_without_piper_voice(env):
    result = env.run(INSTALL, ["--dry-run", "--yes", "--non-interactive", "--piper",
                               "--language", "ko"])
    # Messages are in Korean here (--language ko): check the translated warning.
    ko = Translator(LOCALES_DIR, "ko").tr("Piper has no voice for '{lang}'; alerts will use Kokoro or espeak-ng",
                                         lang="ko")
    assert ko in result.stderr
    assert result.returncode == 0


# --- sensor access (RAPL, drivetemp) ------------------------------------------------------------------
def make_rapl(env: Env) -> None:
    (env.root / "sys/class/powercap/intel-rapl:0").mkdir(parents=True)


def test_rapl_access_explicit(env):
    result = env.install("--rapl-access")
    lines = dry_lines(result)
    assert "sudo groupadd -r systrail" in lines
    assert any(line.startswith("sudo usermod -aG systrail ") for line in lines)
    assert "sudo install -D -m 0644 <generated> /etc/udev/rules.d/70-systrail-rapl.rules" in lines
    assert "sudo udevadm control --reload" in lines
    assert "sudo udevadm trigger --subsystem-match=powercap --action=add" in lines
    assert "manifest += group:systrail" in lines
    assert any(line.startswith("manifest += usergroup:") and line.endswith(":systrail") for line in lines)
    assert "manifest += udev:/etc/udev/rules.d/70-systrail-rapl.rules" in lines
    assert "side channel" in " ".join(result.stdout.split())         # wrapped note
    assert "next login" in result.stdout
    assert_nothing_done(env, result)


def test_rapl_default_answer_is_no(env):
    make_rapl(env)
    result = env.install()
    assert "SECURITY NOTE" in result.stdout
    assert not any("groupadd" in line or "udev" in line for line in dry_lines(result))


def test_rapl_mmio_only_zone_is_detected(env):
    (env.root / "sys/class/powercap/intel-rapl-mmio:0").mkdir(parents=True)
    assert bash_lib("rapl_present", {"SYSTRAIL_ROOT": str(env.root)}).returncode == 0
    assert bash_lib("rapl_present", {"SYSTRAIL_ROOT": str(env.tmp / "none")}).returncode == 1


def test_rapl_absent_nothing_asked(env):
    result = env.install()
    assert "no RAPL powercap zone" in result.stdout


def test_no_rapl_access(env):
    make_rapl(env)
    result = env.install("--no-rapl-access")
    assert "skipped (--no-rapl-access)" in result.stdout
    assert "SECURITY NOTE" not in result.stdout


def test_drivetemp_explicit(env):
    lines = dry_lines(env.install("--drivetemp"))
    assert "sudo modprobe drivetemp" in lines
    assert "sudo install -D -m 0644 <generated> /etc/modules-load.d/systrail-drivetemp.conf" in lines
    assert "manifest += modules-load:/etc/modules-load.d/systrail-drivetemp.conf" in lines


def test_drivetemp_default_no(env):
    lines = dry_lines(env.install())
    assert not any("modprobe" in line for line in lines)


def test_drivetemp_already_loaded(env):
    (env.root / "sys/module/drivetemp").mkdir(parents=True)
    lines = dry_lines(env.install("--drivetemp"))
    assert not any("modprobe" in line for line in lines)


def test_no_drivetemp(env):
    result = env.install("--no-drivetemp")
    assert "skipped (--no-drivetemp)" in result.stdout


# --- shell library ----------------------------------------------------------------------------------
@pytest.mark.parametrize("ident,like,expected", [
    ("debian", "", "debian"), ("ubuntu", "debian", "ubuntu"), ("linuxmint", "ubuntu debian", "linuxmint"),
    ("fedora", "", "fedora"), ("rhel", "fedora", "rhel"), ("rocky", "rhel centos fedora", "rhel"),
    ("almalinux", "rhel", "rhel"), ("centos", "rhel fedora", "rhel"), ("gentoo", "", "gentoo"),
    ("pop", "ubuntu debian", "ubuntu"), ("somederivative", "debian", "debian"),
    ("arch", "", ""), ("opensuse-leap", "suse opensuse", ""),
])
def test_normalize_distro(ident, like, expected):
    result = bash_lib(f'normalize_distro "{ident}" "{like}"')
    assert result.stdout == (expected + "\n" if expected else "")


@pytest.mark.parametrize("raw,expected", [
    ("ubuntu:GNOME", "gnome"), ("GNOME", "gnome"), ("KDE", "kde"), ("XFCE", "xfce"),
    ("LXDE", "lxde"), ("X-Cinnamon", "other"), ("Unity", "gnome"), ("", "unknown"),
])
def test_detect_desktop(raw, expected):
    assert bash_lib(f'detect_desktop "{raw}"').stdout.strip() == expected


@pytest.mark.parametrize("env_vars,expected", [
    ({"XDG_SESSION_TYPE": "wayland"}, "wayland"), ({"XDG_SESSION_TYPE": "x11"}, "x11"),
    ({"WAYLAND_DISPLAY": "wayland-0"}, "wayland"), ({"DISPLAY": ":0"}, "x11"), ({}, "unknown"),
])
def test_detect_session(env_vars, expected):
    assert bash_lib("detect_session", env_vars).stdout.strip() == expected


@pytest.mark.parametrize("a,b,expected", [("22.04", "24.04", 1), ("24.04", "24.04", 0),
                                          ("24.10", "24.04", 0), ("13", "13", 0), ("9.4", "13", 1),
                                          ("21.3", "22", 1)])
def test_version_ge(a, b, expected):
    assert bash_lib(f'version_ge "{a}" "{b}"').returncode == expected


def test_os_release_parsing_quotes():
    result = bash_lib(f'os_release_get "{OS_RELEASE / "rocky-9"}" ID_LIKE; echo; '
                      f'os_release_get "{OS_RELEASE / "rocky-9"}" ID')
    assert result.stdout.splitlines() == ["rhel centos fedora", "rocky"]


def test_manifest_add_deduplicates_and_entries(tmp_path):
    manifest = tmp_path / "m"
    result = bash_lib(f'manifest_init "{manifest}" "user prefix=/x"; manifest_add file /a; '
                      f'manifest_add file /a; manifest_add pkg apt:foo; manifest_add file /b; '
                      f'manifest_entries "{manifest}" file')
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == ["/a", "/b"]
    lines = manifest.read_text().splitlines()
    assert lines[0].startswith("# SysTrail install manifest v1")
    assert "# mode: user prefix=/x" in lines
    assert [line for line in lines if not line.startswith("#")] == ["file:/a", "pkg:apt:foo", "file:/b"]


def test_manifest_init_keeps_existing(tmp_path):
    manifest = tmp_path / "m"
    manifest.write_text("# SysTrail install manifest v1\nfile:/old\n")
    bash_lib(f'manifest_init "{manifest}" user; manifest_add file /new')
    assert manifest.read_text().splitlines()[-2:] == ["file:/old", "file:/new"]


def test_dry_run_run_does_not_execute(tmp_path):
    target = tmp_path / "created"
    result = bash_lib(f'DRY_RUN=1; run touch "{target}"')
    assert result.stdout.startswith("[dry-run] touch ")
    assert not target.exists()


def test_quote_cmd_quotes_spaces():
    assert bash_lib("quote_cmd echo 'a b' c").stdout == "echo a\\ b c"


@pytest.mark.parametrize("distro,version", [("debian", "12"), ("ubuntu", "24.04"), ("fedora", "40"),
                                            ("rhel", "9.4"), ("gentoo", "")])
@pytest.mark.parametrize("desktop", ["gnome", "kde", "xfce", "lxde", "other"])
def test_packages_for_has_no_duplicates(distro, version, desktop):
    pkgs = bash_lib(f'packages_for {distro} "{version}" {desktop}').stdout.split()
    assert pkgs and len(pkgs) == len(set(pkgs))


def test_package_commands():
    assert bash_lib("pkg_install_cmd dnf a b | paste -sd' '").stdout.strip() == "dnf install -y a b"
    assert bash_lib("pkg_remove_cmd apt a | paste -sd' '").stdout.strip() == "apt-get remove -y a"
    assert bash_lib("pkg_remove_cmd emerge x/y | paste -sd' '").stdout.strip() == \
        "emerge --ask=n --depclean x/y"


@pytest.mark.parametrize("distro,version", [("debian", "12"), ("ubuntu", "24.04"),
                                            ("linuxmint", "22"), ("fedora", "40"), ("rhel", "9")])
def test_disk_tools_are_dependencies(distro, version):
    packages = bash_lib(f'packages_for {distro} "{version}" kde').stdout.split()
    assert {"baobab", "ncdu", "bleachbit"} <= set(packages)


def test_disk_tools_on_gentoo_and_epel():
    packages = bash_lib('packages_for gentoo "" kde').stdout.split()
    assert {"sys-apps/baobab", "sys-fs/ncdu", "sys-apps/bleachbit"} <= set(packages)
    assert bash_lib("is_epel_package ncdu && is_epel_package bleachbit").returncode == 0
    assert bash_lib("is_epel_package baobab").returncode != 0


def test_pkg_is_installed_override():
    ok = bash_lib('SYSTRAIL_INSTALLED_PACKAGES="a b"; pkg_is_installed apt b')
    ko = bash_lib('SYSTRAIL_INSTALLED_PACKAGES="a b"; pkg_is_installed apt c')
    assert ok.returncode == 0 and ko.returncode == 1


def test_rapl_udev_rule_content():
    rule = bash_lib("rapl_udev_rule systrail").stdout
    active = [line for line in rule.splitlines() if line and not line.startswith("#")]
    assert len(active) == 1
    line = active[0]
    assert 'ACTION=="add|change"' in line and 'SUBSYSTEM=="powercap"' in line
    assert 'KERNEL=="intel-rapl:*|intel-rapl-mmio:*"' in line
    assert 'RUN+="/bin/chgrp systrail /sys%p/energy_uj"' in line
    assert 'RUN+="/bin/chmod g+r /sys%p/energy_uj"' in line


def test_every_language_has_a_piper_mapping_entry():
    from systrail.i18n import LANGUAGES
    for code in LANGUAGES:
        result = bash_lib(f'[[ -v PIPER_VOICES[{code}] ]]')
        assert result.returncode == 0, code


def test_piper_voice_url():
    url = bash_lib('piper_voice_url "$(piper_voice_for en)" onnx').stdout
    assert url == ("https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/"
                   "medium/en_US-lessac-medium.onnx")


@pytest.mark.parametrize("locale,code", [("fr_FR.UTF-8", "fr"), ("zh_TW.UTF-8", "zh-Hant"),
                                         ("zh_CN.UTF-8", "en"), ("pt_BR", "pt"), ("C", "en"),
                                         ("ko_KR.UTF-8", "ko")])
def test_language_from_locale(locale, code):
    assert bash_lib(f'language_from_locale "{locale}"').stdout.strip() == code


def test_human_size():
    assert bash_lib("human_size 63201294").stdout == "63.2 MB"
    assert bash_lib("human_size ''").stdout == "unknown size"


# --- packaging templates --------------------------------------------------------------------------
@pytest.mark.parametrize("name", ["systrail.desktop.in", "systrail-autostart.desktop.in",
                                  "systrail.service.in"])
def test_templates_use_only_bindir_placeholder(name):
    import re
    text = (ROOT / "packaging" / name).read_text()
    assert set(re.findall(r"@([A-Z_]+)@", text)) == {"BINDIR"}


def test_autostart_template_keys():
    text = (ROOT / "packaging" / "systrail-autostart.desktop.in").read_text()
    assert "X-GNOME-Autostart-enabled=true" in text
    assert "OnlyShowIn" not in text and "NotShowIn" not in text
    assert "@BINDIR@/systrail-start --quiet" in text and "exec @BINDIR@/systrail run" in text


# --- uninstaller ------------------------------------------------------------------------------------
def write_manifest(env: Env, name: str = "manifest-full", system: bool = False) -> Path:
    text = (FIXTURES / name).read_text().replace("@HOME@", str(env.home))
    if system:
        text = text.replace("# mode: user prefix=" + str(env.home) + "/.local", "# mode: system prefix=/usr/local")
        path = env.home / ".local/share/systrail/install-manifest-system"
    else:
        path = env.home / ".local/share/systrail/install-manifest"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return path


def populate_home(env: Env) -> None:
    """Create the files a real installation leaves in the home directory."""
    h = env.home
    for d in (".local/share/systrail/venv/bin", ".local/share/systrail/voices/piper",
              ".local/share/gnome-shell/extensions/systrail@systrail.local", ".config/systrail",
              ".local/state/systrail", ".config/autostart", ".local/bin",
              ".local/share/applications", ".local/share/icons/hicolor/scalable/apps",
              ".config/systemd/user"):
        (h / d).mkdir(parents=True, exist_ok=True)
    for f in (".local/bin/systrail-genmon", ".local/share/applications/systrail.desktop",
              ".local/share/icons/hicolor/scalable/apps/systrail.svg", ".config/systrail/config.json",
              ".config/autostart/systrail.desktop", ".config/systemd/user/systrail.service",
              ".local/share/systrail/voices/piper/v.onnx", ".local/state/systrail/systrail.log"):
        (h / f).write_text("x")
    (h / ".local/bin/systrail").symlink_to(h / ".local/share/systrail/venv/bin/systrail")


def test_uninstall_dry_run_reverses_every_action(env):
    manifest = write_manifest(env)
    before = sorted(env.home_files())
    result = env.run(UNINSTALL, ["--dry-run", "--yes"])
    assert result.returncode == 0, result.stderr
    lines = dry_lines(result)
    h = env.home
    expected = [
        "systemctl --user disable --now systrail.service",
        "gnome-extensions disable appindicatorsupport@rgcjonas.gmail.com",
        "gnome-extensions disable systrail@systrail.local",
        f"rm -rf -- {h}/.local/share/gnome-shell/extensions/systrail@systrail.local",
        "kpackagetool6 --type Plasma/Applet --remove org.systrail.monitor",
        f"rm -rf -- {h}/.config/autostart/systrail.desktop",
        f"rm -rf -- {h}/.config/systemd/user/systrail.service",
        "systemctl --user daemon-reload",
        f"rm -rf -- {h}/.local/bin/systrail",
        f"rm -rf -- {h}/.local/bin/systrail-genmon",
        f"rm -rf -- {h}/.local/share/applications/systrail.desktop",
        f"rm -rf -- {h}/.local/share/icons/hicolor/scalable/apps/systrail.svg",
        f"rm -rf -- {h}/.local/share/systrail/venv",
        f"rm -rf -- {h}/.local/share/systrail/voices",
        f"rm -rf -- {h}/.local/state/systrail",
        "sudo rm -rf -- /etc/udev/rules.d/70-systrail-rapl.rules",
        "sudo udevadm control --reload",
        "sudo rm -rf -- /etc/modules-load.d/systrail-drivetemp.conf",
        "sudo gpasswd -d alice systrail",
        "sudo groupdel systrail",
        f"rm -f -- {manifest}",
    ]
    for action in expected:
        assert action in lines, f"missing: {action}\n{result.stdout}"
    assert any(line.startswith("pkill -f -- ") and "venv/bin/python" in line for line in lines)
    # Defaults: configuration and packages are kept.
    assert f"rm -rf -- {h}/.config/systrail" not in lines
    assert not any("apt-get remove" in line for line in lines)
    assert "packages kept" in result.stdout
    assert env.recorded() == []
    assert sorted(env.home_files()) == before


def test_uninstall_remove_packages_only_recorded_ones(env):
    write_manifest(env)
    lines = dry_lines(env.run(UNINSTALL, ["--dry-run", "--yes", "--remove-packages"]))
    removes = [line for line in lines if "apt-get remove" in line]
    assert removes == ["sudo apt-get remove -y espeak-ng gnome-shell-extension-appindicator"]


def test_uninstall_gentoo_packages(env):
    manifest = write_manifest(env)
    manifest.write_text(manifest.read_text().replace("pkg:apt:", "pkg:emerge:app-accessibility/", 1))
    lines = dry_lines(env.run(UNINSTALL, ["--dry-run", "--yes", "--remove-packages"]))
    assert "sudo emerge --ask=n --depclean app-accessibility/espeak-ng" in lines


def test_uninstall_purge_removes_config(env):
    write_manifest(env)
    lines = dry_lines(env.run(UNINSTALL, ["--dry-run", "--yes", "--purge"]))
    assert f"rm -rf -- {env.home}/.config/systrail" in lines


def test_uninstall_keep_config(env):
    write_manifest(env)
    result = env.run(UNINSTALL, ["--dry-run", "--keep-config"])
    assert "configuration kept" in result.stdout


def test_uninstall_real_run_and_idempotent(env):
    write_manifest(env)
    populate_home(env)
    first = env.run(UNINSTALL, ["--yes"])
    assert first.returncode == 0, first.stdout + first.stderr
    remaining = sorted(str(p.relative_to(env.home)) for p in env.home_files() if p.is_file())
    assert remaining == [".config/systrail/config.json"]          # configuration kept
    assert not (env.home / ".local/share/systrail").exists()       # manifest and app dir gone
    calls = env.recorded()
    assert any(c.startswith("pkill -f") for c in calls)
    assert "gnome-extensions disable systrail@systrail.local" in calls
    assert "sudo gpasswd -d alice systrail" in calls
    assert not any("apt-get" in c for c in calls)
    second = env.run(UNINSTALL, ["--yes"])
    assert second.returncode == 0, second.stdout + second.stderr
    assert "no install manifest" in second.stderr


def test_uninstall_purge_real_run(env):
    write_manifest(env)
    populate_home(env)
    result = env.run(UNINSTALL, ["--yes", "--purge"])
    assert result.returncode == 0
    assert not (env.home / ".config/systrail").exists()


def test_uninstall_without_manifest_cleans_defaults(env):
    populate_home(env)
    result = env.run(UNINSTALL, ["--yes", "--purge"])
    assert result.returncode == 0, result.stderr
    assert "no install manifest" in result.stderr
    files = [p for p in env.home_files() if p.is_file() or p.is_symlink()]
    assert files == []
    assert not any(line.startswith("sudo") for line in env.recorded())


def test_uninstall_refuses_suspicious_paths(env):
    manifest = write_manifest(env)
    precious = env.home / "precious.txt"
    precious.write_text("keep me")
    manifest.write_text(manifest.read_text() + f"file:{precious}\ndir:{env.home}\nvenv:/\n")
    result = env.run(UNINSTALL, ["--yes"])
    assert result.returncode == 0
    assert precious.exists()
    assert result.stderr.count("refusing to delete suspicious path") == 3


def test_uninstall_system_manifest_uses_sudo(env):
    write_manifest(env, system=True)
    lines = dry_lines(env.run(UNINSTALL, ["--dry-run", "--yes", "--system"]))
    assert f"sudo rm -rf -- {env.home}/.local/share/systrail/venv" in lines
    # Per-user files are never removed through sudo.
    assert f"rm -rf -- {env.home}/.config/autostart/systrail.desktop" in lines


def test_installer_and_uninstaller_agree_on_manifest_path(env):
    result = env.install()
    planned = [line for line in dry_lines(result) if line.startswith("manifest /")][0]
    manifest_path = Path(planned.split(" ", 1)[1])
    assert manifest_path == env.home / ".local/share/systrail/install-manifest"
    write_manifest(env)
    uninstall = env.run(UNINSTALL, ["--dry-run", "--yes"])
    assert f"using the install manifest {manifest_path}" in uninstall.stdout


# --- language step ------------------------------------------------------------------------------------
from systrail.i18n import LANGUAGES, LOCALES_DIR, Translator  # noqa: E402

#: Flags that remove every question but the language ones (and Piper/Kokoro, answered by EOF).
QUIET_STEPS = ["--dry-run", "--no-packages", "--no-rapl-access", "--no-drivetemp", "--no-applet",
               "--no-autostart", "--no-start"]


def fr(message: str, **params: str) -> str:
    return Translator(LOCALES_DIR, "fr").tr(message, **params)


def wizard_line(result: subprocess.CompletedProcess) -> str:
    lines = [line for line in dry_lines(result) if "-m systrail.wizard" in line]
    assert lines, result.stdout + result.stderr
    return lines[0]


def test_language_option_skips_the_question(env):
    result = env.interactive(QUIET_STEPS + ["--language", "de"], "\n\n")
    assert result.returncode == 0, result.stderr
    assert "Deutsch (de)" in result.stdout
    assert " 1. English (en)" not in result.stdout.split("---", 3)[2]   # no menu before platform
    assert "--language de" in wizard_line(result)


@pytest.mark.parametrize("answer, code", [("2", "fr"), ("fr", "fr"), ("ZH-hant", "zh-Hant"),
                                          ("11", "ko"), (" 9 ", "ja")])
def test_language_chosen_by_number_or_code(env, answer, code):
    result = env.interactive(QUIET_STEPS, f"{answer}\n")
    assert result.returncode == 0, result.stderr
    assert " 1. English (en)" in result.stdout and "11. 한국어 (ko)" in result.stdout
    assert f"{LANGUAGES[code]} ({code})" in result.stdout
    assert f"--language {code} " in wizard_line(result) + " "


def test_language_invalid_answers_are_asked_again(env):
    result = env.interactive(QUIET_STEPS, "42\nklingon\nnl\n")
    assert "Unknown choice: 42" in result.stdout and "Unknown choice: klingon" in result.stdout
    assert "--language nl" in wizard_line(result)


def test_language_endless_invalid_answers_keep_the_default(env):
    result = env.interactive(QUIET_STEPS, "zz\n" * 12)
    assert result.returncode == 0
    assert "Too many invalid answers" in result.stderr
    assert "--language en" in wizard_line(result)


def test_language_default_detected_from_locale(env):
    result = env.interactive(QUIET_STEPS, "\n", extra={"LANG": "fr_FR.UTF-8"})
    assert "[Français]" in result.stdout
    assert "--language fr" in wizard_line(result)


def test_language_detected_non_interactive_is_not_forced(env):
    result = env.install(extra={"LANG": "pt_BR.UTF-8"})
    assert result.returncode == 0, result.stderr
    assert "Português (pt)" in result.stdout
    assert " 1. English (en)" not in result.stdout                   # nothing asked
    line = wizard_line(result)
    assert "--language" not in line.replace("--voice-language", "")   # config keeps "auto"
    assert "--voice-language auto" in line


@pytest.mark.parametrize("option", ["--language", "--voice-language"])
def test_invalid_language_options_exit_2(env, option):
    result = env.install(option, "xx")
    assert result.returncode == 2
    assert "xx" in result.stderr


def test_language_is_the_first_question(env):
    # Not a dry run: "Continue with the installation?" is asked, answered "n": nothing done.
    result = env.interactive(["--no-packages"], "2\nn\n")
    assert result.returncode == 0, result.stderr
    out = result.stdout
    assert out.index("Default language") < out.index(fr("Platform")) < \
        out.index(fr("Continue with the installation?"))
    assert fr("nothing changed") in out
    assert env.recorded() == [] and env.home_files() == []


# --- spoken alerts language ------------------------------------------------------------------------
PIPER = "https://huggingface.co/rhasspy/piper-voices/resolve/main/"


def test_voice_language_confirmed_downloads_its_piper_voice(env):
    result = env.interactive(QUIET_STEPS, "2\n\n")          # French, confirm, Piper = default yes
    assert "Piper voice fr_FR-siwis-medium" in result.stdout or "fr_FR-siwis-medium" in result.stdout
    assert any(line.startswith(f"download {PIPER}fr/fr_FR/siwis/medium/") for line in dry_lines(result))
    assert "--voice-language auto" in wizard_line(result)     # follows the interface
    assert env.recorded() == []


def test_voice_language_refused_then_japanese(env):
    result = env.interactive(QUIET_STEPS, "2\nn\n9\ny\n")
    out = result.stdout
    assert "Kokoro" in out and "jf_alpha" in out and "espeak-ng" in out
    assert not any(line.startswith(f"download {PIPER}") for line in dry_lines(result))
    assert not any("pip install piper-tts" in line for line in dry_lines(result))
    line = wizard_line(result)
    assert "--language fr" in line and "--voice-language ja" in line
    assert "日本語 (ja)" in out.split(fr("Done"))[-1]           # final summary


def test_voice_language_refused_then_language_without_any_neural_voice(env):
    result = env.interactive(QUIET_STEPS, "1\nn\nko\n\n")
    assert "한국어 (ko)" in result.stdout and "espeak-ng (no Piper or Kokoro voice" in result.stdout
    assert "--voice-language ko" in wizard_line(result)


def test_voice_language_option_skips_the_question(env):
    result = env.run(INSTALL, ["--dry-run", "--yes", "--non-interactive", "--language", "fr",
                               "--voice-language", "de"])
    assert result.returncode == 0, result.stderr
    assert any("de_DE-thorsten-medium.onnx" in line for line in dry_lines(result))
    assert not any("fr_FR-siwis" in line for line in dry_lines(result))
    assert "--voice-language de" in wizard_line(result)


def test_voice_language_option_equal_to_interface_is_kept_explicit(env):
    result = env.install("--language", "es", "--voice-language", "es")
    assert "--voice-language es" in wizard_line(result)


def test_voice_language_non_interactive_defaults_to_interface(env):
    result = env.run(INSTALL, ["--dry-run", "--yes", "--non-interactive", "--language", "ru"])
    assert any("ru_RU-irina-medium.onnx" in line for line in dry_lines(result))
    assert "--voice-language auto" in wizard_line(result)


def test_voice_language_confirmed_even_without_voices(env):
    result = env.interactive(QUIET_STEPS + ["--no-voices"], "1\n\n")
    assert "espeak-ng (neural voices skipped with --no-voices)" in result.stdout
    assert not any(line.startswith("download") for line in dry_lines(result))


def test_dry_run_prints_decisions_and_downloads_nothing(env):
    result = env.interactive(QUIET_STEPS + ["--piper", "--kokoro"], "6\n\n")
    assert result.returncode == 0
    assert any(line.startswith(f"download {PIPER}pt/pt_BR/faber/medium/") for line in dry_lines(result))
    assert_nothing_done(env, result)


# --- shell library: languages, catalogs, yes/no ---------------------------------------------------------
def lib_env(**extra: str) -> Dict[str, str]:
    env = {"SCRIPT_DIR": str(ROOT), "SYSTRAIL_FORCE_PROMPTS": "1", "LANG": "C.UTF-8"}
    env.update(extra)
    return env


def test_shell_language_table_matches_python():
    out = bash_lib('for c in "${LANGUAGE_CODES[@]}"; do printf "%s=%s\\n" "$c" "${LANGUAGE_NAMES[$c]}"; done')
    assert dict(line.split("=", 1) for line in out.stdout.splitlines()) == LANGUAGES
    assert [line.split("=")[0] for line in out.stdout.splitlines()] == list(LANGUAGES)


def test_shell_kokoro_table_matches_tts():
    from systrail.alerting.tts import KOKORO_LANGUAGES
    out = bash_lib('for c in "${!KOKORO_VOICES[@]}"; do printf "%s=%s\\n" "$c" "${KOKORO_VOICES[$c]}"; done')
    table = dict(line.split("=", 1) for line in out.stdout.splitlines())
    assert table == {code: voice for code, (_lang, voice) in KOKORO_LANGUAGES.items()}


@pytest.mark.parametrize("code, engine", [("fr", "piper:fr_FR-siwis-medium"),
                                          ("ja", "kokoro:jf_alpha"), ("ko", "espeak"),
                                          ("id", "espeak"), ("zh-Hant", "piper:zh_CN-huayan-medium")])
def test_tts_engine_for(code, engine):
    assert bash_lib(f"tts_engine_for {code}").stdout == engine


@pytest.mark.parametrize("answer, code", [("1", "en"), ("8", "zh-Hant"), ("zh-hant", "zh-Hant"),
                                          ("JA", "ja"), ("011", "ko")])
def test_parse_language_choice(answer, code):
    assert bash_lib(f"parse_language_choice '{answer}'").stdout == code


@pytest.mark.parametrize("answer", ["0", "12", "", "xx", "-1", "1.5"])
def test_parse_language_choice_rejects(answer):
    assert bash_lib(f"parse_language_choice '{answer}'").returncode == 1


def test_t_substitutes_named_placeholders_and_falls_back_to_english():
    out = bash_lib('i18n_load fr; t "Language: {language}" language="a&b/{x}"; echo; '
                   't "not a catalog key {n}" n=3', lib_env())
    first, second = out.stdout.splitlines()
    assert first == fr("Language: {language}", language="a&b/{x}")
    assert second == "not a catalog key 3"


@pytest.mark.parametrize("code", list(LANGUAGES))
def test_shell_hints_and_answers_match_the_wizard(code):
    import systrail.wizard as wizard
    out = bash_lib(f'i18n_load {code}; t "[Y/n]"; echo; t "[y/N]"; echo; '
                   'printf "%s\\n" "${YES_WORDS[*]}" "${NO_WORDS[*]}"', lib_env())
    hint_yes, hint_no, yes, no = out.stdout.splitlines()
    tr = Translator(LOCALES_DIR, code)
    assert (hint_yes, hint_no) == (tr.tr("[Y/n]"), tr.tr("[y/N]"))
    assert set(yes.split()) == wizard._YES and set(no.split()) == wizard._NO


@pytest.mark.parametrize("answer, expected", [("o", 0), ("O", 0), ("oui", 0), ("OUI", 0), ("y", 0),
                                              ("yes", 0), ("да", 0), ("はい", 0), ("n", 1),
                                              ("non", 1), ("NON", 1), ("nein", 1), ("", 1)])
def test_ask_yes_no_accepts_every_language(answer, expected):
    out = bash_lib(f'i18n_load fr; ask_yes_no "Q?" n <<<"{answer}"', lib_env())
    assert out.returncode == expected
    assert "Q? [o/N] " in out.stdout


def test_ask_yes_no_invalid_then_valid_and_bounded():
    out = bash_lib('i18n_load fr; printf "peut-être\\noui\\n" | ask_yes_no "Q?" n', lib_env())
    assert out.returncode == 0 and fr("Please answer yes or no.") in out.stdout
    out = bash_lib('i18n_load en; printf "maybe\\n%.0s" {1..12} | ask_yes_no "Q?" y', lib_env())
    assert out.returncode == 0 and "Too many invalid answers" in out.stderr


def test_ask_yes_no_without_prompts_prints_localized_default():
    out = bash_lib('i18n_load fr; ask_yes_no "Q?" y', {"SCRIPT_DIR": str(ROOT), "ASSUME_YES": "1"})
    assert out.returncode == 0 and out.stdout.strip() == f"Q? [O/n] {fr('yes')}"


def test_missing_python3_falls_back_to_english(tmp_path):
    empty = tmp_path / "bin"
    empty.mkdir()
    out = bash_lib('i18n_load fr; t "Start SysTrail now?"; echo; t "[Y/n]"; echo; '
                   'echo "$I18N_LANGUAGE ${#I18N_MESSAGES[@]}"; ask_yes_no "Q?" n <<<"oui"',
                   lib_env(PATH=str(empty)))
    lines = out.stdout.splitlines()
    assert lines[:3] == ["Start SysTrail now?", "[Y/n]", "fr 0"]
    assert out.returncode == 0                             # built-in answers still accept "oui"


def test_missing_catalog_falls_back_to_english(tmp_path):
    out = bash_lib('i18n_load fr; t "Start SysTrail now?"',
                   lib_env(SYSTRAIL_SOURCE_ROOT=str(tmp_path)))
    assert out.stdout == "Start SysTrail now?"


def test_configured_language(tmp_path):
    path = tmp_path / "config.json"
    path.write_text('{"language": "ja"}')
    assert bash_lib(f"configured_language '{path}'").stdout.strip() == "ja"
    path.write_text("{broken")
    assert bash_lib(f"configured_language '{path}'").stdout.strip() == ""
    assert bash_lib(f"configured_language '{tmp_path}/none'").stdout.strip() == ""


def test_note_wraps_long_text_by_characters():
    text = " ".join(["énergie"] * 30)
    out = bash_lib(f'note "{text}"')
    lines = out.stdout.splitlines()
    assert len(lines) > 1 and all(len(line) <= 92 for line in lines)
    assert " ".join(line.strip() for line in lines) == text


# --- localized installer and uninstaller -------------------------------------------------------------
def test_french_installer_questions_use_french_and_o_n_hints(env):
    make_rapl(env)
    args = ["--dry-run", "--no-packages", "--no-applet", "--no-voices", "--language", "fr"]
    result = env.interactive(args, "", extra={"DISPLAY": ":0"})
    out = result.stdout
    for question in ("Start SysTrail automatically when you log in?", "Start SysTrail now?",
                     "Load the drivetemp module now and at every boot?"):
        assert f"{fr(question)} [O/n]" in out or f"{fr(question)} [o/N]" in out, question
        assert question not in out
    assert fr("Autostart") in out and "--- Autostart ---" not in out
    assert "[Y/n]" not in out and "[y/N]" not in out


def test_french_answers_drive_the_installer(env):
    args = ["--dry-run", "--no-packages", "--no-applet", "--no-voices", "--no-rapl-access",
            "--no-drivetemp", "--language", "fr"]
    # voice language: "oui"; autostart: "non"; start now: "O"
    result = env.interactive(args, "oui\nnon\nO\n", extra={"DISPLAY": ":0"})
    lines = dry_lines(result)
    assert not any(line.startswith("manifest += autostart:") for line in lines)
    assert any(line.startswith("setsid -f") for line in lines)


def test_japanese_hints_follow_the_wizard(env):
    result = env.interactive(QUIET_STEPS + ["--language", "ja", "--no-voices"], "")
    hint = Translator(LOCALES_DIR, "ja").tr("[Y/n]")
    assert f"{Translator(LOCALES_DIR, 'ja').tr('Use {language} for spoken alerts?', language='日本語')} {hint}" \
        in result.stdout


def test_english_output_unchanged(env):
    result = env.install()
    assert "--- Autostart ---" in result.stdout
    assert "Start SysTrail automatically when you log in? [Y/n] yes" in result.stdout


def test_uninstaller_uses_configured_language(env):
    config = env.home / ".config/systrail/config.json"
    config.parent.mkdir(parents=True)
    config.write_text('{"language": "fr"}')
    result = env.run(UNINSTALL, ["--dry-run", "--yes"])
    assert fr("User configuration") in result.stdout
    assert "[o/N]" in result.stdout or "[O/n]" in result.stdout
    result = env.run(UNINSTALL, ["--dry-run", "--yes", "--language", "en"])
    assert "--- User configuration ---" in result.stdout


def test_uninstaller_auto_language_uses_locale(env):
    config = env.home / ".config/systrail/config.json"
    config.parent.mkdir(parents=True)
    config.write_text('{"language": "auto"}')
    result = env.run(UNINSTALL, ["--dry-run", "--yes"], extra={"LANG": "fr_FR.UTF-8"})
    assert fr("User configuration") in result.stdout


def test_extractor_finds_shell_strings_and_no_dynamic_keys():
    import importlib.util
    spec = importlib.util.spec_from_file_location("extract_strings", ROOT / "tools" / "extract_strings.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    strings = module.shell_strings()
    assert "Start SysTrail now?" in strings and "Install Kokoro TTS (~{size} download)?" in strings
    assert "{bindir} is not in your PATH: add 'export PATH=\"{bindir}:$PATH\"' to ~/.profile." in strings
    assert module.shell_problems() == []
    assert set(strings) <= set(module.source_strings())


# --- start step: GNOME reload, RAPL group, liveness ----------------------------------------------------
GNOME_START = ["--no-packages", "--no-voices", "--no-rapl-access", "--no-drivetemp", "--start"]


def test_gnome_x11_reloads_shell_before_starting(env):
    result = env.install(*GNOME_START, extra={"DISPLAY": ":0", "FAKE_GNOME_VERSION": "46.0"})
    lines = dry_lines(result)
    replace = lines.index("setsid gnome-shell --replace >/dev/null 2>&1 </dev/null &")
    start = next(i for i, line in enumerate(lines) if line.startswith("setsid -f"))
    assert replace < start
    assert lines.count("gnome-extensions enable systrail@systrail.local") >= 1
    assert "Reloading GNOME Shell" in result.stdout
    assert "press Alt+F2" not in result.stdout
    assert not [c for c in env.recorded() if "--replace" in c or c.startswith("sg ")]


def test_gnome_wayland_never_reloads(env):
    result = env.install(*GNOME_START, extra={"DISPLAY": ":0", "WAYLAND_DISPLAY": "wayland-0",
                                              "XDG_SESSION_TYPE": "wayland"})
    assert not any("--replace" in line for line in dry_lines(result))
    assert "log out and back in" in result.stdout


def test_gnome_extension_already_active_no_reload(env):
    result = env.install(*GNOME_START, extra={"DISPLAY": ":0", "FAKE_GNOME_EXT_STATE": "ACTIVE"})
    assert not any("--replace" in line for line in dry_lines(result))
    assert "already active" in result.stdout
    assert "press Alt+F2" not in result.stdout


def test_start_restarts_an_instance_running_the_previous_code(tmp_path):
    # A dry run assumes that nothing runs, so step_start is called with a fake launcher; what
    # --restart does is covered by test_launcher.py.
    launcher = tmp_path / "load-and-start-systrail.sh"
    launcher.write_text('#!/bin/sh\necho "launcher $*"\n')
    launcher.chmod(0o755)
    source = INSTALL.read_text()
    body = source[source.index("\nstep_start() {"):]
    body = body[:body.index("\n}\n") + 3]
    script = (f"set -euo pipefail; section() {{ :; }}; t() {{ :; }}; has_graphical_session() {{ :; }}\n"
              f"START_NOW=yes PREFIX=/p UI_LANGUAGE=en SYSTEM_MODE=0 VERBOSE=0 DRY_RUN=0\n"
              f"GNOME_EXT_INSTALLED=0 SOURCE_DIR='{tmp_path}'\n{body}\nstep_start")
    result = subprocess.run([BASH, "-c", script], capture_output=True, text=True, timeout=20)
    assert result.returncode == 0, result.stderr
    assert "launcher --restart --prefix /p" in result.stdout


def test_start_declined_keeps_notes_only(env):
    result = env.install("--no-packages", "--no-voices", "--rapl-access", "--no-drivetemp",
                         "--no-start", extra={"DISPLAY": ":0"})
    lines = dry_lines(result)
    assert not any("--replace" in line or line.startswith(("sg ", "setsid -f")) for line in lines)
    assert "press Alt+F2" in result.stdout and "next login" in result.stdout


def test_rapl_group_just_added_starts_through_sg(env):
    result = env.install("--no-packages", "--no-voices", "--no-applet", "--rapl-access",
                         "--no-drivetemp", "--start", extra={"DISPLAY": ":0"})
    lines = dry_lines(result)
    sg = [line for line in lines if line.startswith("sg systrail -c ")]
    assert sg and "setsid -f" in sg[0] and "systrail run" in sg[0]
    assert not any(line.startswith("setsid -f") for line in lines)
    assert "RAPL counters are readable now" in result.stdout


def test_rapl_group_already_effective_no_sg(env):
    result = env.install("--no-packages", "--no-voices", "--no-applet", "--rapl-access",
                         "--no-drivetemp", "--start",
                         extra={"DISPLAY": ":0", "FAKE_GROUPS": "users systrail"})
    lines = dry_lines(result)
    assert not any(line.startswith("sg ") for line in lines)
    assert any(line.startswith("setsid -f") for line in lines)


def test_rapl_without_sg_falls_back_with_note(env):
    (env.bin / "sg").unlink()
    path = f"{env.bin}:/usr/bin:/bin"
    if shutil.which("sg", path=path):
        pytest.skip("a real sg is installed in /usr/bin: cannot simulate its absence")
    result = env.install("--no-packages", "--no-voices", "--no-applet", "--rapl-access",
                         "--no-drivetemp", "--start", extra={"DISPLAY": ":0"})
    lines = dry_lines(result)
    assert any(line.startswith("setsid -f") for line in lines)
    assert "next login" in result.stdout


# --- interpreter, Qt check, package verification ----------------------------------------------------
def test_distribution_python_preferred_over_path(env):
    env._stub("python3", 'echo "Python 3.14.0"\n')               # e.g. Linuxbrew first in PATH
    result = env.install()
    lines = dry_lines(result)
    assert any(line.startswith("/usr/bin/python3 -m venv --system-site-packages") for line in lines)
    assert "Python:" in result.stdout and "/usr/bin/python3" in result.stdout


def test_python_option_and_environment(env):
    custom = env.tmp / "py" / "python3"
    custom.parent.mkdir()
    custom.symlink_to("/usr/bin/python3")
    lines = dry_lines(env.install("--python", str(custom)))
    assert any(line.startswith(f"{custom} -m venv") for line in lines)
    lines = dry_lines(env.install(extra={"SYSTRAIL_PYTHON": str(custom)}))
    assert any(line.startswith(f"{custom} -m venv") for line in lines)


def test_pip_and_setuptools_upgraded_then_installation_verified(env):
    lines = dry_lines(env.install())
    upgrade = next(i for i, line in enumerate(lines) if "pip install --upgrade pip setuptools\\>=61 wheel" in line)
    source = next(i for i, line in enumerate(lines) if f"pip install --upgrade {ROOT}" in line)
    verify = next(i for i, line in enumerate(lines) if "imports systrail and systrail.cli (version 1.0.0)" in line)
    assert upgrade < source < verify
    assert any("loads QtGui and QtWidgets" in line for line in lines)


def source_install(env: Env, snippet: str, extra: Optional[Dict[str, str]] = None):
    """Source install.sh (main is not run) and run ``snippet`` with stub commands only."""
    script = (f"source '{INSTALL}'; DRY_RUN=0; BINDIR='{env.home}/bin'; "
              f"LOG_FILE='{env.home}/systrail.log'; VENV_DIR='{env.home}/venv'; {snippet}")
    full = env.environ(extra=extra)
    return subprocess.run([BASH, "-c", script], env=full, capture_output=True, text=True, timeout=60)


def fake_venv(env: Env, body: str) -> Path:
    venv = env.home / "venv"
    (venv / "bin").mkdir(parents=True)
    python = venv / "bin" / "python"
    python.write_text("#!/bin/sh\n" + body)
    python.chmod(0o755)
    return venv


def test_verify_installation_detects_unknown_package(env):
    fake_venv(env, "exit 1\n")                                    # import systrail fails
    result = source_install(env, "verify_installation")
    assert result.returncode != 0 and "import systrail" in result.stderr


def test_verify_installation_version_mismatch_and_success(env):
    fake_venv(env, 'echo "0.9"\n')
    result = source_install(env, "verify_installation")
    assert result.returncode != 0 and "0.9" in result.stderr
    (env.home / "venv/bin/python").write_text('#!/bin/sh\necho "1.0.0"\n')
    result = source_install(env, "verify_installation")
    assert result.returncode == 0 and "1.0.0" in result.stdout


def test_qt_available_requires_qtgui_and_an_application(env):
    fake_venv(env, f'echo "$QT_QPA_PLATFORM $*" >> "{env.calls}"\nexit 1\n')
    result = source_install(env, "qt_available && echo YES || echo NO")
    assert result.stdout.strip() == "NO"
    call = env.recorded()[0]
    assert call.startswith("offscreen -c") and "QtGui" in call and "QApplication" in call


def test_venv_built_with_another_interpreter_is_rebuilt(env):
    venv = fake_venv(env, "exit 0\n")
    (venv / "pyvenv.cfg").write_text("home = /home/linuxbrew/.linuxbrew/bin\n")
    result = source_install(env, "PYTHON=/usr/bin/python3; venv_matches_python && echo SAME || echo OTHER")
    assert result.stdout.strip() == "OTHER"
    (venv / "pyvenv.cfg").write_text("home = /usr/bin\n")
    result = source_install(env, "PYTHON=/usr/bin/python3; venv_matches_python && echo SAME || echo OTHER")
    assert result.stdout.strip() == "SAME"


# --- launcher integration ---------------------------------------------------------------------------
def test_installer_installs_the_launcher(env):
    lines = dry_lines(env.install())
    app = env.home / ".local/share/systrail/launcher"
    bindir = env.home / ".local/bin"
    assert f"install -D -m 0755 {ROOT}/load-and-start-systrail.sh {app}/load-and-start-systrail.sh" in lines
    assert f"install -D -m 0644 {ROOT}/scripts/lib/common.sh {app}/scripts/lib/common.sh" in lines
    assert f"install -D -m 0644 {ROOT}/scripts/lib/sensors.sh {app}/scripts/lib/sensors.sh" in lines
    assert f"ln -sfn {app}/load-and-start-systrail.sh {bindir}/systrail-start" in lines
    assert f"manifest += file:{bindir}/systrail-start" in lines
    assert f"manifest += dir:{app}" in lines


def test_installer_start_now_runs_the_launcher(env):
    result = env.install("--start", extra={"DISPLAY": ":0"})
    out = result.stdout
    assert out.index("--- Start ---") < out.index("--- Starting SysTrail ---") < out.index("--- Done ---")
    assert "imports systrail and a working Qt binding" in out          # launcher's own plan


def test_start_declined_mentions_the_launcher(env):
    result = env.install("--no-start", extra={"DISPLAY": ":0"})
    assert "systrail-start" in result.stdout
    assert "--- Starting SysTrail ---" not in result.stdout


def test_uninstall_without_manifest_removes_the_launcher(env):
    result = env.run(UNINSTALL, ["--dry-run", "--yes"])
    lines = dry_lines(result)
    assert f"rm -rf -- {env.home}/.local/bin/systrail-start" in lines
    assert f"rm -rf -- {env.home}/.local/share/systrail/launcher" in lines


def test_kokoro_voice_follows_the_voice_language(env):
    result = env.run(INSTALL, ["--dry-run", "--yes", "--non-interactive", "--kokoro",
                               "--language", "en", "--voice-language", "fr"])
    line = wizard_line(result)
    assert "--kokoro-voice ff_siwis" in line and "--voice-language fr" in line
    result = env.run(INSTALL, ["--dry-run", "--yes", "--non-interactive", "--kokoro",
                               "--language", "ko"])
    assert "--kokoro-voice " not in wizard_line(result)             # Kokoro has no Korean voice


@pytest.mark.parametrize("distro, version, expected", [
    ("ubuntu", "22.04", "qttranslations5-l10n"), ("ubuntu", "24.04", "qt6-translations-l10n"),
    ("debian", "12", "qttranslations5-l10n"), ("linuxmint", "21", "qttranslations5-l10n"),
    ("fedora", "41", "qt6-qttranslations"), ("rhel", "9", "qt5-qttranslations"),
    ("gentoo", "", "dev-qt/qttranslations:5"),
])
def test_qt_translations_package(distro, version, expected):
    assert expected in bash_lib(f'packages_for {distro} "{version}" gnome').stdout.split()


# --- GNOME extension: install, verification, enabling ------------------------------------------------
GS_STUB = """echo "gsettings $*" >> "{calls}"
d="${{FAKE_GS_DIR:-/nonexistent}}"
case "$1" in
  get) if [ -f "$d/$3" ]; then cat "$d/$3"; else
         case "$3" in disable-user-extensions) echo false ;; *) echo "@as []" ;; esac; fi ;;
  set) printf '%s\\n' "$4" > "$d/$3" ;;
esac
"""
UUID = "systrail@systrail.local"


def gsettings(env: Env, **values: str) -> Path:
    """Install a stateful gsettings stub (one file per org.gnome.shell key)."""
    store = env.tmp / "gsettings"
    store.mkdir(exist_ok=True)
    for key, value in values.items():
        (store / key.replace("_", "-")).write_text(value + "\n")
    env._stub("gsettings", GS_STUB.format(calls=env.calls))
    return store


def gs_value(store: Path, key: str) -> str:
    path = store / key
    return path.read_text().strip() if path.exists() else ""


def gnome_install(env: Env, version: str = "46.0", state: Optional[str] = None,
                  session: str = "x11", option: str = "ask", answers: Optional[str] = None,
                  store: Optional[Path] = None):
    """Run install_gnome_applet for real against the fake home and stub commands only."""
    store = store if store is not None else gsettings(env)
    extra = {"FAKE_GNOME_VERSION": version, "FAKE_GS_DIR": str(store),
             "SYSTRAIL_GNOME_VERIFY_TIMEOUT": "0"}
    if state is not None:
        extra["FAKE_GNOME_EXT_STATE"] = state
    if answers is not None:
        extra["SYSTRAIL_FORCE_PROMPTS"] = "1"
    manifest = env.home / "manifest"
    manifest.touch()
    script = (f"source '{INSTALL}'; DRY_RUN=0; MANIFEST='{manifest}'; "
              f"DATADIR='{env.home}/.local/share'; APPLETS_DIR='{APPLETS}'; SESSION={session}; "
              f"DESKTOP=gnome; GNOME_EXT_OPT={option}; install_gnome_applet; "
              'echo "RESULT enabled=$GNOME_EXT_ENABLED active=$GNOME_EXT_ACTIVE"')
    result = subprocess.run([BASH, "-c", script], env=env.environ(extra=extra),
                            input=answers or "", capture_output=True, text=True, timeout=60)
    return result, manifest.read_text().splitlines()


def ext_dir(env: Env) -> Path:
    return env.home / ".local/share/gnome-shell/extensions" / UUID


def test_gnome_42_installs_and_verifies_the_legacy_copy(env):
    result, manifest = gnome_install(env, version="42.9")
    assert result.returncode == 0, result.stderr
    meta = json.loads((ext_dir(env) / "metadata.json").read_text())
    assert "42" in meta["shell-version"] and (ext_dir(env) / "extension.js").is_file()
    for line in ("✓ metadata.json is valid", f"✓ uuid {UUID}", "✓ extension.js present",
                 "✓ GNOME Shell 42 is listed in shell-version"):
        assert line in result.stdout
    assert f"gnome-ext:{UUID}" in manifest and f"dir:{ext_dir(env)}" in manifest


def test_gnome_46_installs_the_modern_copy(env):
    result, _ = gnome_install(env, version="46.0")
    assert "45" in json.loads((ext_dir(env) / "metadata.json").read_text())["shell-version"]
    assert "✓ GNOME Shell 46 is listed in shell-version" in result.stdout


def test_gnome_unknown_version_installs_modern_with_warning(env):
    result, _ = gnome_install(env, version="(development build)")
    assert "cannot read the GNOME Shell version" in result.stderr
    assert "45" in json.loads((ext_dir(env) / "metadata.json").read_text())["shell-version"]
    assert "unknown GNOME Shell version" in result.stderr


def test_gnome_version_mismatch_warns_but_never_changes_validation(env):
    result, _ = gnome_install(env, version="50.1")
    assert "✗ GNOME Shell 50 is not listed in shell-version" in result.stdout
    assert "disable-extension-version-validation" in result.stdout
    assert not any("disable-extension-version-validation" in c for c in env.recorded())


def test_fresh_copy_is_enabled_through_gsettings(env):
    store = gsettings(env, enabled_extensions="['other@x']",
                      disabled_extensions=f"['{UUID}', 'b@x']")
    result, manifest = gnome_install(env, store=store)       # shell does not know it yet
    assert gs_value(store, "enabled-extensions") == f"['other@x', '{UUID}']"
    assert gs_value(store, "disabled-extensions") == "['b@x']"
    assert f"gnome-gsettings-enabled:{UUID}" in manifest
    assert f"gnome-gsettings-disabled:{UUID}" in manifest
    assert "✓ SysTrail GNOME extension enabled" in result.stdout
    assert "loaded when GNOME Shell reloads" in result.stdout
    assert "RESULT enabled=1 active=0" in result.stdout


def test_known_disabled_extension_uses_gnome_extensions(env):
    store = gsettings(env)
    result, manifest = gnome_install(env, state="DISABLED", store=store)
    assert f"gnome-extensions enable {UUID}" in env.recorded()
    assert not any(c.startswith("gsettings set org.gnome.shell enabled") for c in env.recorded())
    assert not any(line.startswith("gnome-gsettings-enabled") for line in manifest)


def test_already_active_extension_changes_nothing(env):
    store = gsettings(env, enabled_extensions=f"['{UUID}']")
    result, manifest = gnome_install(env, state="ACTIVE", store=store)
    assert f"gnome-extensions enable {UUID}" not in env.recorded()
    assert not any(c.startswith("gsettings set") for c in env.recorded())
    assert f"✓ SysTrail GNOME extension: ACTIVE" in result.stdout
    assert "only used as a fallback" in result.stdout
    assert "RESULT enabled=1 active=1" in result.stdout


@pytest.mark.parametrize("answer, allowed", [("y\n", True), ("n\n", False)])
def test_disabled_user_extensions_is_asked(env, answer, allowed):
    store = gsettings(env, disable_user_extensions="true")
    result, manifest = gnome_install(env, store=store, option="yes", answers=answer)
    assert "disable-user-extensions" in result.stdout
    assert gs_value(store, "disable-user-extensions") == ("false" if allowed else "true")
    assert ("gnome-gsettings-user-extensions:true" in manifest) is allowed
    assert ("RESULT enabled=1" in result.stdout) is allowed


def test_error_state_prints_the_journal_hint(env):
    result, _ = gnome_install(env, state="ERROR")
    assert "✗ SysTrail GNOME extension: ERROR" in result.stdout
    assert "journalctl --user -b -g systrail" in result.stdout
    assert "journalctl /usr/bin/gnome-shell -b" in result.stdout
    assert "tray icons stay visible" in result.stdout
    assert "RESULT enabled=1 active=0" in result.stdout


def test_wayland_fresh_copy_is_pending_login_not_failure(env):
    result, _ = gnome_install(env, session="wayland")
    assert "✓ SysTrail GNOME extension: enabled, active after the next login (Wayland)" in result.stdout
    assert result.returncode == 0 and "✗" not in result.stdout


def test_gnome_extension_no_leaves_it_disabled(env):
    store = gsettings(env)
    result, manifest = gnome_install(env, option="no", store=store)
    assert "not enabled" in result.stdout and "RESULT enabled=0" in result.stdout
    assert not any(c.startswith(("gsettings set", f"gnome-extensions enable {UUID}"))
                   for c in env.recorded())
    assert (ext_dir(env) / "metadata.json").exists()          # installed, just not enabled


def test_interactive_question_default_yes(env):
    store = gsettings(env)
    result, _ = gnome_install(env, answers="\n", store=store)
    assert "Enable the SysTrail GNOME extension (live curves in the top bar)? [Y/n]" in result.stdout
    assert UUID in gs_value(store, "enabled-extensions")


def test_incomplete_extension_falls_back_to_tray_icons(env, tmp_path):
    broken = tmp_path / "applets" / "gnome" / UUID
    broken.mkdir(parents=True)
    (broken / "metadata.json").write_text('{"uuid": "other@x", "shell-version": ["46"]}')
    store = gsettings(env)
    manifest = env.home / "manifest"
    manifest.touch()
    script = (f"source '{INSTALL}'; DRY_RUN=0; MANIFEST='{manifest}'; "
              f"DATADIR='{env.home}/.local/share'; APPLETS_DIR='{tmp_path}/applets'; SESSION=x11; "
              "install_gnome_applet; echo \"RESULT enabled=$GNOME_EXT_ENABLED\"")
    result = subprocess.run([BASH, "-c", script], capture_output=True, text=True, timeout=60,
                            env=env.environ(extra={"FAKE_GS_DIR": str(store)}))
    assert "✗ uuid mismatch" in result.stdout and "✗ extension.js is missing" in result.stdout
    assert "tray icons are used instead" in result.stderr and "RESULT enabled=0" in result.stdout


def test_dry_run_passes_the_answer_to_the_launcher(env):
    result = env.install("--gnome-extension=no", "--start", desktop="GNOME",
                         extra={"DISPLAY": ":0"})
    assert "not enabled" in result.stdout
    assert f"gnome-extensions enable {UUID}" not in dry_lines(result)
    result = env.install("--gnome-extension", "maybe")
    assert result.returncode != 0 and "--gnome-extension" in result.stderr


def test_kde_plasmoid_is_verified(env):
    env._stub("kpackagetool6", f'echo "kpackagetool6 $*" >> "{env.calls}"\n'
                               'case "$*" in *--list*) echo "org.systrail.monitor" ;; '
                               '*--show*) exit 1 ;; esac\n')
    manifest = env.home / "manifest"
    manifest.touch()
    script = (f"source '{INSTALL}'; DRY_RUN=0; MANIFEST='{manifest}'; APPLETS_DIR='{APPLETS}'; "
              "install_kde_applet; printf '%s\\n' \"${NOTES[@]}\"")
    result = subprocess.run([BASH, "-c", script], capture_output=True, text=True, timeout=60,
                            env=env.environ(desktop="KDE", extra={"FAKE_PLASMA": "6"}))
    assert "✓ Plasma widget org.systrail.monitor installed" in result.stdout
    assert "Add Widgets" in result.stdout


def test_uninstall_restores_gnome_settings(env):
    store = gsettings(env, enabled_extensions="['a@x']", disabled_extensions=f"['{UUID}']",
                      disable_user_extensions="true")
    _, manifest = gnome_install(env, option="yes", store=store, answers="y\n")
    assert gs_value(store, "enabled-extensions") == f"['a@x', '{UUID}']"
    assert gs_value(store, "disable-user-extensions") == "false"
    path = env.home / ".local/share/systrail/install-manifest"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("# SysTrail install manifest v1\n# mode: user prefix=" + str(env.home / ".local")
                    + "\n" + "\n".join(manifest) + "\n")
    result = env.run(UNINSTALL, ["--yes", "--keep-config", "--keep-packages"],
                     extra={"FAKE_GS_DIR": str(store)})
    assert result.returncode == 0, result.stderr
    assert gs_value(store, "enabled-extensions") == "['a@x']"
    assert gs_value(store, "disabled-extensions") == f"['{UUID}']"
    assert gs_value(store, "disable-user-extensions") == "true"
    assert not ext_dir(env).exists()


def test_uninstall_dry_run_plans_the_gsettings_restore(env):
    path = env.home / ".local/share/systrail/install-manifest"
    path.parent.mkdir(parents=True)
    path.write_text(f"# SysTrail install manifest v1\ngnome-ext:{UUID}\n"
                    f"gnome-gsettings-enabled:{UUID}\ngnome-gsettings-user-extensions:true\n")
    result = env.run(UNINSTALL, ["--dry-run", "--yes"])
    lines = dry_lines(result)
    assert f"gsettings: remove {UUID} in org.gnome.shell enabled-extensions" in lines
    assert "gsettings set org.gnome.shell disable-user-extensions true" in lines
    assert not any(c.startswith("gsettings") for c in env.recorded())
