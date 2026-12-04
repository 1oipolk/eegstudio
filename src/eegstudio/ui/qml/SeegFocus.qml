import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The time-frequency picture of one contact (the one in focus): the whole record on the left, a window of it in detail on the right.
// The person looks at it, switches to the next contact (buttons or the arrow keys: Left/Right = the table's order, Up/Down = the same shaft), and takes the contact out of the
// record here or in the table. Clicking the overview centres the detail window there.
Rectangle {
    id: panel
    objectName: "focusPanel"
    color: "#fbfcfd"
    border.color: "#c9d3db"
    focus: true
    readonly property var info: seeg.focusInfo
    readonly property var tf: seeg.tfInfo
    readonly property var fticks: tf.fticks ? tf.fticks : []
    readonly property var overTicks: tf.over ? tf.over.ticks : []
    readonly property var detailTicks: tf.detail ? tf.detail.ticks : []
    readonly property bool has: seeg.focus !== ""
    component CB: Button { focusPolicy: Qt.NoFocus; font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 8; rightPadding: 8 }
    component Chip: Button { id: chip; focusPolicy: Qt.NoFocus; checkable: true; font.pixelSize: 12; implicitHeight: 26; leftPadding: 8; rightPadding: 8
        contentItem: Text { text: chip.text; font: chip.font; color: chip.checked ? "white" : "#243746"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 3; color: chip.checked ? "#286579" : chip.hovered ? "#dfe8ee" : "#eef2f5"; border.color: chip.checked ? "#286579" : "#c9d3db" } }

    Keys.onPressed: function (e) {
        if (e.key === Qt.Key_Left) { seeg.stepFocus(-1); e.accepted = true }
        else if (e.key === Qt.Key_Right) { seeg.stepFocus(1); e.accepted = true }
        else if (e.key === Qt.Key_Up) { seeg.stepShaft(-1); e.accepted = true }
        else if (e.key === Qt.Key_Down) { seeg.stepShaft(1); e.accepted = true }
    }

    ColumnLayout { anchors.fill: parent; anchors.margins: 6; spacing: 4
        RowLayout { Layout.fillWidth: true; spacing: 8
            Text { objectName: "focusName"; font.pixelSize: 18; font.bold: true; color: panel.has && panel.info.removed === true ? "#d0364a" : "#243746"; font.strikeout: panel.has && panel.info.removed === true
                text: panel.has ? seeg.focus : "（在下面的谱图墙或触点表里点一个触点）" }
            Text { objectName: "focusDetail"; Layout.fillWidth: true; font.pixelSize: 11; color: "#41546a"; elide: Text.ElideRight
                text: !panel.has || panel.info.name === undefined ? "" :
                      "表里第 " + panel.info.position + "/" + panel.info.total + " 个 · 轴 " + panel.info.shaft + " 第 " + panel.info.shaftPosition + "/" + panel.info.shaftSize + " 个"
                      + (panel.info.score > 0 ? " · 线索分 " + panel.info.score + "（" + panel.info.flagged + "）" : "")
                      + (panel.info.removed ? " · 已去掉（" + panel.info.removedBy + "）" : "") }
            CB { objectName: "focusPrev"; text: "◀ 上一个"; enabled: panel.has; onClicked: seeg.stepFocus(-1) }
            CB { objectName: "focusNext"; text: "下一个 ▶"; enabled: panel.has; onClicked: seeg.stepFocus(1) }
            CB { objectName: "focusShaftPrev"; text: "同轴 ▲"; enabled: panel.has; onClicked: seeg.stepShaft(-1) }
            CB { objectName: "focusShaftNext"; text: "同轴 ▼"; enabled: panel.has; onClicked: seeg.stepShaft(1) }
            Rectangle { width: 1; height: 20; color: "#c9d3db" }
            Chip { objectName: "tfCommon"; text: "统一色标"; checked: seeg.tfColor === "common"; onClicked: seeg.setTfColor("common") }
            Chip { objectName: "tfOwn"; text: "本触点色标"; checked: seeg.tfColor === "own"; onClicked: seeg.setTfColor("own") }
            Rectangle { width: 1; height: 20; color: "#c9d3db" }
            CB { objectName: "focusRemove"; text: seeg.stepped ? "勾选剔除" : "去掉这个触点"; enabled: panel.has && (seeg.stepped ? panel.info.proposed !== true : !panel.info.removed); onClicked: seeg.removeFocus() }
            CB { objectName: "focusRestore"; text: seeg.stepped ? "取消勾选" : "恢复"; enabled: panel.has && (seeg.stepped ? panel.info.proposed === true : panel.info.removed === true); onClicked: seeg.restoreFocus() } }

        RowLayout { Layout.fillWidth: true; Layout.fillHeight: true; spacing: 6
            // ------------------------------------------------ the whole record
            Item { Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 3
                Text { x: 40; y: 0; font.pixelSize: 11; color: "#41546a"; text: "全记录（鼠标点一下＝细看窗口移到那里）" }
                Rectangle { id: overBox; x: 40; y: 16; width: parent.width - 44; height: parent.height - 16 - 18; color: "#e6ebf0"; border.color: "#c9d3db"
                    Image { id: overImg; objectName: "tfOverview"; anchors.fill: parent; source: panel.has ? seeg.tfOverSource : ""; cache: false; fillMode: Image.Stretch; smooth: false }
                    Repeater { model: panel.fticks
                        Rectangle { y: modelData.pos * overBox.height; width: overBox.width; height: 1; color: "white"; opacity: 0.22 } }
                    Repeater { model: panel.overTicks
                        Rectangle { x: modelData.pos * overBox.width; width: 1; height: overBox.height; color: "white"; opacity: 0.18 } }
                    Rectangle { objectName: "detailWindow"; visible: panel.has && panel.tf.over !== undefined && panel.tf.detail !== undefined
                        x: visible ? (panel.tf.detail.t0 - panel.tf.over.t0) / (panel.tf.over.t1 - panel.tf.over.t0) * overBox.width : 0
                        width: visible ? Math.max(2, (panel.tf.detail.t1 - panel.tf.detail.t0) / (panel.tf.over.t1 - panel.tf.over.t0) * overBox.width) : 0
                        height: overBox.height; color: "#33ffffff"; border.color: "white"; border.width: 1 }
                    MouseArea { objectName: "tfOverviewArea"; anchors.fill: parent; enabled: panel.has
                        onPressed: function (m) { panel.forceActiveFocus(); seeg.setDetailCentre(Math.min(Math.max(m.x / width, 0), 1)) }
                        onPositionChanged: function (m) { if (pressed) seeg.setDetailCentre(Math.min(Math.max(m.x / width, 0), 1)) } }
                    BusyIndicator { anchors.centerIn: parent; running: seeg.tfBusy; visible: seeg.tfBusy; width: 28; height: 28 }
                    Text { anchors.centerIn: parent; visible: seeg.tfError !== ""; width: parent.width - 20; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter; font.pixelSize: 12; color: "#d0364a"; text: seeg.tfError } }
                Repeater { model: panel.fticks
                    Text { x: 0; width: 36; horizontalAlignment: Text.AlignRight; y: overBox.y + modelData.pos * overBox.height - 6; font.pixelSize: 9; color: "#41546a"; text: modelData.label } }
                Repeater { model: panel.overTicks
                    Text { x: overBox.x + modelData.pos * overBox.width - 20; width: 40; horizontalAlignment: Text.AlignHCenter; y: overBox.y + overBox.height + 2; font.pixelSize: 9; color: "#41546a"; text: modelData.label } } }

            // ------------------------------------------------ a window in detail
            Item { Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 2
                RowLayout { x: 40; y: 0; height: 16; spacing: 4
                    Text { font.pixelSize: 11; color: "#41546a"; text: "细看窗口" }
                    Repeater { model: seeg.detailSpans
                        Chip { objectName: "detailSpan_" + modelData; text: modelData >= 60 ? (modelData / 60) + " 分钟" : modelData + " 秒"; implicitHeight: 18; topPadding: 0; bottomPadding: 0; font.pixelSize: 10
                            checked: panel.tf.detail !== undefined && Math.abs(panel.tf.detail.t1 - panel.tf.detail.t0 - modelData) < 1.0; onClicked: seeg.setDetailSpan(modelData) } }
                    Chip { objectName: "detailEarlier"; text: "◀"; checkable: false; implicitHeight: 18; topPadding: 0; bottomPadding: 0; font.pixelSize: 10; onClicked: seeg.shiftDetail(-1) }
                    Chip { objectName: "detailLater"; text: "▶"; checkable: false; implicitHeight: 18; topPadding: 0; bottomPadding: 0; font.pixelSize: 10; onClicked: seeg.shiftDetail(1) } }
                Rectangle { id: detBox; x: 40; y: 20; width: parent.width - 44; height: parent.height - 20 - 18; color: "#e6ebf0"; border.color: "#c9d3db"
                    Image { id: detImg; objectName: "tfDetail"; anchors.fill: parent; source: panel.has ? seeg.tfDetailSource : ""; cache: false; fillMode: Image.Stretch; smooth: false }
                    Repeater { model: panel.fticks
                        Rectangle { y: modelData.pos * detBox.height; width: detBox.width; height: 1; color: "white"; opacity: 0.22 } }
                    Repeater { model: panel.detailTicks
                        Rectangle { x: modelData.pos * detBox.width; width: 1; height: detBox.height; color: "white"; opacity: 0.18 } }
                    MouseArea { anchors.fill: parent; onPressed: panel.forceActiveFocus() } }
                Repeater { model: panel.fticks
                    Text { x: 0; width: 36; horizontalAlignment: Text.AlignRight; y: detBox.y + modelData.pos * detBox.height - 6; font.pixelSize: 9; color: "#41546a"; text: modelData.label } }
                Repeater { model: panel.detailTicks
                    Text { x: detBox.x + modelData.pos * detBox.width - 20; width: 40; horizontalAlignment: Text.AlignHCenter; y: detBox.y + detBox.height + 2; font.pixelSize: 9; color: "#41546a"; text: modelData.label } } }
        }
        Text { Layout.fillWidth: true; font.pixelSize: 10; color: "#6b7a89"; elide: Text.ElideRight
            text: panel.has && panel.tf.lo !== undefined ? "颜色 = 功率（dB re 1 µV²/Hz）" + panel.tf.lo + " … " + panel.tf.hi + "；纵轴 0.5–500 Hz 对数，低频在下" + (seeg.tfColor === "common" ? "；统一色标：触点之间可以比较" : "；本触点色标：只看本触点内部的变化") : "" }
    }
}
