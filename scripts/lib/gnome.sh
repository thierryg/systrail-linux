# shellcheck shell=bash
# -----------------------------------------------------------------------------------------------
# SysTrail - GNOME Shell extension helpers shared by install.sh, uninstall.sh and the launcher
# (load-and-start-systrail.sh): version detection, variant choice, verification of the copied
# files, enabling (gnome-extensions, or gsettings for a copy the running shell has not scanned
# yet), state checks and the applet heartbeat.
#
# Requires common.sh (t, run, have, check_ok, check_fail, note, warn, ask_yes_no, manifest_add).
# Nothing here reloads GNOME Shell: that is the launcher's job (X11 only).
#
# Manifest kinds written here (reverted by uninstall.sh):
#   gnome-gsettings-enabled:UUID     UUID appended to org.gnome.shell enabled-extensions
#   gnome-gsettings-disabled:UUID    UUID removed from org.gnome.shell disabled-extensions
#   gnome-gsettings-user-extensions:true   disable-user-extensions was true, set to false
#
# SPDX-License-Identifier: MIT
# -----------------------------------------------------------------------------------------------

if [[ -n "${_SYSTRAIL_GNOME_SH:-}" ]]; then
    return 0
fi
_SYSTRAIL_GNOME_SH=1

readonly GNOME_SHELL_SCHEMA="org.gnome.shell"

# gnome_shell_major - major version of GNOME Shell: "0" when gnome-shell is not installed, ""
# when it is installed but its version cannot be parsed.
gnome_shell_major() {
    local out
    have gnome-shell || { echo 0; return; }
    out="$(gnome-shell --version 2>/dev/null || true)"
    out="$(grep -oE '[0-9]+(\.[0-9]+)*' <<<"${out}" | head -n1 || true)"
    if [[ -z "${out}" ]]; then
        echo ""
        return
    fi
    version_major "${out}"
}

# gnome_ext_variant MAJOR - "legacy" for GNOME 40-44 (imports.* API), else "modern" (ES modules,
# GNOME 45 and later; also the choice when the version is unknown).
gnome_ext_variant() {
    local major="$1"
    if [[ -n "${major}" ]] && ((major >= 40 && major < 45)); then
        echo legacy
    else
        echo modern
    fi
}

# gnome_metadata DIR - print "uuid" then the shell-version list (space separated) of
# DIR/metadata.json; 1 when the file is missing or is not valid JSON.
gnome_metadata() {
    python3 - "$1/metadata.json" <<'PY' 2>/dev/null
import json
import sys

with open(sys.argv[1], encoding="utf-8") as handle:
    data = json.load(handle)
if not isinstance(data, dict):
    sys.exit(1)
print(data.get("uuid", ""))
print(" ".join(str(v) for v in data.get("shell-version", []) or []))
PY
}

# gnome_version_listed MAJOR "V1 V2..." - true when one of the declared versions has MAJOR as
# its major number ("46", "46.1"; "3.38" is major 3).
gnome_version_listed() {
    local major="$1" version
    for version in $2; do
        [[ "${version%%.*}" == "${major}" ]] && return 0
    done
    return 1
}

# gnome_ext_verify DIR UUID MAJOR - check an extension directory, one ✓/✗ line per check:
# metadata.json parses, its uuid is UUID, extension.js exists, the running shell's major version
# is declared in shell-version (a warning only: GNOME then reports OUT OF DATE). 1 when the
# extension cannot work at all.
gnome_ext_verify() {
    local dir="$1" uuid="$2" major="$3" meta found versions rc=0
    if ! meta="$(gnome_metadata "${dir}")"; then
        check_fail "$(t "metadata.json is missing or invalid: {path}" path="${dir}/metadata.json")"
        return 1
    fi
    check_ok "$(t "metadata.json is valid")"
    found="$(sed -n 1p <<<"${meta}")"
    versions="$(sed -n 2p <<<"${meta}")"
    if [[ "${found}" == "${uuid}" ]]; then
        check_ok "$(t "uuid {uuid}" uuid="${uuid}")"
    else
        check_fail "$(t "uuid mismatch: metadata.json declares '{found}', expected '{uuid}'" found="${found}" uuid="${uuid}")"
        rc=1
    fi
    if [[ -f "${dir}/extension.js" ]]; then
        check_ok "$(t "extension.js present")"
    else
        check_fail "$(t "extension.js is missing in {path}" path="${dir}")"
        rc=1
    fi
    if [[ -z "${major}" ]]; then
        warn "$(t "unknown GNOME Shell version: cannot check shell-version ({versions})" versions="${versions}")"
    elif gnome_version_listed "${major}" "${versions}"; then
        check_ok "$(t "GNOME Shell {major} is listed in shell-version" major="${major}")"
    else
        check_fail "$(t "GNOME Shell {major} is not listed in shell-version ({versions}): GNOME will report the extension OUT OF DATE and not load it" major="${major}" versions="${versions}")"
        note "$(t "Hint (not changed by the installer): 'gsettings set org.gnome.shell disable-extension-version-validation true' lets GNOME load extensions that do not declare its version.")"
    fi
    return "${rc}"
}

