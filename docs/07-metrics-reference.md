# 07. Metrics Reference

This chapter lists every metric of the catalog and explains how each family is measured. The
catalog (`systrail/core/catalog.py`) is the single source of truth for keys, labels, units,
colors, ranges and default thresholds. Collectors (`systrail/collectors/`) produce the values.

## Measurement principles

* **Base units.** Values are stored in base units: percent, bytes, bytes per second, MHz, °C,
  W, Wh, RPM, counts, events per second, seconds. Formatting is done only for display
  (`core/units.py`: `format_value`, `compact_value`).
* **Rates from counters.** Cumulative kernel counters (CPU jiffies, disk sectors, network bytes,
  context switches, RAPL energy) become rates with `RateCounter.update(name, value, now)`. The
  first reading returns `None`: no sample is emitted until two readings exist. A counter that
  goes backwards (reset, device replaced, hot-unplug) also returns `None` for that interval,
  so no negative or huge spike appears.
* **Details.** A `Sample` carries a `details` dictionary with the breakdown (per core, per
  disk, per interface, per mount point, per sensor, per RAPL domain). Tooltips, bar gauges and
  `systrail metrics` show it.
* **Unavailable is not an error.** A collector whose sources do not exist on the machine
  answers `available() == False` and is not polled. A metric whose source vanished is just
  absent from the poll; the alert state machine keeps its state.
* **Only what is needed.** `AppConfig.needed_keys()` returns the metrics that are enabled, shown
  by an enabled tray indicator or shown by a dashboard panel. `MonitorEngine` skips the
  collectors that produce none of them.

## Metric catalog

The table is generated from the code by `tools/gen_doc_tables.py`. "On" means enabled by
default. Every metric has a default threshold in its own unit, shown even when it is disabled
by default ("(off)"), so that enabling one in the settings starts from a meaningful limit (the
uptime limit of 365 days is only a placeholder). `MetricConfig.default_for` never falls back to
a percentage value for another unit. Every threshold can be enabled and changed in the settings.

