// SysTrail plasmoid for KDE Plasma 6.
//
// Live mini panels ("sparklines") in the panel: one small Grafana-like panel per enabled
// SysTrail indicator, drawn with a QML Canvas from the state file written by the SysTrail tray
// application ($XDG_RUNTIME_DIR/systrail/state.json, read every second through the
// Plasma5Support "executable" data engine running `cat`). The popup shows a larger curve per
// indicator with min/max, the active alerts and Dashboard / Metric curves / Settings buttons.
//
// While the widget exists it refreshes the applet heartbeat every 5 seconds with
// `systrail applet-heartbeat kde` (removed with `--remove` when the widget goes away), so that
// SysTrail hides its own tray icons instead of showing the indicators twice
// (tray.native_applet = auto). It is a pure view: no metric is computed here.
//
// MIT License.

import QtQuick
import QtQuick.Layouts
import org.kde.plasma.plasmoid
import org.kde.plasma.core as PlasmaCore
import org.kde.plasma.components as PlasmaComponents
import org.kde.plasma.plasma5support as Plasma5Support
import org.kde.kirigami as Kirigami

PlasmoidItem {
    id: root

    readonly property string alertColor: "#f2495c"
    readonly property string panelColor: "#181b1f"
    readonly property string labelColor: "#a9adb3"
    readonly property string staleColor: "#6e7681"
    readonly property string readCommand:
        "sh -c 'cat \"${XDG_RUNTIME_DIR:-/nonexistent}/systrail/state.json\" 2>/dev/null"
        + " || cat \"/tmp/systrail-$(id -u)/state.json\" 2>/dev/null'"
    readonly property string heartbeatCommand: "systrail applet-heartbeat kde"
    property var state: null
    property real now: Date.now() / 1000
    property bool blinkOn: true
    readonly property bool running: state !== null && state.metrics !== undefined
        && now - (state.timestamp || 0) <= Math.max(3 * (state.interval || 2), 5)
    readonly property var panels: computePanels(state, running)
    readonly property int panelWidth: running && state.applet
        ? Math.max(24, Math.min(200, state.applet.width || 56)) : 56
    readonly property bool showThreshold: !(running && state.applet
        && state.applet.show_threshold === false)
    readonly property bool anyAlert: panels.some(function (p) { return p.alert })

    // --- state -> mini panels (same rules as systrail/ui/panelstrip.py) --------------------
    function finite(v) {
        return typeof v === "number" && isFinite(v) ? v : null
    }

    function computePanels(st, fresh) {
        var out = []
        var metrics = st && st.metrics ? st.metrics : {}
        var indicators = st && st.indicators ? st.indicators : []
        for (var i = 0; i < indicators.length; i++) {
            var ind = indicators[i]
            if (!ind || ind.enabled === false)
                continue
            var found = []
            for (var k = 0; k < (ind.metrics || []).length; k++) {
                var m = metrics[ind.metrics[k]]
                if (m)
                    found.push(m)
            }
            var series = []
            for (var j = 0; j < Math.min(2, found.length) && fresh; j++) {
                series.push({
                    values: (found[j].history || []).map(finite),
                    color: found[j].color, max: finite(found[j].max),
                    threshold: finite(found[j].threshold),
                    // limit to draw, also when the alert is disabled
                    line: finite(found[j].threshold_line === undefined
                                 ? found[j].threshold : found[j].threshold_line)
                })
            }
            out.push({
                label: ind.label || "",
                value: !fresh || found.length === 0 ? "—"
                       : (found[0].compact || found[0].text || "–"),
                metrics: fresh ? found.slice(0, 2) : [],
                series: series,
                alert: fresh && found.some(function (x) { return x.alert }),
                stale: !fresh,
                showValue: ind.show_value !== false
            })
        }
        if (out.length === 0)
            out.push({label: "SysTrail", value: "—", metrics: [], series: [], alert: false,
                      stale: true, showValue: true})
        return out
    }

    function niceCeiling(v) {
        if (!(v > 0) || !isFinite(v))
            return 1
        var mag = Math.pow(10, Math.floor(Math.log(v) / Math.LN10))
        var steps = [1, 2, 2.5, 5, 10]
        for (var i = 0; i < steps.length; i++)
            if (steps[i] * mag >= v * (1 - 1e-9))
                return steps[i] * mag
        return 10 * mag
    }

    function panelScale(series) {
        var fixed = series.filter(function (s) { return s.max !== null && s.max > 0 })
        if (fixed.length > 0 && fixed.length === series.length)
            return Math.max.apply(null, fixed.map(function (s) { return s.max }))
        var peak = 0
        series.forEach(function (s) {
            s.values.forEach(function (v) { if (v !== null && v > peak) peak = v })
        })
        if (showThreshold && series.length > 0 && series[0].threshold !== null)
            peak = Math.max(peak, series[0].threshold)
        return peak > 0 ? niceCeiling(peak * 1.05) : 1
    }

    // --- Canvas drawing (same look as the GNOME extension) --------------------------------
    function roundedRect(ctx, x, y, w, h, r) {
        ctx.beginPath()
        ctx.moveTo(x + r, y)
        ctx.arcTo(x + w, y, x + w, y + h, r)
        ctx.arcTo(x + w, y + h, x, y + h, r)
        ctx.arcTo(x, y + h, x, y, r)
        ctx.arcTo(x, y, x + w, y, r)
        ctx.closePath()
    }

    function segments(values, top, x, y, w, h) {
        var out = [], cur = []
        if (values.length < 2)
            return out
        var step = w / (values.length - 1)
        for (var i = 0; i < values.length; i++) {
            if (values[i] === null) {
                if (cur.length > 1)
                    out.push(cur)
                cur = []
                continue
            }
            var ratio = top > 0 ? Math.max(0, Math.min(1, values[i] / top)) : 0
            cur.push([x + i * step, y + h - ratio * h])
        }
        if (cur.length > 1)
            out.push(cur)
        return out
    }

    function smoothPath(ctx, pts) {
        ctx.moveTo(pts[0][0], pts[0][1])
        for (var i = 1; i < pts.length - 1; i++)
            ctx.quadraticCurveTo(pts[i][0], pts[i][1], (pts[i][0] + pts[i + 1][0]) / 2,
                                 (pts[i][1] + pts[i + 1][1]) / 2)
        ctx.lineTo(pts[pts.length - 1][0], pts[pts.length - 1][1])
    }

    function escapeHtml(text) {
        return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    }

    function withAlpha(hex, alpha) {
        var c = Qt.color(hex || "#3b82f6")
        return Qt.rgba(c.r, c.g, c.b, alpha)
    }

    function drawText(ctx, text, x, baseline, size, color, alignRight, maxWidth) {
        if (!text)
            return 0
        var px = size
        ctx.font = "bold " + px + "px sans-serif"
        while (ctx.measureText(text).width > maxWidth && px > 6) {
            px -= 0.5
            ctx.font = "bold " + px + "px sans-serif"
        }
        var width = ctx.measureText(text).width
        var left = alignRight ? x - width : x
        ctx.fillStyle = Qt.rgba(0, 0, 0, 0.65)
        ctx.fillText(text, left + 1, baseline + 1)
        ctx.fillStyle = color
        ctx.fillText(text, left, baseline)
        return width
    }

    function drawPanel(ctx, w, h, panel, showLabel, showValue, blink) {
        ctx.reset()
        ctx.clearRect(0, 0, w, h)
        if (!panel)
            return
        var radius = Math.min(5, h * 0.22)
        roundedRect(ctx, 0.5, 0.5, w - 1, h - 1, radius)
        ctx.fillStyle = withAlpha(panelColor, 0.92)
        ctx.fill()
        var pad = Math.max(1.5, h * 0.08)
        var textSize = Math.max(7, Math.min(13, h * 0.36))
        var plotTop = pad + textSize * 0.55
        var px = pad, pw = w - 2 * pad, ph = h - pad - plotTop
        if (!panel.stale && panel.series.length > 0) {
            var top = panelScale(panel.series)
            for (var index = Math.min(2, panel.series.length) - 1; index >= 0; index--) {
                var s = panel.series[index]
                var segs = segments(s.values, top, px, plotTop, pw, ph)
                for (var k = 0; k < segs.length; k++) {
                    var pts = segs[k]
                    ctx.beginPath()
                    smoothPath(ctx, pts)
                    ctx.lineTo(pts[pts.length - 1][0], plotTop + ph)
                    ctx.lineTo(pts[0][0], plotTop + ph)
                    ctx.closePath()
                    var g = ctx.createLinearGradient(0, plotTop, 0, plotTop + ph)
                    g.addColorStop(0, withAlpha(s.color, index === 0 ? 0.59 : 0.35))
                    g.addColorStop(1, withAlpha(s.color, 0.04))
                    ctx.fillStyle = g
                    ctx.fill()
                    ctx.beginPath()
                    smoothPath(ctx, pts)
                    ctx.strokeStyle = s.color
                    ctx.lineWidth = Math.max(1, ph * 0.06)
                    ctx.stroke()
                }
            }
            for (var n = 0; showThreshold && n < Math.min(2, panel.series.length); n++) {
                var t = panel.series[n].line
                if (t === null || t <= 0 || t > top)
                    continue
                var ty = Math.floor(plotTop + ph - t / top * ph) + 0.5
                ctx.strokeStyle = alertColor
                ctx.lineWidth = 1
                ctx.beginPath()
                ctx.moveTo(px, ty)
                ctx.lineTo(px + pw, ty)
                ctx.stroke()
            }
        }
        var baseline = pad + textSize * 0.82
        var value = (panel.showValue && showValue) || panel.stale ? panel.value : ""
        var valueColor = panel.stale ? staleColor : (panel.alert ? "#ff7385" : "#ffffff")
        var vw = drawText(ctx, value, w - pad, baseline, textSize, valueColor, true, pw * 0.62)
        var room = pw - vw - 2
        if (showLabel && panel.label && room > 6)
            drawText(ctx, panel.label, pad, baseline, textSize * 0.85,
                     panel.stale ? staleColor : labelColor, false, room)
        if (panel.alert && blink) {
            var bw = Math.max(1.5, h * 0.08)
            roundedRect(ctx, bw / 2, bw / 2, w - bw, h - bw, radius)
            ctx.strokeStyle = alertColor
            ctx.lineWidth = bw
            ctx.stroke()
        }
    }

    // --- data sources ---------------------------------------------------------------------
    Plasma5Support.DataSource {
        id: executable
        engine: "executable"
        connectedSources: []
        onNewData: function (sourceName, data) {
            disconnectSource(sourceName)
            if (sourceName !== root.readCommand)
                return
            try {
                root.state = data["exit code"] === 0 ? JSON.parse(data["stdout"]) : null
            } catch (e) {
                root.state = null          // half-written or missing file: greyed panels
            }
        }
    }

    Timer {
        interval: 1000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: {
            root.now = Date.now() / 1000
            executable.connectSource(root.readCommand)
        }
    }

    Timer {                                  // applet heartbeat (tray icons hidden meanwhile)
        interval: 5000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: executable.connectSource(root.heartbeatCommand)
    }

    Timer {
        interval: 600
        running: root.anyAlert && !(root.state && root.state.applet
                                     && root.state.applet.blink === false)
        repeat: true
        onTriggered: root.blinkOn = !root.blinkOn
        onRunningChanged: if (!running) root.blinkOn = true
    }

    Component.onDestruction: executable.connectSource(root.heartbeatCommand + " --remove")

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: i18n("Dashboard")
            icon.name: "utilities-system-monitor"
            onTriggered: executable.connectSource("systrail dashboard")
        },
        PlasmaCore.Action {
            text: i18n("Metric curves")
            icon.name: "office-chart-line"
            onTriggered: executable.connectSource("systrail curves")
        },
        PlasmaCore.Action {
            text: i18n("Settings…")
            icon.name: "configure"
            onTriggered: executable.connectSource("systrail settings")
        }
    ]

    toolTipMainText: "SysTrail"
    toolTipSubText: running ? (state.alerts && state.alerts.length > 0 ? state.alerts[0].message
                                                                      : "")
                            : i18n("SysTrail is not running")

    compactRepresentation: MouseArea {
        id: compact
        readonly property real stripHeight: Math.max(12, height - 4)
        Layout.minimumWidth: strip.implicitWidth + Kirigami.Units.smallSpacing * 2
        Layout.preferredWidth: Layout.minimumWidth
        onClicked: root.expanded = !root.expanded

        Row {
            id: strip
            anchors.centerIn: parent
            spacing: 3

            Repeater {
                model: root.panels.length
                delegate: Canvas {
                    width: root.panelWidth
                    height: compact.stripHeight
                    readonly property var panel: root.panels[index]
                    readonly property bool blink: root.blinkOn
                    onPanelChanged: requestPaint()
                    onBlinkChanged: requestPaint()
                    onWidthChanged: requestPaint()
                    onHeightChanged: requestPaint()
                    onPaint: root.drawPanel(getContext("2d"), width, height, panel, true, true,
                                            blink)
                }
            }
        }
    }

    fullRepresentation: ColumnLayout {
        Layout.preferredWidth: Kirigami.Units.gridUnit * 24
        Layout.preferredHeight: Kirigami.Units.gridUnit * 22
        spacing: Kirigami.Units.smallSpacing

        PlasmaComponents.Label {
            visible: !root.running
            text: i18n("SysTrail is not running")
            Layout.alignment: Qt.AlignHCenter
        }

        Repeater {
            model: root.running ? root.panels.length : 0
            delegate: RowLayout {
                readonly property var panel: root.panels[index]
                Layout.fillWidth: true
                spacing: Kirigami.Units.largeSpacing

                ColumnLayout {
                    Layout.fillWidth: true
                    spacing: 0
                    PlasmaComponents.Label {
                        text: panel ? panel.label : ""
                        font.bold: true
                    }
                    PlasmaComponents.Label {
                        textFormat: Text.StyledText
                        text: panel ? panel.metrics.map(function (m) {
                            return "<font color=\"" + (m.alert ? root.alertColor : m.color)
                                   + "\"><b>" + root.escapeHtml(m.text) + "</b></font>"
                        }).join("  ") : ""
                    }
                    PlasmaComponents.Label {
                        visible: !!panel && panel.metrics.length > 0
                                 && panel.metrics[0].min_text !== undefined
                        text: visible ? i18n("min %1 · max %2", panel.metrics[0].min_text,
                                             panel.metrics[0].max_text) : ""
                        opacity: 0.7
                        font.pointSize: Kirigami.Theme.smallFont.pointSize
                    }
                }

                Canvas {
                    Layout.preferredWidth: 220
                    Layout.preferredHeight: 48
                    readonly property var curve: panel
                    onCurveChanged: requestPaint()
                    onPaint: root.drawPanel(getContext("2d"), width, height, curve, false, false,
                                            true)
                }
            }
        }

        Repeater {
            model: root.running && root.state.alerts ? root.state.alerts : []
            delegate: PlasmaComponents.Label {
                text: "⚠ " + modelData.message
                color: root.alertColor
                wrapMode: Text.Wrap
                Layout.fillWidth: true
            }
        }

        Item { Layout.fillHeight: true }

        RowLayout {
            Layout.alignment: Qt.AlignRight
            PlasmaComponents.Button {
                text: i18n("Dashboard")
                icon.name: "utilities-system-monitor"
                onClicked: executable.connectSource("systrail dashboard")
            }
            PlasmaComponents.Button {
                text: i18n("Metric curves")
                icon.name: "office-chart-line"
                onClicked: executable.connectSource("systrail curves")
            }
            PlasmaComponents.Button {
                text: i18n("Settings…")
                icon.name: "configure"
                onClicked: executable.connectSource("systrail settings")
            }
        }
    }
}
