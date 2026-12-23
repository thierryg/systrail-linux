"""SysTrail: a Linux system tray monitor.

SysTrail maps the hardware and the operating system, samples system metrics (CPU, GPU, memory,
disk I/O, network, pressure, sensors...), raises threshold alerts (desktop notification, soft
beep, synthesized voice) and follows the kernel log and syslog in real time.

The package is layered so that everything except :mod:`systrail.ui` works without Qt:

``core``        data model, metric catalog, event bus, monitoring engine
``config``      typed configuration schema and its JSON store
``collectors``  metric collectors reading ``/proc`` and ``/sys``
``inventory``   hardware and OS inventory (the "map" of the machine)
``platform``    distribution, desktop environment and display server detection
``logs``        kernel log and syslog sources and the live follower
``alerting``    threshold engine and alert actions (notification, beep, text-to-speech)
``i18n``        message translation (11 languages)
``ui``          Qt system tray, windows and dialogs
"""

__version__ = "1.0.0"
APP_ID = "systrail"
APP_NAME = "SysTrail"
APP_URL = "https://github.com/thierryg/systrail-linux"
APP_LICENSE = "MIT"
APP_COPYRIGHT = "Copyright (c) 2026 Thierry GAYET"