<!-- BEGIN GENERATED: metrics -->
| Key | Code | Unit | Family | Range | Default threshold | On | Collector |
|---|---|---|---|---|---|:-:|---|
| `cpu.usage` | CPU | % | cpu | 0–100 | `> 90%` for 30 s | ✓ | `cpu` |
| `cpu.iowait` | IOW | % | cpu | 0–100 | `> 25%` for 60 s (off) |  | `cpu` |
| `cpu.steal` | STL | % | cpu | 0–100 | `> 10%` for 60 s (off) |  | `cpu` |
| `cpu.frequency` | MHz | MHz | cpu | 0–auto | `> 6000 MHz` for 60 s (off) |  | `cpu` |
| `cpu.temperature` | TMP | °C | cpu | 0–110 | `> 90 °C` for 10 s | ✓ | `thermal` |
| `cpu.load1` | LD1 | load | cpu | 0–auto | `> 16` for 60 s (off) | ✓ | `load` |
| `cpu.load5` | LD5 | load | cpu | 0–auto | `> 16` for 60 s (off) |  | `load` |
| `cpu.load15` | L15 | load | cpu | 0–auto | `> 16` for 60 s (off) |  | `load` |
| `cpu.throttling` | THR | /s | cpu | 0–auto | `> 1/s` for 30 s (off) | ✓ | `thermal` |
| `cpu.context_switches` | CSW | /s | cpu | 0–auto | `> 200000/s` for 60 s (off) |  | `cpu` |
| `cpu.interrupts` | IRQ | /s | cpu | 0–auto | `> 100000/s` for 60 s (off) |  | `cpu` |
| `gpu.usage` | GPU | % | gpu | 0–100 | `> 95%` for 60 s (off) | ✓ | `gpu` |
| `gpu.memory` | VRM | % | gpu | 0–100 | `> 95%` for 30 s (off) | ✓ | `gpu` |
| `gpu.temperature` | GTM | °C | gpu | 0–110 | `> 90 °C` for 10 s | ✓ | `gpu` |
| `gpu.power` | GPW | W | gpu | 0–auto | `> 150 W` for 60 s (off) |  | `gpu` |
| `memory.usage` | RAM | % | memory | 0–100 | `> 90%` for 30 s | ✓ | `memory` |
| `memory.available` | AVL | B | memory | 0–auto | `< 512 MiB` for 30 s (off) |  | `memory` |
| `memory.swap` | SWP | % | memory | 0–100 | `> 50%` for 60 s (off) | ✓ | `memory` |
| `memory.dirty` | DRT | B | memory | 0–auto | `> 1 GiB` for 60 s (off) |  | `memory` |
| `disk.read` | RD | B/s | disk | 0–auto | `> 500 MiB/s` for 60 s (off) | ✓ | `disk` |
| `disk.write` | WR | B/s | disk | 0–auto | `> 500 MiB/s` for 60 s (off) | ✓ | `disk` |
| `disk.iops` | IOP | /s | disk | 0–auto | `> 20000/s` for 60 s (off) |  | `disk` |
| `disk.busy` | BSY | % | disk | 0–100 | `> 95%` for 60 s (off) | ✓ | `disk` |
| `network.rx` | IN | B/s | network | 0–auto | `> 100 MiB/s` for 60 s (off) | ✓ | `network` |
| `network.tx` | OUT | B/s | network | 0–auto | `> 100 MiB/s` for 60 s (off) | ✓ | `network` |
| `network.errors` | ERR | /s | network | 0–auto | `> 10/s` for 30 s (off) | ✓ | `network` |
| `network.connections` | TCP | count | network | 0–auto | `> 5000` for 60 s (off) |  | `network` |
| `filesystem.usage` | FS | % | filesystem | 0–100 | `> 90%` | ✓ | `filesystem` |
| `filesystem.inodes` | INO | % | filesystem | 0–100 | `> 90%` (off) | ✓ | `filesystem` |
| `pressure.cpu` | PSC | % | pressure | 0–100 | `> 50%` for 60 s (off) |  | `pressure` |
| `pressure.memory` | PSM | % | pressure | 0–100 | `> 20%` for 30 s (off) |  | `pressure` |
| `pressure.io` | PSI | % | pressure | 0–100 | `> 40%` for 60 s (off) |  | `pressure` |
| `sensors.temperature` | HOT | °C | sensors | 0–110 | `> 95 °C` for 10 s (off) | ✓ | `thermal` |
| `sensors.disk_temperature` | DSK | °C | sensors | 0–100 | `> 70 °C` for 60 s | ✓ | `thermal` |
| `sensors.fan` | FAN | RPM | sensors | 0–auto | `> 5000 RPM` for 60 s (off) |  | `thermal` |
| `power.battery` | BAT | % | power | 0–100 | `< 15%` | ✓ | `power` |
| `power.draw` | DIS | W | power | 0–auto | `> 60 W` for 60 s (off) |  | `power` |
| `power.cpu` | CPW | W | power | 0–auto | `> 100 W` for 60 s (off) | ✓ | `energy` |
| `power.platform` | PSY | W | power | 0–auto | `> 120 W` for 60 s (off) |  | `energy` |
| `power.total` | PWR | W | power | 0–auto | `> 150 W` for 60 s (off) | ✓ | `energy` |
| `power.energy` | NRG | Wh | power | 0–auto | `> 1000 Wh` (off) | ✓ | `energy` |
| `system.processes` | PRC | count | system | 0–auto | `> 5000` for 60 s (off) |  | `system` |
| `system.threads` | THD | count | system | 0–auto | `> 50000` for 60 s (off) |  | `system` |
| `system.zombies` | ZMB | count | system | 0–auto | `> 20` for 60 s (off) |  | `system` |
| `system.file_descriptors` | FD | % | system | 0–100 | `> 80%` (off) |  | `system` |
| `system.uptime` | UP | s | system | 0–auto | `> 365 d` (off) |  | `system` |

