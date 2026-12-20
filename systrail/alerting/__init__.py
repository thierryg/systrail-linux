"""Threshold alerting: evaluation engine and alert actions (notification, beep, voice).

Data flow::

    MonitorEngine samples ──► AlertEngine.evaluate() ──► AlertEvent ──► AlertDispatcher.handle()
                                (state machines)                          │ worker thread
                                                       Notifier ◄─────────┼──► Beeper
                                                                          └──► Speaker (TTS)
"""

from __future__ import annotations

from systrail.alerting.beep import Beeper, NullBeeper, SoftBeeper, create_beeper
from systrail.alerting.dispatcher import AlertDispatcher
from systrail.alerting.engine import AlertEngine
from systrail.alerting.model import AlertEvent, AlertState
from systrail.alerting.notify import (DBusNotifier, JeepneyNotifier, Notifier, NotifySendNotifier,
                                      NullNotifier, create_notifier)
from systrail.alerting.tts import (TTS_ENGINES, EspeakSpeaker, KokoroSpeaker, NullSpeaker,
                                   PiperSpeaker, SerializedSpeaker, Speaker,
                                   available_tts_engines, create_speaker)

__all__ = [
    "AlertState", "AlertEvent", "AlertEngine", "AlertDispatcher",
    "Notifier", "DBusNotifier", "JeepneyNotifier", "NotifySendNotifier", "NullNotifier",
    "create_notifier", "Beeper", "SoftBeeper", "NullBeeper", "create_beeper",
    "Speaker", "PiperSpeaker", "KokoroSpeaker", "EspeakSpeaker", "NullSpeaker",
    "SerializedSpeaker", "TTS_ENGINES", "available_tts_engines", "create_speaker",
]
