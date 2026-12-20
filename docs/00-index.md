# 00. SysTrail Architecture Documentation

SysTrail is a system tray monitor for Linux desktops. It draws live metrics as small
Grafana-style graphs directly in the notification area. It also offers a dashboard window,
threshold alerts (desktop notification, soft beep, Piper/Kokoro voice), a live kernel log and
syslog viewer, and a hardware and operating system inventory.

This documentation describes **how SysTrail is built**: the layers, the classes, the threads,
the runtime sequences, the state machines and the design decisions. It is written for Linux
system engineers who deploy or extend SysTrail, and for developers who maintain it.

| Item | Value |
|---|---|
| Version | 1.0.0 (`systrail.__version__`) |
| Language | Python ≥ 3.9. The core uses the standard library only; the UI uses Qt (PySide6, PyQt6 or PyQt5) |
| Code size | about 15 700 lines in the `systrail` package, 1 326 unit tests |
| License | MIT |
| Source of truth | the code. Every class, method, constant and default quoted here exists in the repository. The tables in chapters 7 and 13 are generated from the code by `tools/gen_doc_tables.py` |

![SysTrail dashboard](assets/screenshots/dashboard.png)

## Reading guide

| If you want to… | Read |
|---|---|
| Understand what SysTrail does and why each module exists | [01. Overview and requirements](01-overview.md) |
| See the big picture: layers, threads, packages | [02. Architecture](02-architecture.md) |
| Find a class and its collaborators | [03. Class diagrams](03-class-diagrams.md) |
| Follow a runtime scenario step by step | [04. Sequence diagrams](04-sequence-diagrams.md) |
| Understand alert, log source and tray behaviors | [05. State machines](05-state-machines.md) |
| Learn the design patterns and where they are used | [06. Design patterns](06-design-patterns.md) |
| Know exactly how a metric is computed | [07. Metrics reference](07-metrics-reference.md) |
| Configure thresholds and alert outputs | [08. Alerting](08-alerting.md) and [13. Configuration reference](13-configuration-reference.md) |
| Debug the log viewer | [09. Log subsystem](09-logs.md) |
| Extend the hardware/OS inventory | [10. Inventory](10-inventory.md) |
| Change the tray icons, dashboard or settings | [11. User interface](11-user-interface.md) |
| Support a new desktop, panel applet or display server | [12. Desktop integration](12-desktop-integration.md) |
| Add a language | [14. Internationalization](14-internationalization.md) |
| Package or install SysTrail on a distribution | [15. Installation and packaging](15-installation-and-packaging.md) |
| Run or write tests | [16. Testing](16-testing.md) |
| Understand failure handling | [17. Error handling and robustness](17-error-handling-and-robustness.md) |
| Look up a term | [90. Glossary](90-glossary.md) |

A quick path for a first reading is chapters 1, 2, 4 and 6. Chapters 7, 13 and 90 are reference
material.

## Chapters

1. [Overview and requirements](01-overview.md): goals, features, requirements traceability.
2. [Architecture](02-architecture.md): layers, dependency rules, components, deployment,
   threading model, Qt bridge.
3. [Class diagrams](03-class-diagrams.md): one diagram per package.
4. [Sequence diagrams](04-sequence-diagrams.md): start-up, polling, alerts, live
   configuration, logs, single instance, inventory, installer, uninstaller.
5. [State machines](05-state-machines.md): alert rule, log source, tray indicator, install
   steps.
6. [Design patterns](06-design-patterns.md): catalog of the patterns, with code excerpts.
7. [Metrics reference](07-metrics-reference.md): the 46 metrics and how each family is
   measured (CPU, disks, PSI, GPU, temperatures, RAPL, power, energy).
8. [Alerting](08-alerting.md): thresholds, hysteresis, cooldown, notification, beep, voice.
9. [Log subsystem](09-logs.md): journal, files, `/dev/kmsg`, parsing, follower threads.
10. [Inventory](10-inventory.md): hardware and OS map, providers, exporters.
11. [User interface](11-user-interface.md): tray rendering, dashboard, settings, screenshots.
12. [Desktop integration](12-desktop-integration.md): GNOME, KDE Plasma, XFCE, LXDE, X11,
    Wayland, state file and applets.
13. [Configuration reference](13-configuration-reference.md): every key, `systrail config`.
14. [Internationalization](14-internationalization.md): 11 languages, catalogs, tooling.
15. [Installation and packaging](15-installation-and-packaging.md): installer, uninstaller,
    manifest, Make, CMake.
16. [Testing](16-testing.md): test strategy, fixtures, counts per file, coverage.
17. [Error handling and robustness](17-error-handling-and-robustness.md): exception hierarchy,
    degradation, failure isolation.
90. [Glossary](90-glossary.md).

## Building this documentation

The chapters are GitHub-flavored Markdown with [Mermaid](https://mermaid.js.org/) diagrams.
They read well on GitHub or GitLab. A single PDF is built with `tools/md2pdf.py`:

```sh
# Mermaid CLI (mmdc) renders the diagrams; pandoc and Chrome (or WeasyPrint) build the PDF.
make docs DOCS_ARGS="--mmdc /path/to/node_modules/.bin/mmdc"
# or directly
python3 tools/md2pdf.py --mmdc /path/to/mmdc         # -> docs/SysTrail-Architecture.pdf
```

The helper scripts that keep the documentation in sync with the code are:

| Script | Purpose |
|---|---|
| `tools/md2pdf.py` | Builds `docs/SysTrail-Architecture.pdf` (title page, table of contents, rendered diagrams, cross-chapter links) |
| `tools/gen_doc_tables.py` | Regenerates the metric and configuration tables from `systrail.core.catalog` and `systrail.config.schema` (`--check` for CI) |
| `tools/screenshots.py` | Regenerates `docs/assets/screenshots/*.png` offscreen with synthetic data |
| `tools/check_links.py` | Checks every relative link and `#anchor` of the chapters with the GitHub anchor rules |

## Conventions

* `monospace` names are Python identifiers (`MonitorEngine.poll_once`), paths
  (`/sys/class/powercap`), configuration keys (`tray.window_s`) or commands.
* "GUI thread" is the Qt main thread. "Engine thread" is the `systrail-engine` polling thread
  (see [threading model](02-architecture.md#threading-model)).
* Diagrams use the Python names. Private members keep their leading underscore only when the
  diagram is about them.
* Units: SysTrail stores every value in its base unit (bytes, bytes per second, °C, W, Wh,
  seconds). Only formatting converts them (`systrail.core.units`).
