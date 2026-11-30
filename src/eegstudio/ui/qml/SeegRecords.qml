import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// ① the sEEG records of the work folder: one row each (patient group, start, length, contacts, shafts, stimulation marks, state of the aids and of the result)
Rectangle {
    id: page
    color: "#f4f7f9"
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    readonly property var stateColor: ({ "none": "#9aa7b4", "fresh": "#2e9b5b", "stale": "#e0a020" })

    ColumnLayout { anchors.fill: parent; spacing: 0
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 40; color: "#243746"
            Text { x: 10; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 14; font.bold: true; color: "white"; text: "① sEEG 记录" } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: seeg.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Text { objectName: "seegMessage"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"; width: parent.width - 16; elide: Text.ElideRight; text: seeg.message } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 24; color: "#e9eef2"
            Row { x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                Repeater { model: [["记录", 110], ["患者组", 70], ["开始时间", 130], ["时长", 70], ["采样率", 80], ["触点", 60], ["电极轴", 60], ["刺激标记", 70], ["触点辅助", 90], ["处理结果", 90], ["已去掉", 60]]
                    Text { width: modelData[1]; font.pixelSize: 11; font.bold: true; color: "#41546a"; text: modelData[0] } } } }
        ListView { id: table; objectName: "seegRecordTable"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: seeg.records
            ScrollBar.vertical: ScrollBar { }
            delegate: Rectangle { objectName: "seegrec_" + modelData.id; width: table.width; height: 28; color: modelData.current ? "#dbe9f6" : rowMouse.containsMouse ? "#e8f0f7" : index % 2 ? "#f7f9fb" : "#eef2f5"
                Row { x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                    Text { width: 110; font.pixelSize: 12; font.bold: modelData.current; color: "#243746"; text: modelData.id }
                    Text { width: 70; font.pixelSize: 11; font.family: "Consolas"; color: "#6b7a89"; text: modelData.patient }
                    Text { width: 130; font.pixelSize: 11; color: "#41546a"; text: modelData.start }
                    Text { width: 70; font.pixelSize: 11; text: modelData.hours.toFixed(2) + " h" }
                    Text { width: 80; font.pixelSize: 11; text: modelData.fs }
                    Text { width: 60; font.pixelSize: 11; text: modelData.contacts }
                    Text { width: 60; font.pixelSize: 11; text: modelData.shafts }
                    Text { width: 70; font.pixelSize: 11; text: modelData.stim }
                    Row { width: 90; spacing: 4; Rectangle { width: 9; height: 9; radius: 5; y: 3; color: page.stateColor[modelData.quality] } Text { font.pixelSize: 11; text: modelData.qualityName } }
                    Row { width: 90; spacing: 4; Rectangle { width: 9; height: 9; radius: 5; y: 3; color: page.stateColor[modelData.result] } Text { font.pixelSize: 11; text: modelData.resultName } }
                    Text { width: 60; font.pixelSize: 11; text: modelData.removed }
                }
                MouseArea { id: rowMouse; anchors.fill: parent; hoverEnabled: true; onClicked: seeg.open(modelData.id) }
            }
            Text { visible: seeg.records.length === 0; anchors.centerIn: parent; horizontalAlignment: Text.AlignHCenter; font.pixelSize: 13; color: "#6b7a89"
                text: "这个工作文件夹里还没有 sEEG 记录。\n在 EEG 窗口的“① 记录”页扫描 NKT 文件夹，给含触点的布局勾选“sEEG 支线”，确认并提取。" } }
        Text { Layout.fillWidth: true; Layout.margins: 6; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
            text: "点一行打开记录，到“② 触点与处理”判断触点、选参考和频带、处理；同一患者的记录在“③ 检查”里排在同一条时间线上。sEEG 和 EEG 是两条独立的支线：记录、参数、结果各自一套，导出时可以汇总。" }
    }
}
