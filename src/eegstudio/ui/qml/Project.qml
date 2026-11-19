import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// ① records: the record table (EEG records and the scalp leads of sEEG files side by side, batch processing, open a record) and the import of an NKT folder
Rectangle {
    id: page
    color: "#f4f7f9"
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    readonly property var stateColor: ({ "none": "#9aa7b4", "fresh": "#2e9b5b", "stale": "#e0a020", "error": "#d0364a" })
    readonly property var typeColor: ({ "eeg_only": "#286579", "seeg_with_scalp": "#8b4fc4", "seeg_only": "#9aa7b4" })

    ColumnLayout { anchors.fill: parent; spacing: 0
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 56; color: "#243746"
            Column { x: 10; y: 6; spacing: 2
                Text { font.pixelSize: 14; font.bold: true; color: "white"; text: "① 记录" }
                Text { objectName: "projectSummary"; font.pixelSize: 12; color: "#dfe8ee"; width: page.width - 640; elide: Text.ElideMiddle; text: project.summary } }
            Row { anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                Text { text: "类型"; color: "white"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                ComboBox { objectName: "typeFilter"; implicitWidth: 170; implicitHeight: 26; font.pixelSize: 12; model: project.typeFilters; onActivated: project.setTypeFilter(currentText) }
                Text { text: "并行"; color: "white"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                SpinBox { objectName: "jobsBox"; from: 1; to: 8; value: project.jobs; implicitWidth: 110; implicitHeight: 26; font.pixelSize: 11; onValueModified: project.setJobs(value) }
                CB { objectName: "batchTodo"; text: project.busy ? "批量处理中…" : "批量处理未处理的记录"; enabled: !project.busy; onClicked: project.batchTodo() }
                CB { text: "取消"; visible: project.busy; onClicked: project.cancel() }
                CB { text: "刷新"; enabled: !project.busy; onClicked: project.refresh() }
            } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: project.busy || project.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: project.busy; width: parent.width * project.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "projectMessage"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"; width: parent.width - 16; elide: Text.ElideRight
                text: project.busy ? Math.round(project.progress * 100) + " %  " + project.progressLabel : project.message } }
        TabBar { id: sub; objectName: "recordsTabs"; Layout.fillWidth: true; currentIndex: project.rows.length > 0 ? 0 : 1
            TabButton { text: "记录列表"; font.pixelSize: 12; implicitHeight: 28; implicitWidth: 130 }
            TabButton { objectName: "importTab"; text: "导入 NKT 文件夹"; font.pixelSize: 12; implicitHeight: 28; implicitWidth: 150 } }
        StackLayout { Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: sub.currentIndex
            // ---------------------------------------------------------------- the table
            ColumnLayout { spacing: 0
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 24; color: "#e9eef2"
                    Row { x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                        Repeater { model: [["记录", 90], ["类型", 150], ["采样率", 70], ["时长", 60], ["通道", 50], ["状态", 80], ["待确认", 60], ["标签", 130], ["发作词", 60], ["说明", 250]]
                            Text { width: modelData[1]; font.pixelSize: 11; font.bold: true; color: "#41546a"; text: modelData[0] } } } }
                ListView { id: table; objectName: "recordTable"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: project.rows
                    ScrollBar.vertical: ScrollBar { }
                    delegate: Rectangle { objectName: "rec_" + modelData.id; width: table.width; height: 30; color: modelData.current ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                        Rectangle { width: 4; height: parent.height; color: page.typeColor[modelData.type] }
                        Row { x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                            Text { width: 90; font.pixelSize: 12; font.bold: modelData.current; color: "#243746"; text: modelData.id }
                            Text { width: 150; font.pixelSize: 11; color: page.typeColor[modelData.type]; text: modelData.typeName }
                            Text { width: 70; font.pixelSize: 11; text: modelData.fsText }
                            Text { width: 60; font.pixelSize: 11; text: modelData.hours.toFixed(2) + " h" }
                            Text { width: 50; font.pixelSize: 11; text: modelData.channels }
                            Row { width: 80; spacing: 4; Rectangle { width: 9; height: 9; radius: 5; y: 3; color: page.stateColor[modelData.state] } Text { font.pixelSize: 11; text: modelData.stateText } }
                            Text { width: 60; font.pixelSize: 11; color: modelData.pending > 0 ? "#a06a00" : "#243746"; text: modelData.state === "none" ? "—" : modelData.pending }
                            Text { width: 130; font.pixelSize: 11; text: modelData.labelText }
                            Text { width: 60; font.pixelSize: 11; text: modelData.onsetWords }
                            Text { width: 250; font.pixelSize: 10; color: "#8a5a00"; elide: Text.ElideRight; text: modelData.note }
                        }
                        Row { anchors.right: parent.right; anchors.rightMargin: 6; anchors.verticalCenter: parent.verticalCenter; spacing: 4
                            CB { objectName: "process_" + modelData.id; text: "处理"; visible: modelData.processable; enabled: !project.busy; onClicked: project.batchOne(modelData.id) }
                            CB { objectName: "open_" + modelData.id; text: "打开"; visible: modelData.processable; onClicked: project.openRecord(modelData.id) } }
                    }
                    Text { visible: project.rows.length === 0; anchors.centerIn: parent; horizontalAlignment: Text.AlignHCenter; font.pixelSize: 13; color: "#6b7a89"; text: "还没有记录。\n到“导入 NKT 文件夹”选择文件夹，扫描、确认通道分类、提取。" } }
                Text { Layout.fillWidth: true; Layout.margins: 6; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                    text: "EEG 文件（500 Hz）与 sEEG 文件里的头皮导联（2000 Hz，参考方式不明，通常没有 A1/A2）放在同一个列表里，一次批量处理，输出采样率都是 250 Hz；两类各有初始参数（项目设置 project.json 的 profiles），已被编辑过的记录不会被覆盖。仅含 sEEG 触点的文件只登记，不能在这里处理。" }
            }
            // ---------------------------------------------------------------- import
            ImportPanel { }
        }
    }
}
