// SysTrail GNOME Shell extension (GNOME 45 and later, ES modules).
//
// Live mini panels ("sparklines") in the top bar: one small Grafana-like panel per enabled
// SysTrail indicator, drawn with St.DrawingArea and Cairo from the state file written by the
// SysTrail tray application ($XDG_RUNTIME_DIR/systrail/state.json). The file is watched with a
// Gio.FileMonitor (atomic renames), so the curves move at every poll without polling here. The
// dropdown shows a larger curve per indicator with min/max, then Dashboard, Metric curves and
// Settings. While enabled, the extension writes a heartbeat ($XDG_RUNTIME_DIR/systrail/
// applet.json) so that SysTrail hides its own tray icons instead of showing them twice.
// No metric is computed here: the extension is a pure view, never blocks the shell and needs
// no privileges.
//
// The SHARED blocks below are identical in legacy/systrail@systrail.local/extension.js (GNOME
// 40 to 44); edit them here and run `python3 tools/sync_gnome_extension.py`.
//
// MIT License.

import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import GObject from 'gi://GObject';
import Cairo from 'cairo';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

function decodeBytes(bytes) {
    return new TextDecoder('utf-8').decode(bytes);
}

// ---- BEGIN SHARED DRAWING (pure Cairo; identical in both extension.js files) ----
// Mini "Grafana-like" panels drawn with Cairo from the state file written by SysTrail.
// Same look as `systrail render-panel` (systrail/ui/panelstrip.py).

const ALERT_COLOR = '#f2495c';
const ALERT_RGB = [0.949, 0.286, 0.361];
const PANEL_RGBA = [0.094, 0.106, 0.122, 0.92];
const LABEL_RGB = [0.663, 0.678, 0.702];
const STALE_RGB = [0.431, 0.463, 0.506];
const MIN_STALE_SECONDS = 5;

// Menu strings only (metric labels and values arrive translated in the state file).
const MENU_STRINGS = {
    'en': {dashboard: 'Dashboard', curves: 'Metric curves', settings: 'Settings…',
        notRunning: 'SysTrail is not running', min: 'min', max: 'max'},
    'fr': {dashboard: 'Tableau de bord', curves: 'Courbes des métriques',
        settings: 'Paramètres…', notRunning: 'SysTrail n’est pas lancé', min: 'min', max: 'max'},
    'de': {dashboard: 'Dashboard', curves: 'Metrikkurven', settings: 'Einstellungen…',
        notRunning: 'SysTrail läuft nicht', min: 'Min.', max: 'Max.'},
    'nl': {dashboard: 'Dashboard', curves: 'Metriekcurves', settings: 'Instellingen…',
        notRunning: 'SysTrail is niet actief', min: 'min', max: 'max'},
    'es': {dashboard: 'Panel de control', curves: 'Curvas de métricas', settings: 'Ajustes…',
        notRunning: 'SysTrail no se está ejecutando', min: 'mín', max: 'máx'},
    'pt': {dashboard: 'Painel', curves: 'Curvas de métricas', settings: 'Configurações…',
        notRunning: 'O SysTrail não está em execução', min: 'mín', max: 'máx'},
    'id': {dashboard: 'Dasbor', curves: 'Kurva metrik', settings: 'Pengaturan…',
        notRunning: 'SysTrail tidak berjalan', min: 'min', max: 'maks'},
    'zh-Hant': {dashboard: '儀表板', curves: '指標曲線', settings: '設定…',
        notRunning: 'SysTrail 未執行', min: '最小', max: '最大'},
    'ja': {dashboard: 'ダッシュボード', curves: 'メトリクス曲線', settings: '設定…',
        notRunning: 'SysTrail は実行されていません', min: '最小', max: '最大'},
    'ru': {dashboard: 'Панель мониторинга', curves: 'Графики метрик', settings: 'Параметры…',
        notRunning: 'SysTrail не запущен', min: 'мин.', max: 'макс.'},
    'ko': {dashboard: '대시보드', curves: '메트릭 곡선', settings: '설정…',
        notRunning: 'SysTrail이 실행 중이 아닙니다', min: '최소', max: '최대'},
};

function menuText(language, key) {
    const code = String(language || 'en');
    const table = MENU_STRINGS[code] || MENU_STRINGS[code.split(/[-_]/)[0]] || MENU_STRINGS.en;
    return table[key] || MENU_STRINGS.en[key];
}

