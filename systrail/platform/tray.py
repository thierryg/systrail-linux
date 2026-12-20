"""System tray capability of the detected desktop (used by the installer and ``doctor``).

Two protocols exist on Linux: the freedesktop **StatusNotifierItem** (SNI, D-Bus based, works
on X11 and Wayland) and the legacy **XEmbed** system tray (X11 only). Qt picks SNI when a
``StatusNotifierWatcher`` is registered on the session bus and falls back to XEmbed otherwise.
"""

from __future__ import annotations

from dataclasses import dataclass

from systrail.i18n import N_, tr
from systrail.platform.detect import PlatformInfo

MECHANISMS = ("sni", "xembed", "none")

_ADVICE_GNOME_UBUNTU = N_("The Ubuntu AppIndicators extension shows the tray icon; keep it enabled.")
_ADVICE_GNOME = N_("GNOME needs the 'AppIndicator and KStatusNotifierItem Support' extension.")
_ADVICE_KDE = N_("KDE Plasma supports tray icons natively (StatusNotifierItem).")
_ADVICE_XFCE = N_("Xfce: add the 'Status Tray Plugins' item to a panel if the icon is hidden.")
_ADVICE_LXQT = N_("LXQt supports tray icons natively (Status Notifier plugin).")
_ADVICE_CINNAMON = N_("Cinnamon supports tray icons natively (XApp status applet).")
_ADVICE_MATE = N_("MATE: keep the Notification Area applet in a panel.")
_ADVICE_LXDE = N_("LXDE uses XEmbed: add the 'System Tray' plugin to lxpanel.")
_ADVICE_LXDE_WAYLAND = N_("LXDE has no system tray on Wayland: use an X11 session.")
_ADVICE_OTHER_X11 = N_("Your panel must provide a system tray (StatusNotifierItem or XEmbed).")
_ADVICE_OTHER_WAYLAND = N_("Your panel must provide a StatusNotifierItem tray (e.g. waybar tray).")
_ADVICE_NONE = N_("No graphical session detected: use the dashboard or the CLI instead.")


@dataclass(frozen=True)
class TraySupport:
    """Whether a tray icon can be shown, through which protocol, and a hint for the user."""

    available: bool
    mechanism: str     # "sni" | "xembed" | "none"
    advice: str        # translated, short, user-facing hint


def _make(available: bool, mechanism: str, advice: str) -> TraySupport:
    return TraySupport(available=available, mechanism=mechanism, advice=tr(advice))


def tray_support(info: PlatformInfo) -> TraySupport:
    """Assess tray support for ``info`` (pure function, no I/O).

    GNOME Shell has no tray of its own: Ubuntu (and Pop!_OS) ship the AppIndicator extension
    enabled, elsewhere it must be installed, hence ``available=False`` with an advice.
    """
    desktop = info.desktop
    raw = info.desktop_raw.lower()
    session = info.session_type
    if session not in ("x11", "wayland") and desktop in ("unknown", ""):
        return _make(False, "none", _ADVICE_NONE)
    if desktop == "gnome":
        vendor = "ubuntu" in raw or "pop" in raw or info.distro_id in ("ubuntu", "pop")
        if vendor:
            return _make(True, "sni", _ADVICE_GNOME_UBUNTU)
        return _make(False, "sni", _ADVICE_GNOME)
    if desktop == "kde":
        return _make(True, "sni", _ADVICE_KDE)
    if desktop == "xfce":
        return _make(True, "sni", _ADVICE_XFCE)
    if desktop == "lxqt":
        return _make(True, "sni", _ADVICE_LXQT)
    if desktop == "cinnamon":
        return _make(True, "sni", _ADVICE_CINNAMON)
    if desktop == "mate":
        return _make(True, "sni", _ADVICE_MATE)
    if desktop == "lxde":
        if session == "wayland":
            return _make(False, "none", _ADVICE_LXDE_WAYLAND)
        return _make(True, "xembed", _ADVICE_LXDE)
    # "other" / "unknown" with a display: Unity, Budgie, Pantheon, tiling WMs...
    if session == "wayland" or "unity" in raw:
        return _make(True, "sni", _ADVICE_OTHER_WAYLAND if session == "wayland"
                     else _ADVICE_OTHER_X11)
    return _make(True, "xembed", _ADVICE_OTHER_X11)
