"""Settings dialog: every option of SysTrail, editable at any time and applied live.

The dialog edits a private copy of the configuration. Each tab is a :class:`SettingsPage`
(``load(config)`` fills the widgets, ``store(config)`` writes them back), and the dialog is a
Composite of pages: :meth:`SettingsDialog.result_config` runs every page's ``store`` on a fresh
copy. *Apply* and *OK* hand that configuration to ``on_apply`` (normally
``ConfigStore.save``, whose listeners reconfigure the running engine, tray, alerting, language
and theme without restart). *Restore defaults* reloads the factory configuration into the
widgets, which takes effect only once applied.
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional

from systrail.config.schema import (INDICATOR_STYLES, LOG_SOURCES, URGENCIES, VOICE_ENGINES,
                                    AppConfig, IndicatorConfig, VoiceConfig)
from systrail.core import catalog
from systrail.errors import SysTrailError, TTSError
from systrail.i18n import LANGUAGES, N_, resolve_language, tr
from systrail.ui.labels import STYLE_NAMES, family_name, unit_input
from systrail.ui.log_view import PRIORITY_NAMES
from systrail.ui.qt import QtCore, QtGui, QtWidgets, Signal, exec_
from systrail.ui.qt_i18n import ask_yes_no, translate_buttons
from systrail.ui.theme import apply_theme, resolve_theme

log = logging.getLogger(__name__)
Qt = QtCore.Qt

THEME_NAMES = {"auto": N_("Follow the desktop"), "light": N_("Light"), "dark": N_("Dark")}
URGENCY_NAMES = {"low": N_("Low"), "normal": N_("Normal"), "critical": N_("Critical")}
SOURCE_NAMES = {"auto": N_("Automatic (journald, else files)"), "journal": N_("systemd journal"),
                "files": N_("Log files")}
ENGINE_NAMES = {"auto": N_("Automatic"), "piper": "Piper", "kokoro": "Kokoro",
                "espeak": "eSpeak NG"}


def _combo(items: Mapping[str, str], translate: bool = True) -> "QtWidgets.QComboBox":
    combo = QtWidgets.QComboBox()
    for data, text in items.items():
        combo.addItem(tr(text) if translate else text, data)
    return combo


def _select(combo: "QtWidgets.QComboBox", data: Any) -> None:
    index = combo.findData(data)
    combo.setCurrentIndex(index if index >= 0 else 0)


def _spin(lo: float, hi: float, decimals: int = 0, suffix: str = "",
          step: float = 1.0) -> "QtWidgets.QAbstractSpinBox":
    spin: Any = QtWidgets.QDoubleSpinBox() if decimals else QtWidgets.QSpinBox()
    if decimals:
        spin.setDecimals(decimals)
    spin.setRange(lo, hi)
    spin.setSingleStep(step)
    if suffix:
        spin.setSuffix(suffix)
    spin.setKeyboardTracking(False)
    return spin


def _centered(widget: "QtWidgets.QWidget") -> "QtWidgets.QWidget":
    host = QtWidgets.QWidget()
    layout = QtWidgets.QHBoxLayout(host)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
    layout.addWidget(widget)
    return host


class ColorButton(QtWidgets.QPushButton):
    """Push button showing a color swatch; opens ``QColorDialog`` when clicked."""

    color_changed = Signal(str)

    def __init__(self, color: str = "#3b82f6", parent: object = None) -> None:
        super().__init__(parent)
        self._color = ""
        self.setFixedWidth(70)
        self.clicked.connect(self.choose)
        self.set_color(color)

    @property
    def color(self) -> str:
        return self._color

    def set_color(self, color: str) -> None:
        qcolor = QtGui.QColor(color)
        if not qcolor.isValid():
            return
        self._color = qcolor.name()
        pixmap = QtGui.QPixmap(28, 14)
        pixmap.fill(qcolor)
        self.setIcon(QtGui.QIcon(pixmap))
        self.setIconSize(QtCore.QSize(28, 14))
        self.setText("")
        self.setToolTip(self._color)
        self.color_changed.emit(self._color)

    def choose(self) -> None:
        color = QtWidgets.QColorDialog.getColor(QtGui.QColor(self._color), self,
                                                tr("Choose a color"))
        if color.isValid():
            self.set_color(color.name())


class SettingsPage(QtWidgets.QWidget):
    """One tab of the dialog (Composite leaf)."""

    title = ""

    def load(self, config: AppConfig) -> None:  # pragma: no cover - abstract
        raise NotImplementedError

    def store(self, config: AppConfig) -> None:  # pragma: no cover - abstract
        raise NotImplementedError


# --- General ----------------------------------------------------------------------------------
class GeneralPage(SettingsPage):
    title = N_("General")

    def __init__(self, parent: object = None) -> None:
        super().__init__(parent)
        form = QtWidgets.QFormLayout(self)
        self.language = QtWidgets.QComboBox()
        self.language.addItem(tr("Automatic (system language)"), "auto")
        for code, native in LANGUAGES.items():
            self.language.addItem(native, code)
        form.addRow(tr("Language"), self.language)
        self.theme = _combo(THEME_NAMES)
        form.addRow(tr("Theme"), self.theme)
        self.interval = _spin(0.5, 3600, 1, " s", 0.5)
        form.addRow(tr("Polling interval"), self.interval)
        self.history = _spin(10, 86400, 0, " " + tr("samples"), 60)
        form.addRow(tr("History size"), self.history)
        self.history_span = QtWidgets.QLabel()
        self.history_span.setObjectName("Muted")
        form.addRow("", self.history_span)
        self.state_file = QtWidgets.QCheckBox(tr("Write the state file read by desktop applets"))
        form.addRow(tr("Applets"), self.state_file)
        self.interval.valueChanged.connect(self._span)
        self.history.valueChanged.connect(self._span)

    def _span(self, *_args: Any) -> None:
        from systrail.core.units import format_duration
        self.history_span.setText(tr("Keeps {duration} of history in memory",
                                     duration=format_duration(self.interval.value()
                                                              * self.history.value())))

    def load(self, config: AppConfig) -> None:
        _select(self.language, config.language)
        _select(self.theme, config.theme)
        self.interval.setValue(config.interval_s)
        self.history.setValue(config.history_size)
        self.state_file.setChecked(config.state_file)
        self._span()

    def store(self, config: AppConfig) -> None:
        config.language = self.language.currentData()
        config.theme = self.theme.currentData()
        config.interval_s = float(self.interval.value())
        config.history_size = int(self.history.value())
        config.state_file = self.state_file.isChecked()


# --- Metrics ----------------------------------------------------------------------------------
@dataclass
class MetricRow:
    """Widgets of one metric row in the metrics table."""

    key: str
    enabled: Any
    color: ColorButton
    alert: Any
    comparator: Any
    value: Any
    duration: Any
    cooldown: Any
    hysteresis: Any
    notify: Any
    beep: Any
    voice: Any
    message: Any
    factor: float
    loaded: Any = None                   # (shown value, raw value) pairs, see MetricsPage.store


METRIC_COLUMNS = (N_("Metric"), N_("On"), N_("Color"), N_("Alert"), N_("When"), N_("Threshold"),
                  N_("For"), N_("Cooldown"), N_("Hysteresis"), N_("Notify"), N_("Beep"),
                  N_("Voice"), N_("Message"))


class MetricsPage(SettingsPage):
    """Table of every catalog metric grouped by family."""

    title = N_("Metrics")

    def __init__(self, unavailable: Optional[Mapping[str, str]] = None,
                 parent: object = None) -> None:
        super().__init__(parent)
        self.unavailable = dict(unavailable or {})
        layout = QtWidgets.QVBoxLayout(self)
        hint = QtWidgets.QLabel(tr("Thresholds: an alert fires when the value stays beyond the "
                                   "threshold for the given time, then repeats after the "
                                   "cooldown. Placeholders in messages: {label}, {value}, "
                                   "{limit}."))
        hint.setWordWrap(True)
        hint.setObjectName("Muted")
        layout.addWidget(hint)
        self.table = QtWidgets.QTableWidget(0, len(METRIC_COLUMNS))
        self.table.setHorizontalHeaderLabels([tr(c) for c in METRIC_COLUMNS])
        self.table.verticalHeader().hide()
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table, 1)
        self.rows: Dict[str, MetricRow] = {}
        self._build_rows()

    def _build_rows(self) -> None:
        table = self.table
        for family, specs in catalog.by_family().items():
            row = table.rowCount()
            table.insertRow(row)
            header = QtWidgets.QTableWidgetItem(family_name(family))
            font = header.font()
            font.setBold(True)
            header.setFont(font)
            header.setFlags(Qt.ItemFlag.ItemIsEnabled)
            table.setItem(row, 0, header)
            table.setSpan(row, 0, 1, len(METRIC_COLUMNS))
            for spec in specs:
                self._add_metric_row(spec)
        table.resizeColumnsToContents()
        table.setColumnWidth(0, max(200, table.columnWidth(0)))
        for column, width in ((5, 130), (6, 80), (7, 90), (8, 110)):
            table.setColumnWidth(column, width)

    def _add_metric_row(self, spec: Any) -> None:
        table = self.table
        row = table.rowCount()
        table.insertRow(row)
        item = QtWidgets.QTableWidgetItem(tr(spec.label))
        item.setFlags(Qt.ItemFlag.ItemIsEnabled)
        tip = tr(spec.description) + f"\n[{spec.key}]"
        reason = self.unavailable.get(spec.key)
        if reason:
            tip += "\n" + tr("Unavailable on this machine: {reason}", reason=reason)
            item.setForeground(QtGui.QBrush(QtGui.QColor("#8e9297")))
            font = item.font()
            font.setItalic(True)
            item.setFont(font)
        item.setToolTip(tip)
        table.setItem(row, 0, item)
        suffix, factor = unit_input(spec.unit)
        decimals = 2 if factor != 1.0 or spec.unit.value in ("load", "watts", "watt_hours") else 1
        widgets = MetricRow(
            key=spec.key, enabled=QtWidgets.QCheckBox(), color=ColorButton(spec.color),
            alert=QtWidgets.QCheckBox(), comparator=_combo({">": "  >  ", "<": "  <  "}, False),
            value=_spin(-1e12, 1e12, decimals, suffix), duration=_spin(0, 86400, 0, " s", 5),
            cooldown=_spin(0, 604800, 0, " s", 30),
            hysteresis=_spin(0, 1e12, decimals, suffix), notify=QtWidgets.QCheckBox(),
            beep=QtWidgets.QCheckBox(), voice=QtWidgets.QCheckBox(),
            message=QtWidgets.QLineEdit(), factor=factor)
        widgets.message.setPlaceholderText(tr("Default message"))
        cells = (widgets.enabled, widgets.color, widgets.alert, widgets.comparator, widgets.value,
                 widgets.duration, widgets.cooldown, widgets.hysteresis, widgets.notify,
                 widgets.beep, widgets.voice, widgets.message)
        for column, widget in enumerate(cells, start=1):
            if isinstance(widget, QtWidgets.QCheckBox):
                table.setCellWidget(row, column, _centered(widget))
            else:
                table.setCellWidget(row, column, widget)
            if reason:
                widget.setToolTip(tr("Unavailable on this machine: {reason}", reason=reason))
        self.rows[spec.key] = widgets

    def load(self, config: AppConfig) -> None:
        for key, w in self.rows.items():
            metric = config.metric(key)
            th = metric.threshold
            w.enabled.setChecked(metric.enabled)
            w.color.set_color(metric.color)
            w.alert.setChecked(th.enabled)
            _select(w.comparator, th.comparator)
            w.value.setValue(th.value / w.factor)
            w.duration.setValue(int(th.duration_s))
            w.cooldown.setValue(int(th.cooldown_s))
            w.hysteresis.setValue(th.hysteresis / w.factor)
            # Remember what the spin boxes show for the raw values: an untouched spin box must
            # give back the exact raw value, not a rounded one (e.g. bytes shown in MiB).
            w.loaded = {"value": (w.value.value(), th.value),
                        "hysteresis": (w.hysteresis.value(), th.hysteresis)}
            w.notify.setChecked(th.actions.notify)
            w.beep.setChecked(th.actions.beep)
            w.voice.setChecked(th.actions.voice)
            w.message.setText(th.message)

    @staticmethod
    def _raw(w: MetricRow, name: str) -> float:
        shown = float(getattr(w, name).value())
        if w.loaded and name in w.loaded and w.loaded[name][0] == shown:
            return float(w.loaded[name][1])
        return shown * w.factor

    def store(self, config: AppConfig) -> None:
        for key, w in self.rows.items():
            metric = config.metric(key)
            th = metric.threshold
            metric.enabled = w.enabled.isChecked()
            metric.color = w.color.color
            th.enabled = w.alert.isChecked()
            th.comparator = w.comparator.currentData()
            th.value = self._raw(w, "value")
            th.duration_s = float(w.duration.value())
            th.cooldown_s = float(w.cooldown.value())
            th.hysteresis = self._raw(w, "hysteresis")
            th.actions.notify = w.notify.isChecked()
            th.actions.beep = w.beep.isChecked()
            th.actions.voice = w.voice.isChecked()
            th.message = w.message.text().strip()


# --- Tray -------------------------------------------------------------------------------------
class TrayPage(SettingsPage):
    """Tray indicators (one icon each) and icon rendering options."""

    title = N_("Tray")
    #: ``tray.native_applet`` choices (see systrail.ui.appletwatch).
    NATIVE_APPLET_NAMES = {"auto": N_("Automatic"), "always": N_("Use the applet only"),
                           "never": N_("Use tray icons only")}

    def __init__(self, parent: object = None) -> None:
        super().__init__(parent)
        self.indicators: List[IndicatorConfig] = []
        self._loading = False
        layout = QtWidgets.QHBoxLayout(self)
        left = QtWidgets.QVBoxLayout()
        self.list = QtWidgets.QListWidget()
        self.list.currentRowChanged.connect(self._select)
        left.addWidget(self.list, 1)
        buttons = QtWidgets.QHBoxLayout()
        self.add_button = QtWidgets.QPushButton(tr("Add"))
        self.remove_button = QtWidgets.QPushButton(tr("Remove"))
        self.up_button = QtWidgets.QPushButton("▲")
        self.down_button = QtWidgets.QPushButton("▼")
        self.up_button.setToolTip(tr("Move up"))
        self.down_button.setToolTip(tr("Move down"))
        for button in (self.add_button, self.remove_button, self.up_button, self.down_button):
            buttons.addWidget(button)
        left.addLayout(buttons)
        layout.addLayout(left, 1)
        self.add_button.clicked.connect(self.add_indicator)
        self.remove_button.clicked.connect(self.remove_indicator)
        self.up_button.clicked.connect(lambda: self.move_indicator(-1))
        self.down_button.clicked.connect(lambda: self.move_indicator(1))

        right = QtWidgets.QVBoxLayout()
        editor = QtWidgets.QGroupBox(tr("Indicator"))
        form = QtWidgets.QFormLayout(editor)
        self.enabled = QtWidgets.QCheckBox(tr("Show in the tray"))
        form.addRow("", self.enabled)
        self.label = QtWidgets.QLineEdit()
        self.label.setMaxLength(8)
        form.addRow(tr("Label"), self.label)
        self.metric1 = QtWidgets.QComboBox()
        self.metric2 = QtWidgets.QComboBox()
        self.metric2.addItem(tr("(none)"), "")
        for spec in catalog.CATALOG:
            self.metric1.addItem(tr(spec.label), spec.key)
            self.metric2.addItem(tr(spec.label), spec.key)
        form.addRow(tr("Metric"), self.metric1)
        form.addRow(tr("Second metric"), self.metric2)
        self.style = _combo({s: STYLE_NAMES[s] for s in INDICATOR_STYLES})
        form.addRow(tr("Style"), self.style)
        self.show_value = QtWidgets.QCheckBox(tr("Show the current value"))
        form.addRow("", self.show_value)
        right.addWidget(editor)
        icons = QtWidgets.QGroupBox(tr("Icons"))
        iform = QtWidgets.QFormLayout(icons)
        self.icon_size = _spin(16, 256, 0, " px", 8)
        iform.addRow(tr("Rendering size"), self.icon_size)
        self.window = _spin(10, 3600, 0, " s", 10)
        iform.addRow(tr("Time window"), self.window)
        self.show_threshold = QtWidgets.QCheckBox(tr("Draw the threshold line"))
        iform.addRow("", self.show_threshold)
        self.blink = QtWidgets.QCheckBox(tr("Blink when in alert"))
        iform.addRow("", self.blink)
        # Native panel applets (GNOME extension, Plasma widget, XFCE genmon): live curves.
        self.native_applet = _combo(self.NATIVE_APPLET_NAMES)
        self.native_applet.setToolTip(tr("Automatic hides the tray icons while a GNOME, Plasma "
                                         "or XFCE panel applet shows the live curves."))
        iform.addRow(tr("Native panel applet"), self.native_applet)
        self.applet_width = _spin(24, 200, 0, " px", 4)
        iform.addRow(tr("Applet panel width"), self.applet_width)
        right.addWidget(icons)

        # Optional "metric curves" popup (one sparkline per metric, opened from the tray).
        curves = QtWidgets.QGroupBox(tr("Metric curves in the tray"))
        cform = QtWidgets.QFormLayout(curves)
        self.click_action = QtWidgets.QComboBox()
        self.click_action.addItem(tr("Dashboard"), "dashboard")
        self.click_action.addItem(tr("Metric curves"), "curves")
        cform.addRow(tr("Left click"), self.click_action)
        self.curves_window = _spin(30, 3600, 0, " s", 30)
        cform.addRow(tr("Curves time window"), self.curves_window)
        self.curves_metrics = QtWidgets.QListWidget()
        self.curves_metrics.setMaximumHeight(150)
        self.curves_metrics.setToolTip(tr("Nothing checked: every collected metric is shown."))
        for spec in (catalog.get_spec(k) for k in catalog.keys()):
            item = QtWidgets.QListWidgetItem(f"{tr(spec.label)}  [{spec.key}]")
            item.setData(Qt.ItemDataRole.UserRole, spec.key)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.curves_metrics.addItem(item)
        cform.addRow(tr("Curves metrics"), self.curves_metrics)
        hint = QtWidgets.QLabel(tr("Also available from the tray menu: \"Metric curves\"."))
        hint.setWordWrap(True)
        cform.addRow("", hint)
        right.addWidget(curves)
        right.addStretch(1)
        layout.addLayout(right, 2)
        for signal in (self.enabled.toggled, self.label.textEdited,
                       self.metric1.currentIndexChanged, self.metric2.currentIndexChanged,
                       self.style.currentIndexChanged, self.show_value.toggled):
            signal.connect(self._edited)

    # -- list management -----------------------------------------------------------------------
    def _item_text(self, ind: IndicatorConfig) -> str:
        names = " + ".join(tr(catalog.get_spec(k).short) for k in ind.metrics)
        state = "" if ind.enabled else "  (" + tr("hidden") + ")"
        return f"{ind.label} — {names} · {tr(STYLE_NAMES.get(ind.style, ind.style))}{state}"

    def _refresh_list(self, select: int) -> None:
        self._loading = True
        self.list.clear()
        for ind in self.indicators:
            self.list.addItem(self._item_text(ind))
        self._loading = False
        if self.indicators:
            self.list.setCurrentRow(max(0, min(select, len(self.indicators) - 1)))
        self._select(self.list.currentRow())

    def _select(self, row: int) -> None:
        if self._loading:
            return
        valid = 0 <= row < len(self.indicators)
        for widget in (self.enabled, self.label, self.metric1, self.metric2, self.style,
                       self.show_value, self.remove_button, self.up_button, self.down_button):
            widget.setEnabled(valid)
        if not valid:
            return
        ind = self.indicators[row]
        self._loading = True
        self.enabled.setChecked(ind.enabled)
        self.label.setText(ind.label)
        _select(self.metric1, ind.metrics[0])
        _select(self.metric2, ind.metrics[1] if len(ind.metrics) > 1 else "")
        _select(self.style, ind.style)
        self.show_value.setChecked(ind.show_value)
        self._loading = False

    def _edited(self, *_args: Any) -> None:
        row = self.list.currentRow()
        if self._loading or not 0 <= row < len(self.indicators):
            return
        ind = self.indicators[row]
        first = self.metric1.currentData()
        second = self.metric2.currentData()
        ind.enabled = self.enabled.isChecked()
        ind.label = self.label.text().strip()[:8] or catalog.get_spec(first).short
        ind.metrics = [first] + ([second] if second and second != first else [])
        ind.style = self.style.currentData()
        ind.show_value = self.show_value.isChecked()
        item = self.list.item(row)
        if item is not None:
            item.setText(self._item_text(ind))

    def _new_id(self) -> str:
        used = {i.id for i in self.indicators}
        n = 1
        while f"indicator-{n}" in used:
            n += 1
        return f"indicator-{n}"

    def add_indicator(self, metric: str = "cpu.usage") -> None:
        key = metric if isinstance(metric, str) and catalog.has_spec(metric) else "cpu.usage"
        self.indicators.append(IndicatorConfig(id=self._new_id(),
                                               label=catalog.get_spec(key).short,
                                               metrics=[key]))
        self._refresh_list(len(self.indicators) - 1)

    def remove_indicator(self) -> None:
        row = self.list.currentRow()
        if 0 <= row < len(self.indicators):
            del self.indicators[row]
            self._refresh_list(row)

    def move_indicator(self, offset: int) -> None:
        row = self.list.currentRow()
        target = row + offset
        if 0 <= row < len(self.indicators) and 0 <= target < len(self.indicators):
            self.indicators.insert(target, self.indicators.pop(row))
            self._refresh_list(target)

    def load(self, config: AppConfig) -> None:
        import copy
        self.indicators = copy.deepcopy(config.tray.indicators)
        self.icon_size.setValue(config.tray.icon_size)
        self.window.setValue(config.tray.window_s)
        self.show_threshold.setChecked(config.tray.show_threshold)
        self.blink.setChecked(config.tray.blink_on_alert)
        _select(self.native_applet, config.tray.native_applet)
        self.applet_width.setValue(config.tray.applet_width)
        _select(self.click_action, config.tray.click_action)
        self.curves_window.setValue(config.tray.curves_window_s)
        selected = set(config.tray.curves_metrics)
        for i in range(self.curves_metrics.count()):
            item = self.curves_metrics.item(i)
            checked = item.data(Qt.ItemDataRole.UserRole) in selected
            item.setCheckState(Qt.CheckState.Checked if checked else Qt.CheckState.Unchecked)
        self._refresh_list(0)

    def store(self, config: AppConfig) -> None:
        import copy
        config.tray.indicators = copy.deepcopy(self.indicators)
        config.tray.icon_size = int(self.icon_size.value())
        config.tray.window_s = int(self.window.value())
        config.tray.show_threshold = self.show_threshold.isChecked()
        config.tray.blink_on_alert = self.blink.isChecked()
        config.tray.native_applet = self.native_applet.currentData()
        config.tray.applet_width = int(self.applet_width.value())
        config.tray.click_action = self.click_action.currentData()
        config.tray.curves_window_s = int(self.curves_window.value())
        config.tray.curves_metrics = [
            self.curves_metrics.item(i).data(Qt.ItemDataRole.UserRole)
            for i in range(self.curves_metrics.count())
            if self.curves_metrics.item(i).checkState() == Qt.CheckState.Checked]


# --- Alerts -----------------------------------------------------------------------------------
#: Alert action -> translatable name (status messages of the "Test" buttons).
ACTION_NAMES: Dict[str, str] = {"notify": N_("notification"), "beep": N_("beep"),
                                "voice": N_("voice")}


VoiceDownloader = Callable[[str, str, Callable[[int, int], bool]], str]


def _default_voice_downloader(language: str, target: str,
                              progress: Callable[[int, int], bool]) -> str:
    from systrail.alerting.voices import download_piper_voice

    return download_piper_voice(language, target, progress=progress, size_probe=True)


class AlertsPage(SettingsPage):
    """Desktop notifications, soft beep and text-to-speech."""

    title = N_("Alerts")
    test_requested = Signal(str)
    #: Emitted from the download thread (queued to the GUI thread): done, total bytes.
    download_progress = Signal(int, int)
    #: Emitted from the download thread: model path ("" on failure), error ("cancelled").
    download_finished = Signal(str, str)

    def __init__(self, tts_engines: Optional[Callable[[], List[str]]] = None,
                 ui_language: Optional[Callable[[], str]] = None,
                 voice_downloader: Optional[VoiceDownloader] = None,
                 env: Optional[Mapping[str, str]] = None, parent: object = None) -> None:
        super().__init__(parent)
        self._tts_engines = tts_engines
        self._ui_language = ui_language or (lambda: "auto")
        self._downloader = voice_downloader or _default_voice_downloader
        self._env = env
        self._cancel = threading.Event()
        self._download_thread: Optional[threading.Thread] = None
        self._progress: Any = None
        layout = QtWidgets.QVBoxLayout(self)
        # notifications
        box = QtWidgets.QGroupBox(tr("Desktop notifications"))
        form = QtWidgets.QFormLayout(box)
        self.notify_enabled = QtWidgets.QCheckBox(tr("Show a notification"))
        form.addRow("", self.notify_enabled)
        self.urgency = _combo({u: URGENCY_NAMES[u] for u in URGENCIES})
        form.addRow(tr("Urgency"), self.urgency)
        self.notify_timeout = _spin(0, 600, 1, " s", 1)
        form.addRow(tr("Display time"), self.notify_timeout)
        self.test_notify = QtWidgets.QPushButton(tr("Test"))
        form.addRow("", self.test_notify)
        layout.addWidget(box)
        # beep
        box = QtWidgets.QGroupBox(tr("Soft beep"))
        form = QtWidgets.QFormLayout(box)
        self.beep_enabled = QtWidgets.QCheckBox(tr("Play a soft beep"))
        form.addRow("", self.beep_enabled)
        self.frequency = _spin(100, 4000, 0, " Hz", 20)
        form.addRow(tr("Frequency"), self.frequency)
        self.beep_duration = _spin(30, 3000, 0, " ms", 10)
        form.addRow(tr("Duration"), self.beep_duration)
        self.beep_volume = _spin(0, 100, 0, " %", 5)
        form.addRow(tr("Volume"), self.beep_volume)
        self.repeat = _spin(1, 5, 0, "", 1)
        form.addRow(tr("Repeat"), self.repeat)
        self.test_beep = QtWidgets.QPushButton(tr("Test"))
        form.addRow("", self.test_beep)
        layout.addWidget(box)
        # voice
        box = QtWidgets.QGroupBox(tr("Voice (text-to-speech)"))
        form = QtWidgets.QFormLayout(box)
        self.voice_enabled = QtWidgets.QCheckBox(tr("Speak the alert message"))
        form.addRow("", self.voice_enabled)
        self.engine = QtWidgets.QComboBox()
        form.addRow(tr("Engine"), self.engine)
        self.voice_language = QtWidgets.QComboBox()
        self.voice_language.addItem(tr("Same as interface"), "auto")
        for code, native in LANGUAGES.items():
            self.voice_language.addItem(native, code)
        self.voice_language.setToolTip(tr("Language spoken by the voice alerts"))
        form.addRow(tr("Voice language"), self.voice_language)
        self.piper_model = self._path_row(form, tr("Piper voice model"), "*.onnx")
        self.kokoro_model = self._path_row(form, tr("Kokoro model"), "*.onnx")
        self.kokoro_voices = self._path_row(form, tr("Kokoro voices file"), "*.bin *.npz *.json")
        self.kokoro_voice = QtWidgets.QLineEdit()
        form.addRow(tr("Kokoro voice name"), self.kokoro_voice)
        self.speed = _spin(0.5, 2.0, 2, " ×", 0.05)
        form.addRow(tr("Speed"), self.speed)
        self.voice_volume = _spin(0, 100, 0, " %", 5)
        form.addRow(tr("Volume"), self.voice_volume)
        self.voice_hint = QtWidgets.QLabel()
        self.voice_hint.setObjectName("Warning")
        self.voice_hint.setWordWrap(True)
        self.voice_hint.setStyleSheet("color: #d97706;")
        self.voice_hint.hide()
        form.addRow("", self.voice_hint)
        self.download_voice = QtWidgets.QPushButton()
        form.addRow("", self.download_voice)
        self.voice_status = QtWidgets.QLabel()
        self.voice_status.setObjectName("Muted")
        self.voice_status.setWordWrap(True)
        form.addRow("", self.voice_status)
        self.test_voice = QtWidgets.QPushButton(tr("Test voice"))
        form.addRow("", self.test_voice)
        layout.addWidget(box)
        layout.addStretch(1)
        self.test_notify.clicked.connect(lambda: self.test_requested.emit("notify"))
        self.test_beep.clicked.connect(lambda: self.test_requested.emit("beep"))
        self.test_voice.clicked.connect(lambda: self.test_requested.emit("voice"))
        self.download_voice.clicked.connect(self.start_voice_download)
        self.download_progress.connect(self._on_download_progress)
        self.download_finished.connect(self._on_download_finished)
        for combo in (self.engine, self.voice_language):
            combo.currentIndexChanged.connect(lambda _index: self.refresh_voice_hint())
        self.piper_model.textChanged.connect(lambda _text: self.refresh_voice_hint())
        self.fill_engines()
        self.refresh_voice_hint()

    # -- voice language consistency -------------------------------------------------------------
    def effective_voice_language(self) -> str:
        """Language the voice will speak: the voice language, or the interface language."""
        code = self.voice_language.currentData() or "auto"
        if code == "auto":
            code = resolve_language(self._ui_language() or "auto")
        return code

    def effective_engine(self) -> str:
        """Engine used: the chosen one, or the first available for ``auto``."""
        engine = self.engine.currentData() or "auto"
        if engine == "auto":
            available = self._tts_engines() if self._tts_engines else []
            engine = available[0] if available else "espeak"
        return engine

    def refresh_voice_hint(self) -> None:
        """Show whether the engine has a voice for the language, and offer the Piper download."""
        from systrail.alerting.tts import voice_mismatch
        from systrail.alerting.voices import piper_voice_spec

        language = self.effective_voice_language()
        cfg = VoiceConfig(engine=self.engine.currentData() or "auto",
                          piper_model=self.piper_model.text().strip(),
                          kokoro_voice=self.kokoro_voice.text().strip(), language=language)
        try:
            hint = voice_mismatch(cfg, language, self.effective_engine(), self._env)
        except Exception:  # noqa: BLE001 - a hint must never break the dialog
            log.exception("voice hint failed")
            hint = ""
        self.voice_hint.setText(hint)
        self.voice_hint.setVisible(bool(hint))
        self.download_voice.setText(tr("Download voice for {language}",
                                       language=LANGUAGES.get(language, language)))
        self.download_voice.setVisible(bool(piper_voice_spec(language)))
        self.download_voice.setEnabled(self._download_thread is None)

    def start_voice_download(self) -> None:
        """Download the Piper voice of the effective language in a worker thread."""
        if self._download_thread is not None:
            return
        from systrail.alerting.tts import voices_dir

        language = self.effective_voice_language()
        self._cancel = threading.Event()
        self._progress = QtWidgets.QProgressDialog(
            tr("Downloading the Piper voice for {language}…",
               language=LANGUAGES.get(language, language)), tr("Cancel"), 0, 0, self)
        self._progress.setWindowTitle(tr("Download voice for {language}",
                                         language=LANGUAGES.get(language, language)))
        self._progress.setMinimumDuration(0)
        self._progress.canceled.connect(self._cancel.set)
        self._progress.show()
        self.download_voice.setEnabled(False)
        self.voice_status.setText("")
        target = voices_dir(self._env)
        self._download_thread = threading.Thread(
            target=self._download_worker, args=(language, target), name="systrail-voice-download",
            daemon=True)
        self._download_thread.start()

    def _download_worker(self, language: str, target: str) -> None:
        from systrail.alerting.voices import DownloadCancelled

        def progress(done: int, total: int) -> bool:
            self.download_progress.emit(done, total)
            return not self._cancel.is_set()

        try:
            path = self._downloader(language, target, progress)
        except DownloadCancelled:
            self.download_finished.emit("", "cancelled")
        except TTSError as exc:
            self.download_finished.emit("", str(exc))
        except Exception as exc:  # noqa: BLE001 - isolation boundary of the worker thread
            log.exception("voice download crashed")
            self.download_finished.emit("", str(exc))
        else:
            self.download_finished.emit(path, "")

    def _on_download_progress(self, done: int, total: int) -> None:
        if self._progress is None:
            return
        if total > 0:
            self._progress.setMaximum(100)
            self._progress.setValue(min(100, int(done * 100 / total)))

    def _on_download_finished(self, path: str, error: str) -> None:
        if self._progress is not None:
            self._progress.close()
            self._progress = None
        thread, self._download_thread = self._download_thread, None
        if thread is not None:
            thread.join(1.0)
        if path:
            self.piper_model.setText(path)
            self.voice_status.setText(tr("Voice downloaded: {path}", path=path))
        elif error == "cancelled":
            self.voice_status.setText(tr("Download cancelled."))
        else:
            self.voice_status.setText(tr("Download failed: {error}", error=error))
        self.refresh_voice_hint()

    def wait_download(self, timeout: float = 10.0) -> bool:
        """Block until the download thread ends (tests); True when it ended."""
        thread = self._download_thread
        if thread is not None:
            thread.join(timeout)
            return not thread.is_alive()
        return True

    def _path_row(self, form: Any, label: str, pattern: str) -> "QtWidgets.QLineEdit":
        row = QtWidgets.QHBoxLayout()
        edit = QtWidgets.QLineEdit()
        edit.setPlaceholderText(tr("Default location"))
        browse = QtWidgets.QPushButton("…")
        browse.setFixedWidth(32)
        browse.setToolTip(tr("Browse…"))

        def pick() -> None:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(self, label, edit.text(),
                                                            f"{label} ({pattern});;* (*)")
            if path:
                edit.setText(path)

        browse.clicked.connect(pick)
        row.addWidget(edit, 1)
        row.addWidget(browse)
        form.addRow(label, row)
        return edit

    def fill_engines(self) -> None:
        """List the engines, marking those not installed on this machine."""
        available: Optional[List[str]] = None
        if self._tts_engines is not None:
            try:
                available = list(self._tts_engines())
            except Exception:  # noqa: BLE001 - detection problems only affect the labels
                log.exception("cannot detect the text-to-speech engines")
        current = self.engine.currentData()
        self.engine.clear()
        for name in VOICE_ENGINES:
            text = tr(ENGINE_NAMES[name]) if name == "auto" else ENGINE_NAMES[name]
            if available is not None and name != "auto":
                text += "  ✓" if name in available else "  (" + tr("not installed") + ")"
            self.engine.addItem(text, name)
        _select(self.engine, current or "auto")

    def load(self, config: AppConfig) -> None:
        n, b, v = config.notifications, config.beep, config.voice
        self.notify_enabled.setChecked(n.enabled)
        _select(self.urgency, n.urgency)
        self.notify_timeout.setValue(n.timeout_ms / 1000.0)
        self.beep_enabled.setChecked(b.enabled)
        self.frequency.setValue(int(b.frequency_hz))
        self.beep_duration.setValue(b.duration_ms)
        self.beep_volume.setValue(int(round(b.volume * 100)))
        self.repeat.setValue(b.repeat)
        self.voice_enabled.setChecked(v.enabled)
        _select(self.engine, v.engine)
        _select(self.voice_language, v.language)
        self.refresh_voice_hint()
        self.piper_model.setText(v.piper_model)
        self.kokoro_model.setText(v.kokoro_model)
        self.kokoro_voices.setText(v.kokoro_voices)
        self.kokoro_voice.setText(v.kokoro_voice)
        self.speed.setValue(v.speed)
        self.voice_volume.setValue(int(round(v.volume * 100)))

    def store(self, config: AppConfig) -> None:
        n, b, v = config.notifications, config.beep, config.voice
        n.enabled = self.notify_enabled.isChecked()
        n.urgency = self.urgency.currentData()
        n.timeout_ms = int(round(self.notify_timeout.value() * 1000))
        b.enabled = self.beep_enabled.isChecked()
        b.frequency_hz = float(self.frequency.value())
        b.duration_ms = int(self.beep_duration.value())
        b.volume = self.beep_volume.value() / 100.0
        b.repeat = int(self.repeat.value())
        v.enabled = self.voice_enabled.isChecked()
        v.engine = self.engine.currentData()
        v.language = self.voice_language.currentData()
        v.piper_model = self.piper_model.text().strip()
        v.kokoro_model = self.kokoro_model.text().strip()
        v.kokoro_voices = self.kokoro_voices.text().strip()
        v.kokoro_voice = self.kokoro_voice.text().strip() or "af_heart"
        v.speed = float(self.speed.value())
        v.volume = self.voice_volume.value() / 100.0


# --- Logs -------------------------------------------------------------------------------------
class LogsPage(SettingsPage):
    title = N_("Logs")

    def __init__(self, parent: object = None) -> None:
        super().__init__(parent)
        form = QtWidgets.QFormLayout(self)
        self.kernel = QtWidgets.QCheckBox(tr("Follow the kernel log"))
        self.syslog = QtWidgets.QCheckBox(tr("Follow syslog / messages"))
        form.addRow("", self.kernel)
        form.addRow("", self.syslog)
        self.source = _combo({s: SOURCE_NAMES[s] for s in LOG_SOURCES})
        form.addRow(tr("Source"), self.source)
        self.files = QtWidgets.QPlainTextEdit()
        self.files.setMaximumHeight(70)
        form.addRow(tr("Syslog files (one per line)"), self.files)
        self.kernel_files = QtWidgets.QPlainTextEdit()
        self.kernel_files.setMaximumHeight(50)
        form.addRow(tr("Kernel log files"), self.kernel_files)
        self.max_lines = _spin(100, 1000000, 0, " " + tr("lines"), 500)
        form.addRow(tr("Lines kept in the viewer"), self.max_lines)
        self.backlog = _spin(0, 100000, 0, " " + tr("lines"), 50)
        form.addRow(tr("Initial backlog"), self.backlog)
        self.min_priority = QtWidgets.QComboBox()
        for level, name in enumerate(PRIORITY_NAMES):
            self.min_priority.addItem(f"{level} — {name}", level)
        form.addRow(tr("Lowest priority shown"), self.min_priority)

    @staticmethod
    def _paths(edit: "QtWidgets.QPlainTextEdit") -> List[str]:
        return [line.strip() for line in edit.toPlainText().splitlines() if line.strip()]

    def load(self, config: AppConfig) -> None:
        lg = config.logs
        self.kernel.setChecked(lg.kernel)
        self.syslog.setChecked(lg.syslog)
        _select(self.source, lg.source)
        self.files.setPlainText("\n".join(lg.files))
        self.kernel_files.setPlainText("\n".join(lg.kernel_files))
        self.max_lines.setValue(lg.max_lines)
        self.backlog.setValue(lg.backlog)
        _select(self.min_priority, lg.min_priority)

    def store(self, config: AppConfig) -> None:
        lg = config.logs
        lg.kernel = self.kernel.isChecked()
        lg.syslog = self.syslog.isChecked()
        lg.source = self.source.currentData()
        lg.files = self._paths(self.files)
        lg.kernel_files = self._paths(self.kernel_files)
        lg.max_lines = int(self.max_lines.value())
        lg.backlog = int(self.backlog.value())
        lg.min_priority = int(self.min_priority.currentData())


# --- dialog -----------------------------------------------------------------------------------
class SettingsDialog(QtWidgets.QDialog):
    """Tabbed settings with OK / Apply / Cancel / Restore defaults."""

    def __init__(self, config: AppConfig, on_apply: Optional[Callable[[AppConfig], None]] = None,
                 on_test: Optional[Callable[[str, AppConfig], None]] = None,
                 tts_engines: Optional[Callable[[], List[str]]] = None,
                 unavailable: Optional[Mapping[str, str]] = None,
                 voice_downloader: Optional[VoiceDownloader] = None,
                 env: Optional[Mapping[str, str]] = None,
                 parent: object = None) -> None:
        super().__init__(parent)
        self.setObjectName("SysTrailWindow")
        self.setWindowTitle(tr("SysTrail settings"))
        self.resize(1180, 760)
        self._base = config.copy()
        self._on_apply = on_apply
        self._on_test = on_test
        apply_theme(self, resolve_theme(config.theme))
        layout = QtWidgets.QVBoxLayout(self)
        self.tabs = QtWidgets.QTabWidget()
        self.general = GeneralPage()
        self.metrics = MetricsPage(unavailable)
        self.tray = TrayPage()
        self.alerts = AlertsPage(tts_engines,
                                 ui_language=lambda: self.general.language.currentData(),
                                 voice_downloader=voice_downloader, env=env)
        self.logs = LogsPage()
        self.pages: List[SettingsPage] = [self.general, self.metrics, self.tray, self.alerts,
                                          self.logs]
        for page in self.pages:
            if isinstance(page, (MetricsPage,)):
                self.tabs.addTab(page, tr(page.title))
            else:
                scroll = QtWidgets.QScrollArea()
                scroll.setWidgetResizable(True)
                scroll.setWidget(page)
                self.tabs.addTab(scroll, tr(page.title))
        layout.addWidget(self.tabs, 1)
        self.message = QtWidgets.QLabel()
        self.message.setObjectName("Muted")
        layout.addWidget(self.message)
        buttons = QtWidgets.QDialogButtonBox.StandardButton
        self.buttons = QtWidgets.QDialogButtonBox(buttons.Ok | buttons.Apply | buttons.Cancel
                                                  | buttons.RestoreDefaults)
        self.buttons.accepted.connect(self.accept_and_apply)
        self.buttons.rejected.connect(self.reject)
        self.buttons.button(buttons.Apply).clicked.connect(self.apply)
        self.buttons.button(buttons.RestoreDefaults).clicked.connect(
            lambda: self.restore_defaults(confirm=True))
        translate_buttons(self.buttons)
        layout.addWidget(self.buttons)
        self.alerts.test_requested.connect(self._test)
        self.general.language.currentIndexChanged.connect(
            lambda _index: self.alerts.refresh_voice_hint())
        self.load(self._base)

    def load(self, config: AppConfig) -> None:
        for page in self.pages:
            page.load(config)

    def result_config(self) -> AppConfig:
        """The configuration described by the widgets (the input is never modified)."""
        config = self._base.copy()
        for page in self.pages:
            page.store(config)
        return config

    def apply(self) -> bool:
        """Hand the edited configuration to ``on_apply``; False (and a message) on error."""
        config = self.result_config()
        if self._on_apply is not None:
            try:
                self._on_apply(config)
            except SysTrailError as exc:
                self.message.setText(tr("Cannot apply the settings: {error}", error=str(exc)))
                return False
        self._base = config.copy()
        translate_buttons(self.buttons)          # the language may just have changed
        self.message.setText(tr("Settings applied."))
        return True

    def accept_and_apply(self) -> None:
        if self.apply():
            self.accept()

    def restore_defaults(self, confirm: bool = True) -> None:
        if confirm:
            if not ask_yes_no(self, tr("Restore defaults"),
                              tr("Reset every setting to its factory value? Nothing is saved "
                                 "until you click Apply or OK.")):
                return
        self.load(AppConfig())
        self.message.setText(tr("Factory settings loaded (not applied yet)."))

    def _test(self, action: str) -> None:
        if self._on_test is None:
            self.message.setText(tr("Alert outputs are not available."))
            return
        try:
            self._on_test(action, self.result_config())
            self.message.setText(tr("Test sent: {action}",
                                    action=tr(ACTION_NAMES.get(action, action))))
        except Exception as exc:  # noqa: BLE001 - a failing test is reported, not fatal
            log.exception("alert test %s failed", action)
            self.message.setText(tr("Test failed: {error}", error=str(exc)))


def open_settings(config: AppConfig, **kwargs: Any) -> int:
    """Run the dialog modally (convenience for the CLI ``config --gui``)."""
    dialog = SettingsDialog(config, **kwargs)
    return exec_(dialog)