*46 metrics. Range `auto` means the axis scales to the data.*
<!-- END GENERATED: metrics -->

### Default tray indicators

<!-- BEGIN GENERATED: indicators -->
| Indicator id | Label | Metrics |
|---|---|---|
| `cpu` | CPU | `cpu.usage` |
| `gpu` | GPU | `gpu.usage` |
| `memory` | RAM | `memory.usage` |
| `disk` | I/O | `disk.read`, `disk.write` |
| `network` | NET | `network.rx`, `network.tx` |
| `temperature` | TMP | `cpu.temperature`, `gpu.temperature` |
| `power` | PWR | `power.total` |
<!-- END GENERATED: indicators -->

## CPU

**Source:** `/proc/stat`, `/proc/loadavg`, `/sys/devices/system/cpu/cpu*/cpufreq/scaling_cur_freq`,
`/proc/cpuinfo`. **Collectors:** `cpu` (`CpuCollector`), `load` (`LoadCollector`).

`/proc/stat` gives cumulative times in clock ticks for the line `cpu` (all CPUs) and for each
`cpuN` line. `CpuTimes.total` is the sum of `user`, `nice`, `system`, `idle`, `iowait`, `irq`,
`softirq` and `steal`. `guest` and `guest_nice` are left out because the kernel already counts
them in `user` and `nice`. Between two readings (`compute_shares`):

```text
Δtotal     = total(t1) − total(t0)               (no sample if Δtotal ≤ 0)
Δx         = max(0, x(t1) − x(t0))               (each state clamped at 0)
cpu.usage  = 100 × (1 − min(Δidle + Δiowait, Δtotal) / Δtotal)
cpu.iowait = 100 × Δiowait / Δtotal
cpu.steal  = 100 × Δsteal  / Δtotal
```

* **I/O wait counts as idle.** For the CPU, waiting for I/O is idle time. Counting it as busy
  would show a "busy" CPU while it is only waiting for a slow disk. `cpu.iowait` exposes it
  separately.
* **Clamping.** The per-CPU `iowait` counter can go backwards on some kernels, so each delta is
  clamped at zero. A negative `Δtotal` (CPU hot-unplug) produces no sample.
* **Details.** `cpu.usage` carries the usage of each core (`cpu0`, `cpu1`, …, in natural
  order). The tooltip shows the busiest cores.
* **Steal time** is the time the hypervisor gave to other guests. It is relevant only in
  virtual machines and is disabled by default.
* **Frequency.** `cpu.frequency` is the average of `scaling_cur_freq` (kHz) over the CPUs, with
  the maximum and per-core values in the details. Without cpufreq (some VMs), the `cpu MHz`
  lines of `/proc/cpuinfo` are used.
* **Context switches and interrupts** are the rates of the `ctxt` and `intr` totals of
  `/proc/stat`.
* **Load average** comes from `/proc/loadavg`. `cpu.load1` carries the running and total
  scheduling entities in its details. The default threshold of 16 is a placeholder; set it to
  about the number of CPU threads of the machine.

## Memory

**Source:** `/proc/meminfo`. **Collector:** `memory`.

```text
memory.usage     = 100 × (MemTotal − MemAvailable) / MemTotal
memory.available = MemAvailable                         (bytes)
memory.swap      = 100 × (SwapTotal − SwapFree) / SwapTotal, or 0 without swap
memory.dirty     = Dirty                                (bytes, Writeback in the details)
```

`MemAvailable` is the kernel's estimate of the memory that can be allocated without swapping.
It includes reclaimable page cache and slab, which `MemFree` does not. On kernels older than
3.14 the collector uses `MemFree + Buffers + Cached + SReclaimable`, as `free` does. A large
`Dirty` value with a high `cpu.iowait` usually means that the storage cannot absorb the
writes.

## Disk I/O

