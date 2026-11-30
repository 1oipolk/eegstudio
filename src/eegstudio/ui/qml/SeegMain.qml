import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// the sEEG branch's window: ① records  |  ② contacts and processing  |  ③ inspection (the generic viewer, with analysis and labelling)  |  ④ export
// (importing an NKT folder is on the common import page of the EEG window, which gives every file layout to a branch)
Rectangle {
    id: main
    color: "#f4f7f9"
    ColumnLayout { anchors.fill: parent; spacing: 0
        RowLayout { Layout.fillWidth: true; spacing: 0
            TabBar { id: pages; objectName: "pages"; Layout.fillWidth: true; currentIndex: 0
                TabButton { objectName: "pageRecords"; text: "① sEEG 记录"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 120 }
                TabButton { objectName: "pagePrep"; text: "② 触点与处理"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 120 }
                TabButton { objectName: "pageView"; text: "③ 检查（波形）"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 140 }
                TabButton { objectName: "pageExport"; text: "④ 导出"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 100 }
                onCurrentIndexChanged: { if (currentIndex === 2) { viewerPage.forceActiveFocus(); backend.refresh() } if (currentIndex === 1) seeg.ensureFocus() }
            }
            Rectangle { id: operatorBox; Layout.preferredWidth: 270; Layout.preferredHeight: 30; color: opFlash ? "#d0364a" : "#243746"
                property bool opFlash: false  // a decision wanted a name and there was none: this box turns red for a moment and the field takes the focus
                Timer { id: opTimer; interval: 2500; onTriggered: operatorBox.opFlash = false }
                function needed() { opFlash = true; opTimer.restart(); operatorField.forceActiveFocus() }
                Connections { target: labels; function onOperatorNeeded() { operatorBox.needed() } }
                Connections { target: backend; function onOperatorNeeded() { operatorBox.needed() } }
                Connections { target: seeg; function onOperatorNeeded() { operatorBox.needed() } }
                Row { anchors.verticalCenter: parent.verticalCenter; x: 8; spacing: 6
                    Text { text: "操作者"; font.pixelSize: 12; color: "white"; anchors.verticalCenter: parent.verticalCenter }
                    TextField { id: operatorField; objectName: "globalOperator"; width: 190; height: 24; font.pixelSize: 12; topPadding: 2; bottomPadding: 2; placeholderText: "姓名（决定会被记录）"
                        onTextEdited: { seeg.operatorName = text; backend.operatorName = text; labels.operatorName = text } } }
            }
        }
        StackLayout { Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: pages.currentIndex
            SeegRecords { }
            Item {
                SeegPrep { anchors.fill: parent }
                NoSeegRecord { anchors.fill: parent; visible: !seeg.hasRecord }
            }
            Item {
                Viewer { id: viewerPage; objectName: "viewerRoot"; anchors.fill: parent }
                NoSeegRecord { anchors.fill: parent; visible: !seeg.hasRecord }
            }
            Item {
                SeegExport { anchors.fill: parent }
                NoSeegRecord { anchors.fill: parent; visible: !seeg.hasRecord }
            }
        }
    }
    Connections { target: seeg
        function onRecordOpened(rid) { if (pages.currentIndex === 0) pages.currentIndex = 1; else if (pages.currentIndex === 1) seeg.ensureFocus() }
        function onShowMarks() { pages.currentIndex = 2; viewerPage.showBadTab(); backend.nextBad(1) }
        function onResultReady() { backend.refresh() }
    }
}
