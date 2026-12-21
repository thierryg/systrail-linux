// Test harness for the SHARED blocks of the SysTrail GNOME extension (run by gjs, no shell).
//
// tests/test_ui_applets.py concatenates: this header + the shared DRAWING and INDICATOR blocks
// of extension.js + the scenario below. St, PanelMenu, PopupMenu, Main and Clutter are small
// fakes; GLib, Gio, GObject and Cairo are the real libraries, so the file monitor, the
// heartbeat file and the Cairo drawing run for real. Prints one JSON line with the results.

const {GLib, Gio, GObject} = imports.gi;
const Cairo = imports.cairo;
const ByteArray = imports.byteArray;

function decodeBytes(bytes) {
    return ByteArray.toString(bytes);
}

class FakeActor {
    constructor(props) {
        Object.assign(this, props || {});
        this.children = [];
        this.handlers = {};
        this.repaints = 0;
        this.clutter_text = {set_markup: m => (this.markup = m)};
    }
    add_child(child) { this.children.push(child); }
    destroy_all_children() { this.children = []; }
    set_style(style) { this.style = style; }
    connect(name, cb) { this.handlers[name] = cb; return 1; }
    queue_repaint() { this.repaints++; }
}

class FakeDrawingArea extends FakeActor {
    get_surface_size() { return [this.width || 56, this.height || 26]; }
    get_context() {
        this.surface = new Cairo.ImageSurface(Cairo.Format.ARGB32, ...this.get_surface_size());
        return new Cairo.Context(this.surface);
    }
    paint() { this.handlers.repaint(this); }
}

const St = {BoxLayout: FakeActor, Label: FakeActor, DrawingArea: FakeDrawingArea};
const Clutter = {ActorAlign: {CENTER: 'center', FILL: 'fill'}};
const Main = {notify: (title, text) => print(`notify ${title} ${text}`)};

class FakeMenu {
    constructor() { this.items = []; this.isOpen = false; this.handlers = {}; }
    addMenuItem(item) { this.items.push(item); }
    connect(name, cb) { this.handlers[name] = cb; return 1; }
    open() { this.isOpen = true; this.handlers['open-state-changed'](this, true); }
}

const PopupMenu = {
    PopupMenuSection: class extends FakeMenu { removeAll() { this.items = []; } },
    PopupSeparatorMenuItem: class {},
    PopupMenuItem: class extends FakeActor {
        constructor(text, props) {
            super(props);
            this.label = {text};
        }
    },
    PopupBaseMenuItem: class extends FakeActor {},
};

const PanelMenu = {
    Button: GObject.registerClass(class FakeButton extends GObject.Object {
        _init(align, name) {
            super._init();
            this.name = name;
            this.menu = new FakeMenu();
            this.children = [];
        }
        add_child(child) { this.children.push(child); }
        destroy() { this.destroyed = true; }
    }),
};