**Source:** `/proc/diskstats`, `/sys/block`. **Collector:** `disk` (`DiskCollector`).

**Device filtering.** Only physical whole disks are counted, to avoid counting the same I/O
twice (partition, then disk; device-mapper, then the underlying disk):

* the name must have an entry in `/sys/block/` (partitions do not);
* names matching `^(loop|ram|zram|dm-|md|nbd|fd)\d*` are excluded (loop devices, RAM disks,
  compressed swap, LVM/LUKS, software RAID, network block devices, floppy).

For each kept disk, with sectors of 512 bytes (the unit of `/proc/diskstats` whatever the
physical sector size):

```text
disk.read  = Σ rate(sectors_read)    × 512    (B/s)
disk.write = Σ rate(sectors_written) × 512    (B/s)
disk.iops  = Σ rate(reads + writes)           (operations/s)
disk.busy  = max over disks of rate(io_ticks_ms) / 10    (%)
```

`io_ticks` counts the milliseconds during which the device had at least one request in flight.
Its rate in ms/s divided by 10 gives the percentage of time busy, like `%util` in
`iostat -x`. The **maximum** over disks is used, because one saturated disk is the problem to
report even if the others are idle. On NVMe and RAID devices with deep queues, 100 % busy
does not always mean saturated. The read and write values carry per-disk details. Counters of
removed disks are forgotten, so a re-plugged disk does not produce a negative rate.

## Network

**Source:** `/proc/net/dev`, `/proc/net/tcp`, `/proc/net/tcp6`. **Collector:** `network`.

```text
network.rx     = Σ rate(rx_bytes)                          (B/s)
network.tx     = Σ rate(tx_bytes)                          (B/s)
network.errors = Σ rate(rx_errs + rx_drop + tx_errs + tx_drop)   (/s)
network.connections = number of sockets in state 01 (ESTABLISHED) in tcp and tcp6
```

The loopback interface `lo` is excluded. Virtual interfaces (bridges, `veth`, VPN tunnels) are
counted, because the user may want to see container or VPN traffic. Each value carries
per-interface details. Drops are counted with errors, because for a desktop user both mean
"packets lost".

## Filesystems

**Source:** `/proc/self/mounts` and `statvfs()`. **Collector:** `filesystem`.

**Selection.** A mount point is kept when:

* its type is a local disk filesystem (`LOCAL_FILESYSTEMS`): `ext2`, `ext3`, `ext4`, `xfs`,
  `btrfs`, `f2fs`, `vfat`, `exfat`, `ntfs`, `ntfs3`, `zfs`, `jfs`, `reiserfs`, `bcachefs`,
  `nilfs2`, `hfsplus`. Pseudo filesystems (`proc`, `sysfs`, `tmpfs`, `overlay`, `squashfs`
  snaps) and network filesystems (which can hang `statvfs`) are excluded;
* its device has not been seen yet. Btrfs subvolumes and bind mounts share a device and are
  counted once, at their first mount point.

For each mount point:

```text
used           = (f_blocks − f_bfree) × f_frsize
space percent  = 100 × used / (used + f_bavail × f_frsize)        (same as df)
inode percent  = 100 × (f_files − f_ffree) / f_files              (0 when f_files = 0)
```

The denominator `used + available` leaves out the blocks reserved for root (5 % by default on
ext4), so the value matches `df` and reaches 100 % when a normal user can no longer write.
`filesystem.usage` and `filesystem.inodes` report the **maximum** over the mount points, with
every mount point in the details. The dashboard's *Filesystems* bar gauge shows them all.
Btrfs and some other filesystems report `f_files = 0`; their inode usage is 0.

## Pressure stall information

**Source:** `/proc/pressure/{cpu,memory,io}` (Linux ≥ 4.20 with `CONFIG_PSI=y` and not
disabled by `psi=0`). **Collector:** `pressure`.

PSI measures the share of wall time during which **some** runnable tasks were stalled waiting
for a resource. It is a direct measure of contention, unlike utilization:

