"""Alert dispatcher: turns alert events into actions run off the caller's thread.

Facade over the notifier, the beeper and the speaker, using the Command pattern: each action is
a small object (:class:`NotifyCommand`, :class:`BeepCommand`, :class:`SpeakCommand`) queued to a
single worker thread, so the monitor thread never waits for D-Bus, an audio player or a speech
synthesizer.

Routing rules for an event of metric ``key``:

* the per-metric switches are ``config.metric(key).threshold.actions`` (notify, beep, voice);
* the global switches are ``config.notifications.enabled``, ``config.beep.enabled`` and
  ``config.voice.enabled``; an action runs only when both switches are on;
* RESOLVED events only notify (no beep, no voice): a recovery is good news that does not need
  to grab attention;
* CLEARED events (an alert dropped because the user changed or disabled its threshold) run no
  action at all: they only update the UI state;
* urgency: ``config.notifications.urgency`` for FIRING and REMINDER, ``"low"`` for RESOLVED;
  title: "SysTrail alert" or "SysTrail: back to normal" (translated).

Failures of an action are logged and never propagate. :meth:`AlertDispatcher.test` runs one
action regardless of the switches (the settings dialog's "Test" buttons).

Spoken alerts use ``config.voice.language`` when it differs from the interface language: the
text is then rebuilt in that language (:meth:`AlertDispatcher.spoken_text`), so that a Japanese
voice never reads a French sentence.
"""

from __future__ import annotations

import abc
import copy
import logging
import queue
import threading
from typing import List, Optional

from systrail.alerting.beep import Beeper, create_beeper
from systrail.alerting.messages import build_message
from systrail.alerting.model import AlertEvent, AlertState
from systrail.alerting.notify import Notifier, create_notifier
from systrail.alerting.tts import SerializedSpeaker, Speaker, create_speaker, speech_language
from systrail.collectors.base import CommandRunner
from systrail.config.schema import AlertActions, AppConfig
from systrail.core import catalog
from systrail.errors import AlertError
from systrail.i18n import tr, tr_in, translator

log = logging.getLogger(__name__)

ICON_ALERT = "dialog-warning"
ICON_RESOLVED = "dialog-information"
ACTIONS = ("notify", "beep", "voice")


class Command(abc.ABC):
    """One alert action (Command pattern)."""

    name = "command"

    @abc.abstractmethod
    def execute(self) -> None:
        """Run the action; may raise :class:`AlertError`."""


class NotifyCommand(Command):
    """Show a desktop notification."""

    name = "notify"

    def __init__(self, notifier: Notifier, title: str, body: str, urgency: str,
                 timeout_ms: int, icon: str = "") -> None:
        self.notifier, self.title, self.body = notifier, title, body
        self.urgency, self.timeout_ms, self.icon = urgency, timeout_ms, icon

    def execute(self) -> None:
        self.notifier.notify(self.title, self.body, self.urgency, self.timeout_ms, self.icon)


class BeepCommand(Command):
    """Play the soft beep."""

    name = "beep"

    def __init__(self, beeper: Beeper) -> None:
        self.beeper = beeper

    def execute(self) -> None:
        self.beeper.beep()


class SpeakCommand(Command):
    """Speak a text."""

    name = "voice"

    def __init__(self, speaker: Speaker, text: str) -> None:
        self.speaker, self.text = speaker, text

    def execute(self) -> None:
        self.speaker.say(self.text)


_STOP = object()


