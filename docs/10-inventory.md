# 10. Inventory

The inventory is the "map" of the machine: hardware, firmware, operating system, kernel and
desktop. It answers the first questions of any support or audit session without root
privileges. The `systrail/inventory/` package has no Qt dependency.

![Inventory window](assets/screenshots/inventory.png)

## Structure

```mermaid
flowchart LR
    CTX["InventoryContext<br/>SysFS, CommandRunner, env,<br/>uname, statvfs, platform, pci_names"]
    B["InventoryBuilder(ctx)<br/>add_sections(DEFAULT_SECTIONS)"]
    R["PROVIDERS registry"]
    P1["OperatingSystemProvider"]
    P2["MachineProvider"]
    P3["ProcessorProvider"]
    P4["... 9 more"]
    T["InventoryNode tree<br/>System"]
    V["Exporters (Visitor)<br/>json, text, markdown, html"]
    W["InventoryWindow<br/>QTreeWidget"]
    R --> B
    B --> P1
    B --> P2
    B --> P3
    B --> P4
    CTX --> P1
    CTX --> P2
    CTX --> P3
    CTX --> P4
    P1 --> T
    P2 --> T
    P3 --> T
    P4 --> T
    T --> V
    T --> W
```

* **Composite.** `InventoryNode(title, value, children)` represents a section, a group or a
  value. `add(title, value)` returns the new child (for chaining). `add_if()` skips empty
  values, `section(title)` returns or creates a child section, and `walk()`, `find()` and
  `find_all()` support searches. `to_dict()` and `from_dict()` give a JSON round trip.
* **Template Method.** `Provider.build(ctx)` creates the section node, calls `populate(node,
  ctx)` and turns any exception into an `Error` child.
* **Builder.** `InventoryBuilder(ctx)` queues providers (`add_provider()`, or
  `add_sections(names)` through the `PROVIDERS` registry). `build()` runs them in order under a
  second isolation guard and returns the root node `System`.
* **Visitor.** Exporters walk the tree with `node.accept(visitor)`.
* **Context.** `InventoryContext` gives the providers the injected `SysFS`, `CommandRunner`,
  environment, `uname` and `statvfs`. It also offers the lazily computed `PlatformInfo`
  (`detect_platform()`) and `pci_names` (one `lspci -mm -nn` call shared by the graphics, PCI
  and USB providers). `run_optional(argv)` returns `None` instead of raising when a tool is
  missing, fails or needs root.

`collect_inventory(fs, runner, env, uname=, statvfs=, platform=, sections=)` is the Facade used
by the window and the CLI.

## Sections

`DEFAULT_SECTIONS = ("os", "machine", "processor", "memory", "graphics", "storage", "network",
"pci", "usb", "sensors", "power", "kernel")`.

| Section (provider name) | Class | Main sources | Content |
|---|---|---|---|
| Operating system (`os`) | `OperatingSystemProvider` | `os-release` parser chain, `uname`, `/proc/uptime`, `/sys/firmware/efi`, EFI variable `SecureBoot-*`, `/sys/fs/selinux`, `/sys/module/apparmor`, `systemd-detect-virt`, `/.dockerenv`, `/run/.containerenv`, package databases, `snap`, `flatpak` | Distribution, kernel, host name, init system, desktop and session type, uptime, boot mode (UEFI or BIOS), Secure Boot, virtualization, container, SELinux, AppArmor, package counts |
| Machine (`machine`) | `MachineProvider` | `/sys/class/dmi/id/*` (world-readable fields only) | Vendor, product, family, chassis type (decoded from the SMBIOS chassis code), board, firmware vendor, version and date |
| Processor (`processor`) | `ProcessorProvider` | `/proc/cpuinfo`, `/sys/devices/system/cpu` (topology, cpufreq, cache), `vulnerabilities/` | Model, vendor, architecture, family/model/stepping, sockets, cores, threads, frequency range, scaling driver, governor, caches, VT-x/AMD-V, notable flags, microcode, address sizes, CPU vulnerability mitigations |
| Memory (`memory`) | `MemoryProvider` | `/proc/meminfo`, `/proc/swaps`, transparent huge pages settings, `dmidecode -t memory` (only when it works without a password) | Total, available, swap and swap devices, huge pages, THP mode, memory modules when `dmidecode` is usable |
| Graphics (`graphics`) | `GraphicsProvider` | `/sys/class/drm` (cards, drivers, connectors), `lspci` names, `nvidia-smi` | GPUs with name, card, PCI ID and slot, driver and driver version, video memory, primary GPU; displays (connectors) |
| Storage (`storage`) | `StorageProvider` | `/sys/block` (size, model, rotational, removable, transport), `/proc/self/mounts`, `statvfs` | Block devices with their kind (NVMe, SSD, HDD, USB, virtual) and size; local filesystems with type, size and usage |
| Network (`network`) | `NetworkProvider` | `ip -j addr` (JSON), fallback `/sys/class/net`, `/proc/net/if_inet6`, `/proc/net/route`, `/proc/net/ipv6_route`, `/etc/resolv.conf` | Interfaces with kind (Ethernet, Wi-Fi, bridge, virtual, VPN), MAC, MTU, state, speed, addresses; default routes; DNS servers and search domains |
| PCI devices (`pci`) | `PciProvider` | `/sys/bus/pci/devices`, `lspci -mm -nn` names | One node per device: class, vendor, device, IDs, driver |
| USB devices (`usb`) | `UsbProvider` | `/sys/bus/usb/devices` | One node per device: manufacturer, product, IDs, speed, driver |
| Sensors (`sensors`) | `SensorsProvider` | `/sys/class/hwmon`, `/sys/class/thermal` (zones and cooling devices) | Every chip with its temperatures, fans, voltages and power values; thermal zones with trip points; cooling devices |
| Power (`power`) | `PowerProvider` | `/sys/class/power_supply`, `/sys/class/powercap`, `intel_pstate`/`amd_pstate`, `/sys/firmware/acpi/platform_profile`, `/sys/module/pcie_aspm/parameters/policy` | AC adapter, batteries (health = full / design capacity, cycle count, technology), USB power sources, RAPL domains (and whether `energy_uj` is readable), CPU power management (driver, EPP, platform profile, ASPM policy) |
| Kernel (`kernel`) | `KernelProvider` | `/proc/version`, `/proc/modules`, `/proc/cmdline`, `/proc/sys/kernel/tainted`, `/sys/fs/cgroup`, selected sysctls | Release, loaded module count, command line, taint flags decoded, cgroup version, `vm.swappiness`, `vm.overcommit_memory`, `vm.dirty_ratio`, `kernel.dmesg_restrict` and others |