```text
some avg10=4.12 avg60=2.03 avg300=0.88 total=123456789
full avg10=0.00 avg60=0.00 avg300=0.00 total=0
```

`pressure.cpu`, `pressure.memory` and `pressure.io` report `some avg10` (a 10-second
exponential moving average, in percent). The other averages and the `full` line (all
non-idle tasks stalled at once) are in the details. `available()` is false when the files do
not exist or cannot be read, so the collector is skipped on kernels without PSI. A sustained
`pressure.memory` above a few percent means the machine is reclaiming or swapping and
interactive latency suffers, even when `memory.usage` does not look critical.

## Processes and system

**Source:** `/proc/[pid]/stat`, `/proc/loadavg`, `/proc/sys/fs/file-nr`, `/proc/uptime`.
**Collector:** `system`.

* `system.processes` counts the numeric directories of `/proc`. `system.zombies` counts those
  whose state is `Z`. The state is parsed after the **last** `)` of `/proc/[pid]/stat`,
  because the command name between parentheses can itself contain spaces and parentheses. A
  process that exits during the scan is skipped.
* `system.threads` is the total number of scheduling entities, taken from the fourth field of
  `/proc/loadavg` (`running/total`). It is cheaper than reading every `/proc/[pid]/status`.
* `system.file_descriptors` is `100 × (allocated − free) / max` from `/proc/sys/fs/file-nr`.
* `system.uptime` comes from `/proc/uptime`.

## GPU

**Collector:** `gpu` (`GpuCollector`), backed by `GpuReader` and three `GpuSource` strategies.
The collector reports the **maximum** usage, memory and temperature over the GPUs and the
**sum** of their power, with one entry per GPU in the details.

| Strategy | Detection | Values |
|---|---|---|
| `NvidiaSmiSource` | `nvidia-smi` in `PATH` and an NVIDIA PCI device (vendor `0x10de`) in `/sys/class/drm` | `nvidia-smi --query-gpu=index,name,utilization.gpu,memory.used,memory.total,temperature.gpu,power.draw --format=csv,noheader,nounits` (3 s timeout). `[N/A]` fields become missing values |
| `AmdgpuSource` | `gpu_busy_percent` in a DRM card device | `gpu_busy_percent`, `mem_info_vram_used / mem_info_vram_total`, hwmon `temp1_input` (m°C) and `power1_average` (µW, `power1_input` on newer kernels) |
| `IntelSource` | i915/xe hwmon with `energy1_input` or `temp1_input` | Power as the rate of `energy1_input` (µJ), temperature from `temp1_input`. Usage and VRAM are not exposed through sysfs |

Two details avoid side effects on laptops:

* **Runtime suspend.** On hybrid graphics laptops the NVIDIA GPU sleeps when unused
  (`power/runtime_status = suspended`). Running `nvidia-smi` would wake it, costing several
  watts. `NvidiaSmiSource.all_suspended()` skips the query while every NVIDIA device is
  suspended.
* **One query per poll.** `GpuReader.shared()` returns one reader per runner and file system
  root. The reader caches its result for the current `now`, so `GpuCollector` and
  `EnergyCollector` (which adds GPU power to `power.total`) share one `nvidia-smi` call.

`GpuReader.read()` raises `CollectorError` only when **all** sources fail. One broken source
(for example a crashed driver on one of two GPUs) does not hide the others.

## Temperatures and fans

**Source:** `/sys/class/hwmon/hwmon*`, `/sys/class/thermal/thermal_zone*`,
`/sys/devices/system/cpu/cpu*/thermal_throttle`. **Collector:** `thermal` (`ThermalCollector`).

Every reading outside the sane range `−40 °C < t ≤ 150 °C` is ignored. This drops
disconnected sensors (−127 °C, 255 °C) and firmware placeholders.

**CPU temperature selection** (Chain of Responsibility, first match wins):

