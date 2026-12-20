# 06. Design Patterns

SysTrail uses patterns where they solve a concrete problem: many interchangeable back-ends,
work crossing threads, configuration applied at run time, and code that must be testable
without real hardware. This chapter lists each pattern, where it is used and why, with short
excerpts of the actual code.

## Summary

| # | Pattern | Where | Why |
|---|---|---|---|
| 1 | Registry and Factory | `core/registry.py` instances `COLLECTORS`, `LOG_SOURCES`, `TTS_ENGINES`, `PROVIDERS`; name-to-class dictionaries `PANEL_WIDGETS` and `EXPORTERS` | Add a collector, engine, provider or panel by declaring a class; no central `if` chain |
| 2 | Template Method | `Collector.collect()` → `_collect()`; `Provider.build()` → `populate()`; `PanelWidget.paint()` → `paint_content()`; `Exporter.export()` → `begin()`, visit, `end()`; `Wizard.run()` → `step_*()`; `SettingsPage.load()/store()` | Error handling, isolation and common drawing live in one place; subclasses only implement the specific part |
| 3 | Strategy | `GpuSource` (NVIDIA, AMD, Intel); icon styles in `IconRenderer._styles`; `Notifier`, `Beeper`, `Speaker`; `LogSource`; `Exporter` | Interchangeable algorithms selected at run time by hardware, configuration or availability |
| 4 | Chain of Responsibility | `create_notifier()`; `AudioPlayer` (`pw-play`, `paplay`, `aplay`, `ffplay`); TTS `auto` (Piper → Kokoro → eSpeak NG); CPU temperature sensor selection; `RELEASE_PARSERS`; `power.total` source selection; log source decision table | Try the best source first and fall back without the caller knowing which one answered |
| 5 | State | `alerting/engine.py`: `_Normal`, `_Pending`, `_Firing` with a `_Context` | Each state's rule is small and testable; transitions are explicit |
| 6 | Command | `NotifyCommand`, `BeepCommand`, `SpeakCommand` | Actions are created in the engine thread and executed later in the alert worker; `commands_for()` can be tested without side effects |
| 7 | Facade | `AlertDispatcher`; `detect_platform()`; `collect_inventory()`; `Services` | One simple entry point over many collaborators |
| 8 | Observer (publish/subscribe) | `EventBus`, `ConfigStore.add_listener`, `Translator.on_change`, Qt signals | Producers do not know their consumers; components are added without changing the engine |
| 9 | Mediator | `MonitorEngine` (collectors ↔ history ↔ bus); `AlertPipeline` (engine ↔ tracker ↔ bus ↔ dispatcher); `SysTrailApp` | Collaborators talk through one object instead of to each other |
| 10 | Adapter | `QtBridge` (bus → Qt signals); `QtNotifier` (`Notifier` → tray balloon); `ui/qt.py` (three bindings → one API) | Keep Qt out of the core and hide binding differences |
| 11 | Decorator | `SerializedSpeaker` wraps any `Speaker` | Adds asynchronous, serialized, bounded speech without changing the engines |
| 12 | Composite | `InventoryNode` | Uniform tree of sections and values of any depth |
| 13 | Visitor | `NodeVisitor` and the four exporters | New export formats without changing the tree |
| 14 | Builder | `InventoryBuilder(ctx).add_provider(...).add_sections(...).build()` | Assemble an inventory from selected providers step by step |
| 15 | Repository | `ConfigStore` | Persistence (atomic write, corrupt file backup) hidden behind `load()`/`save()` |
| 16 | Singleton (module level) | `i18n._translator`; `GpuReader.shared()` per runner and root | One language state for the process; one GPU query per poll |
| 17 | Null Object | `NullNotifier`, `NullBeeper`, `NullSpeaker`, `NullAlertEngine`, `NullDispatcher` | No `if x is not None` in the callers; a missing back-end is a normal case |
| 18 | Dependency Injection | `SysFS`, `CommandRunner`, `Clock`, `statvfs`, `env`, `popen`, `module_loader`, `icon_factory`, `Services` | Every external effect can be replaced by a fake in tests |
| 19 | Composition Root | `SysTrailApp.__init__` | All wiring in one place; the other classes receive their collaborators |
| 20 | Producer–Consumer | `AlertDispatcher` queue (64), `SerializedSpeaker` (3 pending), `LogTableModel` batching | Decouple fast producers from slow consumers; bounded memory |
| 21 | Immutable snapshot / copy-on-write | `AppConfig.copy()` in `apply_config`, `DashboardModel`, frozen `MetricSpec`, `Sample`, `AlertEvent`, `LogRecord` | Safe sharing between threads without locks around the configuration |
| 22 | Memoization and cache | `GpuReader` cached per `now`; `SoftBeeper` WAV cache; `Translator` catalogs loaded lazily; Mermaid SVG cache in `md2pdf.py` | Avoid repeating expensive work |
| 23 | Value Object | `Sample`, `MetricSpec`, `ThresholdDefaults`, `LogRecord`, `AlertEvent`, `PlatformInfo`, `TraySupport` | Plain immutable data with equality, easy to test |
| 24 | Guard / single instance | `SingleInstance` with `QLocalServer` | One tray per user; commands forwarded to it |
| 25 | Proxy (Qt model proxy) | `LogFilterProxy(QSortFilterProxyModel)` | Filtering of the log table without copying rows |
| 26 | Test Double | `FakeRunner`, `FakeClock`, fixture `SysFS` roots, `FakeTrayIcon`, fake popen | Deterministic tests of hardware-dependent code |

