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
                // the detector over every record: after a run (a switch kept with the work folder), or now
                Row { spacing: 2; anchors.verticalCenter: parent.verticalCenter
                    CheckBox { id: autoDetectBox; objectName: "autoDetectBox"; implicitHeight: 26; topPadding: 0; bottomPadding: 0; leftPadding: 0; rightPadding: 0; checked: prep.autoDetect
                        ToolTip.visible: hovered; ToolTip.delay: 500; ToolTip.text: "全部运行结束后，用自动模型（判读页选的检测器，默认 EventNet）扫描每个记录的全段；结果是候选，在判读页审"
                        onToggled: { prep.setAutoDetect(checked); checked = Qt.binding(function() { return prep.autoDetect }) } }
                    Text { anchors.verticalCenter: parent.verticalCenter; text: "处理完自动全段判别"; font.pixelSize: 12; color: "white"
                        MouseArea { anchors.fill: parent; onClicked: prep.setAutoDetect(!prep.autoDetect) } } }
                CB { objectName: "scanNowButton"; text: labels.scanning ? "判别中 " + Math.round(labels.scanProgress * 100) + " %" : "现在全段判别"; enabled: !labels.scanning && prep.state !== "none"; onClicked: prep.scanNow() }
                CB { objectName: "paramsMenuButton"; text: "参数 ▾"; enabled: !prep.running; onClicked: paramMenu.popup() }
                CB { objectName: "runButton"; text: prep.running ? "处理中…" : prep.state === "fresh" ? "全部自动运行（重新）" : "全部自动运行"; enabled: prep.canRun && !prep.previewing; onClicked: prep.run() }
                CB { objectName: "cancelButton"; text: "取消"; visible: prep.running; onClicked: prep.cancel() }
            }
        }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: prep.running || prep.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: prep.running; width: parent.width * prep.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "messageText"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"
                text: prep.running ? Math.round(prep.progress * 100) + " %  " + prep.progressLabel : prep.message } }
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
