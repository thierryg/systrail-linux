"""Distribution identification: ``os-release`` parsing, legacy release files, distro family.

``/etc/os-release`` (freedesktop.org specification) is the primary source. Very old or minimal
systems may only ship ``/usr/lib/os-release`` or a vendor file (``/etc/lsb-release``,
``/etc/redhat-release``, ``/etc/gentoo-release``, ``/etc/debian_version``); each is handled by a
small parser tried in order (Chain of Responsibility), and the first one that recognizes the
system wins.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from systrail.collectors.base import SysFS

log = logging.getLogger(__name__)

#: Distribution IDs (os-release ``ID`` / ``ID_LIKE`` tokens) mapped to their family.
FAMILY_BY_ID: Dict[str, str] = {
    # Debian family
    "debian": "debian", "ubuntu": "debian", "linuxmint": "debian", "pop": "debian",
    "elementary": "debian", "raspbian": "debian", "kali": "debian", "zorin": "debian",
    "neon": "debian", "devuan": "debian", "mx": "debian", "deepin": "debian",
    # Red Hat family
    "fedora": "redhat", "rhel": "redhat", "centos": "redhat", "rocky": "redhat",
    "almalinux": "redhat", "ol": "redhat", "amzn": "redhat", "nobara": "redhat",
    # Gentoo family
    "gentoo": "gentoo", "funtoo": "gentoo", "calculate": "gentoo",
    # Arch family
    "arch": "arch", "archarm": "arch", "manjaro": "arch", "endeavouros": "arch",
    "garuda": "arch", "artix": "arch",
    # SUSE family
    "suse": "suse", "opensuse": "suse", "opensuse-leap": "suse",
    "opensuse-tumbleweed": "suse", "opensuse-slowroll": "suse", "sles": "suse", "sled": "suse",
}

FAMILIES: Tuple[str, ...] = ("debian", "redhat", "gentoo", "arch", "suse", "unknown")


@dataclass(frozen=True)
class DistroRelease:
    """Normalized distribution identity, whatever file it came from."""

    distro_id: str = "unknown"
    name: str = ""
    version: str = ""
    id_like: Tuple[str, ...] = ()
    source: str = ""          # Linux path of the file that identified the distribution

    @property
    def family(self) -> str:
        """Distribution family derived from ``ID`` then ``ID_LIKE``."""
        return distro_family(self.distro_id, self.id_like)


def _unquote(raw: str) -> str:
    """Decode a shell-like os-release value.

    Implements the subset of shell quoting allowed by os-release(5): single quotes are
    literal; inside double quotes ``\\$``, ``\\```, ``\\"`` and ``\\\\`` are escapes; unquoted
    values honor backslash escapes. Several quoted chunks are concatenated as in a shell.
    An unbalanced quote keeps the rest of the line instead of failing.
    """
    raw = raw.strip()
    out: List[str] = []
    i, n = 0, len(raw)
    while i < n:
        char = raw[i]
        if char == "'":
            end = raw.find("'", i + 1)
            end = n if end < 0 else end
            out.append(raw[i + 1:end])
            i = end + 1
        elif char == '"':
            i += 1
            while i < n and raw[i] != '"':
                if raw[i] == "\\" and i + 1 < n and raw[i + 1] in '$`"\\':
                    i += 1
                out.append(raw[i])
                i += 1
            i += 1                                      # closing quote (or end of line)
        elif char == "\\" and i + 1 < n:
            out.append(raw[i + 1])
            i += 2
        else:
            out.append(char)
            i += 1
    return "".join(out)


def parse_os_release(text: str) -> Dict[str, str]:
    """Parse os-release formatted ``text`` into a ``KEY -> value`` mapping.

    Blank lines, comments and malformed lines (no ``=``, invalid key) are ignored rather than
    rejected: a broken line in a vendor file must not hide the rest of the information.
    """
    result: Dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            continue
        result[key] = _unquote(value)
    return result


def distro_family(distro_id: str, id_like: Sequence[str] = ()) -> str:
    """Return the family of ``distro_id``, falling back on each ``ID_LIKE`` token in order."""
    for token in [distro_id, *id_like]:
        token = (token or "").strip().lower()
        if not token:
            continue
        if token in FAMILY_BY_ID:
            return FAMILY_BY_ID[token]
        if token.startswith("opensuse") or token.startswith("sle"):
            return "suse"
    return "unknown"