## Registry and Factory

A `Registry` maps a name to a class. Concrete classes register themselves with a decorator. The
factories create them by name.

```python
# core/registry.py
def register(self, name: str) -> Callable[[Type[T]], Type[T]]:
    """Class decorator registering the class under ``name`` (names must be unique)."""
    def decorator(cls: Type[T]) -> Type[T]:
        if name in self._items and self._items[name] is not cls:
            raise ValueError(f"{self.kind} {name!r} is already registered")
        self._items[name] = cls
        return cls
    return decorator

# collectors/thermal.py
@COLLECTORS.register("thermal")
class ThermalCollector(Collector):
    name = "thermal"
    keys = ("cpu.temperature", "cpu.throttling", "sensors.temperature",
            "sensors.disk_temperature", "sensors.fan")
```

`test_collectors_registry.py` checks that every catalog key is produced by exactly one
registered collector, and that every collector key exists in the catalog.

## Template Method

`Collector.collect()` fixes the error contract. Subclasses implement only `_collect()`.

```python
# collectors/base.py
def collect(self, now: float) -> List[Sample]:
    """Return the current samples; raise :class:`CollectorError` on failure."""
    try:
        return list(self._collect(now))
    except CollectorError:
        raise
    except (OSError, ValueError, IndexError, KeyError, CommandError) as exc:
        raise CollectorError(self.name, f"{type(exc).__name__}: {exc}") from exc
```

`Provider.build()` uses the same idea for the inventory, and turns any exception into an
`Error` child so that the other sections are still shown:

```python
# inventory/base.py
def build(self, ctx: InventoryContext) -> InventoryNode:
    node = InventoryNode(self.title)
    try:
        self.populate(node, ctx)
    except Exception as exc:  # isolation boundary: keep the other sections
        log.exception("inventory provider %s failed", self.name)
        node.add(ERROR_TITLE, f"{type(exc).__name__}: {exc}")
    return node
```

## Strategy

The icon renderer selects its drawing strategy from `IconModel.style`. The common layers
(background, pause overlay, alert border) are shared.

```python
# ui/render.py
self._styles = {"graph": self._graph, "bar": self._bar, "gauge": self._gauge, "text": self._text}
...
draw = self._styles.get(model.style, self._graph)
draw(painter, inner, model)
if model.paused:
    self._paused(painter, rect)
if model.alert and model.blink_on:
    self._alert_border(painter, rect)
```

