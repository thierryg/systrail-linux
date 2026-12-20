"""Tests of the Graphics, Storage, Network, PCI and USB providers."""

from __future__ import annotations

from systrail.collectors.base import FakeRunner
from systrail.errors import CommandError
from systrail.inventory.providers.devices import PciProvider, UsbProvider
from systrail.inventory.providers.graphics import GraphicsProvider, parse_nvidia_smi
from systrail.inventory.providers.network import (NetworkProvider, parse_default_route,
                                                  parse_default_route6, parse_if_inet6,
                                                  parse_ip_json, parse_resolv_conf)
from systrail.inventory.providers.storage import (StorageProvider, decode_mount_path, disk_kind,
                                                  parse_mounts)
from inventory_helpers import build, make_ctx, values, write_tree

LSPCI = ('00:02.0 "VGA compatible controller [0300]" "Intel Corporation [8086]" '
         '"Alder Lake-P GT2 [Iris Xe Graphics] [a7a0]" -r04 "Dell [1028]" "Device [0c02]"\n'
         '02:00.0 "3D controller [0302]" "NVIDIA Corporation [10de]" "Device [25bb]" -ra1 "" ""\n')
NVIDIA_SMI = "NVIDIA RTX A500 Laptop GPU, 580.196.07, 4096 MiB, 00000000:02:00.0\n"


# ----------------------------------------------------------------------------------- graphics
def test_dell_hybrid_graphics_with_tools():
    runner = FakeRunner({"lspci": LSPCI, "nvidia-smi": NVIDIA_SMI})
    node = build(GraphicsProvider(), "dell-precision", runner=runner)
    gpus = [n for n in node.children if n.title == "GPU"]
    assert [g.value for g in gpus] == ["NVIDIA RTX A500 Laptop GPU",
                                      "Intel Corporation Alder Lake-P GT2 [Iris Xe Graphics]"]
    nvidia, intel = gpus
    assert nvidia.find("Driver").value == "nvidia"
    assert nvidia.find("Driver version").value == "580.196.07"
    assert nvidia.find("Video memory").value == "4096 MiB"
    assert nvidia.find("PCI slot").value == "0000:02:00.0"
    assert intel.find("Driver").value == "i915"
    assert intel.find("Primary").value == "yes"
    displays = node.find("Displays")
    assert displays.value == "2"
    assert displays.find("eDP-1").value == "1920x1080 (card1)"
    assert displays.find("DP-1") is None                       # disconnected


def test_graphics_without_tools_uses_vendor_table():
    node = build(GraphicsProvider(), "dell-precision")
    assert values(node, "GPU") == ["NVIDIA [10de:25bb]", "Intel [8086:a7a0]"]


def test_nvidia_smi_failure_is_ignored():
    runner = FakeRunner({"nvidia-smi": CommandError("NVIDIA-SMI has failed")})
    node = build(GraphicsProvider(), "dell-precision", runner=runner)
    assert node.find("GPU", "Driver version") is None and node.find("Error") is None


def test_amd_vram_and_vm_virtio():
    amd = build(GraphicsProvider(), "amd-laptop")
    assert amd.find("GPU", "Video memory").value == "512.0 MiB"
    vm = build(GraphicsProvider(), "qemu-vm")
    assert vm.find("GPU").value == "Red Hat (virtio) [1af4:1050]"


def test_no_gpu(tmp_path):
    node = build(GraphicsProvider(), tmp_path)
    assert node.find("GPU").value == "none detected"
    assert node.find("Displays").value == "0"


def test_parse_nvidia_smi_skips_bad_lines():
    rows = parse_nvidia_smi(NVIDIA_SMI + "garbage\n")
    assert rows == [{"name": "NVIDIA RTX A500 Laptop GPU", "driver": "580.196.07",
                     "memory": "4096 MiB", "slot": "0000:02:00.0"}]


# ------------------------------------------------------------------------------------ storage
def test_dell_storage():
    node = build(StorageProvider(), "dell-precision")
    disks = node.find("Block devices")
    assert values(disks, "Disk") == ["dm-0: nvme0n1p3_crypt", "dm-1: vgubuntu-root",
                                     "nvme0n1: 2550 Micron 512GB", "sda: Generic- SD/MMC"]
    nvme = next(d for d in disks.children if d.value.startswith("nvme0n1"))
    assert nvme.find("Size").value == "476.9 GiB"
    assert nvme.find("Type").value == "NVMe SSD"
    assert nvme.find("Scheduler").value == "none"
    assert values(nvme, "Partition")[0] == "nvme0n1p1: 512.0 MiB"
    sda = next(d for d in disks.children if d.value.startswith("sda"))
    assert sda.find("Size").value == "no medium"
    assert sda.find("Type").value == "removable"
    assert disks.find("Loop devices").value == "1 attached"      # loop1 is empty
    filesystems = node.find("Filesystems")
    assert values(filesystems, "Filesystem") == ["/", "/boot", "/boot/efi"]
    root = filesystems.find("Filesystem")
    assert root.find("Type").value == "ext4"
    assert root.find("Size").value == "100.0 GiB"
    assert root.find("Used").value == "25.0 GiB (25 %)"
    assert root.find("Available").value == "70.0 GiB"


def test_statvfs_failure_keeps_mount_entry():
    def failing(path):
        raise OSError(13, "Permission denied")
    ctx = make_ctx("amd-laptop")
    ctx.statvfs = failing
    node = StorageProvider().build(ctx)
    entry = node.find("Filesystems", "Filesystem")
    assert entry.find("Type").value == "btrfs" and entry.find("Size") is None


