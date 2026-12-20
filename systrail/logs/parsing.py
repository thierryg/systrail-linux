"""Parsers turning native log formats into :class:`~systrail.logs.model.LogRecord` objects.

Supported formats:

* systemd journal export as JSON (``journalctl -o json``), one object per line;
* syslog text files written by rsyslog/syslog-ng/busybox:

  - RFC 3164 / BSD (``Dec 20 09:23:08 host prog[pid]: msg``), with an optional ``<PRI>`` prefix;
  - ISO 8601 / RSYSLOG_FileFormat (``2026-12-20T09:23:08.123456+01:00 host prog[pid]: msg``);
  - full RFC 5424 (``<165>1 2026-12-20T09:23:08Z host app 123 ID47 [sd] msg``);

* the kernel ring buffer device ``/dev/kmsg`` (``pri,seq,usec,flags;message``).

The parsers are pure functions (no I/O, the current time is a parameter), which keeps them
trivial to test against recorded lines.
"""

from __future__ import annotations

import calendar
import datetime as _dt
import json
import re
import time
from typing import Any, Mapping, Optional, Tuple

from systrail.errors import LogSourceError
from systrail.logs.model import DEFAULT_PRIORITY, KIND_KERNEL, LogRecord, clamp_priority

_MONTHS = {name: index for index, name in enumerate(calendar.month_abbr) if name}
# Locale-independent month names (calendar.month_abbr follows LC_TIME).
_MONTHS.update({m: i + 1 for i, m in enumerate(
    ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"))})

_PRI_PREFIX = re.compile(r"^<(\d{1,3})>")
_TAG = r"(?P<tag>[^\s\[:]+)(?:\[(?P<pid>\d+)\])?:\s?(?P<msg>.*)"
_RFC3164 = re.compile(
    r"^(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<time>\d{2}:\d{2}:\d{2})"
    r"\s+(?P<host>\S+)\s+" + _TAG + r"$", re.DOTALL)
_RFC3164_NOTAG = re.compile(
    r"^(?P<mon>[A-Z][a-z]{2})\s+(?P<day>\d{1,2})\s+(?P<time>\d{2}:\d{2}:\d{2})"
    r"\s+(?P<host>\S+)\s+(?P<msg>.*)$", re.DOTALL)
_ISO_TS = r"(?P<ts>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?)"
_ISO_LINE = re.compile(r"^" + _ISO_TS + r"\s+(?P<host>\S+)\s+" + _TAG + r"$", re.DOTALL)
_RFC5424 = re.compile(
    r"^<(?P<pri>\d{1,3})>1\s+(?P<ts>\S+)\s+(?P<host>\S+)\s+(?P<app>\S+)\s+(?P<pid>\S+)"
    r"\s+(?P<msgid>\S+)\s+(?P<sd>-|(?:\[(?:[^\]\\]|\\.)*\])+)\s?(?P<msg>.*)$", re.DOTALL)
_KERNEL_TIME = re.compile(r"^\[\s*\d+\.\d+\]\s?")
_KMSG_ESCAPE = re.compile(r"\\x([0-9a-fA-F]{2})")

# Keyword heuristics, checked in order, used only when a line carries no explicit priority.
_KEYWORDS: Tuple[Tuple[int, "re.Pattern[str]"], ...] = (
    (0, re.compile(r"\b(?:kernel panic|panic|emerg(?:ency)?)\b", re.IGNORECASE)),
    (2, re.compile(r"\b(?:critical|crit|fatal|oops|segfault|out of memory)\b", re.IGNORECASE)),
    (3, re.compile(r"\b(?:error|errors|err|failed|failure)\b", re.IGNORECASE)),
    (4, re.compile(r"\b(?:warn|warning)\b", re.IGNORECASE)),
)


def infer_priority(message: str, default: int = DEFAULT_PRIORITY) -> Tuple[int, str]:
    """Guess the priority of a text line without structured metadata.

    A kernel-style ``<N>`` prefix wins (it is stripped from the returned message); otherwise
    keywords such as ``error`` or ``warning`` are looked up; otherwise ``default`` is returned.

    Returns:
        ``(priority, message_without_prefix)``.
    """
    match = _PRI_PREFIX.match(message)
    if match:
        return int(match.group(1)) & 7, message[match.end():]
    for priority, pattern in _KEYWORDS:
        if pattern.search(message):
            return priority, message
    return default, message


def _to_int(value: Any) -> Optional[int]:
    try:
        return int(str(value))
    except (TypeError, ValueError):
        return None


def decode_journal_message(value: Any) -> str:
    """Decode a journal ``MESSAGE`` field.

    journald exports non-UTF-8 or binary payloads as a JSON array of byte values instead of a
    string; ``null`` is used for fields too large to be exported.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        try:
            return bytes(int(b) & 0xFF for b in value).decode("utf-8", errors="replace")
        except (TypeError, ValueError):
            return ""
    return str(value)


def parse_journal_entry(entry: Mapping[str, Any], kind: str) -> LogRecord:
    """Convert one decoded journal JSON object into a :class:`LogRecord`.

    Args:
        entry: The JSON object of ``journalctl -o json``.
        kind: Record kind to assign (``"kernel"`` or ``"syslog"``).

    Missing fields get neutral defaults: current time, priority 6, identifier from ``_COMM``.
    """
    realtime = _to_int(entry.get("__REALTIME_TIMESTAMP")) or _to_int(
        entry.get("_SOURCE_REALTIME_TIMESTAMP"))
    timestamp = realtime / 1_000_000.0 if realtime is not None else time.time()
    message = decode_journal_message(entry.get("MESSAGE")).rstrip("\n")
    if entry.get("_TRANSPORT") == "kernel":
        identifier = "kernel"
    else:
        identifier = decode_journal_message(entry.get("SYSLOG_IDENTIFIER")) or \
            decode_journal_message(entry.get("_COMM")) or "unknown"
    pid = _to_int(entry.get("_PID"))
    if pid is None:
        pid = _to_int(entry.get("SYSLOG_PID"))
    return LogRecord(timestamp=timestamp, source=kind,
                     priority=clamp_priority(entry.get("PRIORITY")), identifier=identifier,
                     message=message, pid=pid,
                     host=decode_journal_message(entry.get("_HOSTNAME")))


def parse_journal_line(line: str, kind: str) -> Optional[LogRecord]:
    """Parse one line of ``journalctl -o json``; return ``None`` for blank lines.

    Raises:
        LogSourceError: the line is not a JSON object.
    """
    line = line.strip()
    if not line:
        return None
    try:
        entry = json.loads(line)
    except ValueError as exc:
        raise LogSourceError(f"invalid journal JSON line: {exc}") from None
    if not isinstance(entry, dict):
        raise LogSourceError("invalid journal JSON line: not an object")
    return parse_journal_entry(entry, kind)


def parse_iso_timestamp(text: str) -> float:
    """Parse an ISO 8601 / RFC 3339 timestamp into epoch seconds.

    Handles ``Z``, offsets with or without colon, comma decimal separators and fractions of any
    length (``datetime.fromisoformat`` of Python 3.9 only accepts 3 or 6 digits). A timestamp
    without offset is interpreted in local time.

    Raises:
        ValueError: the text is not a valid timestamp.
    """
    match = re.match(r"^(\d{4}-\d{2}-\d{2})[T ](\d{2}:\d{2}:\d{2})(?:[.,](\d+))?"
                     r"(Z|[+-]\d{2}:?\d{2})?$", text.strip())
    if not match:
        raise ValueError(f"not an ISO 8601 timestamp: {text!r}")
    date, clock, fraction, zone = match.groups()
    base = _dt.datetime.fromisoformat(f"{date}T{clock}")
    micro = int((fraction or "0")[:6].ljust(6, "0"))
    base = base.replace(microsecond=micro)
    if zone is None:
        return time.mktime(base.timetuple()) + micro / 1_000_000.0
    if zone == "Z":
        offset = _dt.timedelta(0)
    else:
        sign = -1 if zone[0] == "-" else 1
        digits = zone[1:].replace(":", "")
        offset = sign * _dt.timedelta(hours=int(digits[:2]), minutes=int(digits[2:]))
    return base.replace(tzinfo=_dt.timezone(offset)).timestamp()


def parse_bsd_timestamp(month: str, day: int, clock: str, now: float) -> float:
    """Parse an RFC 3164 timestamp (no year, local time), inferring the year from ``now``.

    The year of ``now`` is assumed, unless the resulting date lies more than one day in the
    future: then the line was written last year (reading ``Dec 31`` lines on January 1st).

    Raises:
        ValueError: invalid month, day or time.
    """
    if month not in _MONTHS:
        raise ValueError(f"unknown month {month!r}")
    hours, minutes, seconds = (int(part) for part in clock.split(":"))
    year = time.localtime(now).tm_year
    for candidate in (year, year - 1):
        moment = _dt.datetime(candidate, _MONTHS[month], day, hours, minutes, seconds)
        stamp = time.mktime(moment.timetuple())
        if stamp <= now + 86400:
            return stamp
    return stamp


def parse_syslog_line(line: str, kind: str, now: Optional[float] = None) -> Optional[LogRecord]:
    """Parse one line of a syslog text file (RFC 3164, ISO 8601 file format or RFC 5424).

    Args:
        line: The raw line (trailing newline allowed).
        kind: Record kind to assign.
        now: Current epoch time used for the year inference of RFC 3164 lines.

    Returns:
        The record, or ``None`` for a blank line. A line in an unknown format is still returned
        (whole line as message, current time) so that nothing is silently lost.
    """
    now = time.time() if now is None else now
    line = line.rstrip("\r\n")
    if not line.strip():
        return None
    match = _RFC5424.match(line)
    if match:
        try:
            stamp = parse_iso_timestamp(match.group("ts"))
        except ValueError:
            stamp = now
        app = match.group("app")
        pid = _to_int(match.group("pid"))
        return LogRecord(stamp, kind, int(match.group("pri")) & 7,
                         "" if app == "-" else app, match.group("msg"), pid,
                         "" if match.group("host") == "-" else match.group("host"))
    explicit: Optional[int] = None
    pri = _PRI_PREFIX.match(line)
    if pri:
        explicit = int(pri.group(1)) & 7
        line = line[pri.end():]
    stamp: Optional[float] = None
    match = _ISO_LINE.match(line)
    if match:
        try:
            stamp = parse_iso_timestamp(match.group("ts"))
        except ValueError:
            match = None
    if match is None:
        match = _RFC3164.match(line) or _RFC3164_NOTAG.match(line)
        if match:
            try:
                stamp = parse_bsd_timestamp(match.group("mon"), int(match.group("day")),
                                            match.group("time"), now)
            except ValueError:
                match = None
    if match is None or stamp is None:
        priority, message = (explicit, line) if explicit is not None else infer_priority(line)
        return LogRecord(now, kind, priority, "", message)
    groups = match.groupdict()
    identifier = groups.get("tag") or ""
    message = groups.get("msg") or ""
    if identifier == "kernel" or kind == KIND_KERNEL:
        message = _KERNEL_TIME.sub("", message)
    if explicit is not None:
        priority = explicit
    else:
        priority, message = infer_priority(message)
    return LogRecord(stamp, kind, priority, identifier or ("kernel" if kind == KIND_KERNEL else ""),
                     message, _to_int(groups.get("pid")), groups.get("host") or "")


def unescape_kmsg(text: str) -> str:
    """Undo the ``\\xHH`` escaping applied by the kernel to non-printable bytes in /dev/kmsg."""
    if "\\x" not in text:
        return text
    raw = _KMSG_ESCAPE.sub(lambda m: chr(int(m.group(1), 16)), text)
    try:
        return raw.encode("latin-1").decode("utf-8")
    except (UnicodeEncodeError, UnicodeDecodeError):
        return raw


def parse_kmsg_line(line: str, boot_time: float) -> Optional[Tuple[int, LogRecord]]:
    """Parse one ``/dev/kmsg`` record: ``pri,seq,usec,flags[,...];message``.

    Continuation lines (``" KEY=value"`` device properties) and blank lines return ``None``.

    Args:
        line: The record text.
        boot_time: Epoch time of the boot (``btime`` of ``/proc/stat``).

    Returns:
        ``(sequence_number, record)``.

    Raises:
        LogSourceError: malformed header.
    """
    line = line.rstrip("\n")
    if not line or line.startswith(" "):
        return None
    header, sep, message = line.partition(";")
    if not sep:
        raise LogSourceError(f"malformed /dev/kmsg record: {line[:80]!r}")
    fields = header.split(",")
    if len(fields) < 3:
        raise LogSourceError(f"malformed /dev/kmsg header: {header!r}")
    try:
        pri, seq, usec = int(fields[0]), int(fields[1]), int(fields[2])
    except ValueError:
        raise LogSourceError(f"malformed /dev/kmsg header: {header!r}") from None
    record = LogRecord(boot_time + usec / 1_000_000.0, KIND_KERNEL, pri & 7, "kernel",
                       unescape_kmsg(message))
    return seq, record


def read_boot_time(stat_text: str) -> float:
    """Extract ``btime`` (boot time, epoch seconds) from the text of ``/proc/stat``.

    Raises:
        LogSourceError: no ``btime`` line.
    """
    for line in stat_text.splitlines():
        if line.startswith("btime "):
            try:
                return float(line.split()[1])
            except (IndexError, ValueError):
                break
    raise LogSourceError("cannot read the boot time from /proc/stat")
