# shellcheck shell=bash disable=SC2034  # globals are consumed by the sourcing scripts
# -----------------------------------------------------------------------------------------------
# SysTrail - optional sensor access helpers (RAPL energy counters, drivetemp module).
#
# RAPL (Running Average Power Limit) counters under /sys/class/powercap/intel-rapl* expose the
# energy consumed by the CPU package, cores, uncore and DRAM (Intel and AMD Zen expose the same
# "intel-rapl" powercap interface). Since the PLATYPUS fix (CVE-2020-8694, CVE-2020-8695) their
# energy_uj files are mode 0400 root, so an unprivileged monitor cannot compute power.cpu.
# The optional udev rule below gives read access to a dedicated group instead of widening the
# permissions for everybody.
#
# SATA/SAS drive temperatures are exported through hwmon only when the "drivetemp" kernel module
# is loaded (Linux 5.6+); NVMe drives do not need it.
#
# SPDX-License-Identifier: MIT
# -----------------------------------------------------------------------------------------------

if [[ -n "${_SYSTRAIL_SENSORS_SH:-}" ]]; then
    return 0
fi
_SYSTRAIL_SENSORS_SH=1

SYSTRAIL_GROUP="systrail"
RAPL_RULE_PATH="/etc/udev/rules.d/70-systrail-rapl.rules"
DRIVETEMP_CONF_PATH="/etc/modules-load.d/systrail-drivetemp.conf"

# rapl_udev_rule GROUP - print the udev rule granting GROUP read access to the energy counters.
#
# * SUBSYSTEM=="powercap" + KERNEL=="intel-rapl:*|intel-rapl-mmio:*" matches every RAPL zone
#   and sub-zone (intel-rapl:0, intel-rapl:0:1, ...) and the MMIO copies of the package domain
#   that some Intel CPUs expose (intel-rapl-mmio:0, used when the MSR zone cannot be read), but
#   not the "intel-rapl" / "intel-rapl-mmio" control types themselves, which have no energy_uj.
# * "add" covers boot and module loading; "change" covers re-triggers (udevadm trigger) and
#   driver re-binds, after which the kernel resets the file mode.
# * %p is the device path (DEVPATH) relative to /sys.
rapl_udev_rule() {
    local group="${1:-${SYSTRAIL_GROUP}}"
    cat <<EOF
# SysTrail: let members of the '${group}' group read the RAPL energy counters (CPU power).
# Installed by the SysTrail installer (--rapl-access); removed by uninstall.sh.
# Security: energy readings can leak information through a power side channel
# (CVE-2020-8694/8695, "PLATYPUS"); do not use on shared or multi-tenant hosts.
ACTION=="add|change", SUBSYSTEM=="powercap", KERNEL=="intel-rapl:*|intel-rapl-mmio:*", RUN+="/bin/chgrp ${group} /sys%p/energy_uj", RUN+="/bin/chmod g+r /sys%p/energy_uj"
EOF
}

# rapl_present - true when at least one RAPL powercap zone (MSR or MMIO) exists
# (SYSTRAIL_ROOT aware).
rapl_present() {
    local zone
    for zone in "${SYSTRAIL_ROOT:-}"/sys/class/powercap/intel-rapl:* \
                "${SYSTRAIL_ROOT:-}"/sys/class/powercap/intel-rapl-mmio:*; do
        [[ -e "${zone}" ]] && return 0
    done
    return 1
}

# drivetemp_loaded - true when the drivetemp module is loaded (or built in).
drivetemp_loaded() {
    [[ -d "${SYSTRAIL_ROOT:-}/sys/module/drivetemp" ]]
}
