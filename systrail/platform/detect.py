"""Platform detection facade: distribution, package manager, desktop, session, init, kernel."""

from __future__ import annotations

import logging
import os
from dataclasses import asdict, dataclass
from typing import Dict, Mapping, Optional, Tuple

from systrail.collectors.base import CommandRunner, SysFS
from systrail.platform.desktop import detect_desktop, detect_session_type
from systrail.platform.osrelease import read_distro_release

log = logging.getLogger(__name__)

#: Package managers per family: (program probed with ``which``, reported name), by preference.
PACKAGE_MANAGERS: Dict[str, Tuple[Tuple[str, str], ...]] = {
    "debian": (("apt-get", "apt"),),
    "redhat": (("dnf", "dnf"), ("yum", "yum")),
    "gentoo": (("emerge", "emerge"),),
    "arch": (("pacman", "pacman"),),
    "suse": (("zypper", "zypper"),),
}

#: Probe order when the family is unknown.
_ALL_MANAGERS: Tuple[Tuple[str, str], ...] = (
    ("apt-get", "apt"), ("dnf", "dnf"), ("yum", "yum"), ("zypper", "zypper"),
    ("pacman", "pacman"), ("emerge", "emerge"),
)

INIT_SYSTEMS: Tuple[str, ...] = ("systemd", "openrc", "sysvinit", "unknown")


@dataclass(frozen=True)
class PlatformInfo:
    """Immutable description of the running platform (Value Object)."""

    distro_id: str
    distro_name: str
    distro_version: str
    distro_family: str
    package_manager: str
    desktop: str
    desktop_raw: str
    session_type: str
    init_system: str
    kernel: str

    def to_dict(self) -> Dict[str, str]:
        """Plain mapping, convenient for JSON output and the doctor command."""
        return asdict(self)


def detect_package_manager(family: str, runner: CommandRunner) -> str:
    """Return the package manager consistent with ``family`` that is installed, or ``""``.

    For a known family only that family's tools are considered (finding ``apt-get`` on a
    Fedora box, e.g. through a container toolbox, must not make the installer use it). For an
    unknown family every supported tool is probed.
    """
    candidates = PACKAGE_MANAGERS.get(family, _ALL_MANAGERS)
    for program, name in candidates:
        try:
            if runner.which(program):
                return name
        except OSError as exc:            # defensive: broken PATH entries
            log.debug("which(%s) failed: %s", program, exc)
    return ""


def detect_init_system(fs: SysFS) -> str:
    """Identify PID 1: ``systemd``, ``openrc``, ``sysvinit`` or ``unknown``.

    ``/run/systemd/system`` is the canonical "booted with systemd" test (``sd_booted(3)``);
    ``/run/openrc`` is created by OpenRC, which usually runs under a sysvinit-style PID 1.
    """
    comm = (fs.read_optional("/proc/1/comm", "") or "").strip()
    if fs.isdir("/run/systemd/system") or comm == "systemd":
        return "systemd"
    if fs.exists("/run/openrc") or comm == "openrc-init":
        return "openrc"
    if comm == "init":
        return "sysvinit"
    return "unknown"


def detect_kernel(fs: SysFS) -> str:
    """Kernel release from ``/proc/sys/kernel/osrelease`` (``os.uname`` on the live system)."""
    release = fs.read_optional("/proc/sys/kernel/osrelease")
    if release:
        return release
    if fs.root == "/":
        try:
            return os.uname().release
        except (AttributeError, OSError):  # non-POSIX interpreter
            return ""
    return ""


def detect_platform(fs: Optional[SysFS] = None, env: Optional[Mapping[str, str]] = None,
                    runner: Optional[CommandRunner] = None) -> PlatformInfo:
    """Detect the platform (Facade over the specialized detectors). Never raises."""
    fs = fs or SysFS()
    env = os.environ if env is None else env
    runner = runner or CommandRunner()
    release = read_distro_release(fs)
    family = release.family
    desktop, desktop_raw = detect_desktop(env)
    return PlatformInfo(
        distro_id=release.distro_id,
        distro_name=release.name or release.distro_id,
        distro_version=release.version,
        distro_family=family,
        package_manager=detect_package_manager(family, runner),
        desktop=desktop,
        desktop_raw=desktop_raw,
        session_type=detect_session_type(env),
        init_system=detect_init_system(fs),
        kernel=detect_kernel(fs),
    )