# gs_list_edit add|remove ITEM CURRENT - print the GVariant string list CURRENT with ITEM added
# (appended, order kept) or removed. Exit 1 when nothing changes, 2 when CURRENT cannot be parsed.
gs_list_edit() {
    python3 - "$1" "$2" "$3" <<'PY'
import ast
import sys

action, item, raw = sys.argv[1], sys.argv[2], sys.argv[3].strip()
if raw.startswith("@as"):
    raw = raw[3:].strip()
try:
    items = [str(x) for x in ast.literal_eval(raw or "[]")]
except (ValueError, SyntaxError):
    sys.exit(2)
if action == "add":
    if item in items:
        sys.exit(1)
    items.append(item)
else:
    if item not in items:
        sys.exit(1)
    items = [x for x in items if x != item]
print(str(items))
PY
}

# gs_list_change add|remove KEY ITEM - edit an org.gnome.shell string list; 0 when changed,
# 1 when unchanged, 2 on error.
gs_list_change() {
    local action="$1" key="$2" item="$3" current updated rc=0
    have gsettings || return 2
    current="$(gsettings get "${GNOME_SHELL_SCHEMA}" "${key}" 2>/dev/null)" || return 2
    updated="$(gs_list_edit "${action}" "${item}" "${current}")" || rc=$?
    ((rc == 0)) || return "${rc}"
    gsettings set "${GNOME_SHELL_SCHEMA}" "${key}" "${updated}" || return 2
}

# gnome_ext_state UUID - state reported by the running shell (ENABLED, ACTIVE, DISABLED, ERROR,
# OUT OF DATE, INITIALIZED...); 1 when the shell does not know the extension.
gnome_ext_state() {
    local out
    have gnome-extensions || return 1
    out="$(gnome-extensions info "$1" 2>/dev/null)" || return 1
    out="$(sed -nE 's/^[[:space:]]*State:[[:space:]]*(.*[^[:space:]])[[:space:]]*$/\1/p' <<<"${out}" | head -n1)"
    printf '%s\n' "${out^^}"
}

# gnome_state_loaded STATE - ENABLED (GNOME 40-44) and ACTIVE (45+) both mean running.
gnome_state_loaded() {
    [[ "$1" == ENABLED || "$1" == ACTIVE ]]
}

# gnome_allow_user_extensions RECORD - make sure org.gnome.shell disable-user-extensions is
# false, after asking; RECORD=1 writes the change to the manifest. 1 when they stay disabled.
gnome_allow_user_extensions() {
    local record="${1:-1}" value
    [[ "${DRY_RUN}" == 1 ]] && return 0
    have gsettings || return 0
    value="$(gsettings get "${GNOME_SHELL_SCHEMA}" disable-user-extensions 2>/dev/null)" || return 0
    [[ "${value}" == true ]] || return 0
    if ask_yes_no "$(t "GNOME user extensions are disabled (org.gnome.shell disable-user-extensions). Allow them, so that the SysTrail extension can run?")" y; then
        gsettings set "${GNOME_SHELL_SCHEMA}" disable-user-extensions false || return 1
        [[ "${record}" == 0 ]] || manifest_add gnome-gsettings-user-extensions true
        return 0
    fi
    warn "$(t "GNOME user extensions stay disabled: the SysTrail extension will not run")"
    return 1
}

# gnome_ext_enable UUID [RECORD] - enable an extension. A shell that knows it is asked through
# gnome-extensions; a fresh copy the shell has not scanned yet is added to enabled-extensions
# with gsettings (and removed from disabled-extensions), which GNOME applies when it loads the
# extension (shell reload on X11, next login on Wayland). Already enabled: nothing changes.
# RECORD=1 (default) records the gsettings changes in the manifest.
gnome_ext_enable() {
    local uuid="$1" record="${2:-1}" state rc
    gnome_allow_user_extensions "${record}" || return 1
    if [[ "${DRY_RUN}" == 1 ]]; then
        run gnome-extensions enable "${uuid}"
        return 0
    fi
    if state="$(gnome_ext_state "${uuid}")"; then
        gnome_state_loaded "${state}" && return 0
        gnome-extensions enable "${uuid}" 2>/dev/null && return 0
    fi
    rc=0
    gs_list_change add enabled-extensions "${uuid}" || rc=$?
    case "${rc}" in
        0) [[ "${record}" == 0 ]] || manifest_add gnome-gsettings-enabled "${uuid}" ;;
        1) ;;
        *) return 1 ;;
    esac
    rc=0
    gs_list_change remove disabled-extensions "${uuid}" || rc=$?
    if [[ "${rc}" == 0 && "${record}" != 0 ]]; then
        manifest_add gnome-gsettings-disabled "${uuid}"
    fi
    return 0
}