function parseColor(value) {
    const m = /^#([0-9a-fA-F]{6})$/.exec(String(value || ''));
    if (!m)
        return [0.231, 0.510, 0.965];
    const n = parseInt(m[1], 16);
    return [((n >> 16) & 255) / 255, ((n >> 8) & 255) / 255, (n & 255) / 255];
}

function finiteOrNull(value) {
    return typeof value === 'number' && isFinite(value) ? value : null;
}

// True when the state is missing or older than three poll intervals.
function isStale(state, nowSeconds) {
    if (!state || typeof state !== 'object' || !state.metrics)
        return true;
    const interval = Number(state.interval) || 2;
    const age = nowSeconds - (Number(state.timestamp) || 0);
    return !(age <= Math.max(3 * interval, MIN_STALE_SECONDS));
}

function niceCeiling(value) {
    if (!(value > 0) || !isFinite(value))
        return 1;
    const magnitude = Math.pow(10, Math.floor(Math.log10(value)));
    for (const step of [1, 2, 2.5, 5, 10]) {
        if (step * magnitude >= value * (1 - 1e-9))
            return step * magnitude;
    }
    return 10 * magnitude;
}

// Mini panels of the enabled indicators; greyed ("—") when the state is stale.
function panelsFromState(state, nowSeconds) {
    const stale = isStale(state, nowSeconds);
    const metrics = state && state.metrics ? state.metrics : {};
    const panels = [];
    for (const indicator of (state && state.indicators) || []) {
        if (!indicator || indicator.enabled === false)
            continue;
        const found = (indicator.metrics || []).map(k => metrics[k]).filter(m => m);
        const first = found[0] || {};
        panels.push({
            id: String(indicator.id || indicator.label || panels.length),
            label: String(indicator.label || ''),
            value: stale || !found.length ? '—' : String(first.compact || first.text || '–'),
            metrics: stale ? [] : found.slice(0, 2),
            series: stale ? [] : found.slice(0, 2).map(m => ({
                values: (m.history || []).map(finiteOrNull),
                color: m.color,
                max: finiteOrNull(m.max),
                threshold: finiteOrNull(m.threshold),
                // Limit to draw, also when the alert is disabled (absent before 'threshold_line').
                line: finiteOrNull(m.threshold_line === undefined ? m.threshold : m.threshold_line),
            })),
            alert: !stale && found.some(m => m.alert),
            stale,
            showValue: indicator.show_value !== false,
        });
    }
    if (!panels.length)
        panels.push({id: 'systrail', label: 'SysTrail', value: '—', metrics: [], series: [],
            alert: false, stale: true, showValue: true});
    return panels;
}

function panelScale(series, includeThreshold) {
    const fixed = series.filter(s => s.max !== null && s.max > 0).map(s => s.max);
    if (fixed.length && fixed.length === series.length)
        return Math.max(...fixed);
    let peak = 0;
    for (const s of series) {
        for (const v of s.values) {
            if (v !== null && v > peak)
                peak = v;
        }
    }
    if (includeThreshold && series.length && series[0].threshold !== null)
        peak = Math.max(peak, series[0].threshold);
    return peak > 0 ? niceCeiling(peak * 1.05) : 1;
}

// Pixel points of evenly spaced values, split at the gaps (null values).
function curveSegments(values, top, x, y, w, h) {
    const segments = [];
    if (values.length < 2)
        return segments;
    const step = w / (values.length - 1);
    let current = [];
    values.forEach((v, i) => {
        if (v === null) {
            if (current.length)
                segments.push(current);
            current = [];
            return;
        }
        const ratio = top > 0 ? Math.max(0, Math.min(1, v / top)) : 0;
        current.push([x + i * step, y + h - ratio * h]);
    });
    if (current.length)
        segments.push(current);
    return segments.filter(s => s.length >= 2);
}

function roundedRect(cr, x, y, w, h, r) {
    cr.newSubPath();
    cr.arc(x + w - r, y + r, r, -Math.PI / 2, 0);
    cr.arc(x + w - r, y + h - r, r, 0, Math.PI / 2);
    cr.arc(x + r, y + h - r, r, Math.PI / 2, Math.PI);
    cr.arc(x + r, y + r, r, Math.PI, 3 * Math.PI / 2);
    cr.closePath();
}