## Chain of Responsibility

Notification back-ends are probed from the most capable to the simplest:

```python
# alerting/notify.py
def create_notifier(cfg=None, runner=None, env=None, use_python_dbus=True,
                    module_loader=importlib.import_module) -> Notifier:
    runner = runner or CommandRunner()
    if use_python_dbus and JeepneyNotifier.probe(env, module_loader):
        return JeepneyNotifier(module_loader=module_loader)
    if DBusNotifier.probe(runner, env):
        return DBusNotifier(runner)
    if NotifySendNotifier.probe(runner, env):
        return NotifySendNotifier(runner)
    log.info("no desktop notification service found; notifications are disabled")
    return NullNotifier()
```

The distribution is identified by the first parser that recognizes a file:

```python
# platform/osrelease.py
RELEASE_PARSERS = (
    lambda fs: _from_os_release(fs, "/etc/os-release"),
    lambda fs: _from_os_release(fs, "/usr/lib/os-release"),
    _from_redhat_release,
    _from_gentoo_release,
    _from_lsb_release,
    _from_debian_version,
)
```

## State

Each state class decides the transition for one sample. The machine data is in `_Context`.

```python
# alerting/engine.py
class _Pending(_State):
    name = "pending"

    def on_sample(self, ctx, sample, now):
        if not ctx.comparator.breached(sample.value, ctx.threshold.value):
            ctx.state = NORMAL
            return None
        if now - ctx.since >= ctx.threshold.duration_s:
            return self._fire(ctx, sample, now)
        return None
```

The states are stateless singletons (`NORMAL`, `PENDING`, `FIRING`). This keeps memory constant:
`AlertEngine` deletes a context as soon as it returns to `NORMAL`.

## Command and Facade

`AlertDispatcher` is a Facade. Its `handle(event)` turns an `AlertEvent` into Command objects
and queues them. `commands_for()` is pure routing, so tests can check which outputs an event
triggers without playing a sound.

```python
# alerting/dispatcher.py
def commands_for(self, event: AlertEvent) -> List[Command]:
    cfg = self._config
    actions = self._actions(event.key)
    resolved = event.state is AlertState.RESOLVED
    commands: List[Command] = []
    if actions.notify and cfg.notifications.enabled:
        ...
        commands.append(NotifyCommand(self.notifier, title, event.message, urgency,
                                      cfg.notifications.timeout_ms, icon))
    if not resolved:
        if actions.beep and cfg.beep.enabled:
            commands.append(BeepCommand(self.beeper))
        if actions.voice and cfg.voice.enabled:
            commands.append(SpeakCommand(self.speaker, event.message))
    return commands
```

## Observer and Mediator

`EventBus` delivers each payload to every subscriber of a topic in the publisher's thread. It
isolates failures, so one broken subscriber never prevents the others from running:

```python
# core/bus.py
def publish(self, topic: Topic, payload: Any) -> int:
    with self._lock:
        handlers = list(self._handlers.get(topic, ()))
    delivered = 0
    for handler in handlers:
        try:
            handler(payload)
            delivered += 1
        except Exception:  # isolation of subscribers is the point
            log.exception("event handler %r failed on topic %s", handler, topic.value)
    return delivered
```

`AlertPipeline` mediates between the engine, the alert engine, the tracker, the bus and the
dispatcher:

```python
# ui/services.py
def on_samples(self, samples):
    for event in self.engine.evaluate(samples):
        self.tracker.update(event)
        self.bus.publish(Topic.ALERT, event)
        try:
            self.dispatcher.handle(event)
        except Exception:  # a failing output must not stop evaluation
            log.exception("alert dispatch failed")
```

## Adapter