1. hwmon `coretemp` (Intel) `Package id N` sensors: the hottest package;
2. hwmon `k10temp` or `zenpower` (AMD) `Tdie`, else `Tctl` (`Tctl` may carry a fixed offset on
   some Ryzen models);
3. hwmon `coretemp` per-core sensors, when no package sensor exists;
4. the thermal zone of type `x86_pkg_temp`;
5. the hottest CPU-like thermal zone (type containing `cpu`, `soc`, `pkg` or `core`), or a hwmon
   chip whose name contains `cpu` (for example `cpu_thermal` on ARM boards).

The CPU chip sensors are in the details of `cpu.temperature`.

**Drive temperatures.** `sensors.disk_temperature` is the hottest drive. It reads the hwmon
chips `nvme` (`temp1` is the NVMe *Composite* temperature) and `drivetemp` (SATA and SAS
drives, after `modprobe drivetemp`; the installer option `--drivetemp` loads it at boot). Drive
sensors are never used as the CPU temperature.

**Highest temperature.** `sensors.temperature` is the maximum over every sane hwmon and thermal
zone reading (CPU, GPU, chipset, drives, Wi-Fi, battery). The details keep the hottest value
per sensor name.

**Fans.** `sensors.fan` is the fastest `fanN_input` (RPM). It is missing on most laptops,
where the embedded controller hides the fans.

**Throttling.** `cpu.throttling` is the rate of thermal throttling events from the Intel
`core_throttle_count` and `package_throttle_count` files. Every CPU of a package exposes the
same package counter, so it is counted once per `topology/physical_package_id`. Any non-zero
value means the CPU is slowing down to protect itself; the default threshold is 1 event per
second held for 30 s.

## Power and energy

**Collectors:** `power` (`PowerCollector`, batteries) and `energy` (`EnergyCollector`, RAPL,
system power and energy).

### Batteries

`BatteryReader` reads `/sys/class/power_supply/*` entries of type `Battery`. It ignores
`scope = Device` (the batteries of wireless mice and keyboards).

* **Level.** `capacity` (%) of each battery. With several batteries whose energies are known,
  `power.battery` is the energy-weighted level `100 × Σ energy_now / Σ energy_full`;
  otherwise it is the mean of the capacities.
* **Discharge power.** `power_now` (µW), or `current_now × voltage_now` (µA × µV) for
  batteries that report a current instead. `power.draw` is the sum over discharging batteries
  and **0 while charging or full**, so the value always means "power taken from the battery".
* **Units.** The reader accepts `energy_*` (µWh) as well as `charge_*` (µAh) and converts with
  `voltage_now`.

### RAPL counters

RAPL (Running Average Power Limit) is exposed by the powercap framework under
`/sys/class/powercap/`. AMD Zen processors expose the same `intel-rapl` interface.

| Zone | `name` | Meaning | SysTrail use |
|---|---|---|---|
| `intel-rapl:N` | `package-N` | Whole CPU package N (cores, uncore, integrated GPU) | Summed into `power.cpu` |
| `intel-rapl:N:M` | `core`, `uncore`, `dram` | Sub-domains of the package | Details of `power.cpu` (`package-0/core`, …) |
| `intel-rapl:N` | `psys` | Platform: SoC plus the components the platform power meter sees (recent Intel laptops) | `power.platform`; first source of `power.total` |
| `intel-rapl-mmio:N` | `package-N` | MMIO copy of the MSR package domain (some Intel CPUs) | Used only when the MSR domain with the same key cannot be read |

`RaplReader.read(now)` turns each cumulative `energy_uj` counter into watts:

```text
Δt     = now − t_prev                         (skip when Δt ≤ 0)
ΔE     = energy_uj − energy_prev
if ΔE < 0:                                    counter wrapped around
    if max_energy_range_uj > 0: ΔE += max_energy_range_uj
    else: skip this interval                  (reset with an unknown range)
watts  = ΔE / 10^6 / Δt
```

