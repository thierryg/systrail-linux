# 09. Log Subsystem

SysTrail shows the kernel log and the system log live, like `journalctl -f` and `dmesg -w`
side by side, with filters. The `systrail/logs/` package has no Qt dependency. It is used by
the log viewer window and by the `systrail logs` command.

![Log viewer](assets/screenshots/logs.png)

## Data model

`LogRecord` (`logs/model.py`) is an immutable value object:

| Field | Type | Meaning |
|---|---|---|
| `timestamp` | `float` | Epoch seconds (UTC) |
| `source` | `str` | `kernel` or `syslog` (`KIND_KERNEL`, `KIND_SYSLOG`) |
| `priority` | `int` | syslog severity 0 (`emerg`) … 7 (`debug`), clamped with `& 7` |
| `identifier` | `str` | `SYSLOG_IDENTIFIER`, program name or `kernel` |
| `message` | `str` | Text, control characters removed |
| `pid` | `Optional[int]` | Process ID when known |
| `host` | `str` | Host name when known |

`PRIORITY_NAMES` maps the numbers to `emerg`, `alert`, `crit`, `err`, `warning`, `notice`,
`info` and `debug`.

## Sources

`LogSource` (`logs/sources.py`) is the Strategy interface:

```python
class LogSource(abc.ABC):
    name: str            # "journal-kernel", "file:/var/log/syslog", "kmsg"
    kind: str            # "kernel" or "syslog"
    def available(self) -> bool: ...
    def backlog(self, lines: int) -> List[LogRecord]: ...
    def follow(self, stop: threading.Event) -> Iterator[LogRecord]: ...
```

`follow()` is a generator that yields records until the `stop` event is set. It checks the
event at least every `POLL_INTERVAL = 0.25` s. It raises `LogSourceError` when the source
becomes unusable.

### `JournalSource`: the systemd journal

| Operation | Command |
|---|---|
| Probe | `journalctl -n 1 -q` (fails when the user cannot read the system journal) |
| Backlog | `journalctl -o json --no-pager -q [-k] -n N` (15 s timeout) |
| Follow | `journalctl -o json --no-pager -q [-k] -f --after-cursor=<cursor>`, or `-n 0` when no cursor is known yet |

* `-k` (kernel messages of the current boot) selects the kernel source. The syslog source
  uses `exclude_kernel=True` when the kernel source is also enabled, so kernel messages are not
  shown twice.
* The follow child is started through an injectable `popen` factory. Its standard output is
  read with `selectors` and a 0.25 s timeout, so the stop event is checked even when the journal
  is quiet.
* Each record's `__CURSOR` is remembered. After a restart, `--after-cursor` resumes right
  after the last delivered record: no gap and no duplicate.
* `terminate_process()` stops the child: `terminate()`, `wait(1 s)`, then `kill()`.
* `parse_journal_entry()` maps `PRIORITY`, `SYSLOG_IDENTIFIER` (else `_COMM`), `_PID`,
  `_HOSTNAME` and `__REALTIME_TIMESTAMP` (µs). `MESSAGE` can be a string, or an array of bytes
  when the journal stored a non-UTF-8 message; `decode_journal_message()` handles both.

### `FileTailSource`: classic log files

Used when there is no readable journal (Gentoo with OpenRC and syslog-ng, minimal systems,
`logs.source = files`). Default candidates:

| Kind | `config.logs` key | Default paths |
|---|---|---|
| syslog | `files` | `/var/log/syslog` (Debian family), `/var/log/messages` (Red Hat family, Gentoo) |
| kernel | `kernel_files` | `/var/log/kern.log` |

* **Backlog.** The file is read backwards in blocks from its end until enough lines are found.
  This is fast even for a 1 GB log file.
* **Follow.** The file is polled every 0.25 s from the saved offset; complete lines are parsed.
* **Rotation** (`logrotate` with `create`, `rsyslog` reopen). The inode of the path changes; the
  source reads the rest of the old file, then opens the new one from its beginning.
* **Truncation** (`copytruncate`). The file size becomes smaller than the offset; the source
  restarts at offset 0.
