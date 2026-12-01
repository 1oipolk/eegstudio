import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

// ④ export, merged: the EEG branch and the sEEG branch of the same recordings in one export (the form is the person's choice), one label set, an alignment manifest.
// Before the export the table says, for every recording, what each branch has and whether the two share a clock; "看对齐" opens the recording in the aligned view.
Rectangle {
    id: page
    color: "#f4f7f9"
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    component CK: CheckBox { font.pixelSize: 12; implicitHeight: 26; topPadding: 0; bottomPadding: 0; spacing: 4 }
    component Chip: Button { id: chip; property color accent: "#286579"; checkable: true; font.pixelSize: 12; implicitHeight: 26; leftPadding: 10; rightPadding: 10
        contentItem: Text { text: chip.text; font: chip.font; color: !chip.enabled ? "#9aa7b4" : chip.checked ? "white" : "#243746"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 3; color: !chip.enabled ? "#e7ecf0" : chip.checked ? chip.accent : chip.hovered ? "#dfe8ee" : "#eef2f5"; border.color: chip.checked ? chip.accent : "#c9d3db" } }
    readonly property var o: merged.options

    FolderDialog { id: outDialog; title: "导出到哪个文件夹"; onAccepted: merged.setFolderUrl(selectedFolder.toString()) }

    ColumnLayout { anchors.fill: parent; spacing: 0
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 40; color: "#243746"
            Text { x: 10; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 14; font.bold: true; color: "white"; text: "④ 导出 · EEG 和 sEEG 合并（同一时间轴）" } }
        ColumnLayout { Layout.fillWidth: true; Layout.margins: 10; spacing: 8
            RowLayout { Layout.fillWidth: true; spacing: 6
                Text { text: "导出到"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                TextField { objectName: "mergedFolder"; Layout.fillWidth: true; implicitHeight: 26; font.pixelSize: 12; selectByMouse: true; text: merged.folder; onTextEdited: merged.setFolder(text) }
                CB { text: "浏览…"; enabled: !merged.busy; onClicked: outDialog.open() } }
            RowLayout { spacing: 6
                Text { text: "形式"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                Repeater { model: merged.forms
                    Chip { objectName: "mergedForm_" + modelData.key; text: modelData.text; checked: merged.form === modelData.key; onClicked: merged.setForm(modelData.key) } } }
            RowLayout { spacing: 6
                Text { text: "文件格式"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                Chip { objectName: "mergedFmtEdf"; text: "EDF+"; enabled: merged.fileFormatApplies; checked: merged.form === "edf_single" || (merged.fileFormatApplies && merged.fileFormat === "edf"); onClicked: merged.setFileFormat("edf") }
                Chip { objectName: "mergedFmtNpz"; text: "NPZ"; enabled: merged.fileFormatApplies; checked: merged.form === "npz_single" || (merged.fileFormatApplies && merged.fileFormat === "npz"); onClicked: merged.setFileFormat("npz") }
                Text { font.pixelSize: 11; color: "#6b7a89"; text: merged.fileFormatApplies ? "" : "（这种形式的格式是定好的）" } }
            Text { objectName: "mergedFormHelp"; Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"; text: merged.formHelp }
            RowLayout { spacing: 6
                Text { text: "一起写入"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                CK { objectName: "mergedDoctor"; text: "医生的发作起止"; checked: page.o.doctor; onToggled: merged.setOption("doctor", checked) }
                CK { objectName: "mergedModel"; text: "模型标签（EEG）"; checked: page.o.model; onToggled: merged.setOption("model", checked) }
                CK { objectName: "mergedMasks"; text: "掩码"; checked: page.o.masks; onToggled: merged.setOption("masks", checked) }
                CK { objectName: "mergedStim"; text: "电刺激标记（sEEG）"; checked: page.o.stim; onToggled: merged.setOption("stim", checked) } }
            RowLayout { spacing: 6
                Text { text: "sEEG 信号集"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                CK { objectName: "mergedMain"; text: "主频带"; checked: page.o.main; onToggled: merged.setOption("main", checked) }
                CK { objectName: "mergedHfo"; text: "HFO 频带（处理时开启了才有）"; checked: page.o.hfo; onToggled: merged.setOption("hfo", checked) } }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#8a5a00"
                text: "标签是录制自己的一套（每条事件标着 EEG / sEEG / 两者），两条支线共用的医生标记只写一次；export.json 里每个录制有对齐清单（是否同一时钟、各集合的采样率和时长）。没有标签不等于没有发作。通道的挑选在各支线自己的导出页。" } }
        RowLayout { Layout.fillWidth: true; Layout.leftMargin: 10; Layout.rightMargin: 10; spacing: 6
            Text { text: "录制（" + merged.rows.length + "）"; font.pixelSize: 12; font.bold: true; color: "#243746" }
            CB { text: "全选"; onClicked: merged.pickAll(true) }
            CB { text: "全不选"; onClicked: merged.pickAll(false) }
            CB { text: "刷新"; onClicked: merged.refresh() }
            Item { Layout.fillWidth: true }
            CB { objectName: "mergedExportButton"; text: merged.busy ? "导出中…" : "导出"; enabled: !merged.busy; onClicked: merged.run() }
            CB { text: "取消"; visible: merged.busy; onClicked: merged.cancel() } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: merged.busy || merged.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: merged.busy; width: parent.width * merged.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "mergedMessage"; x: 8; width: parent.width - 16; elide: Text.ElideRight; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"
                text: merged.busy ? Math.round(merged.progress * 100) + " %  " + merged.progressLabel : merged.message } }
        ListView { id: recView; objectName: "mergedRows"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.margins: 10; clip: true; model: merged.rows
            ScrollBar.vertical: ScrollBar { }
            header: Row { height: 24; spacing: 0; x: 34
                Repeater { model: [["录制", 100], ["开始", 100], ["EEG", 80], ["sEEG", 80], ["时间轴", 130], ["导出的内容", 330], ["", 90]]
                    Text { width: modelData[1]; font.pixelSize: 11; font.bold: true; color: "#41546a"; text: modelData[0] } } }
            delegate: Rectangle { width: recView.width; height: 28; color: index % 2 ? "#f7f9fb" : "#eef2f5"
                Row { x: 6; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                    CheckBox { objectName: "mergedPick_" + modelData.id; width: 28; implicitHeight: 22; topPadding: 0; bottomPadding: 0; enabled: modelData.canExport; checked: modelData.picked
                        onToggled: { merged.setPicked(modelData.id, checked); checked = Qt.binding(function() { return modelData.picked }) } }
                    Text { width: 100; font.pixelSize: 12; color: "#243746"; text: modelData.id; anchors.verticalCenter: parent.verticalCenter }
                    Text { width: 100; font.pixelSize: 12; color: "#41546a"; text: modelData.clock; anchors.verticalCenter: parent.verticalCenter }
                    Text { width: 80; font.pixelSize: 12; color: modelData.eegResult ? "#2e9b5b" : "#8795a3"; text: modelData.eegStateText; anchors.verticalCenter: parent.verticalCenter }
                    Text { width: 80; font.pixelSize: 12; color: modelData.seegResult ? "#2e9b5b" : "#8795a3"; text: modelData.seegResultText; anchors.verticalCenter: parent.verticalCenter }
                    Text { objectName: "mergedAligned_" + modelData.id; width: 130; font.pixelSize: 12; color: modelData.aligned ? "#2e7d4b" : "#8795a3"
                        text: !(modelData.eegOn && modelData.seegOn) ? "—" : modelData.aligned ? "同一时钟 ✓" : "不一致"; anchors.verticalCenter: parent.verticalCenter
                        ToolTip.visible: hov.hovered && modelData.reasons.length > 0; ToolTip.text: modelData.reasons.join("；"); HoverHandler { id: hov } }
                    Text { width: 330; font.pixelSize: 12; color: "#41546a"; elide: Text.ElideRight; text: modelData.will; anchors.verticalCenter: parent.verticalCenter }
                    CB { objectName: "mergedLook_" + modelData.id; width: 84; implicitHeight: 22; text: "看对齐"; enabled: modelData.aligned && modelData.eegOn && modelData.seegOn && !merged.busy
                        onClicked: merged.openAligned(modelData.id) } } } }
    }
}
