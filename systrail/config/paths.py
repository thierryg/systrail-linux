"""XDG base directory resolution (configuration, data, state, runtime)."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Mapping, Optional

from systrail import APP_ID


def _base(env: Mapping[str, str], name: str, fallback: str) -> Path:
    value = env.get(name, "")
    if value and os.path.isabs(value):
        return Path(value)
    return Path(env.get("HOME", str(Path.home()))) / fallback


def config_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """``$XDG_CONFIG_HOME/systrail`` (default ``~/.config/systrail``)."""
    return _base(env if env is not None else os.environ, "XDG_CONFIG_HOME", ".config") / APP_ID


def data_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """``$XDG_DATA_HOME/systrail`` (default ``~/.local/share/systrail``)."""
    return _base(env if env is not None else os.environ, "XDG_DATA_HOME", ".local/share") / APP_ID


def state_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """``$XDG_STATE_HOME/systrail`` (default ``~/.local/state/systrail``), for logs."""
    return _base(env if env is not None else os.environ, "XDG_STATE_HOME", ".local/state") / APP_ID


def runtime_dir(env: Optional[Mapping[str, str]] = None) -> Path:
    """``$XDG_RUNTIME_DIR/systrail`` (tmpfs, per user), where the live state file is written.

    Falls back to ``/tmp/systrail-<uid>`` when no runtime directory exists (some minimal
    sessions); the caller creates it with mode 0700.
    """
    env = env if env is not None else os.environ
    value = env.get("XDG_RUNTIME_DIR", "")
    if value and os.path.isabs(value):
        return Path(value) / APP_ID
    return Path("/tmp") / f"{APP_ID}-{os.getuid()}"


def config_file(env: Optional[Mapping[str, str]] = None) -> Path:
    """Configuration file; ``$SYSTRAIL_CONFIG`` overrides the default location."""
    env = env if env is not None else os.environ
    override = env.get("SYSTRAIL_CONFIG", "")
    return Path(override) if override else config_dir(env) / "config.json"


def state_file(env: Optional[Mapping[str, str]] = None) -> Path:
    """Live state file read by the desktop applets (GNOME, KDE Plasma, XFCE genmon)."""
    return runtime_dir(env) / "state.json"
