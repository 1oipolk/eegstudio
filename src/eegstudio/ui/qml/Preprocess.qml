import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

// ② preprocessing page: the steps as a palette (leave out / include), one step at a time with a preview against the step before and a confirmation,
// or all at once ("全部自动运行"); the manual checks of the stored result
Rectangle {
    id: page
    color: "#f4f7f9"

    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    component CL: Label { font.pixelSize: 12; color: "#243746" }

    FileDialog { id: exportDialog; title: "导出参数"; fileMode: FileDialog.SaveFile; nameFilters: ["参数文件 (*.json)"]; defaultSuffix: "json"; onAccepted: prep.exportParams(selectedFile.toString()) }
    FileDialog { id: importDialog; title: "导入参数"; fileMode: FileDialog.OpenFile; nameFilters: ["参数文件 (*.json)"]; onAccepted: prep.importParams(selectedFile.toString()) }
    Menu { id: paramMenu; objectName: "paramMenu"
        MenuItem { objectName: "exportParams"; text: "导出参数…（保存当前的步骤和参数）"; onTriggered: exportDialog.open() }
        MenuItem { objectName: "importParams"; text: "导入参数…（所有记录用这套）"; onTriggered: importDialog.open() }
        MenuSeparator { }
        MenuItem { objectName: "resetParams"; text: "恢复默认参数"; onTriggered: prep.resetDefaults() } }

    ColumnLayout { anchors.fill: parent; spacing: 0
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 62; color: "#243746"
            Column { x: 10; y: 6; spacing: 2
                Text { font.pixelSize: 14; color: "white"; font.bold: true; text: "② 预处理 · " + prep.recordInfo }
                Row { spacing: 8
                    Rectangle { y: 3; width: 10; height: 10; radius: 5; color: prep.state === "fresh" ? "#4cc27f" : prep.state === "stale" ? "#e0a020" : "#9aa7b4" }
                    Text { objectName: "stateText"; font.pixelSize: 12; color: "#dfe8ee"; text: prep.stateText + (prep.state !== "none" ? " · " + (prep.pending > 0 ? prep.pending + " 个检查项待确认" : "检查项已全部确认") : "") + " · 全程因果" }
                }
            }
            Row { anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                CB { objectName: "paramsMenuButton"; text: "参数 ▾"; enabled: !prep.running; onClicked: paramMenu.popup() }
                CB { objectName: "runButton"; text: prep.running ? "处理中…" : prep.state === "fresh" ? "全部自动运行（重新）" : "全部自动运行"; enabled: prep.canRun && !prep.previewing; onClicked: prep.run() }
                CB { objectName: "cancelButton"; text: "取消"; visible: prep.running; onClicked: prep.cancel() }
            }
        }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: prep.running || prep.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: prep.running; width: parent.width * prep.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "messageText"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"
                text: prep.running ? Math.round(prep.progress * 100) + " %  " + prep.progressLabel : prep.message } }
        // S8: the automatic detection by a model over every record (after the processing, or now); which model, and on which signal
        Rectangle { objectName: "s8Card"; Layout.fillWidth: true; Layout.preferredHeight: 34; color: "#e8eef6"; border.color: "#c9d3db"
            Row { x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                Text { anchors.verticalCenter: parent.verticalCenter; text: "⑧ 自动判别（S8）"; font.pixelSize: 13; font.bold: true; color: "#243746" }
                Text { anchors.verticalCenter: parent.verticalCenter; text: "模型（可多选）"; font.pixelSize: 12; color: "#41546a" }
                Repeater { model: prep.detect.names
                    CheckBox { objectName: "s8Detector_" + modelData; text: prep.detect.texts[index]; font.pixelSize: 12; implicitHeight: 26; topPadding: 0; bottomPadding: 0; checked: prep.detect.detectors.indexOf(modelData) >= 0
                        ToolTip.visible: hovered; ToolTip.delay: 500; ToolTip.text: "勾几个就依次运行几个模型；至少留一个。结果都会保存，在“判读”页的“自动判别”里选显示哪一个（同一时间只显示一个）。"
                        onToggled: { prep.setDetectorOn(modelData, checked); checked = Qt.binding(function() { return prep.detect.detectors.indexOf(modelData) >= 0 }) } } }
                Text { anchors.verticalCenter: parent.verticalCenter; text: "在哪个信号上"; font.pixelSize: 12; color: "#41546a" }
                ComboBox { objectName: "s8Source"; implicitWidth: 190; implicitHeight: 26; font.pixelSize: 12; model: prep.detect.sources; textRole: "name"; currentIndex: prep.detect.sourceIndex
                    ToolTip.visible: hovered; ToolTip.delay: 500
                    ToolTip.text: "原始：读原始信号（第一轮坏段置空），由模型按它训练时的方式自己预处理（EventNet：共平均、256 Hz、不滤波；DINO-EEG：陷波、0.1–70 Hz、200 Hz、双极）——推荐。最终 S7：读处理后的最终信号（已 0.5–40 Hz 等），可能和模型训练的输入不一样。"
                    onActivated: (i) => prep.setDetectOption("source", prep.detect.sources[i].id) }
                CheckBox { id: autoDetectBox; objectName: "autoDetectBox"; text: "全部运行后自动做"; font.pixelSize: 12; implicitHeight: 26; topPadding: 0; bottomPadding: 0; checked: prep.autoDetect
                    onToggled: { prep.setAutoDetect(checked); checked = Qt.binding(function() { return prep.autoDetect }) } }
                Button { objectName: "scanNowButton"; text: labels.scanning ? "判别中 " + Math.round(labels.scanProgress * 100) + " %" : "运行 S8（全段判别）"; font.pixelSize: 12; implicitHeight: 26
                    enabled: !labels.scanning && !(prep.detect.source === "final" && prep.detect.finalProblem !== ""); onClicked: prep.scanNow()
                    ToolTip.visible: hovered; ToolTip.delay: 500
                    ToolTip.text: "独立于处理运行：原始信号直接判别（尚未做质量检测时不置空坏段）；选“最终 S7”时需要先处理过。" }
                Text { visible: prep.detect.source === "final" && prep.detect.finalProblem !== ""; objectName: "s8FinalProblem"; anchors.verticalCenter: parent.verticalCenter
                    text: "⚠ " + prep.detect.finalProblem; font.pixelSize: 11; color: "#a1243a"; elide: Text.ElideRight; width: 420 }
                Text { visible: !(prep.detect.source === "final" && prep.detect.finalProblem !== ""); anchors.verticalCenter: parent.verticalCenter; text: labels.scanInfo; font.pixelSize: 11; color: "#6b7a89"; elide: Text.ElideRight; width: 200 } } }
        // the detector's progress (it runs after the processing, or when asked)
        Rectangle { objectName: "prepScanBar"; Layout.fillWidth: true; Layout.preferredHeight: labels.scanning ? 22 : 0; visible: labels.scanning; color: "#eef2f8"
            Rectangle { width: parent.width * labels.scanProgress; height: parent.height; color: "#cfe0f2" }
            Text { x: 8; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 80; elide: Text.ElideRight; font.pixelSize: 12; color: "#243746"
                text: "自动全段判别 " + Math.round(labels.scanProgress * 100) + " %  " + labels.scanLabel }
            Button { anchors.right: parent.right; anchors.rightMargin: 6; anchors.verticalCenter: parent.verticalCenter; text: "取消"; font.pixelSize: 11; implicitHeight: 20; onClicked: labels.cancelScan() } }
        Text { Layout.fillWidth: true; Layout.margins: 8; Layout.bottomMargin: 2; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"
            text: "勾选要做的步骤（方框＝做/跳过）。可以一步一步：选一步→预览（在检查页看它和上一步的对比，参数边看边调）→确认；也可以直接“全部自动运行”。所有记录一起处理。" }
        Flickable { id: flick; objectName: "prepFlick"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; contentWidth: width; contentHeight: wb.height + 30
            ScrollBar.vertical: ScrollBar { }
            StepWorkbench { id: wb; x: 14; y: 6; width: flick.width - 40; compact: false; showChecks: true }
        }
    }
}
