# shellcheck shell=bash disable=SC2034  # globals are consumed by the sourcing scripts
# -----------------------------------------------------------------------------------------------
# SysTrail - text-to-speech voice catalog and downloader (Piper, Kokoro).
#
# Voices are fetched only from the official upstream locations:
#   Piper : https://huggingface.co/rhasspy/piper-voices  (one .onnx model + .onnx.json config)
#   Kokoro: https://github.com/thewh1teagle/kokoro-onnx/releases (model-files-v1.0)
#
# Every network operation is optional and non-fatal: the caller warns and continues, and
# espeak-ng (installed as a distribution package) remains available as a fallback.
#
# Integrity: Hugging Face serves LFS files with an "x-linked-etag" header holding the SHA-256 of
# the content; when present it is verified. In every case the file must be non-empty and a
# Piper .onnx.json configuration must parse as JSON.
#
# SPDX-License-Identifier: MIT
# -----------------------------------------------------------------------------------------------

if [[ -n "${_SYSTRAIL_VOICES_SH:-}" ]]; then
    return 0
fi
_SYSTRAIL_VOICES_SH=1

PIPER_BASE_URL="https://huggingface.co/rhasspy/piper-voices/resolve/main"
KOKORO_BASE_URL="https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0"
KOKORO_FILES=(kokoro-v1.0.onnx voices-v1.0.bin)
KOKORO_APPROX_SIZE="330 MB"

# SysTrail language code -> Piper voice "<lang>/<locale>/<name>/<quality>".
# Piper has no Indonesian, Japanese or Korean voice: those languages use Kokoro (Japanese) or
# espeak-ng. Traditional Chinese uses the Mandarin voice (espeak-ng phonemizer, reads both
# scripts).
declare -gA PIPER_VOICES=(
    [en]="en/en_US/lessac/medium"
    [fr]="fr/fr_FR/siwis/medium"
    [de]="de/de_DE/thorsten/medium"
    [nl]="nl/nl_NL/mls/medium"
    [es]="es/es_ES/davefx/medium"
    [pt]="pt/pt_BR/faber/medium"
    [zh-Hant]="zh/zh_CN/huayan/medium"
    [ru]="ru/ru_RU/irina/medium"
    [id]=""
    [ja]=""
    [ko]=""
)

# piper_voice_for LANG - print the voice spec for a language ("" when Piper has none).
piper_voice_for() {
    printf '%s' "${PIPER_VOICES[$1]-}"
}

# SysTrail language code -> default Kokoro v1.0 voice, for the languages Kokoro speaks (kept in
# sync with KOKORO_LANGUAGES in systrail/alerting/tts.py; a test checks it). Other languages
# are read by espeak-ng when Piper has no voice for them.
declare -gA KOKORO_VOICES=(
    [en]="af_heart"
    [fr]="ff_siwis"
    [es]="ef_dora"
    [pt]="pf_dora"
    [ja]="jf_alpha"
    [zh-Hant]="zf_xiaobei"
)

# tts_engine_for LANG - engine that will speak LANG after a full voice installation:
# "piper:<voice name>", else "kokoro:<voice>", else "espeak".
tts_engine_for() {
    local spec
    spec="$(piper_voice_for "$1")"
    if [[ -n "${spec}" ]]; then
        printf 'piper:%s' "$(piper_voice_name "${spec}")"
    elif [[ -n "${KOKORO_VOICES[$1]-}" ]]; then
        printf 'kokoro:%s' "${KOKORO_VOICES[$1]}"
    else
        printf 'espeak'
    fi
}

# piper_voice_name SPEC - "en/en_US/lessac/medium" -> "en_US-lessac-medium".
piper_voice_name() {
    local spec="$1" lang locale name quality
    IFS=/ read -r lang locale name quality <<<"${spec}"
    : "${lang}"
    printf '%s-%s-%s' "${locale}" "${name}" "${quality}"
}

# piper_voice_url SPEC EXT - URL of the model (EXT=onnx) or its config (EXT=onnx.json).
piper_voice_url() {
    printf '%s/%s/%s.%s' "${PIPER_BASE_URL}" "$1" "$(piper_voice_name "$1")" "$2"
}

# remote_size URL - print the Content-Length of URL in bytes (empty when unknown).
remote_size() {
    curl -fsSIL --max-time 20 "$1" 2>/dev/null \
        | tr -d '\r' | awk 'tolower($1)=="content-length:" {size=$2} END {print size}'
}

# remote_sha256 URL - print the SHA-256 advertised by Hugging Face (x-linked-etag), if any.
remote_sha256() {
    curl -fsSI --max-time 20 "$1" 2>/dev/null | tr -d '\r"' \
        | awk 'tolower($1)=="x-linked-etag:" {print $2}' | grep -E '^[0-9a-f]{64}$' | head -n1 || true
}

# human_size BYTES - "63.2 MB".
human_size() {
    local bytes="${1:-}"
    [[ "${bytes}" =~ ^[0-9]+$ ]] || { printf 'unknown size'; return; }
    awk -v b="${bytes}" 'BEGIN { split("B KB MB GB", u); i = 1; while (b >= 1000 && i < 4) { b /= 1000; i++ } printf "%.1f %s", b, u[i] }'
}

# download_file URL DEST [SHA256] - download atomically (temporary file + rename), verify that
# the file is non-empty and, when given, its SHA-256. Return 1 on any failure (non-fatal).
download_file() {
    local url="$1" dest="$2" sha="${3:-}" tmp actual
    if [[ "${DRY_RUN:-0}" == 1 ]]; then
        printf '[dry-run] download %s -> %s\n' "${url}" "${dest}"
        return 0
    fi
    have curl || { warn "$(t "curl is not installed; cannot download {url}" url="${url}")"; return 1; }
    mkdir -p -- "$(dirname -- "${dest}")"
    tmp="${dest}.part"
    if ! curl -fL --retry 3 --connect-timeout 20 --progress-bar -o "${tmp}" "${url}"; then
        rm -f -- "${tmp}"
        warn "$(t "download failed: {url}" url="${url}")"
        return 1
    fi
    if [[ ! -s "${tmp}" ]]; then
        rm -f -- "${tmp}"
        warn "$(t "downloaded file is empty: {url}" url="${url}")"
        return 1
    fi
    if [[ -n "${sha}" ]]; then
        actual="$(sha256sum "${tmp}" | awk '{print $1}')"
        if [[ "${actual}" != "${sha}" ]]; then
            rm -f -- "${tmp}"
            warn "$(t "checksum mismatch for {url} (expected {sha}, got {actual})" url="${url}" sha="${sha}" actual="${actual}")"
            return 1
        fi
        debug "sha256 verified: ${dest}"
    fi
    mv -f -- "${tmp}" "${dest}"
}

# validate_json FILE - true when FILE parses as JSON (Python standard library).
validate_json() {
    python3 -c 'import json,sys; json.load(open(sys.argv[1], encoding="utf-8"))' "$1" >/dev/null 2>&1
}