`QtBridge` adapts the bus to Qt signals (see [Qt bridge](02-architecture.md#qt-bridge)).
`ui/qt.py` adapts three Qt bindings to one import surface:

```python
from systrail.ui.qt import QtCore, QtGui, QtWidgets, Signal, exec_, BINDING
```

It tries `SYSTRAIL_QT` first, then PySide6, PyQt6 and PyQt5, and maps PyQt's `pyqtSignal` to
`Signal`. Without a binding it raises `QtUnavailableError`.

## Decorator

`SerializedSpeaker` has the `Speaker` interface and wraps another `Speaker`. It returns at once,
speaks one text at a time in its own thread, and merges texts when more than `max_pending` are
waiting:

```python
# alerting/tts.py
def say(self, text: str) -> None:
    text = text.strip()
    if not text:
        return
    with self._cond:
        if self._closed:
            return
        if len(self._pending) >= self.max_pending:
            self._pending[-1] = f"{self._pending[-1]} {text}"
        else:
            self._pending.append(text)
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="systrail-speech",
                                            daemon=True)
            self._thread.start()
        self._cond.notify_all()
```

## Composite, Visitor and Builder

`InventoryNode` is a Composite: a section and a value are the same type. `accept()` is the
double-dispatch entry point of the Visitor:

```python
# inventory/node.py
def accept(self, visitor: "NodeVisitor", depth: int = 0) -> None:
    visitor.enter(self, depth)
    for child in self.children:
        child.accept(visitor, depth + 1)
    visitor.leave(self, depth)
```

`HtmlExporter` uses both `enter` (open a `<section>` or a nested `<ul>`) and `leave` (close it).
`TextExporter` and `MarkdownExporter` only need `enter`. `InventoryBuilder` chains
`add_provider()` and `add_sections()`, then `build()` asks each provider for its section with the context given to the constructor
(see [chapter 10](10-inventory.md)).

## Repository

`ConfigStore` hides the JSON file. `save()` is atomic (temporary file in the same directory,
`fsync`, `os.replace`), so a crash or a full disk never leaves a half-written configuration.
`load()` keeps an unreadable file as `config.json.corrupt-<timestamp>` and returns the
defaults with a warning (see [chapter 17](17-error-handling-and-robustness.md#configuration)).

## Null Object

When no notification service, audio player or TTS engine works, the factories return
`NullNotifier`, `NullBeeper` or `NullSpeaker`. These record nothing and do nothing. The
dispatcher code never checks for `None`. `Services.create_alerting()` falls back to
`NullAlertEngine` and `NullDispatcher` when alerting cannot be built at all, so the tray still
starts.

## Dependency Injection and Test Doubles

No class reaches the system directly. The table shows the injected seams and their test
doubles.

| Seam | Production | Test double |
|---|---|---|
| File system | `SysFS("/")` | `SysFS("tests/fixtures/collectors/laptop_amd")` |
| Commands | `CommandRunner` | `FakeRunner({("nvidia-smi", ...): "csv output"})` |
| Time | `SystemClock` | `FakeClock(start=1e6).advance(30)` |
| Filesystem statistics | `os.statvfs` | `FakeStatvfs({...})` |
| Environment | `os.environ` | plain `dict` |
| Child processes | `subprocess.Popen` | fake popen with scripted stdout |
| Python modules | `importlib.import_module` | loader returning a fake `jeepney` |
| Tray icons | `QSystemTrayIcon` | `FakeTrayIcon` (records `setIcon`, `setToolTip`) |
| Application services | `Services` | subclass returning fixed collectors and null alerting |

## Patterns considered and not used

| Pattern | Reason |
|---|---|
| asyncio event loop | The work is a few blocking reads and child processes per poll. Plain threads with clear ownership are simpler to combine with Qt's event loop and easier to debug |
| Plugin discovery through entry points | All back-ends ship with SysTrail; registries are enough and keep start-up fast |
| Abstract factory for whole toolkits (GTK and Qt) | Qt covers every supported desktop; a second toolkit would double the UI code |
| ORM or database for the history | The history is a bounded in-memory ring buffer; persistence is not a goal |
