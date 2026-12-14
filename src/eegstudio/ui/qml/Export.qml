import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

// ④ export: the final signal (or the raw signal as imported) of every chosen record (EDF+ or NPZ) with its labels, a table of all labels and a summary (review state, parameters)
Rectangle {
    id: page
    color: "#f4f7f9"
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    component CK: CheckBox { font.pixelSize: 12; implicitHeight: 26; topPadding: 0; bottomPadding: 0; spacing: 4 }
    component Chip: Button { id: chip; property color accent: "#286579"; checkable: true; font.pixelSize: 12; implicitHeight: 26; leftPadding: 10; rightPadding: 10
        contentItem: Text { text: chip.text; font: chip.font; color: chip.checked ? "white" : "#243746"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 3; color: chip.checked ? chip.accent : chip.hovered ? "#dfe8ee" : "#eef2f5"; border.color: chip.checked ? chip.accent : "#c9d3db" } }
    readonly property var stateColor: ({ "none": "#9aa7b4", "fresh": "#2e9b5b", "stale": "#e0a020", "error": "#d0364a" })

    FolderDialog { id: outDialog; title: "导出到哪个文件夹"; onAccepted: exporter.setFolderUrl(selectedFolder.toString()) }

    ColumnLayout { anchors.fill: parent; spacing: 0
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 40; color: "#243746"
            Text { x: 10; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 14; font.bold: true; color: "white"; text: exporter.stage === "raw" ? "④ 导出 · 格式转换后的原始信号和标签" : "④ 导出 · 最终信号和标签" } }
        ColumnLayout { Layout.fillWidth: true; Layout.margins: 10; spacing: 8
            RowLayout { Layout.fillWidth: true; spacing: 6
                Text { text: "导出到"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                TextField { objectName: "exportFolder"; Layout.fillWidth: true; implicitHeight: 26; font.pixelSize: 12; selectByMouse: true; text: exporter.folder; onTextEdited: exporter.setFolder(text) }
                CB { text: "浏览…"; enabled: !exporter.busy; onClicked: outDialog.open() } }
            RowLayout { spacing: 6
                Text { text: "阶段"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                Chip { objectName: "stageFinal"; text: "最终结果"; checked: exporter.stage === "final"; enabled: !exporter.busy; onClicked: exporter.setStage("final") }
                Chip { objectName: "stageRaw"; text: "格式转换后（原始）"; checked: exporter.stage === "raw"; enabled: !exporter.busy; onClicked: exporter.setStage("raw") }
                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"
                    text: exporter.stage === "raw"
                          ? "导入时从原文件提取的信号：没有滤波、没有降采样、参考保持记录时的样子、没有去掉任何通道；不需要先处理。EDF+ 的数字值就是原文件的 ADC 计数（无损）。"
                          : "预处理全部步骤之后的结果（只有处理过的记录才有）。" } }
            RowLayout { spacing: 6
                Text { text: "格式"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                Chip { objectName: "fmtEdf"; text: "EDF+"; checked: exporter.format === "edf"; onClicked: exporter.setFormat("edf") }
                Chip { objectName: "fmtNpz"; text: "NPZ"; checked: exporter.format === "npz"; onClicked: exporter.setFormat("npz") }
                Item { width: 16 }
                Text { text: "一起写入"; font.pixelSize: 12; color: "#243746" }
                CK { objectName: "optDoctor"; text: "医生的发作起止"; checked: exporter.options.doctor; onToggled: exporter.setOption("doctor", checked) }
                CK { objectName: "optModel"; text: "模型标签"; checked: exporter.options.model; onToggled: exporter.setOption("model", checked) }
                CK { objectName: "optMasks"; text: exporter.stage === "raw" ? "坏段掩码（原始阶段没有）" : "坏段掩码"; enabled: exporter.stage !== "raw"; checked: exporter.options.masks && exporter.stage !== "raw"; onToggled: exporter.setOption("masks", checked) } }
            RowLayout { spacing: 6
                Text { text: "通道"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                Flow { objectName: "exportChannels"; Layout.fillWidth: true; spacing: 4
                    Repeater { model: exporter.channelState
                        Chip { objectName: "exportChan_" + modelData.name; text: modelData.name; checked: modelData.on; font.pixelSize: 11; implicitHeight: 24; leftPadding: 7; rightPadding: 7
                            onClicked: exporter.toggleChannel(modelData.name) } }
                    Text { visible: exporter.channelState.length === 0; font.pixelSize: 11; color: "#6b7a89"; text: "（选中处理过的记录后，这里列出它们的通道）" } } }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"
                text: exporter.stage === "raw" ? "通道：亮着的会写进文件，点一下去掉或恢复（全部亮着＝全部写）。原始阶段的行是记录里提取的全部通道（含导入时选的辅助通道）。"
                                               : "通道：亮着的会写进文件，点一下去掉或恢复（全部亮着＝全部写）。双极导出的行是电极对。" }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"
                text: exporter.stage === "raw"
                      ? (exporter.format === "edf"
                         ? "每个记录一个 EDF+ 文件：原始信号（采样率同原文件，16 位，数字值＝原文件的 ADC 计数，每个通道的物理范围＝增益×16 位范围）；标签写在 EDF+ 注释里（同最终导出）。不写患者信息。"
                         : "每个记录一个 NPZ 文件：signal（float32，通道×采样点，µV＝计数×增益）、uv_per_count、channels、fs、start_local、labels。原始采样率下文件很大（4 小时 26 导约 0.7 GB）。不写患者信息。")
                      : exporter.format === "edf"
                      ? "每个记录一个 EDF+ 文件：最终信号（µV，16 位，每个通道按自己的范围）；标签写在 EDF+ 注释里（人工最终段 SEIZURE 带起止，可选医生的发作起止、模型标签）；坏段掩码另存为同名 _masks.tsv。不写患者信息。"
                      : "每个记录一个 NPZ 文件：signal（float32，通道×采样点，µV）、channels、fs、start_local、labels（JSON：最终段、医生起止、模型标签、审阅状态）、坏段掩码数组。不写患者信息。" }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#8a5a00"
                text: "另写 labels.csv（所有记录的所有标签，钟点和记录内秒数）和 export.json（阶段、参数、每个记录的审阅状态）。没有标签不等于没有发作：只有“审阅完成”且没有最终段的记录才是“无发作”。" } }
        // the records
        RowLayout { Layout.fillWidth: true; Layout.leftMargin: 10; Layout.rightMargin: 10; spacing: 6
            Text { text: "记录（" + exporter.rows.length + "）"; font.pixelSize: 12; font.bold: true; color: "#243746" }
            CB { text: "全选"; onClicked: exporter.pickAll(true) }
            CB { text: "全不选"; onClicked: exporter.pickAll(false) }
            CB { text: "刷新"; onClicked: exporter.refresh() }
            Item { Layout.fillWidth: true }
            CB { objectName: "exportButton"; text: exporter.busy ? "导出中…" : "导出"; enabled: !exporter.busy; onClicked: exporter.run() }
            CB { text: "取消"; visible: exporter.busy; onClicked: exporter.cancel() } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: exporter.busy || exporter.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: exporter.busy; width: parent.width * exporter.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "exportMessage"; x: 8; width: parent.width - 16; elide: Text.ElideRight; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"
                text: exporter.busy ? Math.round(exporter.progress * 100) + " %  " + exporter.progressLabel : exporter.message } }
        ListView { id: recView; objectName: "exportRows"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.margins: 10; clip: true; model: exporter.rows
            ScrollBar.vertical: ScrollBar { }
            header: Row { height: 24; spacing: 0; x: 34
                Repeater { model: [["记录", 110], ["开始", 110], ["时长", 60], ["处理", 90], ["人工段", 70], ["发作状态", 140]]
                    Text { width: modelData[1]; font.pixelSize: 11; font.bold: true; color: "#41546a"; text: modelData[0] } } }
            delegate: Rectangle { width: recView.width; height: 26; color: index % 2 ? "#f7f9fb" : "#eef2f5"
                Row { x: 6; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                    CheckBox { objectName: "pick_" + modelData.id; width: 28; implicitHeight: 22; topPadding: 0; bottomPadding: 0; enabled: modelData.canExport; checked: modelData.picked
                        onToggled: { exporter.setPicked(modelData.id, checked); checked = Qt.binding(function() { return modelData.picked }) } }
                    Text { width: 110; font.pixelSize: 12; color: "#243746"; text: modelData.id; anchors.verticalCenter: parent.verticalCenter }
                    Text { width: 110; font.pixelSize: 12; color: "#41546a"; text: modelData.clock; anchors.verticalCenter: parent.verticalCenter }
                    Text { width: 60; font.pixelSize: 12; color: "#41546a"; text: modelData.hours + " h"; anchors.verticalCenter: parent.verticalCenter }
                    Row { width: 90; spacing: 4; anchors.verticalCenter: parent.verticalCenter
                        Rectangle { width: 8; height: 8; radius: 4; y: 4; color: page.stateColor[modelData.state] || "#9aa7b4" }
                        Text { font.pixelSize: 12; color: "#41546a"; text: modelData.stateText } }
                    Text { width: 70; font.pixelSize: 12; color: "#41546a"; text: modelData.finals + (modelData.unfinished > 0 ? "（+" + modelData.unfinished + " 未完成）" : ""); anchors.verticalCenter: parent.verticalCenter }
                    Text { width: 140; font.pixelSize: 12; color: modelData.status === "seizure" ? "#1b4f9c" : modelData.status === "none" ? "#2e9b5b" : "#8a5a00"; text: modelData.statusText; anchors.verticalCenter: parent.verticalCenter } } } }
    }
}
