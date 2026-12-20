"""Desktop environment and display-server (session type) detection.

Detection only reads environment variables, which are injected as a mapping, so every desktop
and session combination is unit-tested without a graphical session.
"""

from __future__ import annotations

from typing import Mapping, Optional, Tuple

#: Desktop identifiers returned by :func:`detect_desktop`.
DESKTOPS: Tuple[str, ...] = ("gnome", "kde", "xfce", "lxde", "lxqt", "cinnamon", "mate",
                             "other", "unknown")

#: ``XDG_CURRENT_DESKTOP`` tokens (lower case) mapped to a desktop identifier.
_XDG_TOKENS = {
    "gnome": "gnome", "gnome-classic": "gnome", "gnome-flashback": "gnome",
    "kde": "kde", "plasma": "kde",
    "xfce": "xfce", "xfce4": "xfce",
    "lxde": "lxde",
    "lxqt": "lxqt",
    "x-cinnamon": "cinnamon", "cinnamon": "cinnamon",
    "mate": "mate",
}

#: Vendor prefixes that appear in front of the real desktop name ("ubuntu:GNOME", "pop:GNOME").
_VENDOR_TOKENS = frozenset({"ubuntu", "pop", "zorin", "budgie", "unity7"})

#: Session names (DESKTOP_SESSION, GDMSESSION, XDG_SESSION_DESKTOP) by prefix, checked in order.
_SESSION_PREFIXES: Tuple[Tuple[str, str], ...] = (
    ("gnome", "gnome"), ("ubuntu", "gnome"), ("pop", "gnome"),
    ("plasma", "kde"), ("kde", "kde"),
    ("xfce", "xfce"), ("xubuntu", "xfce"),
    ("lxqt", "lxqt"), ("lubuntu", "lxqt"),
    ("lxde", "lxde"),
    ("cinnamon", "cinnamon"),
    ("mate", "mate"),
)

SESSION_TYPES: Tuple[str, ...] = ("x11", "wayland", "tty", "unknown")


def _map_session_name(value: str) -> Optional[str]:
    name = value.strip().lower()
    if not name:
        return None
    if "/" in name:                       # some display managers store a path
        name = name.rstrip("/").rsplit("/", 1)[-1]
    if name.endswith(".desktop"):
        name = name[: -len(".desktop")]
    for prefix, desktop in _SESSION_PREFIXES:
        if name.startswith(prefix):
            return desktop
    return None


def detect_desktop(env: Mapping[str, str]) -> Tuple[str, str]:
    """Return ``(desktop, raw)`` where ``raw`` is the variable value the answer came from.

    ``XDG_CURRENT_DESKTOP`` is authoritative (a colon-separated list, most specific first,
    possibly prefixed with a vendor name such as ``ubuntu:GNOME``). Session-name variables are
    only consulted when it is absent; ``KDE_FULL_SESSION`` is the last-resort hint used by old
    KDE releases.
    """
    current = env.get("XDG_CURRENT_DESKTOP", "").strip()
    if current:
        tokens = [token.strip().lower() for token in current.split(":") if token.strip()]
        for token in tokens:
            if token in _XDG_TOKENS:
                return _XDG_TOKENS[token], current
        if tokens and all(token in _VENDOR_TOKENS for token in tokens) and "ubuntu" in tokens:
            return "gnome", current        # plain "ubuntu" is the Ubuntu GNOME session
        return "other", current
    for var in ("XDG_SESSION_DESKTOP", "DESKTOP_SESSION", "GDMSESSION"):
        value = env.get(var, "").strip()
        if value:
            mapped = _map_session_name(value)
            if mapped:
                return mapped, value
    if env.get("KDE_FULL_SESSION", "").strip().lower() in ("true", "1", "yes"):
        return "kde", "KDE"
    for var in ("XDG_SESSION_DESKTOP", "DESKTOP_SESSION", "GDMSESSION"):
        value = env.get(var, "").strip()
        if value and value.lower() not in ("default", "none"):
            return "other", value
    return "unknown", ""


def detect_session_type(env: Mapping[str, str]) -> str:
    """Return ``"x11"``, ``"wayland"``, ``"tty"`` or ``"unknown"`` from the environment.

    ``XDG_SESSION_TYPE`` (set by logind) wins; otherwise ``WAYLAND_DISPLAY`` is checked before
    ``DISPLAY`` because XWayland also sets ``DISPLAY`` inside Wayland sessions.
    """
    session = env.get("XDG_SESSION_TYPE", "").strip().lower()
    if session in ("x11", "wayland"):
        return session
    if env.get("WAYLAND_DISPLAY", "").strip():
        return "wayland"
    if env.get("DISPLAY", "").strip():
        return "x11"
    if session == "tty":
        return "tty"
    return "unknown"
