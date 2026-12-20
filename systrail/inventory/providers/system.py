"""Operating system section: distribution, kernel, desktop, boot, virtualization, security."""

from __future__ import annotations

import logging
from typing import Optional, Tuple

from systrail.core.units import format_duration
from systrail.i18n import N_
from systrail.inventory.base import PROVIDERS, InventoryContext, Provider
from systrail.inventory.node import InventoryNode

log = logging.getLogger(__name__)

#: Substrings of DMI vendor/product (lower case) -> virtualization technology.
_DMI_HYPERVISORS: Tuple[Tuple[str, str], ...] = (
    ("qemu", "qemu"), ("kvm", "kvm"), ("vmware", "vmware"), ("virtualbox", "oracle"),
    ("innotek", "oracle"), ("xen", "xen"), ("parallels", "parallels"), ("bochs", "bochs"),
    ("amazon ec2", "amazon"), ("google compute engine", "google"),
    ("virtual machine", "microsoft"), ("hyper-v", "microsoft"),
)

#: Desktop -> command printing the desktop version on its first line.
_DESKTOP_VERSION_COMMANDS = {
    "gnome": ["gnome-shell", "--version"],
    "kde": ["plasmashell", "--version"],
    "xfce": ["xfce4-session", "--version"],
    "lxde": ["lxpanel", "--version"],
    "lxqt": ["lxqt-session", "--version"],
    "cinnamon": ["cinnamon", "--version"],
    "mate": ["mate-session", "--version"],
}


def detect_virtualization(ctx: InventoryContext) -> str:
    """Virtualization technology, ``"none"`` on bare metal.

    ``systemd-detect-virt`` is authoritative when installed (it exits with status 1 and prints
    ``none`` on bare metal, which the runner reports as an error: the heuristics below then
    reach the same conclusion). Otherwise DMI strings and the ``hypervisor`` CPU flag are used.
    """
    output = ctx.run_optional(["systemd-detect-virt"])
    if output and output.strip():
        return output.strip().splitlines()[0]
    fs = ctx.fs
    dmi = " ".join(fs.read_optional(f"/sys/class/dmi/id/{name}", "") or ""
                   for name in ("sys_vendor", "product_name", "board_vendor")).lower()
    for needle, name in _DMI_HYPERVISORS:
        if needle in dmi:
            return name
    cpuinfo = fs.read_optional("/proc/cpuinfo", "") or ""
    for line in cpuinfo.splitlines():
        if line.startswith("flags") and " hypervisor" in f" {line.split(':', 1)[-1]} ":
            return "vm (unknown hypervisor)"
    return "none"


def detect_container(ctx: InventoryContext) -> str:
    """Container runtime hint from marker files, ``"none"`` otherwise."""
    fs = ctx.fs
    if fs.exists("/.dockerenv"):
        return "docker"
    if fs.exists("/run/.containerenv"):
        return "podman"
    hint = ctx.env.get("container", "").strip()
    return hint or "none"


def secure_boot_state(ctx: InventoryContext) -> Optional[str]:
    """``enabled``/``disabled`` from the SecureBoot EFI variable, ``None`` when unreadable.

    efivarfs files start with a 4-byte attribute header; the last byte is the value.
    """
    for path in ctx.fs.glob("/sys/firmware/efi/efivars/SecureBoot-*"):
        try:
            with open(ctx.fs.path(path), "rb") as handle:
                data = handle.read()
        except OSError:
            continue
        if data:
            return "enabled" if data[-1] == 1 else "disabled"
    return None


def selinux_state(ctx: InventoryContext) -> str:
    value = ctx.fs.read_optional("/sys/fs/selinux/enforce")
    if value is None:
        return "disabled" if not ctx.fs.isdir("/sys/fs/selinux") else "unknown"
    return "enforcing" if value == "1" else "permissive"


def apparmor_state(ctx: InventoryContext) -> str:
    value = ctx.fs.read_optional("/sys/module/apparmor/parameters/enabled")
    if value is None:
        return "not available"
    return "enabled" if value.upper().startswith("Y") else "disabled"


