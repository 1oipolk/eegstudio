import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// ② preprocessing page: the steps as a palette (leave out / include), one step at a time with a preview against the step before and a confirmation,
// or all at once ("全部自动运行"); the manual checks of the stored result
Rectangle {
    id: page
    color: "#f4f7f9"

    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    component CL: Label { font.pixelSize: 12; color: "#243746" }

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
                CL { color: "white"; text: "操作者"; anchors.verticalCenter: parent.verticalCenter }
                TextField { objectName: "operatorField"; width: 110; height: 26; font.pixelSize: 12; topPadding: 2; bottomPadding: 2; placeholderText: "姓名"; text: prep.operatorName; onTextEdited: prep.operatorName = text }
                CB { text: "恢复默认"; enabled: !prep.running; onClicked: prep.resetDefaults() }
                CB { objectName: "runButton"; text: prep.running ? "处理中…" : prep.state === "fresh" ? "全部自动运行（重新）" : "全部自动运行"; enabled: prep.canRun && !prep.previewing; onClicked: prep.run() }
                CB { objectName: "cancelButton"; text: "取消"; visible: prep.running; onClicked: prep.cancel() }
            }
        }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: prep.running || prep.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: prep.running; width: parent.width * prep.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "messageText"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"
                text: prep.running ? Math.round(prep.progress * 100) + " %  " + prep.progressLabel : prep.message } }
        Text { Layout.fillWidth: true; Layout.margins: 8; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#41546a"
            text: "两种用法：① 一步一步来——选一步，点“预览”在波形页看它与上一步的对比（参数可以边看边调，波形页右侧“调参”标签里也能改），满意后“确认此步”；② 直接点“全部自动运行”。步骤可以随意加入或跳过。" }
        Flickable { id: flick; objectName: "prepFlick"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; contentWidth: width; contentHeight: wb.height + 30
            ScrollBar.vertical: ScrollBar { }
            StepWorkbench { id: wb; x: 14; y: 6; width: flick.width - 40; compact: false; showChecks: true }
        }
    }
}