// Midpoint smoothing (quadratic segments converted to cubic): no overshoot past 0 or max.
function smoothPath(cr, points) {
    cr.moveTo(points[0][0], points[0][1]);
    if (points.length === 2) {
        cr.lineTo(points[1][0], points[1][1]);
        return;
    }
    let [cx, cy] = points[0];
    for (let i = 1; i < points.length - 1; i++) {
        const [qx, qy] = points[i];
        const ex = (qx + points[i + 1][0]) / 2;
        const ey = (qy + points[i + 1][1]) / 2;
        cr.curveTo(cx + 2 / 3 * (qx - cx), cy + 2 / 3 * (qy - cy),
            ex + 2 / 3 * (qx - ex), ey + 2 / 3 * (qy - ey), ex, ey);
        cx = ex;
        cy = ey;
    }
    const last = points[points.length - 1];
    cr.lineTo(last[0], last[1]);
}

function drawCurves(cr, x, y, w, h, series, showThreshold) {
    const top = panelScale(series, showThreshold);
    const lineWidth = Math.max(1, h * 0.06);
    for (let index = Math.min(2, series.length) - 1; index >= 0; index--) {
        const s = series[index];
        const [r, g, b] = parseColor(s.color);
        for (const points of curveSegments(s.values, top, x, y, w, h)) {
            smoothPath(cr, points);
            cr.lineTo(points[points.length - 1][0], y + h);
            cr.lineTo(points[0][0], y + h);
            cr.closePath();
            const gradient = new Cairo.LinearGradient(0, y, 0, y + h);
            gradient.addColorStopRGBA(0, r, g, b, index === 0 ? 0.59 : 0.35);
            gradient.addColorStopRGBA(1, r, g, b, 0.04);
            cr.setSource(gradient);
            cr.fill();
            smoothPath(cr, points);
            cr.setSourceRGBA(r, g, b, 1);
            cr.setLineWidth(lineWidth);
            cr.stroke();
        }
    }
    for (const {line} of showThreshold ? series.slice(0, 2) : []) {
        if (line === null || line <= 0 || line > top)
            continue;
        const ty = Math.floor(y + h - line / top * h) + 0.5;
        cr.setSourceRGBA(ALERT_RGB[0], ALERT_RGB[1], ALERT_RGB[2], 1);
        cr.setLineWidth(1);
        cr.moveTo(x, ty);
        cr.lineTo(x + w, ty);
        cr.stroke();
    }
}

// Draw bold text (shrunk to maxWidth) with a dark shadow; return its advance width.
function drawText(cr, text, x, baseline, size, rgb, alignRight, maxWidth) {
    if (!text)
        return 0;
    cr.selectFontFace('Sans', Cairo.FontSlant.NORMAL, Cairo.FontWeight.BOLD);
    let fontSize = size;
    cr.setFontSize(fontSize);
    let extents = cr.textExtents(text);
    while (extents.xAdvance > maxWidth && fontSize > 6) {
        fontSize -= 0.5;
        cr.setFontSize(fontSize);
        extents = cr.textExtents(text);
    }
    const left = alignRight ? x - extents.xAdvance : x;
    cr.setSourceRGBA(0, 0, 0, 0.65);
    cr.moveTo(left + 1, baseline + 1);
    cr.showText(text);
    cr.setSourceRGBA(rgb[0], rgb[1], rgb[2], 1);
    cr.moveTo(left, baseline);
    cr.showText(text);
    return extents.xAdvance;
}