def _from_os_release(fs: SysFS, path: str) -> Optional[DistroRelease]:
    text = fs.read_optional(path)
    if not text:
        return None
    data = parse_os_release(text)
    distro_id = data.get("ID", "").strip().lower()
    if not distro_id:
        return None
    name = data.get("PRETTY_NAME") or " ".join(
        part for part in (data.get("NAME", ""), data.get("VERSION", "")) if part) or distro_id
    return DistroRelease(distro_id=distro_id, name=name, version=data.get("VERSION_ID", ""),
                         id_like=tuple(data.get("ID_LIKE", "").lower().split()), source=path)


def _from_lsb_release(fs: SysFS, path: str = "/etc/lsb-release") -> Optional[DistroRelease]:
    text = fs.read_optional(path)
    if not text:
        return None
    data = parse_os_release(text)
    distro_id = data.get("DISTRIB_ID", "").strip().lower().replace(" ", "")
    if not distro_id:
        return None
    version = data.get("DISTRIB_RELEASE", "")
    name = data.get("DISTRIB_DESCRIPTION") or f"{data.get('DISTRIB_ID', '')} {version}".strip()
    return DistroRelease(distro_id=distro_id, name=name, version=version, source=path)


#: Keyword (lower case) found in /etc/redhat-release -> os-release ID.
_REDHAT_NAMES: Tuple[Tuple[str, str], ...] = (
    ("red hat", "rhel"), ("centos", "centos"), ("rocky", "rocky"), ("alma", "almalinux"),
    ("oracle", "ol"), ("fedora", "fedora"),
)


def _from_redhat_release(fs: SysFS, path: str = "/etc/redhat-release") -> Optional[DistroRelease]:
    text = fs.read_optional(path)
    if not text:
        return None
    line = text.splitlines()[0].strip()
    lower = line.lower()
    distro_id = next((ident for key, ident in _REDHAT_NAMES if key in lower), "rhel")
    match = re.search(r"release\s+([0-9][0-9.]*)", line)
    return DistroRelease(distro_id=distro_id, name=line, version=match.group(1) if match else "",
                         source=path)


def _from_gentoo_release(fs: SysFS, path: str = "/etc/gentoo-release") -> Optional[DistroRelease]:
    text = fs.read_optional(path)
    if not text:
        return None
    line = text.splitlines()[0].strip()
    match = re.search(r"release\s+([0-9][0-9.]*)", line)
    return DistroRelease(distro_id="gentoo", name=line or "Gentoo",
                         version=match.group(1) if match else "", source=path)


def _from_debian_version(fs: SysFS, path: str = "/etc/debian_version") -> Optional[DistroRelease]:
    text = fs.read_optional(path)
    if not text:
        return None
    version = text.splitlines()[0].strip()
    return DistroRelease(distro_id="debian", name=f"Debian GNU/Linux {version}".strip(),
                         version=version, source=path)


#: The chain of release-file parsers, in priority order.
RELEASE_PARSERS: Tuple[Callable[[SysFS], Optional[DistroRelease]], ...] = (
    lambda fs: _from_os_release(fs, "/etc/os-release"),
    lambda fs: _from_os_release(fs, "/usr/lib/os-release"),
    _from_redhat_release,
    _from_gentoo_release,
    _from_lsb_release,
    _from_debian_version,
)


def read_distro_release(fs: Optional[SysFS] = None) -> DistroRelease:
    """Identify the distribution of the tree ``fs`` (Chain of Responsibility over release files).

    Never raises: an unidentifiable system yields ``DistroRelease()`` (ID ``"unknown"``).
    """
    fs = fs or SysFS()
    for parser in RELEASE_PARSERS:
        try:
            release = parser(fs)
        except (OSError, ValueError, IndexError) as exc:   # defensive: odd vendor files
            log.debug("release parser failed: %s", exc)
            continue
        if release is not None:
            return release
    return DistroRelease()


def release_candidates() -> List[str]:
    """Linux paths inspected by :func:`read_distro_release`, in priority order (diagnostics)."""
    return ["/etc/os-release", "/usr/lib/os-release", "/etc/redhat-release",
            "/etc/gentoo-release", "/etc/lsb-release", "/etc/debian_version"]