* **Parsing.** `parse_syslog_line()` accepts the three formats written by `rsyslog` and
  `syslog-ng`:

  | Format | Example |
  |---|---|
  | RFC 3164 (BSD) | `Dec 20 10:15:02 host sshd[812]: Accepted publickey for alice` |
  | ISO 8601 (rsyslog `RSYSLOG_FileFormat`) | `2026-12-20T10:15:02.123456+01:00 host sshd[812]: …` |
  | RFC 5424 | `<38>1 2026-12-20T10:15:02Z host sshd 812 - - …` |

  RFC 3164 has no year. `parse_bsd_timestamp()` assumes the current year and goes back one year
  when the date would be more than one day in the future (a December line read in January).
  Text files have no severity, so `infer_priority()` guesses it: a `<N>` prefix wins, otherwise
  keywords (`panic`, `oops`, `segfault`, `out of memory`, `error`, `failed`, `warning`, …),
  otherwise `info`.

### `KmsgSource`: `/dev/kmsg`

The fallback for the kernel log when no kernel log file is readable. Since Linux 3.5,
`/dev/kmsg` returns one structured record per `read()`: `pri,seq,usec,flags;message`.
Continuation lines (` KEY=value` device properties) are skipped.

* Opened with `O_RDONLY | O_NONBLOCK`; `EAGAIN` means "no new record".
* `EPIPE` means the ring buffer overwrote records that had not been read yet. The source logs
  it and continues with the next available record.
* Timestamps are `btime` (from `/proc/stat`, `read_boot_time()`) plus `usec`.
* Records are deduplicated by sequence number (`last_seq`).
* `\xHH` escapes are decoded (`unescape_kmsg()`).
* Reading `/dev/kmsg` requires `kernel.dmesg_restrict = 0` or the `CAP_SYSLOG` capability.
  `KmsgSource.available()` is false otherwise.

## Source selection

`setup_log_sources(config.logs)` (`logs/factory.py`) is a Factory with a decision table. It
returns a `LogSetup(sources, problems)`. The problems are user-facing explanations shown in the
log window banner and by `systrail doctor`.

```mermaid
flowchart TD
    A["kernel or syslog enabled?"] -- no --> Z["no source"]
    A -- yes --> B{"source = auto or journal?"}
    B -- yes --> C{"journalctl -n 1 works?"}
    C -- yes --> J["JournalSource kernel (-k)<br/>JournalSource syslog (exclude_kernel)"]
    C -- "no, not installed" --> C1["problem if source = journal"]
    C -- "no, permission denied" --> C2["problem: add yourself to the<br/>adm or systemd-journal group"]
    C1 --> D
    C2 --> D
    B -- "no (files)" --> F
    D{"source = journal?"} -- yes --> Z
    D -- no --> F["files fallback"]
    F --> K{"readable kernel_files?"}
    K -- yes --> K1["FileTailSource kernel"]
    K -- no --> K2{"/dev/kmsg readable?"}
    K2 -- yes --> K3["KmsgSource"]
    K2 -- no --> K4["problem: cannot read the kernel log"]
    F --> S{"readable files?"}
    S -- yes --> S1["FileTailSource syslog"]
    S -- "exists but unreadable" --> S2["problem: cannot read PATH, group hint"]
    S -- "none exists" --> S3["problem: no syslog file found"]
```

On most desktops the user can read the journal: members of `adm`, `wheel` or
`systemd-journal`, or through the default ACLs of the distribution. When reading fails, the
banner explains how to fix it: `sudo usermod -aG systemd-journal $USER` (or `adm` on Debian
and Ubuntu), then log in again. SysTrail never asks for root to read logs.

## Follower

`LogFollower(sources, on_record, on_error, backlog=200)` (`logs/follower.py`) runs one daemon
thread per source, named `systrail-log-<source.name>`.

1. **Backlog phase.** `source.backlog(backlog)` loads the recent history, so the window is not
   empty when it opens.
2. **Follow phase.** Each record from `source.follow(stop)` is passed to `on_record`.
3. **Restart with backoff.** When `follow()` ends or raises, `on_error(name, message)` is
   called, the thread waits `delay` (1, 2, 4, … up to 30 s) on the stop event, and starts
   `follow()` again. The delay goes back to 1 s after a follow phase that delivered at least
   one record. `restarts[name]` counts the follow attempts.
