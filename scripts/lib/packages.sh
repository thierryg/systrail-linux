# shellcheck shell=bash disable=SC2034  # globals are consumed by the sourcing scripts
# -----------------------------------------------------------------------------------------------
# SysTrail - distribution package maps (data-driven, single place to review).
#
# PKG_MAP["<distro>:<component>"] lists the packages providing <component> on <distro>.
# Distributions are the normalized identifiers of common.sh (debian, ubuntu, linuxmint, fedora,
# rhel, gentoo). Components:
#
#   python        Python 3 interpreter (>= 3.9)
#   venv          virtual environment support (venv + ensurepip)
#   qt            Qt binding for the tray (older releases)
#   qt-pyside6    Qt binding on releases shipping PySide6 packages (see use_pyside6)
#   qt-l10n       Qt's own translations (qtbase_<lang>: standard dialog texts), Qt 5
#   qt-l10n-pyside6  the same for Qt 6 (releases using qt-pyside6)
#   notify        notify-send (libnotify) for desktop notifications
#   sound         audio players for the soft beep (pw-play / paplay / aplay)
#   tts           espeak-ng, the always-available text-to-speech fallback
#   hwtools       lspci, lsusb, ip (hardware inventory and network details)
#   disktools     disk usage and cleaning tools opened from the dashboard (Baobab, ncdu,
#                 BleachBit)
#   desktop-gnome AppIndicator/StatusNotifier support for GNOME Shell
#   desktop-xfce  Generic Monitor (genmon) panel plugin
#   desktop-kde   nothing extra (Plasma has a native StatusNotifier tray)
#   desktop-lxde  nothing extra (lxpanel has a native XEmbed system tray)
#
# Packages listed under EPEL_PACKAGES are only available on RHEL and its rebuilds once EPEL
# is enabled; the installer drops them (and falls back to pip for Qt) when EPEL is declined.
#
# SPDX-License-Identifier: MIT
# -----------------------------------------------------------------------------------------------

if [[ -n "${_SYSTRAIL_PACKAGES_SH:-}" ]]; then
    return 0
fi
_SYSTRAIL_PACKAGES_SH=1

# Components installed for every desktop, in installation order.
PKG_COMPONENTS=(python venv qt qt-l10n notify sound tts hwtools disktools)

