# 17. Error Handling and Robustness

A monitor runs for weeks on machines that differ in hardware, kernel, permissions and desktop.
SysTrail's rule is that **one failing part never stops the others**: a missing sensor, an
unreachable D-Bus service, a crashed `journalctl` or a broken configuration file degrades a
single feature, is reported once, and is retried.

## Exception hierarchy

All domain errors derive from `SysTrailError` (`systrail/errors.py`). Code catches the
narrowest type that it can handle and lets programming errors (`TypeError`, `AttributeError`)
surface in tests.

```mermaid
classDiagram
    class SysTrailError
    class ConfigError
    class CollectorError
    class CommandError
    class InventoryError
    class LogSourceError
    class AlertError
    class TTSError
    class PlatformError
    class StateFileError
    class QtUnavailableError
    SysTrailError <|-- ConfigError
    SysTrailError <|-- CollectorError
    SysTrailError <|-- CommandError
    SysTrailError <|-- InventoryError
    SysTrailError <|-- LogSourceError
    SysTrailError <|-- AlertError
    AlertError <|-- TTSError
    SysTrailError <|-- PlatformError
    SysTrailError <|-- StateFileError
    SysTrailError <|-- QtUnavailableError
```

| Exception | Raised by | Handled by |
|---|---|---|
| `ConfigError` | `ConfigStore.load()` on an unreadable file, `save()` on a write failure | CLI (exit 1 with message); GUI: critical tray message "Cannot save the configuration", the change is not applied |
| `CollectorError` | `Collector.collect()`, converted from low-level errors | `MonitorEngine.poll_once()`: STATUS event, other collectors continue |
| `CommandError` | `CommandRunner.run()`: command not found, timeout (5 s default), non-zero exit, `OSError` | The caller: collector (converted), notifier and TTS chains (next link), inventory provider (value omitted) |
| `InventoryError` | `InventoryNode.from_dict()` on an invalid tree, `export()` with an unknown format | CLI (exit 1). Provider failures of any type are contained by `InventoryBuilder.build()` (see below) |
| `LogSourceError` | `LogSource.backlog()` and `follow()` | `LogFollower`: problem reported, restart with backoff |
| `AlertError`, `TTSError` | Notifiers, audio player, speakers | `AlertDispatcher`: failure recorded, other outputs still run |
| `PlatformError` | Defined for platform detection, currently not raised: detection functions return `unknown` values instead | — |
| `StateFileError` | `StateFileWriter.write_document()` | `StateFileWriter.write()`: logged once per failure streak |
| `QtUnavailableError` | `ui/qt.py` when no binding imports | `systrail run`: "Cannot start the tray" and "Install a Qt binding (PySide6, PyQt6 or PyQt5) or run the installer.", exit 1 |
| `DashboardEditError` (`ValueError`) | `DashboardModel` on an invalid edit | Dashboard edit mode: message, model unchanged |

## Isolation boundaries

A *boundary* is one of the few places where a broad `except Exception` is allowed (marked
`# noqa: BLE001` with the reason). Each boundary logs the traceback (`log.exception`), turns the
failure into data and continues.

| Boundary | Location | On failure |
|---|---|---|
| Per collector | `MonitorEngine.poll_once()` | Its samples are missing from this poll. A `StatusEvent("collector:<name>", False, message)` is published **only when the message changes**, so the log is not flooded every 2 s. Recovery publishes `ok=True` |
| Per poll | `MonitorEngine._run()` | The loop survives and sleeps until the next period |
| Per event handler | `EventBus.publish()` | The other subscribers still receive the event |
| Per alert action | `AlertDispatcher` worker | Recorded in `failures`; the next action runs |
| Per log source thread | `LogFollower._run()` | Problem reported to the UI banner; restart after 1 s, 2 s, 4 s, … up to 30 s; the delay resets after a successful delivery |
| Per inventory section | `InventoryBuilder.build()` | The section contains an `Error` row (`TypeName: message`); other sections are complete |
| Per language listener | `Translator.set_language()` | The other listeners are notified |
| Third-party libraries | `JeepneyNotifier`, Kokoro and Piper modules | Converted to `AlertError`/`TTSError` |
| CLI | `cli.main()` | `SysTrailError` and `OSError` → message on stderr, exit 1; `KeyboardInterrupt` → 130; `BrokenPipeError` (`systrail logs | head`) → 0 |

`Collector.collect()` is a Template Method. Subclasses implement `_collect()`, and the base
class converts `OSError`, `ValueError`, `IndexError`, `KeyError` and `CommandError` into
`CollectorError` with the collector name. Other exceptions are bugs and are caught by the
engine boundary with a full traceback.

## Missing hardware and permissions

Absence is normal, not an error. Each collector reports **availability** separately from
failure:

* `available()` returns whether the collector can work on this machine (no battery, no GPU,
  no PSI on old kernels, RAPL root-only), and `unavailable_reason` explains why not. The
  settings dialog greys unavailable metrics and shows the reason, for example "RAPL energy
  counters are readable by root only; run the installer option --rapl-access to grant read
  access". `systrail doctor` lists the same reasons.
* A file that disappears at run time (hot-unplugged USB disk, GPU reset, battery removed)
  results in a missing sample, not a crash.