def test_mount_point_escapes():
    node = build(StorageProvider(), "amd-laptop")
    assert "/run/media/user/USB KEY" in values(node.find("Filesystems"), "Filesystem")
    assert decode_mount_path("/a\\040b\\011c") == "/a b\tc"


def test_parse_mounts_filters():
    mounts = parse_mounts("/dev/a / ext4 rw 0 0\n/dev/a / ext4 rw 0 0\nproc /proc proc rw 0 0\n"
                          "/dev/loop0 /snap/x squashfs ro 0 0\nsrv:/x /mnt nfs4 rw 0 0\nbad\n")
    assert mounts == [("/dev/a", "/", "ext4")]


def test_disk_kind():
    assert disk_kind("sda", "1") == "HDD"
    assert disk_kind("sda", "0") == "SSD"
    assert disk_kind("mmcblk0", "0") == "eMMC/SD"
    assert disk_kind("vda", "1") == "virtual disk"
    assert disk_kind("md0", "0") == "software RAID"
    assert disk_kind("sdb", "1", removable=True) == "removable"


# ------------------------------------------------------------------------------------ network
IP_JSON = ('[{"ifname":"lo","addr_info":[{"family":"inet","local":"127.0.0.1","prefixlen":8}]},'
           '{"ifname":"wlp0s20f3","addr_info":[{"family":"inet","local":"192.168.1.39","prefixlen":24},'
           '{"family":"inet6","local":"fe80::1","prefixlen":64}]}]')


def test_dell_network_with_ip():
    node = build(NetworkProvider(), "dell-precision", runner=FakeRunner({"ip": IP_JSON}))
    interfaces = {n.value: n for n in node.children if n.title == "Interface"}
    assert set(interfaces) == {"docker0", "enp0s31f6", "lo", "tailscale0", "wlp0s20f3"}
    wifi = interfaces["wlp0s20f3"]
    assert wifi.find("Type").value == "wireless"
    assert wifi.find("Driver").value == "iwlwifi"
    assert values(wifi, "Address") == ["192.168.1.39/24", "fe80::1/64"]
    assert wifi.find("Speed") is None                        # unreadable speed skipped
    assert interfaces["enp0s31f6"].find("Speed") is None     # -1 = unknown
    assert interfaces["docker0"].find("Type").value == "bridge"
    assert interfaces["tailscale0"].find("Type").value == "tun/tap"
    assert interfaces["lo"].find("Type").value == "loopback"
    assert interfaces["lo"].find("MAC address") is None
    assert node.find("Default route").value == "192.168.1.1 via wlp0s20f3"
    assert node.find("DNS servers").value == "127.0.0.53"
    assert node.find("DNS servers", "Resolver") is not None
    assert node.find("Search domains").value == "home"


def test_network_fallback_to_if_inet6():
    node = build(NetworkProvider(), "dell-precision")
    wifi = next(n for n in node.children if n.value == "wlp0s20f3")
    assert values(wifi, "Address") == ["fe80::1/64"]


def test_vm_network_and_missing_route(tmp_path):
    vm = build(NetworkProvider(), "qemu-vm")
    assert vm.find("Default route").value == "10.0.2.2 via ens3"
    empty = build(NetworkProvider(), tmp_path)
    assert empty.find("Default route").value == "none"
    assert empty.find("DNS servers").value == "none"


def test_network_parsers():
    assert parse_ip_json("not json") == {} and parse_ip_json("{}") == {}
    assert parse_ip_json(IP_JSON)["lo"] == ["127.0.0.1/8"]
    assert parse_if_inet6("00000000000000000000000000000001 01 80 10 80 lo\nbad\n") == \
        {"lo": ["::1/128"]}
    assert parse_default_route("Iface\tDestination\tGateway\nx\n") is None
    route6 = ("00000000000000000000000000000000 00 00000000000000000000000000000000 00 "
              "fe80000000000000160c76fffeb4b0a5 00000064 00000001 00000000 00000003 wlp0s20f3\n")
    assert parse_default_route6(route6) == "fe80::160c:76ff:feb4:b0a5 via wlp0s20f3"
    resolv = parse_resolv_conf("nameserver 1.1.1.1 # cf\nsearch a b\n#nameserver 9.9.9.9\n")
    assert resolv == {"nameserver": ["1.1.1.1"], "search": ["a", "b"]}


# -------------------------------------------------------------------------------- pci and usb
def test_pci_without_lspci_uses_class_table():
    node = build(PciProvider(), "dell-precision")
    assert node.value == "6"
    assert node.find("0000:00:02.0").value == "Display controller [8086:a7a0] (i915)"
    assert node.find("0000:00:1f.0").value == "Bridge [8086:519d]"          # no driver


def test_pci_with_lspci_names():
    node = build(PciProvider(), "dell-precision", runner=FakeRunner({"lspci": LSPCI}))
    assert node.find("0000:00:02.0").value == \
        "VGA compatible controller: Intel Corporation Alder Lake-P GT2 [Iris Xe Graphics] [8086:a7a0] (i915)"
    assert node.find("0000:02:00.0").value == "3D controller: NVIDIA Corporation [10de:25bb] (nvidia)"


def test_usb_devices_skip_interfaces():
    node = build(UsbProvider(), "dell-precision")
    assert node.value == "4"
    assert node.find("3-3").value == "Yubico YubiKey OTP+FIDO+CCID [1050:0407] 12 Mb/s"
    assert node.find("3-10").value == "Unknown device [8087:0033] 12 Mb/s"
    assert node.find("3-3:1.0") is None


def test_empty_buses(tmp_path):
    assert build(PciProvider(), tmp_path).value == "0"
    assert build(UsbProvider(), write_tree(tmp_path, {"/sys/bus/usb/devices": None})).value == "0"
