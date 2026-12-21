# SysTrail — implementation contracts (for contributors)

This file fixes the interfaces between packages so that each package can be developed and tested
independently. Read the existing foundation code first; it is the reference:

- `systrail/core/model.py` (Unit, Family, Comparator, MetricSpec, Sample)
- `systrail/core/catalog.py` (all 46 metric keys — single source of truth, `DEFAULT_INDICATORS`)
- `systrail/core/units.py` (format_value, compact_value, format_bytes, format_duration)
- `systrail/core/bus.py` (EventBus, Topic), `core/engine.py` (MonitorEngine, StatusEvent),
  `core/history.py`, `core/clock.py` (SystemClock, FakeClock), `core/registry.py`
- `systrail/config/schema.py` (AppConfig and all sections), `config/store.py`, `config/paths.py`
- `systrail/collectors/base.py` (SysFS, CommandRunner, FakeRunner, RateCounter, Collector,
  COLLECTORS registry, build_collectors)
- `systrail/i18n/__init__.py` (tr, N_, LANGUAGES, resolve_language)
- `systrail/ui/qt.py` (Qt compat: PySide6 / PyQt6 / PyQt5)
- `systrail/errors.py` (exception hierarchy)

Do not change these foundation files' public API. If a foundation change is really needed, make
the smallest backward-compatible addition and list it in your final report.

## General rules (all packages)

- **Python >= 3.9** (RHEL 9). Every module starts with a docstring and
  `from __future__ import annotations`. No `match`, no runtime `X | Y` unions, no
  `dataclass(slots=...)`, no `str.removeprefix`-only APIs is fine (3.9 has it).
- Standard library only in the core (`core`, `config`, `collectors`, `inventory`, `platform`,
  `logs`, `alerting`): no psutil, no requests. Optional imports (Qt, piper, kokoro_onnx, numpy)
  must be guarded and degrade gracefully.
- **US technical English** for all comments, docstrings, messages, docs. Docstrings on every
  public module, class and function (Google/plain style, explain *why* when not obvious).
- User-visible strings go through `tr("...")` (or `N_("...")` for module-level constants,
  translated later with `tr(value)`). English source strings are the keys. Keep them short and
  stable. Do not translate log messages for developers (`logging`), metric keys, file paths.
- Errors: raise the specific subclass from `systrail/errors.py`; never let `OSError`,
  `subprocess` errors or parsing errors escape public APIs unwrapped. Never use bare `except:`.
  Broad `except Exception` only at isolation boundaries, with `log.exception` and a comment.
- Logging with `log = logging.getLogger(__name__)`; no `print` outside the CLI and scripts.
- Dependency injection everywhere I/O happens: `SysFS` (root dir), `CommandRunner`, `Clock`,
  environment mappings (`env: Mapping[str, str]`), so that tests run on fixtures.
- Design patterns are welcome when they fit (Strategy, Template Method, Factory/Registry,
  Observer, Adapter, Facade, Command, Composite, Visitor, Chain of Responsibility, State,
  Builder, Null Object). Name the pattern in the class docstring when used.
- Tests: pytest, in `tests/`, one file per module (`tests/test_<package>_<module>.py`), as many
  meaningful unit tests as possible (normal cases, edge cases, error paths). Fixture trees go in
  `tests/fixtures/<topic>/...` (fake `/proc`, `/sys`, `/etc` copied/adapted from real machines).
  Tests must pass without root, without network, without specific hardware, on any machine.
  Shared fixtures in `tests/conftest.py` are owned by the integrator: create your own
  `tests/<package>_helpers.py` if you need helpers, or define fixtures inside your test files.
- Run tests with `cd ~/Downloads/CV/Documents/systrail-linux && .venv/bin/python -m pytest -q`
  (system python 3.10 + PyQt5). Qt tests must set `QT_QPA_PLATFORM=offscreen` (do it in the test
  module with `os.environ.setdefault` before importing Qt) and use
  `pytest.importorskip`-style skipping when no binding is available. A second interpreter with
  PySide6 exists: `/home/linuxbrew/.linuxbrew/bin/python3` (3.14) — UI code must work on both.
- Do not commit. Do not touch files outside your package, your tests and your fixtures, except
  where your brief says so.