`max_energy_range_uj` is typically 262 143 328 850 µJ (about 262 kJ, the range of a 32-bit
counter in the hardware energy unit). At 65 W the package counter wraps about every 67 minutes,
and much more often on high-power desktop CPUs. The correction is exact as long as the counter
wraps at most once between two polls, which holds for every polling interval SysTrail accepts
(at most 3600 s) below about 70 W per domain. Above that, a 3600 s interval could miss a wrap;
the shorter intervals in normal use cannot.

### The CVE-2020-8694 restriction and `--rapl-access`

Since Linux 5.10, and in the stable kernels that received the fix, `energy_uj` is readable by
root only (mode `0400`). Fine-grained energy readings let an unprivileged process mount the
PLATYPUS side-channel attack (CVE-2020-8694, CVE-2020-8695) and infer data processed by other
processes or by SGX enclaves.

When a RAPL domain exists but reading it raises `PermissionError`, `RaplReader` sets
`permission_denied`, and `EnergyCollector.unavailable_reason` becomes `RAPL_ROOT_ONLY`:

> RAPL energy counters are readable by root only; run the installer option --rapl-access to
> grant read access

The settings dialog shows this reason in the tooltip of `power.cpu` and `power.platform`.
`systrail doctor` reports it. The other power metrics keep working from the batteries and the
GPU.

The installer option `--rapl-access` (opt-in, default *no*) creates the group `systrail`, adds
the user to it, and installs `/etc/udev/rules.d/70-systrail-rapl.rules`:

```text
ACTION=="add|change", SUBSYSTEM=="powercap", KERNEL=="intel-rapl:*|intel-rapl-mmio:*", RUN+="/bin/chgrp systrail /sys%p/energy_uj", RUN+="/bin/chmod g+r /sys%p/energy_uj"
```

The installer then runs `udevadm control --reload` and
`udevadm trigger --subsystem-match=powercap`, so the change applies without a reboot. Group
membership applies at the next login. Grant this only on single-user machines where the side
channel is acceptable. The uninstaller removes the rule, the group membership and the group.
The rule matches both `intel-rapl:*` (MSR zones and sub-zones) and `intel-rapl-mmio:*` (the MMIO
copy of the package domain on some Intel CPUs), so the MMIO fallback works too when the MSR zone
of the same name is missing or unreadable.

### `power.total`: source selection

`power.total` is the best available estimate of the power drawn by the whole machine.
`EnergyCollector.total_power()` takes the first available source, and says which one in the
details:

| Order | Source | Details | Condition |
|---|---|---|---|
| 1 | RAPL `psys` | `{"psys": W}` | A readable `psys` zone (whole platform) |
| 2 | Battery discharge | `{"battery": W}` | At least one battery discharging with a known power. This is the real input power of the laptop |
| 3 | CPU plus GPU | `{"cpu": W, "gpu": W}` | RAPL package power and/or GPU power, whichever exists |

When RAPL is readable but has no rate yet (first poll after start), `total_power()` returns
`None` instead of falling back to a lower-ranked source. This avoids a jump between two
sources during the first two polls. On a desktop without RAPL access and without a supported
GPU, `power.total` is not available.

Source 3 underestimates the wall power: it leaves out the memory (unless `dram` is counted),
chipset, drives, fans, display and power supply losses. Treat it as a trend, not as a
watt-meter reading.

### Energy integration

`power.energy` integrates `power.total` with the trapezoidal rule since SysTrail started, in
watt-hours:

```text
E += (P(t_prev) + P(t)) / 2 × (t − t_prev) / 3600
```

* An interval longer than `MAX_INTEGRATION_GAP_S = 120 s` is not integrated. This covers
  suspend and resume and a stopped engine (pause): the power before and after says nothing
  about the power during the gap.
* A poll without a total breaks the chain; the next interval starts from the next value.
* The value starts at 0 at each start of SysTrail and is not persisted.

The dashboard's *System power* stat panel shows `power.total` and `power.energy` side by side,
with a sparkline and the change over the selected range.
