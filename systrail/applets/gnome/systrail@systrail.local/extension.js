// SysTrail GNOME Shell extension (GNOME 45 and later, ES modules).
//
// Reads the state file written by the SysTrail tray application
// ($XDG_RUNTIME_DIR/systrail/state.json) every 2 seconds with asynchronous Gio I/O and shows
// the indicator values, colored like in SysTrail, in the top bar. The popup menu lists every
// collected metric and opens the SysTrail dashboard. No metric is computed here: the extension
// is a pure view, so it never blocks the shell and needs no privileges.
//
// MIT License.

import GLib from 'gi://GLib';
import Gio from 'gi://Gio';
import St from 'gi://St';
import Clutter from 'gi://Clutter';
import GObject from 'gi://GObject';

import {Extension} from 'resource:///org/gnome/shell/extensions/extension.js';
import * as Main from 'resource:///org/gnome/shell/ui/main.js';
import * as PanelMenu from 'resource:///org/gnome/shell/ui/panelMenu.js';
import * as PopupMenu from 'resource:///org/gnome/shell/ui/popupMenu.js';

const REFRESH_SECONDS = 2;
const STALE_SECONDS = 30;         // older state means SysTrail is not running
const ALERT_COLOR = '#f2495c';

function statePath() {
    const runtime = GLib.get_user_runtime_dir();
    return GLib.build_filenamev([runtime, 'systrail', 'state.json']);
}

function escapeMarkup(text) {
    return GLib.markup_escape_text(String(text), -1);
}

const SysTrailIndicator = GObject.registerClass(
class SysTrailIndicator extends PanelMenu.Button {
    _init() {
        super._init(0.0, 'SysTrail');
        this._label = new St.Label({
            text: 'SysTrail',
            y_align: Clutter.ActorAlign.CENTER,
            style_class: 'systrail-panel-label',
        });
        this.add_child(this._label);
        this._metricsSection = new PopupMenu.PopupMenuSection();
        this.menu.addMenuItem(this._metricsSection);
        this.menu.addMenuItem(new PopupMenu.PopupSeparatorMenuItem());
        const open = new PopupMenu.PopupMenuItem('Open dashboard');
        open.connect('activate', () => this._launch(['systrail', 'dashboard']));
        this.menu.addMenuItem(open);
        const settings = new PopupMenu.PopupMenuItem('Settings');
        settings.connect('activate', () => this._launch(['systrail', 'settings']));
        this.menu.addMenuItem(settings);
        this._file = Gio.File.new_for_path(statePath());
        this._cancellable = new Gio.Cancellable();
        this._refresh();
        this._timer = GLib.timeout_add_seconds(GLib.PRIORITY_DEFAULT, REFRESH_SECONDS, () => {
            this._refresh();
            return GLib.SOURCE_CONTINUE;
        });
    }

    _launch(argv) {
        try {
            Gio.Subprocess.new(argv, Gio.SubprocessFlags.NONE);
        } catch (e) {
            Main.notify('SysTrail', `Cannot run ${argv.join(' ')}: ${e.message}`);
        }
    }

    _refresh() {
        this._file.load_contents_async(this._cancellable, (file, result) => {
            let state = null;
            try {
                const [ok, bytes] = file.load_contents_finish(result);
                if (ok)
                    state = JSON.parse(new TextDecoder('utf-8').decode(bytes));
            } catch (e) {
                if (e.matches && e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    return;
                state = null;   // missing or half-written file: show "not running"
            }
            this._render(state);
        });
    }

    _render(state) {
        const now = Date.now() / 1000;
        if (!state || !state.metrics || now - (state.timestamp || 0) > STALE_SECONDS) {
            this._label.clutter_text.set_markup('<span alpha="60%">SysTrail</span>');
            this._metricsSection.removeAll();
            this._metricsSection.addMenuItem(
                new PopupMenu.PopupMenuItem('SysTrail is not running', {reactive: false}));
            return;
        }
        const parts = [];
        for (const indicator of state.indicators || []) {
            const values = (indicator.metrics || [])
                .map(key => state.metrics[key])
                .filter(m => m)
                .map(m => `<span foreground="${m.alert ? ALERT_COLOR : m.color}">` +
                          `${escapeMarkup(m.text)}</span>`);
            if (values.length)
                parts.push(`<span alpha="70%">${escapeMarkup(indicator.label)}</span> ${values.join(' ')}`);
        }
        this._label.clutter_text.set_markup(parts.join('  ') || 'SysTrail');
        this._metricsSection.removeAll();
        const keys = Object.keys(state.metrics).sort();
        for (const key of keys) {
            const m = state.metrics[key];
            const item = new PopupMenu.PopupMenuItem('', {reactive: false});
            item.label.clutter_text.set_markup(
                `<span foreground="${m.alert ? ALERT_COLOR : m.color}">●</span> ` +
                `${escapeMarkup(m.label)}: <b>${escapeMarkup(m.text)}</b>`);
            this._metricsSection.addMenuItem(item);
        }
        for (const alert of state.alerts || []) {
            const item = new PopupMenu.PopupMenuItem('', {reactive: false});
            item.label.clutter_text.set_markup(
                `<span foreground="${ALERT_COLOR}">⚠ ${escapeMarkup(alert.message)}</span>`);
            this._metricsSection.addMenuItem(item);
        }
    }

    destroy() {
        if (this._timer) {
            GLib.source_remove(this._timer);
            this._timer = 0;
        }
        this._cancellable.cancel();
        super.destroy();
    }
});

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
