"""Platform detection: Linux distribution and family, package manager, desktop environment,
session type (X11/Wayland), init system, kernel, and system tray capability.

All I/O goes through an injected :class:`~systrail.collectors.base.SysFS`, environment mapping
and :class:`~systrail.collectors.base.CommandRunner`, so detection is tested on fixtures.
"""

from __future__ import annotations

from systrail.platform.desktop import DESKTOPS, SESSION_TYPES, detect_desktop, detect_session_type
from systrail.platform.detect import (INIT_SYSTEMS, PACKAGE_MANAGERS, PlatformInfo,
                                      detect_init_system, detect_kernel, detect_package_manager,
                                      detect_platform)
from systrail.platform.osrelease import (FAMILIES, DistroRelease, distro_family,
                                         parse_os_release, read_distro_release)
from systrail.platform.tray import MECHANISMS, TraySupport, tray_support

__all__ = [
    "DESKTOPS", "SESSION_TYPES", "INIT_SYSTEMS", "PACKAGE_MANAGERS", "FAMILIES", "MECHANISMS",
    "PlatformInfo", "DistroRelease", "TraySupport",
    "detect_platform", "detect_desktop", "detect_session_type", "detect_init_system",
    "detect_kernel", "detect_package_manager", "distro_family", "parse_os_release",
    "read_distro_release", "tray_support",
]