declare -gA PKG_MAP=(
    # --- Debian ---------------------------------------------------------------------------
    [debian:python]="python3"
    [debian:venv]="python3-venv python3-pip"
    [debian:qt]="python3-pyqt5 python3-pyqt5.qtsvg"
    [debian:qt-pyside6]="python3-pyside6.qtcore python3-pyside6.qtgui python3-pyside6.qtwidgets python3-pyside6.qtsvg"
    [debian:qt-l10n]="qttranslations5-l10n"
    [debian:qt-l10n-pyside6]="qt6-translations-l10n"
    [debian:notify]="libnotify-bin"
    [debian:sound]="pulseaudio-utils alsa-utils"
    [debian:tts]="espeak-ng"
    [debian:hwtools]="pciutils usbutils iproute2"
    [debian:disktools]="baobab ncdu bleachbit"
    [debian:desktop-gnome]="gnome-shell-extension-appindicator"
    [debian:desktop-xfce]="xfce4-genmon-plugin"
    [debian:desktop-kde]=""
    [debian:desktop-lxde]=""
    # --- Ubuntu (and derivatives reporting ID_LIKE=ubuntu) ----------------------------------
    [ubuntu:python]="python3"
    [ubuntu:venv]="python3-venv python3-pip"
    [ubuntu:qt]="python3-pyqt5 python3-pyqt5.qtsvg"
    [ubuntu:qt-pyside6]="python3-pyside6.qtcore python3-pyside6.qtgui python3-pyside6.qtwidgets python3-pyside6.qtsvg"
    [ubuntu:qt-l10n]="qttranslations5-l10n"
    [ubuntu:qt-l10n-pyside6]="qt6-translations-l10n"
    [ubuntu:notify]="libnotify-bin"
    [ubuntu:sound]="pulseaudio-utils alsa-utils"
    [ubuntu:tts]="espeak-ng"
    [ubuntu:hwtools]="pciutils usbutils iproute2"
    [ubuntu:disktools]="baobab ncdu bleachbit"
    [ubuntu:desktop-gnome]="gnome-shell-extension-appindicator"
    [ubuntu:desktop-xfce]="xfce4-genmon-plugin"
    [ubuntu:desktop-kde]=""
    [ubuntu:desktop-lxde]=""
    # --- Linux Mint --------------------------------------------------------------------------
    [linuxmint:python]="python3"
    [linuxmint:venv]="python3-venv python3-pip"
    [linuxmint:qt]="python3-pyqt5 python3-pyqt5.qtsvg"
    [linuxmint:qt-pyside6]="python3-pyside6.qtcore python3-pyside6.qtgui python3-pyside6.qtwidgets python3-pyside6.qtsvg"
    [linuxmint:qt-l10n]="qttranslations5-l10n"
    [linuxmint:qt-l10n-pyside6]="qt6-translations-l10n"
    [linuxmint:notify]="libnotify-bin"
    [linuxmint:sound]="pulseaudio-utils alsa-utils"
    [linuxmint:tts]="espeak-ng"
    [linuxmint:hwtools]="pciutils usbutils iproute2"
    [linuxmint:disktools]="baobab ncdu bleachbit"
    [linuxmint:desktop-gnome]="gnome-shell-extension-appindicator"
    [linuxmint:desktop-xfce]="xfce4-genmon-plugin"
    [linuxmint:desktop-kde]=""
    [linuxmint:desktop-lxde]=""
    # --- Fedora ------------------------------------------------------------------------------
    [fedora:python]="python3"
    [fedora:venv]="python3-pip"
    [fedora:qt]="python3-pyside6"
    [fedora:qt-pyside6]="python3-pyside6"
    [fedora:qt-l10n]="qt5-qttranslations"
    [fedora:qt-l10n-pyside6]="qt6-qttranslations"
    [fedora:notify]="libnotify"
    [fedora:sound]="pipewire-utils alsa-utils"
    [fedora:tts]="espeak-ng"
    [fedora:hwtools]="pciutils usbutils iproute"
    [fedora:disktools]="baobab ncdu bleachbit"
    [fedora:desktop-gnome]="gnome-shell-extension-appindicator"
    [fedora:desktop-xfce]="xfce4-genmon-plugin"
    [fedora:desktop-kde]=""
    [fedora:desktop-lxde]=""
    # --- RHEL, Rocky Linux, AlmaLinux, CentOS Stream -------------------------------------------
    [rhel:python]="python3"
    [rhel:venv]="python3-pip"
    [rhel:qt]="python3-qt5"
    [rhel:qt-pyside6]="python3-qt5"
    [rhel:qt-l10n]="qt5-qttranslations"
    [rhel:qt-l10n-pyside6]="qt5-qttranslations"
    [rhel:notify]="libnotify"
    [rhel:sound]="pipewire-utils alsa-utils"
    [rhel:tts]="espeak-ng"
    [rhel:hwtools]="pciutils usbutils iproute"
    [rhel:disktools]="baobab ncdu bleachbit"
    [rhel:desktop-gnome]="gnome-shell-extension-appindicator"
    [rhel:desktop-xfce]="xfce4-genmon-plugin"
    [rhel:desktop-kde]=""
    [rhel:desktop-lxde]=""
    # --- Gentoo (portage atoms) ----------------------------------------------------------------
    [gentoo:python]="dev-lang/python"
    [gentoo:venv]=""
    [gentoo:qt]="dev-python/pyqt5"
    [gentoo:qt-pyside6]="dev-python/pyside6"
    [gentoo:qt-l10n]="dev-qt/qttranslations:5"
    [gentoo:qt-l10n-pyside6]="dev-qt/qttranslations:6"
    [gentoo:notify]="x11-libs/libnotify"
    [gentoo:sound]="media-sound/alsa-utils"
    [gentoo:tts]="app-accessibility/espeak-ng"
    [gentoo:hwtools]="sys-apps/pciutils sys-apps/usbutils sys-apps/iproute2"
    [gentoo:disktools]="sys-apps/baobab sys-fs/ncdu sys-apps/bleachbit"
    [gentoo:desktop-gnome]="gnome-extra/gnome-shell-extension-appindicator"
    [gentoo:desktop-xfce]="xfce-extra/xfce4-genmon-plugin"
    [gentoo:desktop-kde]=""
    [gentoo:desktop-lxde]=""
)

# Packages that require EPEL on RHEL-like systems.
EPEL_PACKAGES=(python3-qt5 espeak-ng gnome-shell-extension-appindicator xfce4-genmon-plugin
               ncdu bleachbit)