// One mini panel: rounded dark background, curves, threshold, label, value, alert border.
// options: {showThreshold, blinkOn, showLabel}
function drawPanel(cr, w, h, panel, options) {
    const opts = options || {};
    const radius = Math.min(5, h * 0.22);
    cr.setOperator(Cairo.Operator.CLEAR);
    cr.paint();
    cr.setOperator(Cairo.Operator.OVER);
    roundedRect(cr, 0.5, 0.5, w - 1, h - 1, radius);
    cr.setSourceRGBA(PANEL_RGBA[0], PANEL_RGBA[1], PANEL_RGBA[2], PANEL_RGBA[3]);
    cr.fill();
    const pad = Math.max(1.5, h * 0.08);
    const textSize = Math.max(7, Math.min(13, h * 0.36));
    const plotTop = pad + textSize * 0.55;
    if (!panel.stale && panel.series.length)
        drawCurves(cr, pad, plotTop, w - 2 * pad, h - pad - plotTop, panel.series,
            opts.showThreshold !== false);
    const baseline = pad + textSize * 0.82;
    const value = panel.showValue || panel.stale ? panel.value : '';
    let valueRgb = panel.stale ? STALE_RGB : [1, 1, 1];
    if (panel.alert)
        valueRgb = [1, 0.45, 0.52];
    const valueWidth = drawText(cr, value, w - pad, baseline, textSize, valueRgb, true,
        (w - 2 * pad) * 0.62);
    const room = w - 2 * pad - valueWidth - 2;
    if (opts.showLabel !== false && panel.label && room > 6)
        drawText(cr, panel.label, pad, baseline, textSize * 0.85,
            panel.stale ? STALE_RGB : LABEL_RGB, false, room);
    if (panel.alert && opts.blinkOn !== false) {
        const width = Math.max(1.5, h * 0.08);
        roundedRect(cr, width / 2, width / 2, w - width, h - width, radius);
        cr.setSourceRGBA(ALERT_RGB[0], ALERT_RGB[1], ALERT_RGB[2], 1);
        cr.setLineWidth(width);
        cr.stroke();
    }
}
// ---- END SHARED DRAWING ----

// ---- BEGIN SHARED INDICATOR (identical in both extension.js files) ----
// Needs from the file header: GLib, Gio, St, Clutter, GObject, Cairo, Main, PanelMenu,
// PopupMenu and decodeBytes().

const STATE_NAME = 'state.json';
const HEARTBEAT_NAME = 'applet.json';
const HEARTBEAT_SECONDS = 5;        // the tray app hides its icons while this file is fresh
const STALE_CHECK_SECONDS = 2;      // repaint (greyed) when SysTrail stops writing
const FALLBACK_POLL_SECONDS = 1;    // only when no file monitor can be created
const BLINK_MS = 600;
const PANEL_MARGIN = 3;             // vertical margin of a mini panel inside the top bar
const MENU_CURVE_WIDTH = 220;
const MENU_CURVE_HEIGHT = 48;

function runtimeDir() {
    return GLib.build_filenamev([GLib.get_user_runtime_dir(), 'systrail']);
}

function escapeMarkup(text) {
    return GLib.markup_escape_text(String(text), -1);
}