def package_count(ctx: InventoryContext) -> Optional[str]:
    """Number of installed native packages and the database used, ``None`` if unknown."""
    family = ctx.platform.distro_family
    if family == "gentoo" or ctx.fs.isdir("/var/db/pkg"):
        entries = ctx.fs.glob("/var/db/pkg/*/*")
        if entries:
            return f"{len(entries)} (portage)"
    probes = (
        (("debian",), ["dpkg-query", "-f", ".\\n", "-W"], "dpkg"),
        (("redhat", "suse"), ["rpm", "-qa"], "rpm"),
        (("arch",), ["pacman", "-Qq"], "pacman"),
    )
    for families, command, label in probes:
        if family in families or family == "unknown":
            output = ctx.run_optional(command, timeout=15.0)
            if output is not None:
                count = sum(1 for line in output.splitlines() if line.strip())
                return f"{count} ({label})"
    return None


def count_lines(output: Optional[str], skip_header: bool = False) -> Optional[int]:
    if output is None:
        return None
    lines = [line for line in output.splitlines() if line.strip()]
    return max(0, len(lines) - (1 if skip_header else 0))


@PROVIDERS.register("os")
class OperatingSystemProvider(Provider):
    """Distribution, kernel, desktop session, boot mode, virtualization and security modules."""

    name = "os"
    title = N_("Operating system")

    def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
        fs = ctx.fs
        info = ctx.platform
        uname = ctx.uname()

        distro = node.add(N_("Distribution"), info.distro_name)
        distro.add_if(N_("ID"), info.distro_id)
        distro.add_if(N_("Version"), info.distro_version)
        distro.add(N_("Family"), info.distro_family)
        distro.add_if(N_("Package manager"), info.package_manager)

        kernel = node.add(N_("Kernel"), fs.read_optional("/proc/sys/kernel/osrelease")
                          or info.kernel or getattr(uname, "release", ""))
        kernel.add_if(N_("Version"), fs.read_optional("/proc/sys/kernel/version")
                      or getattr(uname, "version", ""))
        kernel.add_if(N_("Architecture"), getattr(uname, "machine", ""))

        node.add_if(N_("Hostname"), fs.read_optional("/proc/sys/kernel/hostname")
                    or getattr(uname, "nodename", ""))
        node.add(N_("Init system"), info.init_system)

        desktop = info.desktop
        if info.desktop_raw and info.desktop_raw.lower() != desktop:
            desktop = f"{desktop} ({info.desktop_raw})"
        desktop_node = node.add(N_("Desktop"), desktop)
        command = _DESKTOP_VERSION_COMMANDS.get(info.desktop)
        if command:
            output = ctx.run_optional(command)
            if output and output.strip():
                desktop_node.add(N_("Version"), output.strip().splitlines()[0])
        node.add(N_("Session type"), info.session_type)

        uptime = fs.read_optional("/proc/uptime")
        if uptime:
            try:
                node.add(N_("Uptime"), format_duration(float(uptime.split()[0])))
            except (ValueError, IndexError):
                log.debug("malformed /proc/uptime: %r", uptime)

        uefi = fs.isdir("/sys/firmware/efi")
        node.add(N_("Boot mode"), "UEFI" if uefi else "BIOS (legacy)")
        if uefi:
            node.add_if(N_("Secure Boot"), secure_boot_state(ctx))

        node.add(N_("Virtualization"), detect_virtualization(ctx))
        node.add(N_("Container"), detect_container(ctx))
        node.add(N_("SELinux"), selinux_state(ctx))
        node.add(N_("AppArmor"), apparmor_state(ctx))

        node.add_if(N_("Packages"), package_count(ctx))
        snaps = count_lines(ctx.run_optional(["snap", "list"], timeout=10.0), skip_header=True)
        if snaps:
            node.add(N_("Snap packages"), snaps)
        flatpaks = count_lines(ctx.run_optional(["flatpak", "list", "--app", "--columns=application"],
                                                timeout=10.0))
        if flatpaks:
            node.add(N_("Flatpak applications"), flatpaks)