## Package contracts

### collectors (one module per family, registered in `COLLECTORS`)

Modules: `cpu.py` (cpu.usage, cpu.iowait, cpu.steal, cpu.frequency, cpu.context_switches,
cpu.interrupts — and `details` per core `cpu0`..), `load.py` (cpu.load1/5/15), `thermal.py` (cpu.temperature, sensors.temperature, sensors.fan), `gpu.py`
(gpu.*), `memory.py` (memory.*), `disk.py` (disk.*), `network.py` (network.*),
`filesystem.py` (filesystem.*), `pressure.py` (pressure.*), `power.py` (power.*),
`system.py` (system.processes, system.threads, system.zombies, system.file_descriptors,
system.uptime). `systrail/collectors/__init__.py` imports every module so registration happens.
Every catalog key must be produced by exactly one collector (a test checks it).

### platform (`systrail/platform/`)

```python
@dataclass(frozen=True)
class PlatformInfo:
    distro_id: str            # "ubuntu", "debian", "linuxmint", "fedora", "rhel", "gentoo", ...
    distro_name: str          # PRETTY_NAME
    distro_version: str       # VERSION_ID
    distro_family: str        # "debian" | "redhat" | "gentoo" | "arch" | "suse" | "unknown"
    package_manager: str      # "apt" | "dnf" | "yum" | "emerge" | "pacman" | "zypper" | ""
    desktop: str              # "gnome" | "kde" | "xfce" | "lxde" | "lxqt" | "cinnamon" | "mate" | "other" | "unknown"
    desktop_raw: str          # XDG_CURRENT_DESKTOP as found
    session_type: str         # "x11" | "wayland" | "tty" | "unknown"
    init_system: str          # "systemd" | "openrc" | "sysvinit" | "unknown"
    kernel: str               # uname release

def detect_platform(fs: SysFS | None = None, env: Mapping[str, str] | None = None,
                    runner: CommandRunner | None = None) -> PlatformInfo
```

### inventory (`systrail/inventory/`) — Composite + Builder + Visitor

```python
@dataclass
class InventoryNode:
    title: str                 # English, translatable vocabulary ("Processor", "Model", ...)
    value: str = ""            # data, never translated
    children: list[InventoryNode] = field(default_factory=list)
    def add(self, title: str, value: object = "") -> InventoryNode   # append and return the new child (value str()-converted; None -> "")
    def section(self, title: str) -> InventoryNode                   # add child without value
    def walk(self) -> Iterator[tuple[int, InventoryNode]]            # depth, node (pre-order)
    def find(self, *titles: str) -> InventoryNode | None
    def to_dict(self) -> dict

def collect_inventory(fs: SysFS | None = None, runner: CommandRunner | None = None,
                      env: Mapping[str, str] | None = None) -> InventoryNode   # root title "System"
def export_inventory(node: InventoryNode, fmt: str) -> str   # fmt: "json" | "markdown" | "html" | "text"
FORMATS: tuple[str, ...]
```

### logs (`systrail/logs/`)

```python
@dataclass(frozen=True)
class LogRecord:
    timestamp: float           # epoch seconds
    source: str                # "kernel" | "syslog"
    priority: int              # 0 emerg .. 7 debug (syslog levels); 6 when unknown
    identifier: str            # program name / SYSLOG_IDENTIFIER ("kernel" for kernel)
    message: str
    pid: int | None = None
    host: str = ""
PRIORITY_NAMES: tuple[str, ...]   # ("emerg", "alert", "crit", "err", "warning", "notice", "info", "debug")

class LogSource(ABC):              # Strategy; registered in LOG_SOURCES registry
    name: str                      # "journal-kernel", "journal-syslog", "file:/var/log/syslog", "kmsg"
    kind: str                      # "kernel" | "syslog"
    def available(self) -> bool
    def backlog(self, lines: int) -> list[LogRecord]
    def follow(self, stop: threading.Event) -> Iterator[LogRecord]   # blocking generator; ends when stop is set

def create_log_sources(config: LogConfig, fs=None, runner=None) -> list[LogSource]   # Factory
class LogFollower:                 # one thread per source; Observer callbacks
    def __init__(self, sources, on_record: Callable[[LogRecord], None],
                 on_error: Callable[[str, str], None] | None = None, backlog: int = 200)
    def start(self) -> None ; def stop(self, timeout: float = 5.0) -> None ; running: bool
```