class AlertDispatcher:
    """Routes alert events to the notification, beep and voice actions (Facade + Command).

    Args:
        config: Application configuration (routing switches, beep and voice settings).
        notifier, beeper, speaker: Action back-ends; ``None`` builds them with the factories
            (the dispatcher then owns them and rebuilds them when their settings change).
        runner: Command runner given to the factories.
        synchronous: Run actions inline instead of in the worker thread (tests, CLI).
        queue_size: Maximum number of queued actions; extra actions are dropped with a warning.
    """

    def __init__(self, config: AppConfig, notifier: Optional[Notifier] = None,
                 beeper: Optional[Beeper] = None, speaker: Optional[Speaker] = None,
                 runner: Optional[CommandRunner] = None, synchronous: bool = False,
                 queue_size: int = 64) -> None:
        self._config = config
        self._beep_cfg = copy.deepcopy(config.beep)
        self._voice_cfg = copy.deepcopy(config.voice)
        self._runner = runner
        self.synchronous = synchronous
        self._owns_notifier = notifier is None
        self._owns_beeper = beeper is None
        self._owns_speaker = speaker is None
        self.notifier = notifier or create_notifier(config.notifications, runner)
        self.beeper = beeper or create_beeper(config.beep, runner)
        raw_speaker = speaker or create_speaker(config.voice, runner)
        self.speaker = self._wrap_speaker(raw_speaker)
        self._queue: "queue.Queue[object]" = queue.Queue(maxsize=queue_size)
        self._thread: Optional[threading.Thread] = None
        self._lock = threading.Lock()
        self._closed = False
        #: Failures of executed actions, ``"<action>: <message>"`` (diagnostics, tests).
        self.failures: List[str] = []
        self.executed: List[str] = []

    def _wrap_speaker(self, speaker: Speaker) -> Speaker:
        if self.synchronous or isinstance(speaker, SerializedSpeaker):
            return speaker
        return SerializedSpeaker(speaker)

    @property
    def config(self) -> AppConfig:
        """The configuration currently used for routing."""
        return self._config

    def update_config(self, config: AppConfig) -> None:
        """Use a new configuration; rebuild or reconfigure the back-ends whose settings changed."""
        with self._lock:
            self._config = config
            old_beep, self._beep_cfg = self._beep_cfg, copy.deepcopy(config.beep)
            old_voice, self._voice_cfg = self._voice_cfg, copy.deepcopy(config.voice)
        if config.beep != old_beep:
            self.beeper.configure(config.beep)
        if config.voice != old_voice:
            if self._owns_speaker and config.voice.engine != old_voice.engine:
                self.speaker.close()
                self.speaker = self._wrap_speaker(create_speaker(config.voice, self._runner))
            else:
                self.speaker.configure(config.voice)

    def _actions(self, key: str) -> AlertActions:
        metric = self._config.metrics.get(key)
        if metric is None:
            return self._config.metric(key).threshold.actions if catalog.has_spec(key) \
                else AlertActions()
        return metric.threshold.actions

    def commands_for(self, event: AlertEvent) -> List[Command]:
        """Commands that :meth:`handle` would run for ``event`` (pure routing, no side effect)."""
        if event.state is AlertState.CLEARED:
            return []                       # a configuration change is not news to the user
        cfg = self._config
        actions = self._actions(event.key)
        resolved = event.state is AlertState.RESOLVED
        commands: List[Command] = []
        if actions.notify and cfg.notifications.enabled:
            title = tr("SysTrail: back to normal") if resolved else tr("SysTrail alert")
            urgency = "low" if resolved else cfg.notifications.urgency
            commands.append(NotifyCommand(self.notifier, title, event.message, urgency,
                                          cfg.notifications.timeout_ms,
                                          ICON_RESOLVED if resolved else ICON_ALERT))
        if not resolved:
            if actions.beep and cfg.beep.enabled:
                commands.append(BeepCommand(self.beeper))
            if actions.voice and cfg.voice.enabled:
                commands.append(SpeakCommand(self.speaker, self.spoken_text(event)))
        return commands

    def voice_language(self) -> Optional[str]:
        """Language of spoken alerts when it differs from the interface language, else None."""
        language = speech_language(self._config.voice, translator().language)
        return None if language == translator().language else language

    def spoken_text(self, event: AlertEvent) -> str:
        """Text spoken for ``event``: its message, rebuilt in the voice language when the voice
        speaks another language than the interface (a voice cannot read a foreign text)."""
        language = self.voice_language()
        if language is None:
            return event.message
        template = self._config.metric(event.key).threshold.message \
            if catalog.has_spec(event.key) else ""
        return build_message(event.key, event.state, event.value, event.limit, template,
                             language=language)

    def handle(self, event: AlertEvent) -> None:
        """Queue the actions configured for ``event`` (returns immediately)."""
        for command in self.commands_for(event):
            self._submit(command)

    def test(self, action: str) -> None:
        """Run one action now (still in the worker), ignoring the enable switches.

        Raises:
            ValueError: unknown action (not ``"notify"``, ``"beep"`` or ``"voice"``).
        """
        cfg = self._config
        message = tr("This is a SysTrail test alert")
        if action == "notify":
            command: Command = NotifyCommand(self.notifier, tr("SysTrail alert"), message,
                                             cfg.notifications.urgency,
                                             cfg.notifications.timeout_ms, ICON_ALERT)
        elif action == "beep":
            command = BeepCommand(self.beeper)
        elif action == "voice":
            language = self.voice_language()
            text = message if language is None else tr_in(language, "This is a SysTrail test alert")
            command = SpeakCommand(self.speaker, text)
        else:
            raise ValueError(f"unknown alert action {action!r} (expected one of {ACTIONS})")
        self._submit(command)

    # -- execution -------------------------------------------------------------------------------
    def _execute(self, command: Command) -> None:
        try:
            command.execute()
            self.executed.append(command.name)
        except AlertError as exc:
            log.warning("alert action %s failed: %s", command.name, exc)
            self.failures.append(f"{command.name}: {exc}")
        except Exception as exc:  # noqa: BLE001 - isolation boundary: an action never breaks alerting
            log.exception("alert action %s crashed", command.name)
            self.failures.append(f"{command.name}: {type(exc).__name__}: {exc}")

    def _submit(self, command: Command) -> None:
        if self._closed:
            log.debug("dispatcher closed, dropping %s", command.name)
            return
        if self.synchronous:
            self._execute(command)
            return
        self._ensure_worker()
        try:
            self._queue.put_nowait(command)
        except queue.Full:
            log.warning("alert queue full, dropping %s action", command.name)
            self.failures.append(f"{command.name}: queue full")

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._run, name="systrail-alerts",
                                                daemon=True)
                self._thread.start()

    def _run(self) -> None:
        while True:
            item = self._queue.get()
            try:
                if item is _STOP:
                    return
                self._execute(item)  # type: ignore[arg-type]
            finally:
                self._queue.task_done()

    def join(self, timeout: float = 5.0) -> bool:
        """Wait until queued actions (and pending speech) are done; False on timeout."""
        import time

        deadline = time.monotonic() + timeout
        while self._queue.unfinished_tasks and time.monotonic() < deadline:
            time.sleep(0.01)
        done = not self._queue.unfinished_tasks
        if isinstance(self.speaker, SerializedSpeaker):
            done = self.speaker.wait_idle(max(0.0, deadline - time.monotonic())) and done
        return done

    def close(self, timeout: float = 5.0) -> None:
        """Run the queued actions, stop the worker and release owned back-ends."""
        if self._closed:
            return
        self._closed = True
        thread = self._thread
        if thread is not None and thread.is_alive():
            try:
                self._queue.put(_STOP, timeout=timeout)
            except queue.Full:
                log.warning("alert queue still full at close")
            thread.join(timeout)
        if isinstance(self.speaker, SerializedSpeaker) or self._owns_speaker:
            self.speaker.close()
        if self._owns_beeper:
            self.beeper.close()
