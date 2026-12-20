"""Live state file read by the desktop applets (GNOME Shell, KDE Plasma, XFCE genmon).

At every poll the tray writes ``$XDG_RUNTIME_DIR/systrail/state.json`` (see the state file
contract in ``docs/dev/CONTRACTS.md``)::

    {"version": 1, "timestamp": ..., "language": "fr",
     "metrics": {"cpu.usage": {"value": 12.5, "text": "12 %", "short": "CPU",
                                "label": "Utilisation CPU", "color": "#3b82f6", "alert": false}},
     "indicators": [{"id": "cpu", "label": "CPU", "metrics": ["cpu.usage"]}],
     "alerts": [{"key": "cpu.temperature", "message": "..."}]}

The write is atomic (temporary file in the same directory + ``os.replace``) so that an applet
never reads a half-written document; the file is private (0600) inside a 0700 directory because
it reveals activity of the user's session. This module deliberately does not import Qt: it runs
in the engine thread, directly subscribed to the event bus.
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
from pathlib import Path
from typing import Any, Dict, Iterable, Mapping, Optional, Union

from systrail.core import catalog
from systrail.core.clock import Clock, SystemClock
from systrail.core.model import Sample
from systrail.core.units import format_value
from systrail.errors import SysTrailError

log = logging.getLogger(__name__)

STATE_VERSION = 1


class StateFileError(SysTrailError):
    """The state file cannot be written."""


def build_state(config: Any, samples: Mapping[str, Sample], alerts: Iterable[Any] = (),
                language: str = "en", timestamp: float = 0.0) -> Dict[str, Any]:
    """Build the state document (pure function, easy to test).

    ``config`` is an :class:`~systrail.config.schema.AppConfig`; ``alerts`` are objects with
    ``key`` and ``message`` attributes (for example :class:`~systrail.ui.alertstate.ActiveAlert`).
    """
    from systrail.i18n import tr

    alert_list = [{"key": str(a.key), "message": str(getattr(a, "message", ""))} for a in alerts]
    alert_keys = {a["key"] for a in alert_list}
    metrics: Dict[str, Any] = {}
    for key, sample in samples.items():
        if not catalog.has_spec(key):
            continue
        spec = catalog.get_spec(key)
        value = sample.value
        finite = isinstance(value, (int, float)) and math.isfinite(value)
        metrics[key] = {
            "value": round(float(value), 3) if finite else None,
            "text": format_value(value, spec.unit),
            "short": spec.short,
            "label": tr(spec.label),
            "color": config.metric(key).color,
            "alert": key in alert_keys,
        }
    indicators = [{"id": ind.id, "label": ind.label, "metrics": list(ind.metrics)}
                  for ind in config.tray.indicators if ind.enabled]
    return {"version": STATE_VERSION, "timestamp": round(float(timestamp), 3),
            "language": language, "metrics": metrics, "indicators": indicators,
            "alerts": alert_list}


class StateFileWriter:
    """Writes the state document atomically with private permissions."""

    def __init__(self, path: Optional[Union[str, Path]] = None,
                 env: Optional[Mapping[str, str]] = None, clock: Optional[Clock] = None) -> None:
        if path is None:
            from systrail.config import paths
            path = paths.state_file(env)
        self.path = Path(path)
        self._clock = clock or SystemClock()
        self._lock = threading.Lock()
        self._failed = False
        self.enabled = True

    def _ensure_dir(self) -> None:
        directory = self.path.parent
        directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        st = directory.stat()
        # Tighten a directory created by someone else's umask, but only if it is ours.
        if st.st_uid == os.getuid() and (st.st_mode & 0o777) != 0o700:
            os.chmod(directory, 0o700)

    def write_document(self, document: Mapping[str, Any]) -> None:
        """Serialize ``document`` and replace the state file atomically (raises StateFileError)."""
        data = json.dumps(document, ensure_ascii=False, separators=(",", ":"))
        with self._lock:
            tmp = None
            try:
                self._ensure_dir()
                fd, tmp = tempfile.mkstemp(prefix=".state-", suffix=".json",
                                           dir=str(self.path.parent))
                with os.fdopen(fd, "w", encoding="utf-8") as handle:
                    os.fchmod(handle.fileno(), 0o600)
                    handle.write(data)
                    handle.write("\n")
                os.replace(tmp, self.path)
                tmp = None
            except OSError as exc:
                raise StateFileError(f"cannot write {self.path}: {exc.strerror or exc}") from exc
            finally:
                if tmp is not None and os.path.exists(tmp):
                    try:
                        os.unlink(tmp)
                    except OSError:
                        pass

    def write(self, config: Any, samples: Mapping[str, Sample], alerts: Iterable[Any] = (),
              language: str = "en") -> bool:
        """Build and write the state; never raises (logs once per failure streak).

        Returns True when the file was written. Designed to be called from an event bus
        handler where an exception would only be logged anyway.
        """
        if not self.enabled:
            return False
        try:
            self.write_document(build_state(config, samples, alerts, language,
                                            self._clock.time()))
        except StateFileError as exc:
            if not self._failed:
                log.warning("%s", exc)
            self._failed = True
            return False
        if self._failed:
            log.info("state file %s written again", self.path)
        self._failed = False
        return True

    def remove(self) -> None:
        """Delete the state file (clean shutdown): applets then show "not running"."""
        with self._lock:
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            except OSError as exc:
                log.warning("cannot remove %s: %s", self.path, exc)