* Counters that decrease (32-bit overflow, device removed and re-added, driver reset) are
  handled by `RateCounter`: the rate is skipped for one poll and the computation restarts,
  never producing a negative or huge spike. RAPL `energy_uj` counters are corrected with
  `max_energy_range_uj` instead (see
  [power and energy](07-metrics-reference.md#power-and-energy)).
* External tools (`nvidia-smi`, `lspci`, `lsusb`, `journalctl`) are optional. They are looked
  up in `PATH`, run with a timeout, and their absence only removes the values they provide.

## Configuration

The configuration file is user input and is treated as untrusted:

* **Bad values never stop SysTrail.** Each invalid field falls back to its default with a warning
  naming the field (see [validation](13-configuration-reference.md#validation)).
* **Corrupt JSON** is moved aside as `config.json.corrupt-<time>` so the user can recover
  it, and SysTrail starts with defaults.
* **Atomic writes**: temporary file in the same directory, `fsync`, `os.replace()`. A crash or
  power loss during a save leaves either the old or the new file, never a truncated one.
* **CLI writes are validated** before saving; an invalid `systrail config set` changes nothing
  (exit 2).
* **Live changes** are applied by `SysTrailApp.apply_config()` only after the file is saved,
  so the running state and the file stay consistent. The steps that depend on the environment
  cannot fail: an unusable TTS engine becomes the next available one or the `NullSpeaker`, and
  an interval out of the engine range is logged and ignored.

## Threads and shutdown

* All worker threads are daemon threads with names (`systrail-engine`, `systrail-alerts`,
  `systrail-speech`, `systrail-log-<source>`, `systrail-inventory`), so a stack dump
  (`py-spy dump`) is readable.
* Threads never touch Qt widgets. They publish on the `EventBus`, and `QtBridge` forwards the
  events to the GUI thread with queued signals (see the
  [threading model](02-architecture.md#threading-model)).
* Shared state is minimal and locked: `History` (engine writes, UI reads), the engine's active
  key set, the translator catalogs.
* **Bounded queues** protect against slow outputs. The alert queue holds 64 actions, and extra
  actions are dropped with a warning instead of growing memory. The speech queue holds at most
  3 pending messages; further texts are appended to the last pending one, so a burst of
  alerts produces one longer sentence instead of a backlog.
* **Shutdown order** (`SysTrailApp.shutdown()`, idempotent): stop the engine, stop the log
  followers, close the alert dispatcher (worker joined with a timeout, speech worker closed),
  close the Qt bridge, remove the tray icons, close the windows, remove the state file. Each
  `join()` has a timeout, so a blocked child process cannot prevent the exit.
* **Signals.** SIGINT and SIGTERM quit the Qt event loop cleanly. A 300 ms no-op timer gives
  the Python interpreter a chance to run the handler while Qt's C++ loop is running.
* **Child processes.** Short commands run through `CommandRunner` with a timeout (5 s by
  default). A followed `journalctl -f` is always reaped by `terminate_process()` (terminate,
  wait 2 s, kill, wait), so no zombie survives a stop or a crash.

## Single instance and stale resources

* The single-instance socket `systrail-<uid>` is probed with a `ping` (300 ms) before
  listening. A socket left behind by a crash is removed and the listen is retried once. If
  this still fails, SysTrail runs anyway, because the guard is only a convenience.
* The state file is removed at exit. The applets ignore a file older than 30 s, which covers
  a `kill -9`.
* The tray may not exist yet at login. SysTrail checks for it every second for up to 30 s
  before it shows the advice dialog.

## Degradation summary

| Situation | Behavior |
|---|---|
| No Qt binding | `systrail run` exits with installation advice; every CLI command (`metrics`, `inventory`, `logs`, `config`, `doctor`, `wizard`) still works |
| No system tray | Dashboard window and an advice dialog after 30 s |
| No notification service | Chain: `jeepney` D-Bus → `gdbus` → `notify-send`; when all fail, the tray balloon (`QtNotifier`, `QSystemTrayIcon.showMessage`) replaces the Null notifier |
| No audio player | Chain: `pw-play` → `paplay` → `aplay` → `ffplay`; without any player beeps are disabled (logged at INFO) |
| Selected TTS engine missing | Falls back to `auto` (Piper → Kokoro → eSpeak NG), then to `NullSpeaker` |
| No systemd journal | Log files (`/var/log/syslog`, `/var/log/messages`, `/var/log/kern.log`), then `/dev/kmsg` |
| Journal not readable (user not in `adm`/`systemd-journal`) | `journalctl` shows only the user's own entries; the log window and `doctor` suggest joining the `adm` or `systemd-journal` group |
| RAPL root-only | `power.cpu` unavailable with the reason; `power.total` uses batteries or GPU power |
| Old kernel without PSI | `pressure.*` metrics unavailable |
| Read-only or full home directory | Saving fails with a critical tray message and the change is not applied; monitoring continues with the current configuration |

## Logging

`systrail -v` logs at INFO and `-vv` at DEBUG on stderr
(`%(asctime)s %(levelname)s %(name)s: %(message)s`). Logger names follow the modules
(`systrail.collectors.gpu`, `systrail.alerting.dispatcher`), so one area can be raised with
the standard `logging` configuration. The instance started by the installer appends to
`~/.local/state/systrail/systrail.log`. Developer log messages are in English and are not
translated, so that bug reports are readable.

`systrail doctor` prints one line per check: platform (distribution, desktop, session, tray
mechanism and advice, kernel), Qt binding, collectors (available metrics and unavailable
reasons), log sources and their problems, notifications, text-to-speech, and configuration
(file state and warnings). It is the first thing to ask for in a bug report.