# gnome_ext_verify_state UUID SESSION - poll the state of the extension in the running shell
# (SYSTRAIL_GNOME_VERIFY_TIMEOUT, 10 s) and print the result. Returns 0 when loaded, 1 on
# ERROR / OUT OF DATE (with the journalctl hint), 2 when not loaded yet (shell reload on X11,
# next login on Wayland: not a failure).
gnome_ext_verify_state() {
    local uuid="$1" session="$2" timeout="${SYSTRAIL_GNOME_VERIFY_TIMEOUT:-10}" waited=0 state=""
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] gnome-extensions info %s (State ENABLED or ACTIVE expected within %s s)\n' \
            "${uuid}" "${timeout}"
        return 0
    fi
    while :; do
        state="$(gnome_ext_state "${uuid}" || true)"
        if [[ -z "${state}" && "${session}" == wayland ]]; then
            break                                   # a Wayland shell never rescans: no wait
        fi
        case "${state}" in
            ENABLED|ACTIVE|ERROR|"OUT OF DATE") break ;;
        esac
        ((waited >= timeout)) && break
        sleep 1
        waited=$((waited + 1))
    done
    case "${state}" in
        ENABLED|ACTIVE)
            check_ok "$(t "SysTrail GNOME extension: {state}" state="${state}")"
            return 0
            ;;
        ERROR|"OUT OF DATE")
            check_fail "$(t "SysTrail GNOME extension: {state}" state="${state}")"
            note "$(t "See why with: journalctl --user -b -g systrail (GNOME 42 logs to the user journal) or journalctl /usr/bin/gnome-shell -b")"
            note "$(t "The SysTrail tray icons stay visible instead (tray.native_applet = auto).")"
            return 1
            ;;
    esac
    if [[ "${session}" == wayland ]]; then
        check_ok "$(t "SysTrail GNOME extension: enabled, active after the next login (Wayland)")"
    else
        info "$(t "SysTrail GNOME extension: enabled, not loaded by the running GNOME Shell yet ({state})" state="${state:-?}")"
    fi
    return 2
}

# applet_heartbeat_file - $XDG_RUNTIME_DIR/systrail/applet.json, written by a running applet.
applet_heartbeat_file() {
    printf '%s/systrail/applet.json' "${XDG_RUNTIME_DIR:-/nonexistent}"
}

# applet_heartbeat_fresh [MAX_AGE] - the heartbeat exists and its timestamp (seconds) is at most
# MAX_AGE (15) seconds away from now, like systrail/ui/heartbeat.py.
applet_heartbeat_fresh() {
    local file
    file="$(applet_heartbeat_file)"
    [[ -f "${file}" ]] || return 1
    python3 - "${file}" "${1:-15}" <<'PY' 2>/dev/null
import json
import sys
import time

try:
    with open(sys.argv[1], encoding="utf-8") as handle:
        stamp = json.load(handle)["timestamp"]
    if isinstance(stamp, bool):
        raise TypeError
    age = time.time() - float(stamp)
except (OSError, ValueError, TypeError, KeyError):
    sys.exit(1)
sys.exit(0 if abs(age) <= float(sys.argv[2]) else 1)
PY
}

# gnome_check_heartbeat - wait for a fresh heartbeat (SYSTRAIL_HEARTBEAT_TIMEOUT, 12 s) once
# SysTrail runs, and print the result. 1 when none appeared.
gnome_check_heartbeat() {
    local timeout="${SYSTRAIL_HEARTBEAT_TIMEOUT:-12}" waited=0 file
    file="$(applet_heartbeat_file)"
    if [[ "${DRY_RUN}" == 1 ]]; then
        printf '[dry-run] wait for a fresh heartbeat in %s (up to %s s)\n' "${file}" "${timeout}"
        return 0
    fi
    until applet_heartbeat_fresh; do
        if ((waited >= timeout)); then
            check_fail "$(t "no heartbeat from the GNOME extension in {path} after {seconds} s: the SysTrail tray icons stay visible" path="${file}" seconds="${timeout}")"
            return 1
        fi
        sleep 1
        waited=$((waited + 1))
    done
    check_ok "$(t "the GNOME extension draws the live curves (heartbeat {path})" path="${file}")"
}
