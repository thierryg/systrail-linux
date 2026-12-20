"""Persistence of :class:`AppConfig` as JSON with atomic writes (Repository pattern)."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import threading
import time
from pathlib import Path
from typing import Callable, List, Optional, Union

from systrail.config import paths
from systrail.config.schema import AppConfig
from systrail.errors import ConfigError

log = logging.getLogger(__name__)

Listener = Callable[[AppConfig], None]


class ConfigStore:
    """Loads, validates and saves the configuration file.

    * A missing file yields the defaults (not an error).
    * A file that is not valid JSON is kept aside as ``config.json.corrupt-<timestamp>`` and the
      defaults are used, so the user never loses their file silently.
    * Saving writes a temporary file in the same directory, fsyncs it and renames it over the
      old one: a crash never leaves a truncated configuration.
    * Listeners are notified after every successful save (the running tray applies changes at
      once: "configurable at any time").
    """

    def __init__(self, path: Optional[Union[str, Path]] = None) -> None:
        self.path = Path(path) if path else paths.config_file()
        self._listeners: List[Listener] = []
        self._lock = threading.Lock()

    def exists(self) -> bool:
        return self.path.is_file()

    def load(self) -> AppConfig:
        try:
            text = self.path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return AppConfig()
        except OSError as exc:
            raise ConfigError(f"cannot read {self.path}: {exc.strerror or exc}") from exc
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            backup = self.path.with_name(f"{self.path.name}.corrupt-{int(time.time())}")
            try:
                os.replace(self.path, backup)
            except OSError:
                backup = self.path
            log.error("invalid JSON in %s (%s); kept as %s, using defaults", self.path, exc, backup)
            config = AppConfig()
            config.warnings.append(f"{self.path}: invalid JSON ({exc.msg} at line {exc.lineno}), "
                                   f"saved as {backup.name}; defaults used")
            return config
        config = AppConfig.from_dict(raw)
        for warning in config.warnings:
            log.warning("config: %s", warning)
        return config

    def load_existing(self) -> Optional[AppConfig]:
        """Load the file for a live reload; ``None`` when it cannot be used as it is.

        Unlike :meth:`load`, a missing, unreadable or invalid JSON file is *not* replaced by
        the defaults nor renamed aside: an editor may be halfway through writing it, or an
        atomic rename may be in progress. The caller keeps its current configuration and
        tries again at the next change notification.
        """
        try:
            text = self.path.read_text(encoding="utf-8")
        except OSError as exc:                        # missing (rename in progress), denied
            log.debug("cannot reload %s: %s", self.path, exc)
            return None
        try:
            raw = json.loads(text)
        except json.JSONDecodeError as exc:
            log.warning("ignoring %s until it is valid JSON again: %s", self.path, exc)
            return None
        config = AppConfig.from_dict(raw)
        for warning in config.warnings:
            log.warning("config: %s", warning)
        return config

    def save(self, config: AppConfig) -> None:
        data = json.dumps(config.to_dict(), indent=2, ensure_ascii=False, sort_keys=False) + "\n"
        with self._lock:
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                fd, tmp = tempfile.mkstemp(prefix=".config-", suffix=".json",
                                           dir=str(self.path.parent))
                try:
                    with os.fdopen(fd, "w", encoding="utf-8") as handle:
                        handle.write(data)
                        handle.flush()
                        os.fsync(handle.fileno())
                    os.chmod(tmp, 0o644)
                    os.replace(tmp, self.path)
                except BaseException:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
                    raise
            except OSError as exc:
                raise ConfigError(f"cannot write {self.path}: {exc.strerror or exc}") from exc
        for listener in list(self._listeners):
            try:
                listener(config)
            except Exception:  # noqa: BLE001
                log.exception("configuration listener failed")

    def add_listener(self, listener: Listener) -> None:
        self._listeners.append(listener)

    def reset(self) -> AppConfig:
        config = AppConfig()
        self.save(config)
        return config