const SysTrailIndicator = GObject.registerClass(
class SysTrailIndicator extends PanelMenu.Button {
    _init() {
        super._init(0.0, 'SysTrail');
        this._state = null;
        this._panels = [];
        this._areas = [];
        this._layoutKey = '';
        this._language = '';
        this._blinkOn = true;
        this._blinkId = 0;
        this._reloadId = 0;
        this._pollId = 0;
        this._monitor = null;
        this._menuRows = [];
        this._box = new St.BoxLayout({style_class: 'systrail-panels'});
        this.add_child(this._box);

        this._rowsSection = new PopupMenu.PopupMenuSection();
        this.menu.addMenuItem(this._rowsSection);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        this._entries = {};
        for (const [key, command] of [['dashboard', 'dashboard'], ['curves', 'curves'],
            ['settings', 'settings']]) {
            const item = new PopupMenu.PopupMenuItem(menuText('en', key));
            item.connect('activate', () => this._launch(['systrail', command]));
            this.menu.addMenuItem(item);
            this._entries[key] = item;
        }
        this._openId = this.menu.connect('open-state-changed', (_menu, open) => {
            if (open)
                this._buildMenuRows();
        });

        this._dir = Gio.File.new_for_path(runtimeDir());
        this._file = this._dir.get_child(STATE_NAME);
        this._cancellable = new Gio.Cancellable();
        this._ensureDir();
        this._watch();
        this._beat();
        this._beatId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, HEARTBEAT_SECONDS, () => {
            this._beat();
            return GLib.SOURCE_CONTINUE;
        });
        this._staleId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, STALE_CHECK_SECONDS,
            () => {
                this._update(this._state);
                return GLib.SOURCE_CONTINUE;
            });
        this._reload();
    }

    _ensureDir() {
        try {
            GLib.mkdir_with_parents(runtimeDir(), 0o700);
        } catch (e) {
            log(`SysTrail: cannot create ${runtimeDir()}: ${e.message}`);
        }
    }

    // State file updates: directory monitor (atomic renames), else a 1 s poll.
    _watch() {
        try {
            this._monitor = this._dir.monitor_directory(Gio.FileMonitorFlags.NONE, null);
            this._monitorId = this._monitor.connect('changed', (_m, file, other) => {
                const names = [file, other].filter(f => f).map(f => f.get_basename());
                if (names.includes(STATE_NAME))
                    this._scheduleReload();
            });
        } catch (e) {
            this._monitor = null;
            this._pollId = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT,
                FALLBACK_POLL_SECONDS, () => {
                    this._reload();
                    return GLib.SOURCE_CONTINUE;
                });
        }
    }

    _scheduleReload() {
        if (this._reloadId)
            return;
        this._reloadId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, 50, () => {
            this._reloadId = 0;
            this._reload();
            return GLib.SOURCE_REMOVE;
        });
    }

    // Heartbeat read by the SysTrail tray app (tray.native_applet = auto hides its icons).
    _beat() {
        let pid = 0;
        try {
            pid = new Gio.Credentials().get_unix_pid();
        } catch (e) {
            pid = 0;
        }
        const doc = {applet: 'gnome', timestamp: Date.now() / 1000};
        if (pid > 0)
            doc.pid = pid;
        try {
            this._ensureDir();
            GLib.file_set_contents(GLib.build_filenamev([runtimeDir(), HEARTBEAT_NAME]),
                `${JSON.stringify(doc)}\n`);
        } catch (e) {
            if (!this._beatFailed)
                log(`SysTrail: cannot write the applet heartbeat: ${e.message}`);
            this._beatFailed = true;
        }
    }

    _launch(argv) {
        try {
            Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE);
        } catch (e) {
            Main.notify('SysTrail', `Cannot run ${argv.join(' ')}: ${e.message}`);
        }
    }

    _reload() {
        this._file.load_contents_async(this._cancellable, (file, result) => {
            let state = null;
            try {
                const [ok, bytes] = file.load_contents_finish(result);
                if (ok)
                    state = JSON.parse(decodeBytes(bytes));
            } catch (e) {
                if (e.matches && e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    return;
                state = null;   // missing or unreadable file: greyed panels
            }
            this._update(state);
        });
    }

    _options() {
        const applet = (this._state && this._state.applet) || {};
        return {showThreshold: applet.show_threshold !== false, blinkOn: this._blinkOn};
    }

    _update(state) {
        this._state = state;
        this._panels = panelsFromState(state, Date.now() / 1000);
        const language = (state && state.language) || 'en';
        if (language !== this._language) {
            this._language = language;
            for (const key of Object.keys(this._entries))
                this._entries[key].label.text = menuText(language, key);
        }
        const applet = (state && state.applet) || {};
        const width = Math.max(24, Math.min(200, Number(applet.width) || 56));
        const layoutKey = `${this._panels.map(p => p.id).join(',')}|${width}`;
        if (layoutKey !== this._layoutKey) {
            this._layoutKey = layoutKey;
            this._buildPanels(width);
            if (this.menu.isOpen)
                this._buildMenuRows();
        }
        for (const area of this._areas)
            area.queue_repaint();
        if (this.menu.isOpen)
            this._updateMenuRows();
        this._updateBlink(applet.blink !== false && this._panels.some(p => p.alert));
    }

    _buildPanels(width) {
        this._box.destroy_all_children();
        this._areas = this._panels.map((_panel, index) => {
            const area = new St.DrawingArea({
                style_class: 'systrail-mini-panel',
                y_expand: true,
                y_align: Clutter.ActorAlign.FILL,
                width,
            });
            area.set_style(`margin: ${PANEL_MARGIN}px 1px;`);
            area.connect('repaint', a => this._paint(a, () => this._panels[index],
                () => this._options()));
            this._box.add_child(area);
            return area;
        });
    }

    _paint(area, getPanel, getOptions) {
        const panel = getPanel();
        const cr = area.get_context();
        try {
            const [w, h] = area.get_surface_size();
            if (panel && w > 0 && h > 0)
                drawPanel(cr, w, h, panel, getOptions());
        } catch (e) {
            logError(e, 'SysTrail: cannot draw a panel');
        } finally {
            if (cr.$dispose)
                cr.$dispose();
        }
    }

    _updateBlink(active) {
        if (active && !this._blinkId) {
            this._blinkId = GLib.timeout_add(GLib.PRIORITY_DEFAULT, BLINK_MS, () => {
                this._blinkOn = !this._blinkOn;
                for (const area of this._areas)
                    area.queue_repaint();
                return GLib.SOURCE_CONTINUE;
            });
        } else if (!active && this._blinkId) {
            GLib.source_remove(this._blinkId);
            this._blinkId = 0;
            this._blinkOn = true;
        }
    }

    // Dropdown: one row per indicator (larger curve, value, min/max of the window).
    _buildMenuRows() {
        this._rowsSection.removeAll();
        this._menuRows = [];
        if (!this._panels.length || this._panels[0].stale) {
            this._rowsSection.addMenuItem(new PopupMenu.PopupMenuItem(
                menuText(this._language, 'notRunning'), {reactive: false}));
            return;
        }
        this._panels.forEach((_panel, index) => {
            const item = new PopupMenu.PopupBaseMenuItem({reactive: false, can_focus: false});
            const text = new St.BoxLayout({vertical: true, x_expand: true,
                y_align: Clutter.ActorAlign.CENTER, style_class: 'systrail-menu-text'});
            const title = new St.Label({style_class: 'systrail-menu-title'});
            const value = new St.Label({style_class: 'systrail-menu-value'});
            const range = new St.Label({style_class: 'systrail-menu-range'});
            text.add_child(title);
            text.add_child(value);
            text.add_child(range);
            const area = new St.DrawingArea({width: MENU_CURVE_WIDTH, height: MENU_CURVE_HEIGHT,
                y_align: Clutter.ActorAlign.CENTER, style_class: 'systrail-menu-curve'});
            area.connect('repaint', a => this._paint(a,
                () => this._panels[index] && Object.assign({}, this._panels[index],
                    {showValue: false}),
                () => Object.assign(this._options(), {showLabel: false, blinkOn: true})));
            item.add_child(text);
            item.add_child(area);
            this._rowsSection.addMenuItem(item);
            this._menuRows.push({title, value, range, area});
        });
        this._updateMenuRows();
    }

    _updateMenuRows() {
        const wanted = this._panels.length && !this._panels[0].stale ? this._panels.length : 0;
        if (this._menuRows.length !== wanted) {
            this._buildMenuRows();
            return;
        }
        this._panels.forEach((panel, index) => {
            const row = this._menuRows[index];
            row.title.text = panel.label;
            const values = panel.metrics.map(m =>
                `<span foreground="${m.alert ? ALERT_COLOR : escapeMarkup(m.color)}">` +
                `<b>${escapeMarkup(m.text)}</b></span>`);
            row.value.clutter_text.set_markup(values.join('  ') || '—');
            const first = panel.metrics[0] || {};
            row.range.text = first.min_text !== undefined
                ? `${menuText(this._language, 'min')} ${first.min_text} · ` +
                  `${menuText(this._language, 'max')} ${first.max_text}`
                : '';
            row.area.queue_repaint();
        });
    }

    destroy() {
        for (const id of [this._beatId, this._staleId, this._pollId, this._blinkId,
            this._reloadId]) {
            if (id)
                GLib.source_remove(id);
        }
        this._beatId = this._staleId = this._pollId = this._blinkId = this._reloadId = 0;
        if (this._monitor) {
            this._monitor.disconnect(this._monitorId);
            this._monitor.cancel();
            this._monitor = null;
        }
        this._cancellable.cancel();
        try {
            // Applet disabled: the tray app shows its icons again (tray.native_applet = auto).
            this._dir.get_child(HEARTBEAT_NAME).delete(null);
        } catch (e) {
            // Already gone.
        }
        super.destroy();
    }
});
// ---- END SHARED INDICATOR ----

export default class SysTrailExtension extends Extension {
    enable() {
        this._indicator = new SysTrailIndicator();
        Main.panel.addToStatusArea(this.uuid, this._indicator);
    }

    disable() {
        this._indicator?.destroy();
        this._indicator = null;
    }
}