# use_pyside6 DISTRO VERSION - true when the release ships the split python3-pyside6.* packages
# (Debian 13+, Ubuntu 24.04+, Linux Mint 22+); older releases use PyQt5.
use_pyside6() {
    local distro="$1" version="$2"
    case "${distro}" in
        debian) version_ge "${version:-0}" 13 ;;
        ubuntu) version_ge "${version:-0}" 24.04 ;;
        linuxmint) version_ge "${version:-0}" 22 ;;
        fedora) return 0 ;;
        *) return 1 ;;
    esac
}

# packages_for DISTRO VERSION DESKTOP - print the full, de-duplicated package list (one line,
# space-separated) for a distribution release and a normalized desktop name.
packages_for() {
    local distro="$1" version="$2" desktop="$3" component key out="" pkg
    local -A seen=()
    for component in "${PKG_COMPONENTS[@]}"; do
        if [[ "${component}" == qt || "${component}" == qt-l10n ]] \
                && use_pyside6 "${distro}" "${version}"; then
            component="${component}-pyside6"
        fi
        key="${distro}:${component}"
        for pkg in ${PKG_MAP[${key}]-}; do
            if [[ -z "${seen[${pkg}]-}" ]]; then
                seen[${pkg}]=1
                out+="${pkg} "
            fi
        done
    done
    key="${distro}:desktop-${desktop}"
    for pkg in ${PKG_MAP[${key}]-}; do
        if [[ -z "${seen[${pkg}]-}" ]]; then
            seen[${pkg}]=1
            out+="${pkg} "
        fi
    done
    printf '%s' "${out% }"
}

# is_qt_package PKG - true when PKG is one of the Qt binding packages of any distribution.
is_qt_package() {
    local key pkg
    for key in "${!PKG_MAP[@]}"; do
        [[ "${key}" == *:qt || "${key}" == *:qt-pyside6 ]] || continue
        for pkg in ${PKG_MAP[${key}]}; do
            [[ "${pkg}" == "$1" ]] && return 0
        done
    done
    return 1
}

# is_epel_package PKG - true when PKG needs EPEL on RHEL-like systems.
is_epel_package() {
    local pkg
    for pkg in "${EPEL_PACKAGES[@]}"; do
        [[ "${pkg}" == "$1" ]] && return 0
    done
    return 1
}

# pkg_is_installed MANAGER PKG - query the package database (read-only).
# SYSTRAIL_INSTALLED_PACKAGES, when set (even empty), replaces the real query with a
# space-separated list: tests use it to get deterministic results on any machine.
pkg_is_installed() {
    local manager="$1" pkg="$2"
    if [[ -n "${SYSTRAIL_INSTALLED_PACKAGES+x}" ]]; then
        [[ " ${SYSTRAIL_INSTALLED_PACKAGES} " == *" ${pkg} "* ]]
        return
    fi
    case "${manager}" in
        apt)
            have dpkg-query || return 1
            [[ "$(dpkg-query -W -f='${Status}' "${pkg}" 2>/dev/null)" == "install ok installed" ]]
            ;;
        dnf)
            have rpm || return 1
            rpm -q --whatprovides "${pkg}" >/dev/null 2>&1
            ;;
        emerge)
            if have portageq; then
                portageq has_version / "${pkg}" >/dev/null 2>&1
            elif have equery; then
                [[ -n "$(equery -q list "${pkg}" 2>/dev/null)" ]]
            else
                return 1
            fi
            ;;
        *) return 1 ;;
    esac
}

# pkg_install_cmd MANAGER PKGS... - print (one word per line) the command installing PKGS.
pkg_install_cmd() {
    local manager="$1"
    shift
    case "${manager}" in
        apt) printf '%s\n' apt-get install -y "$@" ;;
        dnf) printf '%s\n' dnf install -y "$@" ;;
        emerge) printf '%s\n' emerge --ask=n --noreplace "$@" ;;
        *) return 1 ;;
    esac
}

# pkg_remove_cmd MANAGER PKGS... - print (one word per line) the command removing PKGS.
pkg_remove_cmd() {
    local manager="$1"
    shift
    case "${manager}" in
        apt) printf '%s\n' apt-get remove -y "$@" ;;
        dnf) printf '%s\n' dnf remove -y "$@" ;;
        emerge) printf '%s\n' emerge --ask=n --depclean "$@" ;;
        *) return 1 ;;
    esac
}
