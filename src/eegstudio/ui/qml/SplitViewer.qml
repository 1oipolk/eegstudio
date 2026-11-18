import QtQuick
import EegStudio 1.0

Rectangle {
    id: root
    color: "#ffffff"
    property real laneH: 16
    property real titleH: 18
    property real lanesH: laneH * 3

    component Pane: Item {
        id: pane
        property string paneName
        property string title
        property var labels: []
        width: root.width / 2
        height: parent.height

        Rectangle { id: titleBar; width: parent.width; height: root.titleH; color: "#dfe8ee"
            Text { anchors.verticalCenter: parent.verticalCenter; x: 6; font.pixelSize: 12; color: "#243746"; text: pane.title } }

        // label lanes: doctor / model / final
        Item { id: lanes; y: root.titleH; width: parent.width; height: root.lanesH; clip: true
            Repeater { model: 3
                Rectangle { y: index * root.laneH; width: lanes.width; height: root.laneH; color: index % 2 ? "#f6f8fa" : "#eef2f5" } }
            Repeater { model: ["医生", "模型", "最终"]
                Text { y: index * root.laneH + 1; x: 2; font.pixelSize: 10; color: "#8796a5"; text: modelData } }
            Repeater { model: pane.labels
                Rectangle {
                    objectName: "lane_" + modelData.track
                    x: modelData.x; y: modelData.lane * root.laneH + 1
                    width: modelData.flag ? 3 : Math.max(modelData.w, 2); height: root.laneH - 2
                    color: modelData.color; opacity: modelData.status === "rejected" ? 0.35 : 0.9
                    Text { visible: parent.width > 30; anchors.verticalCenter: parent.verticalCenter; x: 3; width: parent.width - 6
                        elide: Text.ElideRight; font.pixelSize: 10; color: "white"; text: modelData.text }
                }
            }
        }

        Item { id: plot; y: root.titleH + root.lanesH; width: parent.width; height: parent.height - y; clip: true
            WaveItem { objectName: pane.paneName + "Wave"; anchors.fill: parent }
            // translucent tint of every label span across all channels + a line at each edge
            Repeater { model: pane.labels
                Item { x: modelData.x; width: Math.max(modelData.w, 1); height: plot.height
                    Rectangle { anchors.fill: parent; visible: !modelData.flag; color: modelData.color; opacity: 0.10 }
                    Rectangle { width: 1; height: parent.height; color: modelData.color; opacity: 0.8 }
                    Rectangle { x: parent.width - 1; visible: !modelData.flag; width: 1; height: parent.height; color: modelData.color; opacity: 0.8 }
                }
            }
        }

        HoverHandler { id: hover }
        // WheelHandler reacts to ONE orientation only (default vertical): a second one handles horizontal wheels / two-finger swipes
        WheelHandler {
            orientation: Qt.Vertical
            onWheel: (e) => backend.wheel(pane.paneName, e.angleDelta.y, e.angleDelta.x, e.pixelDelta.y, e.pixelDelta.x,
                (e.modifiers & Qt.ControlModifier) !== 0, (e.modifiers & Qt.ShiftModifier) !== 0, (e.modifiers & Qt.AltModifier) !== 0,
                Math.max(0, Math.min(1, hover.point.position.x / pane.width)))
        }
        WheelHandler {
            orientation: Qt.Horizontal
            onWheel: (e) => backend.wheel(pane.paneName, e.angleDelta.y, e.angleDelta.x, e.pixelDelta.y, e.pixelDelta.x,
                (e.modifiers & Qt.ControlModifier) !== 0, (e.modifiers & Qt.ShiftModifier) !== 0, (e.modifiers & Qt.AltModifier) !== 0,
                Math.max(0, Math.min(1, hover.point.position.x / pane.width)))
        }
        MouseArea { id: dragArea; anchors.fill: parent; acceptedButtons: Qt.LeftButton
            property real lastX: 0
            onPressed: (m) => { lastX = m.x }
            onPositionChanged: (m) => { if (pressed) { backend.drag(pane.paneName, m.x - lastX, pane.width); lastX = m.x } }
        }
        PinchHandler { id: pinch; target: null
            property real prev: 1
            onActiveChanged: if (active) prev = 1
            onActiveScaleChanged: { backend.pinch(pane.paneName, activeScale / prev, Math.max(0, Math.min(1, centroid.position.x / pane.width))); prev = activeScale }
        }
    }

    Column {
        anchors.fill: parent
        Rectangle { width: parent.width; height: 26; color: "#243746"
            Text { anchors.verticalCenter: parent.verticalCenter; x: 8; font.pixelSize: 12; color: "white"; text: backend.status } }
        Row {
            width: parent.width; height: parent.height - 26 - 22
            Pane { paneName: "left"; title: "左：原始（系统参考，仅去均值）"; labels: backend.leftLabels }
            Rectangle { width: 1; height: parent.height; color: "#9fb0bf" }
            Pane { paneName: "right"; title: "右：平均参考 + 0.5–40 Hz（仅显示）"; labels: backend.rightLabels }
        }
        Rectangle { width: parent.width; height: 22; color: "#eef2f5"
            Text { anchors.verticalCenter: parent.verticalCenter; x: 8; font.pixelSize: 11; color: "#41546a"
                text: "Ctrl+滚轮 缩放 · 滚轮 上下 · Shift+滚轮 平移 · Alt+滚轮 幅值 · 拖动 平移 · 捏合 缩放" } }
    }
}
