import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// application window: ① records (import, batch)  |  ② preprocessing  |  ③ inspection (viewer, analysis, labelling)  |  ④ export
Rectangle {
    id: main
    color: "#f4f7f9"
    ColumnLayout { anchors.fill: parent; spacing: 0
        RowLayout { Layout.fillWidth: true; spacing: 0
            TabBar { id: pages; objectName: "pages"; Layout.fillWidth: true; currentIndex: project.startPage
                TabButton { objectName: "pageRecords"; text: "① 记录"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 100 }
                TabButton { objectName: "pagePrep"; text: "② 预处理"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 110 }
                TabButton { objectName: "pageView"; text: "③ 检查（波形）"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 140 }
                TabButton { objectName: "pageExport"; text: "④ 导出"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 100 }
                onCurrentIndexChanged: { if (currentIndex === 2) { viewerPage.forceActiveFocus(); backend.refresh() } else if (currentIndex === 3) exporter.refresh() }
            }
            // the operator is needed for every confirmation and decision: one field for the whole window
            Rectangle { id: operatorBox; Layout.preferredWidth: 270; Layout.preferredHeight: 30; color: opFlash ? "#d0364a" : "#243746"
                property bool opFlash: false  // a decision wanted a name and there was none: this box turns red for a moment and the field takes the focus
                Timer { id: opTimer; interval: 2500; onTriggered: operatorBox.opFlash = false }
                function needed() { opFlash = true; opTimer.restart(); operatorField.forceActiveFocus() }
                Connections { target: labels; function onOperatorNeeded() { operatorBox.needed() } }
                Connections { target: backend; function onOperatorNeeded() { operatorBox.needed() } }
                Connections { target: prep; function onOperatorNeeded() { operatorBox.needed() } }
                Row { anchors.verticalCenter: parent.verticalCenter; x: 8; spacing: 6
                    Text { text: "操作者"; font.pixelSize: 12; color: "white"; anchors.verticalCenter: parent.verticalCenter }
                    TextField { id: operatorField; objectName: "globalOperator"; width: 190; height: 24; font.pixelSize: 12; topPadding: 2; bottomPadding: 2; placeholderText: "姓名（决定会被记录）"; text: prep.operatorName
                        onTextEdited: prep.operatorName = text } } }
        }
        StackLayout { Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: pages.currentIndex
            Project { }
            Item {
                Preprocess { anchors.fill: parent }
                NoRecord { anchors.fill: parent; visible: !project.hasRecord }
            }
            Item {
                Viewer { id: viewerPage; objectName: "viewerRoot"; anchors.fill: parent }
                NoRecord { anchors.fill: parent; visible: !project.hasRecord }
            }
            Item {
                Export { anchors.fill: parent }
                NoRecord { anchors.fill: parent; visible: !project.hasRecord }
            }
        }
    }
    Connections { target: project
        function onOpened(rid) { pages.currentIndex = 1 }
        function onViewRequested(rid) { pages.currentIndex = 2 }
    }
    Connections { target: prep
        function onCompareRequested(key) { pages.currentIndex = 2; backend.compareWithPrevious(key) }
        function onWorkingReady(key, enter) { if (enter) pages.currentIndex = 2 }
        function onResultReady() { backend.refresh() }
    }
}