The parsers are pure functions (`parse_cpuinfo`, `parse_ip_json`, `parse_dmidecode_memory`,
`decode_taint`, `parse_lspci_mm`, `battery_health`, …), so each one is tested with
fixture text. Three complete fixture machines live under `tests/fixtures/inventory/`
(`dell-precision`, `amd-laptop`, `qemu-vm`). Each contains the relevant parts of `/proc`, `/sys`,
`/etc` and `/run`.

## No root required

Each provider reads only world-readable files and runs tools that work as a normal user. The
exceptions degrade gracefully:

| Restricted source | Behavior |
|---|---|
| DMI serial number (`product_serial`) | Read with `add_if()`. The file is root-only on most distributions, so the line is simply absent for a normal user. Exports made as root contain it; review them before sharing |
| `dmidecode` | `run_optional()` returns `None` when `/dev/mem` or the SMBIOS tables are not readable; the memory section then shows the kernel totals only |
| RAPL `energy_uj` | The power section shows the domains and "not readable" (see [CVE-2020-8694](07-metrics-reference.md#the-cve-2020-8694-restriction-and---rapl-access)) |
| `lspci` missing | PCI devices are listed with numeric IDs from sysfs only |
| `ip` missing | `/sys/class/net` and `/proc/net/*` fallback |

## Export

`export_inventory(root, fmt)` returns a string. `FORMATS = ("json", "markdown", "html",
"text")`; `md` and `txt` are accepted as aliases. An unknown format raises `InventoryError`.

| Format | Exporter | Output |
|---|---|---|
| `json` | `JsonExporter` | `root.to_dict()` pretty-printed: `{"title", "value", "children"}` |
| `text` | `TextExporter` | Indented `Title: value` lines |
| `markdown` | `MarkdownExporter` | `#` per section, nested bullet lists, Markdown special characters escaped |
| `html` | `HtmlExporter` | Self-contained page: `<h1>`, one `<section>` per provider, nested `<ul>`, inline CSS |

Titles are English vocabulary, translated with `tr()` at render time by the text, Markdown
and HTML exporters (in the window and on the command line). Values are data and are never
translated. The JSON export keeps the English titles, so scripts can rely on them.

```console
$ systrail inventory                          # text to standard output
$ systrail inventory --format json -o inventory.json
$ systrail inventory --format html -o inventory.html
$ systrail inventory --window                 # open the inventory window (running tray if any)
```

## Inventory window

`InventoryWindow` (`ui/inventory_view.py`):

* collects in the `systrail-inventory` thread (some tools take seconds) and receives the tree
  through the `loaded` or `failed` signal, queued to the GUI thread;
* fills a two-column `QTreeWidget` (`populate_tree()`), with the sections expanded;
* filters as the user types (`apply_filter()`): a node is shown when its title or value matches,
  or when one of its descendants does; the ancestors of matching nodes are expanded;
* offers *Expand all*, *Collapse all*, *Refresh*, *Copy* (text export to the clipboard) and
  *Export…* (file dialog with the four formats).

## Adding a provider

1. Create `systrail/inventory/providers/<name>.py`:

   ```python
   from systrail.inventory.base import PROVIDERS, InventoryContext, Provider
   from systrail.inventory.node import InventoryNode
   from systrail.i18n import N_

   @PROVIDERS.register("bluetooth")
   class BluetoothProvider(Provider):
       name = "bluetooth"
       title = N_("Bluetooth")

       def populate(self, node: InventoryNode, ctx: InventoryContext) -> None:
           for hci in ctx.fs.listdir("/sys/class/bluetooth"):
               node.add(hci, ctx.fs.read_optional(f"/sys/class/bluetooth/{hci}/address") or "")
   ```

2. Import the module in `systrail/inventory/providers/__init__.py` and add `"bluetooth"` to
   `DEFAULT_SECTIONS` if it should be shown by default.
3. Add fixture files under `tests/fixtures/inventory/<machine>/sys/class/bluetooth/` and a
   test in `tests/test_inventory_devices.py`.
4. Run `python3 tools/extract_strings.py --sync` and translate the new titles.
