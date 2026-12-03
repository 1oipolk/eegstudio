import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

// ① records: choose the work folder and the data source (an NKT folder or its parent), import (scan, confirm, extract), and below it every record of the work folder
Rectangle {
    id: page
    color: "#f4f7f9"
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    readonly property var stateColor: ({ "none": "#9aa7b4", "fresh": "#2e9b5b", "stale": "#e0a020", "error": "#d0364a" })
    readonly property var typeColor: ({ "eeg_only": "#286579", "seeg_with_scalp": "#8b4fc4", "seeg_only": "#9aa7b4" })

    FolderDialog { id: workDialog; title: "选择（或新建）工作文件夹"; onAccepted: project.setWorkspaceUrl(selectedFolder.toString()) }
    FolderDialog { id: sourceDialog; title: "选择 NKT 文件夹（或它的上级文件夹）"; onAccepted: importer.setFolderUrl(selectedFolder.toString()) }

    ColumnLayout { anchors.fill: parent; spacing: 0
        // ---- the two folders
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 116; color: "#243746"
            Column { anchors.fill: parent; anchors.margins: 8; spacing: 6
                RowLayout { width: parent.width; spacing: 6
                    Text { Layout.preferredWidth: 96; text: "工作文件夹"; font.pixelSize: 12; color: "white" }
                    TextField { id: workField; objectName: "workField"; Layout.fillWidth: true; implicitHeight: 26; font.pixelSize: 12; selectByMouse: true; text: project.workspace
                        placeholderText: "保存记录、参数、结果、标签的文件夹（不存在会新建）"; onTextEdited: project.setWorkspaceText(text); onAccepted: project.switchWorkspace() }
                    CB { objectName: "workBrowse"; text: "浏览…"; enabled: !project.busy; onClicked: workDialog.open() }
                    CB { objectName: "workOpen"; text: "打开"; enabled: !project.busy; onClicked: project.switchWorkspace() }
                }
                RowLayout { width: parent.width; spacing: 6
                    Text { Layout.preferredWidth: 96; text: "数据源文件夹"; font.pixelSize: 12; color: "white" }
                    TextField { id: folderField; objectName: "folderField"; Layout.fillWidth: true; implicitHeight: 26; font.pixelSize: 12; selectByMouse: true; text: importer.folder
                        placeholderText: "NKT 文件夹，或包含它的上级文件夹（目前只支持 NKT；只读，不会修改）"; onTextEdited: importer.setFolder(text); onAccepted: importer.scan() }
                    CB { objectName: "browseButton"; text: "浏览…"; enabled: importer.busy === ""; onClicked: sourceDialog.open() }
                    CB { objectName: "scanButton"; text: importer.busy === "scan" ? "扫描中…" : "扫描并导入"; enabled: importer.busy === ""; onClicked: importer.scan() }
                    CB { objectName: "panelToggle"; text: importer.panelOpen ? "收起导入设置" : "导入设置"; visible: importer.layouts.length > 0; onClicked: importer.setPanelOpen(!importer.panelOpen) }
                }
                // the graphics adapter that draws the waveforms (detected at the start; the choice is used from the next start)
                RowLayout { width: parent.width; spacing: 6
                    Text { Layout.preferredWidth: 96; text: "显示硬件"; font.pixelSize: 12; color: "white" }
                    Text { objectName: "gpuCurrent"; text: "现在：" + gpu.current; font.pixelSize: 12; color: "#dfe8ee"; elide: Text.ElideRight; Layout.maximumWidth: 460 }
                    ComboBox { objectName: "gpuChoice"; implicitWidth: 300; implicitHeight: 26; font.pixelSize: 12; model: gpu.choices; textRole: "text"; currentIndex: gpu.choiceIndex
                        onActivated: (i) => gpu.setChoice(gpu.choices[i].id) }
                    Text { visible: gpu.restartNeeded; text: "重启程序后生效"; font.pixelSize: 12; color: "#ffd24d" }
                    Item { Layout.fillWidth: true }
                }
            } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: importer.busy !== "" || importer.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: importer.busy !== ""; width: parent.width * importer.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "importMessage"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"; width: parent.width - 16; elide: Text.ElideRight
                text: importer.busy !== "" ? Math.round(importer.progress * 100) + " %  " + importer.progressLabel : importer.message } }

        // ---- import settings (after a scan; folds away when everything is extracted)
        ImportPanel { objectName: "importPanel"; Layout.fillWidth: true; Layout.preferredHeight: visible ? Math.max(300, page.height * 0.66) : 0; visible: importer.panelOpen && importer.layouts.length > 0 }

        // ---- all records of the work folder: their state (processing happens on page ②, looking on page ③, both for all of them together)
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 34; color: "#e1e8ee"
            Row { x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 12
                Text { font.pixelSize: 13; font.bold: true; color: "#243746"; text: "记录" }
                Text { objectName: "projectSummary"; font.pixelSize: 11; color: "#41546a"; width: page.width - 360; elide: Text.ElideMiddle; text: project.summary } }
            Row { anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                Text { text: "类型"; color: "#41546a"; font.pixelSize: 12; anchors.verticalCenter: parent.verticalCenter }
                ComboBox { objectName: "typeFilter"; implicitWidth: 150; implicitHeight: 26; font.pixelSize: 12; model: project.typeFilters; onActivated: project.setTypeFilter(currentText) }
                CB { text: "刷新"; enabled: !project.busy; onClicked: project.refresh() }
            } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: project.busy || project.message !== "" || shell.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Text { objectName: "projectMessage"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"; width: parent.width - 16; elide: Text.ElideRight; text: project.message !== "" ? project.message : shell.message } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 24; color: "#e9eef2"
            Row { x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                Repeater { model: [["记录", 90], ["开始时间", 120], ["类型", 130], ["采样率", 62], ["时长", 52], ["EEG 支线", 168], ["sEEG 支线", 176], ["标签", 110], ["说明", 250]]
                    Text { width: modelData[1]; font.pixelSize: 11; font.bold: true; color: "#41546a"; text: modelData[0] } } } }
        ListView { id: table; objectName: "recordTable"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 90; clip: true; model: shell.recordings
            ScrollBar.vertical: ScrollBar { }
            delegate: Rectangle { objectName: "rec_" + modelData.id; width: table.width; height: 28; color: modelData.current ? "#dbe9f6" : rowMouse.containsMouse ? "#e8f0f7" : index % 2 ? "#f7f9fb" : "#eef2f5"
                Rectangle { width: 4; height: parent.height; color: page.typeColor[modelData.type] }
                // a click on the row shows the recording (in the branch the window has, or the one it has)
                MouseArea { id: rowMouse; objectName: "recMouse_" + modelData.id; anchors.fill: parent; hoverEnabled: true; enabled: modelData.processable; onClicked: shell.showRecording(modelData.id) }
                Row { x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                    Text { width: 90; font.pixelSize: 12; color: modelData.processable ? "#243746" : "#9aa7b4"; font.strikeout: !modelData.processable; text: modelData.id }
                    Text { width: 120; font.pixelSize: 11; color: "#41546a"; text: modelData.start }
                    Text { width: 130; font.pixelSize: 11; color: page.typeColor[modelData.type]; text: modelData.typeName }
                    Text { width: 62; font.pixelSize: 11; text: modelData.fsText }
                    Text { width: 52; font.pixelSize: 11; text: modelData.hours.toFixed(2) + " h" }
                    // the EEG branch of the recording: taken in or left out, its state
                    Row { width: 168; spacing: 2
                        CheckBox { objectName: "useEeg_" + modelData.id; width: 24; height: 24; padding: 0; enabled: modelData.hasEeg; checked: modelData.hasEeg && modelData.useEeg
                            ToolTip.visible: hovered; ToolTip.text: !modelData.hasEeg ? modelData.eegWhy : "让这个录制走 EEG 支线（去掉勾：EEG 页面里不再有它）"; onClicked: shell.setUse(modelData.id, "eeg", checked) }
                        Rectangle { width: 9; height: 9; radius: 5; y: 8; color: modelData.hasEeg && modelData.useEeg ? page.stateColor[modelData.eegState] : "#d3dbe2" }
                        Text { width: 130; font.pixelSize: 11; color: modelData.hasEeg && modelData.useEeg ? "#243746" : "#9aa7b4"; elide: Text.ElideRight
                            text: !modelData.hasEeg ? "—" : !modelData.useEeg ? "没用" : modelData.eegStateText + (modelData.eegState !== "none" && modelData.eegPending > 0 ? "（待确认 " + modelData.eegPending + "）" : "") } }
                    // the sEEG branch
                    Row { width: 176; spacing: 2
                        CheckBox { objectName: "useSeeg_" + modelData.id; width: 24; height: 24; padding: 0; enabled: modelData.hasSeeg; checked: modelData.hasSeeg && modelData.useSeeg
                            ToolTip.visible: hovered; ToolTip.text: !modelData.hasSeeg ? modelData.seegWhy : "让这个录制走 sEEG 支线（去掉勾：sEEG 页面里不再有它）"; onClicked: shell.setUse(modelData.id, "seeg", checked) }
                        Rectangle { width: 9; height: 9; radius: 5; y: 8; color: modelData.hasSeeg && modelData.useSeeg ? page.stateColor[modelData.seegResult] : "#d3dbe2" }
                        Text { width: 138; font.pixelSize: 11; color: modelData.hasSeeg && modelData.useSeeg ? "#243746" : "#9aa7b4"; elide: Text.ElideRight
                            text: !modelData.hasSeeg ? "—" : !modelData.useSeeg ? "没用" : modelData.seegResultText + (modelData.seegRemoved > 0 ? "（去掉 " + modelData.seegRemoved + "）" : "") } }
                    Text { width: 110; font.pixelSize: 11; text: modelData.labelText }
                    Text { width: 250; font.pixelSize: 10; color: "#8a5a00"; elide: Text.ElideRight; text: modelData.note }
                }
            }
            Text { visible: shell.recordings.length === 0; anchors.centerIn: parent; horizontalAlignment: Text.AlignHCenter; font.pixelSize: 13; color: "#6b7a89"; text: "这个工作文件夹里还没有记录。
选好数据源文件夹（NKT 或其上级），点“扫描并导入”。" } }
        Text { Layout.fillWidth: true; Layout.margins: 6; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
            text: "这一页只看状态。所有记录按时间排好、一起预处理（② 预处理：一步一步或自动）、一起显示在 ③ 检查的时间线上；点一行就在时间线上看它。EEG（500 Hz）和 sEEG 文件里的头皮导联（2000 Hz）一起处理，输出都是 250 Hz；仅含 sEEG 触点的文件只登记。" }
    }
}
