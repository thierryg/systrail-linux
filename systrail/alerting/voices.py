"""Piper voice catalog and downloader (used by the settings dialog).

:data:`PIPER_VOICES` maps each SysTrail language to the Piper voice that the installer downloads
(``scripts/lib/voices.sh`` holds the same table for the shell; ``tests/test_alerting_voices.py``
checks that both are identical). Voices come from the official repository
``huggingface.co/rhasspy/piper-voices``: one ``.onnx`` model and its ``.onnx.json`` configuration.

:func:`download_piper_voice` writes both files atomically (``.part`` then rename) into
``voices/piper/``, validates the JSON configuration, reports progress through a callback that
can cancel the transfer, and raises :class:`~systrail.errors.TTSError` on any failure (the
partial files are removed). The network access is injectable (``opener``) so that tests run
offline.
"""

from __future__ import annotations

import json
import logging
import os
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Mapping, Optional, Tuple

from systrail.errors import TTSError

log = logging.getLogger(__name__)

PIPER_BASE_URL = "https://huggingface.co/rhasspy/piper-voices/resolve/main"

#: SysTrail language -> Piper voice "<lang>/<locale>/<name>/<quality>" ("" = none available).
PIPER_VOICES: Dict[str, str] = {
    "en": "en/en_US/lessac/medium",
    "fr": "fr/fr_FR/siwis/medium",
    "de": "de/de_DE/thorsten/medium",
    "nl": "nl/nl_NL/mls/medium",
    "es": "es/es_ES/davefx/medium",
    "pt": "pt/pt_BR/faber/medium",
    "zh-Hant": "zh/zh_CN/huayan/medium",
    "ru": "ru/ru_RU/irina/medium",
    "id": "",
    "ja": "",
    "ko": "",
}

#: Progress callback: (bytes done, total bytes or 0 when unknown) -> False to cancel.
Progress = Callable[[int, int], bool]
Opener = Callable[[str], Any]

_CHUNK = 64 * 1024


class DownloadCancelled(TTSError):
    """The user cancelled the download (partial files removed)."""


def piper_voice_spec(language: str) -> str:
    """Voice spec for ``language`` ("" when Piper has no voice for it)."""
    return PIPER_VOICES.get(language, "")


def piper_voice_name(spec: str) -> str:
    """``"fr/fr_FR/siwis/medium"`` -> ``"fr_FR-siwis-medium"``."""
    _lang, locale, name, quality = spec.split("/")
    return f"{locale}-{name}-{quality}"


def piper_voice_urls(spec: str) -> Tuple[str, str]:
    """URLs of the model and of its configuration."""
    base = f"{PIPER_BASE_URL}/{spec}/{piper_voice_name(spec)}"
    return f"{base}.onnx", f"{base}.onnx.json"


def _default_opener(url: str) -> Any:
    request = urllib.request.Request(url, headers={"User-Agent": "SysTrail"})
    return urllib.request.urlopen(request, timeout=30)  # noqa: S310 - fixed https URL


def _fetch(url: str, dest: str, opener: Opener, progress: Optional[Progress],
           done: int, total: int) -> int:
    """Download ``url`` to ``dest`` (atomically); return the new byte count."""
    tmp = dest + ".part"
    try:
        with opener(url) as response, open(tmp, "wb") as handle:
            while True:
                chunk = response.read(_CHUNK)
                if not chunk:
                    break
                handle.write(chunk)
                done += len(chunk)
                if progress is not None and progress(done, total) is False:
                    raise DownloadCancelled("download cancelled")
        if os.path.getsize(tmp) == 0:
            raise TTSError(f"empty download: {url}")
        os.replace(tmp, dest)
        return done
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise TTSError(f"download failed: {url}: {exc}") from None
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _content_length(opener: Opener, url: str) -> int:
    try:
        with opener(url) as response:
            headers: Mapping[str, str] = getattr(response, "headers", {}) or {}
            return int(headers.get("Content-Length", 0) or 0)
    except (urllib.error.URLError, OSError, ValueError, TypeError):
        return 0


def download_piper_voice(language: str, voices_dir: str, opener: Opener = _default_opener,
                         progress: Optional[Progress] = None, size_probe: bool = False) -> str:
    """Download the Piper voice of ``language`` into ``voices_dir/piper``; return the model path.

    Args:
        language: SysTrail language code.
        voices_dir: The voices directory (``$XDG_DATA_HOME/systrail/voices``).
        opener: Opens a URL and returns a file-like response (context manager).
        progress: Called after every chunk; returning False cancels.
        size_probe: Ask the size first (one more request) so that progress has a total.

    Raises:
        TTSError: no voice for the language, network or file error, invalid configuration.
        DownloadCancelled: cancelled through ``progress``.
    """
    spec = piper_voice_spec(language)
    if not spec:
        raise TTSError(f"Piper has no voice for {language!r}")
    folder = os.path.join(voices_dir, "piper")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError as exc:
        raise TTSError(f"cannot create {folder}: {exc}") from None
    model_url, config_url = piper_voice_urls(spec)
    name = piper_voice_name(spec)
    model = os.path.join(folder, f"{name}.onnx")
    config = model + ".json"
    total = _content_length(opener, model_url) if size_probe else 0
    try:
        done = _fetch(model_url, model, opener, progress, 0, total)
        _fetch(config_url, config, opener, progress, done, total)
        with open(config, encoding="utf-8") as handle:
            json.load(handle)
    except (OSError, ValueError, TTSError) as exc:
        for path in (model, config):
            if os.path.exists(path):
                os.unlink(path)
        if isinstance(exc, TTSError):
            raise
        raise TTSError(f"invalid voice configuration {config}: {exc}") from None
    log.info("Piper voice %s downloaded to %s", name, model)
    return model
