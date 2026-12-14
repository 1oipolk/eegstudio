import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

// ④ export of the sEEG branch: the processed signals (main band, HFO band) of every record that has a result, or every record's raw signal as imported, with the labels,
// the stimulation marks and the masks
Rectangle {
    id: page
    color: "#f4f7f9"
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    component CK: CheckBox { font.pixelSize: 12; implicitHeight: 26; topPadding: 0; bottomPadding: 0; spacing: 4 }
    component Chip: Button { id: chip; property color accent: "#286579"; checkable: true; font.pixelSize: 12; implicitHeight: 26; leftPadding: 10; rightPadding: 10
        contentItem: Text { text: chip.text; font: chip.font; color: chip.checked ? "white" : "#243746"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 3; color: chip.checked ? chip.accent : chip.hovered ? "#dfe8ee" : "#eef2f5"; border.color: chip.checked ? chip.accent : "#c9d3db" } }
    readonly property var o: seeg.exportOptions

    FolderDialog { id: outDialog; title: "导出到哪个文件夹"; onAccepted: seeg.setExportUrl(selectedFolder.toString()) }

    ColumnLayout { anchors.fill: parent; spacing: 0
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 40; color: "#243746"
            Text { x: 10; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 14; font.bold: true; color: "white"; text: seeg.exportStage === "raw" ? "④ 导出 · sEEG 格式转换后的原始信号和标签" : "④ 导出 · sEEG 处理后的信号和标签" } }
        ColumnLayout { Layout.fillWidth: true; Layout.margins: 10; spacing: 8
            RowLayout { Layout.fillWidth: true; spacing: 6
                Text { text: "导出到"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                TextField { objectName: "seegExportFolder"; Layout.fillWidth: true; implicitHeight: 26; font.pixelSize: 12; selectByMouse: true; text: seeg.exportFolder; onTextEdited: seeg.setExportFolder(text) }
                CB { text: "浏览…"; enabled: seeg.busy === ""; onClicked: outDialog.open() } }
            RowLayout { spacing: 6
                Text { text: "阶段"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                Chip { objectName: "seegStageFinal"; text: "最终结果"; checked: seeg.exportStage === "final"; enabled: seeg.busy === ""; onClicked: seeg.setExportStage("final") }
                Chip { objectName: "seegStageRaw"; text: "格式转换后（原始）"; checked: seeg.exportStage === "raw"; enabled: seeg.busy === ""; onClicked: seeg.setExportStage("raw") }
                Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"
                    text: seeg.exportStage === "raw"
                          ? "导入时提取的全部触点和辅助通道：原采样率、没有滤波、参考保持记录时的样子，后面步骤去掉的触点也在；不需要先处理。EDF+ 的数字值就是原文件的 ADC 计数（无损）。"
                          : "处理完的结果（只有处理过的记录才有）。" } }
            RowLayout { spacing: 6
                Text { text: "格式"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                Chip { objectName: "seegFmtEdf"; text: "EDF+"; checked: seeg.exportFormat === "edf"; onClicked: seeg.setExportFormat("edf") }
                Chip { objectName: "seegFmtNpz"; text: "NPZ"; checked: seeg.exportFormat === "npz"; onClicked: seeg.setExportFormat("npz") } }
            RowLayout { spacing: 6; visible: seeg.exportStage !== "raw"
                Text { text: "信号集"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                CK { objectName: "optMain"; text: "主频带"; checked: page.o.main; onToggled: seeg.setExportOption("main", checked) }
                CK { objectName: "optHfo"; text: "HFO 频带（处理时开启了才有）"; checked: page.o.hfo; onToggled: seeg.setExportOption("hfo", checked) } }
            RowLayout { spacing: 6
                Text { text: "一起写入"; font.pixelSize: 12; color: "#243746"; Layout.preferredWidth: 60 }
                CK { objectName: "optDoctor"; text: "医生的发作起止"; checked: page.o.doctor; onToggled: seeg.setExportOption("doctor", checked) }
                CK { objectName: "optStim"; text: "电刺激标记"; checked: page.o.stim; onToggled: seeg.setExportOption("stim", checked) }
                CK { objectName: "optMasks"; text: "掩码（去掉的触点、限幅/平直段、刺激）"; visible: seeg.exportStage !== "raw"; checked: page.o.masks; onToggled: seeg.setExportOption("masks", checked) } }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"
                text: seeg.exportStage === "raw"
                      ? "每个记录一个文件：行是记录里的全部触点和辅助通道（如 A'1、EKG），采样率同原文件（2000 Hz、约 200 个触点时，4 小时的 EDF 约 11 GB，NPZ 是 float32 再大一倍）；标签和刺激同最终导出，另有 *_stim.tsv；没有掩码。"
                      : "每个记录一个文件（HFO 另存 *_hfo.edf）：行是处理结果的行（双极是电极对，如 A'1-A'2）；标签在 EDF+ 注释里（人工最终段 SEIZURE 带起止和触点，医生标记，刺激），另有 *_masks.tsv 和 *_stim.tsv。EDF 通道名要唯一且不超过 16 个字符，否则拒绝导出。" }
            Text { Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#8a5a00"
                text: seeg.exportStage === "raw" ? "另写 labels.csv（带“模态”列）和 export.json（阶段、每个记录的通道、增益、采样率、审阅状态）。没有标签不等于没有发作。"
                      : "另写 labels.csv（带“模态”列）和 export.json（参数、增益、去掉的触点、每个记录的审阅状态）。没有标签不等于没有发作。HFO 带通是回顾性的（用了滤波器延迟之内的将来样本），export.json 里 causal=false。EEG 和 sEEG 的导出可以汇总：命令行 seeg-export --eeg-export。" }
            RowLayout { spacing: 8
                CB { objectName: "seegExportButton"; text: seeg.busy === "export" ? "导出中…" : seeg.exportStage === "raw" ? "导出所有记录（原始）" : "导出所有有结果的记录"; enabled: seeg.busy === ""; onClicked: seeg.exportAll() }
                CB { text: "取消"; visible: seeg.busy === "export"; onClicked: seeg.cancel() } }
            Text { objectName: "seegExportMessage"; Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 12; color: "#243746"; text: seeg.busy === "export" ? Math.round(seeg.progress * 100) + " %  " + seeg.progressLabel : seeg.message }
        }
        Item { Layout.fillHeight: true }
    }
}
