// SysTrail plasmoid for KDE Plasma 6.
//
// Reads the state file written by the SysTrail tray application every 2 seconds through the
// Plasma5Support "executable" data engine (running `cat`), and shows the indicator values with
// their SysTrail colors in the panel (compact representation) and every metric in the popup
// (full representation). It is a pure view: no metric is computed here.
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
    readonly property int staleSeconds: 30
    readonly property string readCommand:
        "sh -c 'cat \"${XDG_RUNTIME_DIR:-/nonexistent}/systrail/state.json\" 2>/dev/null"
        + " || cat \"/tmp/systrail-$(id -u)/state.json\" 2>/dev/null'"
    property var state: null
    property bool running: state !== null
        && (Date.now() / 1000 - (state.timestamp || 0)) < staleSeconds

    function metricColor(m) {
        return m.alert ? alertColor : m.color
    }

    function indicatorValues(indicator) {
        var out = []
        for (var i = 0; i < indicator.metrics.length; i++) {
            var m = state.metrics[indicator.metrics[i]]
            if (m)
                out.push(m)
        }
        return out
    }

    function metricList() {
        if (!running)
            return []
        return Object.keys(state.metrics).sort().map(function (key) {
            return state.metrics[key]
        })
    }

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
                root.state = null          // half-written or missing file: "not running"
            }
        }
    }

    Timer {
        interval: 2000
        running: true
        repeat: true
        triggeredOnStart: true
        onTriggered: executable.connectSource(root.readCommand)
    }

    Plasmoid.contextualActions: [
        PlasmaCore.Action {
            text: i18n("Open dashboard")
            icon.name: "utilities-system-monitor"
            onTriggered: executable.connectSource("systrail dashboard")
        }
    ]

    toolTipMainText: "SysTrail"
    toolTipSubText: running ? (state.alerts.length > 0 ? state.alerts[0].message : "")
                            : i18n("SysTrail is not running")

    compactRepresentation: MouseArea {
        Layout.minimumWidth: row.implicitWidth + Kirigami.Units.smallSpacing * 2
        onClicked: root.expanded = !root.expanded

        RowLayout {
            id: row
            anchors.centerIn: parent
            spacing: Kirigami.Units.largeSpacing

            PlasmaComponents.Label {
                visible: !root.running
                text: "SysTrail"
                opacity: 0.6
            }

            Repeater {
                model: root.running ? root.state.indicators : []
                delegate: RowLayout {
                    spacing: Kirigami.Units.smallSpacing
                    PlasmaComponents.Label {
                        text: modelData.label
                        opacity: 0.7
                        font.pointSize: Kirigami.Theme.smallFont.pointSize
                    }
                    Repeater {
                        model: root.indicatorValues(modelData)
                        delegate: PlasmaComponents.Label {
                            text: modelData.text
                            color: root.metricColor(modelData)
                            font.bold: true
                        }
                    }
                }
            }
        }
    }

    fullRepresentation: ColumnLayout {
        Layout.preferredWidth: Kirigami.Units.gridUnit * 20
        Layout.preferredHeight: Kirigami.Units.gridUnit * 24

        PlasmaComponents.Label {
            visible: !root.running
            text: i18n("SysTrail is not running")
            Layout.alignment: Qt.AlignHCenter
        }

        ListView {
            Layout.fillWidth: true
            Layout.fillHeight: true
            clip: true
            model: root.metricList()
            delegate: RowLayout {
                width: ListView.view.width
                Rectangle {
                    width: Kirigami.Units.smallSpacing * 2
                    height: width
                    radius: width / 2
                    color: root.metricColor(modelData)
                }
                PlasmaComponents.Label {
                    text: modelData.label
                    Layout.fillWidth: true
                    elide: Text.ElideRight
                }
                PlasmaComponents.Label {
                    text: modelData.text
                    font.bold: true
                    color: modelData.alert ? root.alertColor : Kirigami.Theme.textColor
                }
            }
        }

        Repeater {
            model: root.running ? root.state.alerts : []
            delegate: PlasmaComponents.Label {
                text: "⚠ " + modelData.message
                color: root.alertColor
                wrapMode: Text.Wrap
                Layout.fillWidth: true
            }
        }

        PlasmaComponents.Button {
            text: i18n("Open dashboard")
            icon.name: "utilities-system-monitor"
            Layout.alignment: Qt.AlignRight
            onClicked: executable.connectSource("systrail dashboard")
        }
    }
}
