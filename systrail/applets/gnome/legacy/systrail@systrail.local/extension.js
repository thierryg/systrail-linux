// SysTrail GNOME Shell extension, legacy variant for GNOME 40 to 44 (imports-based API;
// Ubuntu 22.04 ships GNOME 42, Debian 12 GNOME 43, RHEL 9 GNOME 40).
//
// Same behavior as the GNOME 45+ version: reads $XDG_RUNTIME_DIR/systrail/state.json every
// 2 seconds (asynchronous Gio) and shows the colored indicator values in the top bar.
//
// MIT License.
/* exported init */

const {GLib, Gio, St, Clutter, GObject} = imports.gi;
const ByteArray = imports.byteArray;
const Main = imports.ui.main;
const PanelMenu = imports.ui.panelMenu;
const PopupMenu = imports.ui.popupMenu;
const ExtensionUtils = imports.misc.extensionUtils;

const REFRESH_SECONDS = 2;
const STALE_SECONDS = 30;
const ALERT_COLOR = '#f2495c';

function statePath() {
    return GLib.build_filenamev([GLib.get_user_runtime_dir(), 'systrail', 'state.json']);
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
                    state = JSON.parse(ByteArray.toString(bytes));
            } catch (e) {
                if (e.matches && e.matches(Gio.IOErrorEnum, Gio.IOErrorEnum.CANCELLED))
                    return;
                state = null;
            }
            this._render(state);
        });
    }

    _render(state) {
        const now = Date.now() / 1000;
        this._metricsSection.removeAll();
        if (!state || !state.metrics || now - (state.timestamp || 0) > STALE_SECONDS) {
            this._label.clutter_text.set_markup('<span alpha="60%">SysTrail</span>');
            this._metricsSection.addMenuItem(
                new PopupMenu.PopupMenuItem('SysTrail is not running', {reactive: false}));
            return;
        }
        const parts = [];
        (state.indicators || []).forEach(indicator => {
            const values = (indicator.metrics || [])
                .map(key => state.metrics[key])
                .filter(m => m)
                .map(m => `<span foreground="${m.alert ? ALERT_COLOR : m.color}">` +
                          `${escapeMarkup(m.text)}</span>`);
            if (values.length)
                parts.push(`<span alpha="70%">${escapeMarkup(indicator.label)}</span> ${values.join(' ')}`);
        });
        this._label.clutter_text.set_markup(parts.join('  ') || 'SysTrail');
        Object.keys(state.metrics).sort().forEach(key => {
            const m = state.metrics[key];
            const item = new PopupMenu.PopupMenuItem('', {reactive: false});
            item.label.clutter_text.set_markup(
                `<span foreground="${m.alert ? ALERT_COLOR : m.color}">●</span> ` +
                `${escapeMarkup(m.label)}: <b>${escapeMarkup(m.text)}</b>`);
            this._metricsSection.addMenuItem(item);
        });
        (state.alerts || []).forEach(alert => {
            const item = new PopupMenu.PopupMenuItem('', {reactive: false});
            item.label.clutter_text.set_markup(
                `<span foreground="${ALERT_COLOR}">⚠ ${escapeMarkup(alert.message)}</span>`);
            this._metricsSection.addMenuItem(item);
        });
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

class SysTrailExtension {
    constructor(uuid) {
        this._uuid = uuid;
        this._indicator = null;
    }

    enable() {
        this._indicator = new SysTrailIndicator();
        Main.panel.addToStatusArea(this._uuid, this._indicator);
    }

    disable() {
        if (this._indicator) {
            this._indicator.destroy();
            this._indicator = null;
        }
    }
}

function init() {
    return new SysTrailExtension(ExtensionUtils.getCurrentExtension().metadata.uuid);
}