### alerting (`systrail/alerting/`)

```python
class AlertState(str, Enum): FIRING = "firing"; RESOLVED = "resolved"; REMINDER = "reminder"
@dataclass(frozen=True)
class AlertEvent:
    key: str; state: AlertState; value: float; limit: float; comparator: str
    timestamp: float; message: str            # already translated, ready to show/speak

class AlertEngine:                            # State machine per metric (NORMAL/PENDING/FIRING)
    def __init__(self, config: AppConfig, clock: Clock | None = None)
    def update_config(self, config: AppConfig) -> None
    def evaluate(self, samples: Mapping[str, Sample]) -> list[AlertEvent]
    def active(self) -> dict[str, AlertEvent]  # currently firing, by key

class Notifier(ABC): def notify(self, title: str, body: str, urgency: str = "normal",
                                 timeout_ms: int = 8000, icon: str = "") -> None
class Beeper(ABC):   def beep(self) -> None
class Speaker(ABC):  def say(self, text: str) -> None
def create_notifier(cfg: NotificationConfig, runner=None) -> Notifier   # D-Bus via gdbus/notify-send; Null Object if none
def create_beeper(cfg: BeepConfig, runner=None) -> Beeper              # soft sine WAV + pw-play/paplay/aplay
def create_speaker(cfg: VoiceConfig, runner=None) -> Speaker           # piper / kokoro / espeak-ng
def available_tts_engines(runner=None) -> list[str]

class AlertDispatcher:                        # Facade + Command; non-blocking (worker thread + queue)
    def __init__(self, config: AppConfig, notifier: Notifier | None = None,
                 beeper: Beeper | None = None, speaker: Speaker | None = None)
    def update_config(self, config: AppConfig) -> None
    def handle(self, event: AlertEvent) -> None   # enqueue actions per metric threshold.actions
    def test(self, action: str) -> None           # "notify" | "beep" | "voice": UI test buttons
    def close(self) -> None
```

### state file (applets) — written by `systrail/ui/statefile.py` (no Qt import in it)

`$XDG_RUNTIME_DIR/systrail/state.json`, atomic write at each poll, mode 0600:

```json
{"version": 2, "timestamp": 1797754988.6, "language": "fr", "interval": 2.0, "window": 60,
 "applet": {"width": 56, "blink": true, "show_threshold": true, "mode": "auto"},
 "metrics": {"cpu.usage": {"value": 12.5, "text": "12 %", "compact": "12%", "short": "CPU",
                            "label": "Utilisation CPU", "color": "#3b82f6", "alert": false,
                            "unit": "percent", "max": 100.0, "threshold": 90,
                            "history": [10.2, 11, null, 12.5],
                            "min_text": "10 %", "max_text": "13 %"}},
 "indicators": [{"id": "cpu", "label": "CPU", "metrics": ["cpu.usage"], "style": "graph",
                 "enabled": true, "show_value": true}],
 "alerts": [{"key": "cpu.temperature", "message": "..."}]}
```

Version 2 only adds keys to version 1. `history` (at most 60 points, oldest first, `null` for
gaps, 3 significant digits) is present for the metrics of the enabled indicators when the
writer receives the engine `History` (`build_state(..., history=...)`).

### applet heartbeat — `systrail/ui/heartbeat.py` (no Qt import in it)

`$XDG_RUNTIME_DIR/systrail/applet.json`, `{"applet": "gnome", "pid": 1234, "timestamp": ...}`
(`pid` optional), rewritten every 5 s by an enabled native applet and deleted when it is
disabled. `NativeAppletWatcher` hides the Qt tray icons while it is younger than 15 s,
according to `tray.native_applet` (`auto` | `always` | `never`).

### CLI (integrator): `systrail [run|dashboard|inventory|metrics|logs|config|wizard|doctor]`

The wizard module is `systrail/wizard.py` with `main(argv) -> int` and
`run_wizard(config: AppConfig, platform: PlatformInfo, ask: Callable[[str], str],
say: Callable[[str], None]) -> AppConfig`.
