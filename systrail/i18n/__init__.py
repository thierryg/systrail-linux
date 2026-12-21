"""Message translation (11 languages).

Source strings are US English and act as keys; ``locales/<code>.json`` hold the translations::

    {"language": "Français", "messages": {"CPU usage": "Utilisation CPU", ...}}

A missing translation falls back to the English source, so the UI never shows an empty label.
Placeholders use ``str.format`` syntax with names (``"{count} alerts"``); a missing parameter is
left as-is instead of raising. ``tr`` is a module-level shortcut to the process-wide translator
(a deliberate Singleton: every layer, including worker threads, uses the same language).
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Callable, Dict, List, Mapping, Optional

log = logging.getLogger(__name__)

LOCALES_DIR = Path(__file__).resolve().parent / "locales"
DEFAULT_LANGUAGE = "en"

#: code -> native name, in display order.
LANGUAGES: Dict[str, str] = {
    "en": "English",
    "fr": "Français",
    "de": "Deutsch",
    "nl": "Nederlands",
    "es": "Español",
    "pt": "Português",
    "id": "Bahasa Indonesia",
    "zh-Hant": "繁體中文",
    "ja": "日本語",
    "ru": "Русский",
    "ko": "한국어",
}


class _SafeDict(dict):
    def __missing__(self, key: str) -> str:
        return "{" + key + "}"


def resolve_language(requested: str = "auto", env: Optional[Mapping[str, str]] = None) -> str:
    """Map ``auto`` or a POSIX locale (``fr_FR.UTF-8``, ``zh_TW``, ``pt_BR``) to a supported code."""
    if requested and requested != "auto":
        candidates = [requested]
    else:
        env = env if env is not None else os.environ
        candidates = []
        for var in ("LANGUAGE", "LC_ALL", "LC_MESSAGES", "LANG"):
            value = env.get(var, "")
            if value:
                candidates.extend(value.split(":"))
    for candidate in candidates:
        code = candidate.split(".")[0].split("@")[0].replace("-", "_")
        if not code or code in ("C", "POSIX"):
            continue
        if code in LANGUAGES:
            return code
        lang, _, region = code.partition("_")
        if lang == "zh" and (region.upper() in ("TW", "HK", "MO") or region == "Hant"):
            return "zh-Hant"
        if lang == "zh":
            continue                                   # Simplified Chinese: not provided
        if lang in LANGUAGES:
            return lang
    return DEFAULT_LANGUAGE


class Translator:
    """Loads catalogs lazily and translates messages for the current language."""

    def __init__(self, locales_dir: Path = LOCALES_DIR, language: str = DEFAULT_LANGUAGE) -> None:
        self._dir = Path(locales_dir)
        self._catalogs: Dict[str, Dict[str, str]] = {DEFAULT_LANGUAGE: {}}
        self._language = DEFAULT_LANGUAGE
        self._listeners: List[Callable[[str], None]] = []
        self._lock = threading.Lock()
        self.set_language(language)

    @property
    def language(self) -> str:
        return self._language

    def catalog(self, code: str) -> Dict[str, str]:
        with self._lock:
            if code not in self._catalogs:
                path = self._dir / f"{code}.json"
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    messages = data.get("messages", {})
                    if not isinstance(messages, dict):
                        raise ValueError("'messages' must be an object")
                    self._catalogs[code] = {str(k): str(v) for k, v in messages.items() if v}
                except (OSError, ValueError) as exc:
                    log.warning("translation catalog %s unavailable: %s", path, exc)
                    self._catalogs[code] = {}
            return self._catalogs[code]

    def set_language(self, requested: str = "auto") -> str:
        """Select a language (``auto`` = from the environment); return the effective code."""
        code = resolve_language(requested)
        self.catalog(code)
        changed = code != self._language
        self._language = code
        if changed:
            for listener in list(self._listeners):
                try:
                    listener(code)
                except Exception:  # noqa: BLE001
                    log.exception("language listener failed")
        return code

    def on_change(self, listener: Callable[[str], None]) -> None:
        self._listeners.append(listener)

    def tr(self, message: str, /, **params: object) -> str:
        return self.tr_in(self._language, message, **params)

    def tr_in(self, language: str, message: str, /, **params: object) -> str:
        """Translate ``message`` into ``language`` without changing the current language.

        Used for text produced in another language than the interface's (spoken alerts in the
        configured voice language). An unknown code yields the English source string.
        """
        code = language if language in LANGUAGES else DEFAULT_LANGUAGE
        text = self.catalog(code).get(message, message)
        if params:
            try:
                return text.format_map(_SafeDict(params))
            except (ValueError, IndexError):
                return message.format_map(_SafeDict(params))
        return text


_translator = Translator()


def translator() -> Translator:
    return _translator


def tr(message: str, /, **params: object) -> str:
    """Translate ``message`` into the current language (module-level shortcut).

    ``message`` is positional-only so that a placeholder may itself be named ``message``.
    """
    return _translator.tr(message, **params)


def tr_in(language: str, message: str, /, **params: object) -> str:
    """Translate ``message`` into ``language`` (module-level shortcut of :meth:`Translator.tr_in`)."""
    return _translator.tr_in(language, message, **params)


def N_(message: str) -> str:
    """Mark a string for extraction without translating it now (translated later with ``tr``)."""
    return message


def set_language(requested: str = "auto") -> str:
    return _translator.set_language(requested)