4. **Isolation.** Exceptions from `on_record` and `on_error` are logged and swallowed, so a bug
   in a consumer cannot kill a source thread.
5. **Stop.** `stop(timeout=5)` sets the event and joins all threads within **one shared
   deadline**, so stopping five sources takes at most 5 s, not 25 s.

See the [log source state machine](05-state-machines.md#log-source-thread) and the
[log following sequence](04-sequence-diagrams.md#log-following).

## Integration with the tray application

* The follower is started **lazily** by `SysTrailApp.start_logs()`, the first time the log
  window is shown (`LogWindow.showEvent` → `on_first_show`). Users who never open the window
  run no `journalctl` child.
* `on_record` publishes `Topic.LOG` on the bus from the source thread. `QtBridge` re-emits it
  as `log_record` in the GUI thread, and `SysTrailApp._log_record()` calls
  `LogWindow.add_record()`.
* `on_error` publishes a `StatusEvent("log:<source>", ok=False, message)`, shown as a banner by
  `LogWindow.add_problem()`.
* When the `logs` section of the configuration changes, `apply_config()` calls
  `restart_logs()`: stop, rebuild the sources, start.

## Log window

`LogWindow` (`ui/log_view.py`) shows the records in a `QTableView`.

| Component | Role |
|---|---|
| `LogTableModel` (`QAbstractTableModel`) | Holds at most `logs.max_lines` rows (default 5000). `enqueue()` only appends to a pending list; a 200 ms timer (`FLUSH_MS`) inserts the pending rows in one `beginInsertRows`/`endInsertRows` batch and drops the oldest rows in one `beginRemoveRows` batch. A burst of thousands of lines per second costs one view update per 200 ms |
| `LogFilterProxy` (`QSortFilterProxyModel`) | Filters by text (case-insensitive, plain or regular expression; an invalid regex falls back to a plain search and shows the error), by maximum priority and by source |
| Toolbar | Filter field, *Regex*, priority (`≤ debug` … `≤ emerg`), source (*All sources*, *kernel*, *syslog*), *Pause* (rows stay pending), *Auto-scroll*, *Clear*, *Save…* (visible rows as text) |
| Colors (`PRIORITY_COLORS`) | `emerg`, `alert`, `crit` in red (`#f2495c`), `err` in light red, `warning` in orange, `notice` in blue, `info` in the theme text color, `debug` in grey |
| Banner | Problems from `setup_log_sources()` and from the follower |

`logs/buffer.py` also provides a Qt-free `LogBuffer` ring with a `generation` counter and a
`LogFilter`. They are exported by `systrail.logs` for library use and tested, but the window
uses the Qt model and proxy above.

## Dashboard System logs tab

The last tab of the dashboard, `LogFilesView` (`ui/logfiles_view.py`), reads the text files of
`/var/log` directly, whatever `logs.source` is.

* **File list.** `discover_log_files()` (`logs/files.py`) lists the files that exist on the
  machine: the main logs first (`MAIN_LOGS`: `syslog`, `messages`, `kern.log`, `auth.log`,
  `secure`, `dmesg`, …), then the other `*.log` files of `/var/log` and of its direct
  subdirectories. Rotated, compressed and binary files are left out. The list is refreshed
  every 10 s. Files the user cannot read are greyed; the tooltip names the group that can read
  them, or says that only root can.
* **Live view.** Only the selected file is followed, and only while the tab is visible, by a
  `LogFollower` with one `RawFileSource`. This is `FileTailSource` (same rotation and truncation
  handling) but each line is shown exactly as written, because these files have no common
  format. The priority used by the color and the filter is guessed from the line.
* **History.** Opening a file loads its last lines: `logs.backlog`, at least 1000, at most
  `logs.max_lines` and 16 MiB.
* The table, text/regex filter, priority filter, pause, auto-scroll, clear and save come from
  `LogWindow`.

## Command line

```console
$ systrail logs --kernel -n 20            # last 20 kernel records
$ systrail logs -f --priority 4           # follow kernel and syslog, warning and above
$ systrail logs --window                  # open the log viewer (in the running tray if any)
```

`cmd_logs` uses the same `create_log_sources()` factory and `LogFollower` as the window. It
prints the problems on standard error.
