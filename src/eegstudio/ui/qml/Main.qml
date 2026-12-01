import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// application window: ① records (import, the table of recordings with both branches)  |  ② preprocessing  |  ③ inspection (viewer, analysis, labelling)  |  ④ export
// EEG and sEEG are side by side: pages ②③④ have a branch switch (which branch the page shows for the open recording); the label set is the recording's, the same in both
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
                onCurrentIndexChanged: { if (currentIndex === 2) { viewerPage.forceActiveFocus(); backend.refresh() } else if (currentIndex === 3) { exporter.refresh() }
                                         if (currentIndex === 1 && shell.branch === "seeg") seeg.ensureFocus() }
            }
            // the operator is needed for every confirmation and decision: one field for the whole window
            Rectangle { id: operatorBox; Layout.preferredWidth: 270; Layout.preferredHeight: 30; color: opFlash ? "#d0364a" : "#243746"
                property bool opFlash: false  // a decision wanted a name and there was none: this box turns red for a moment and the field takes the focus
                Timer { id: opTimer; interval: 2500; onTriggered: operatorBox.opFlash = false }
                function needed() { opFlash = true; opTimer.restart(); operatorField.forceActiveFocus() }
                Connections { target: labels; function onOperatorNeeded() { operatorBox.needed() } }
                Connections { target: backend; function onOperatorNeeded() { operatorBox.needed() } }
                Connections { target: prep; function onOperatorNeeded() { operatorBox.needed() } }
                Connections { target: seeg; function onOperatorNeeded() { operatorBox.needed() } }
                Row { anchors.verticalCenter: parent.verticalCenter; x: 8; spacing: 6
                    Text { text: "操作者"; font.pixelSize: 12; color: "white"; anchors.verticalCenter: parent.verticalCenter }
                    TextField { id: operatorField; objectName: "globalOperator"; width: 190; height: 24; font.pixelSize: 12; topPadding: 2; bottomPadding: 2; placeholderText: "姓名（决定会被记录）"
                        onTextEdited: prep.operatorName = text } } }
        }
        // which branch the pages ② ③ ④ show for the open recording (a branch the recording does not have, or that the person left out, is greyed out with the reason)
        Rectangle { objectName: "branchBar"; Layout.fillWidth: true; Layout.preferredHeight: visible ? 34 : 0; visible: pages.currentIndex > 0; color: "#e1e8ee"
            Row { x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                Text { anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#41546a"; text: shell.current === "" ? "还没有打开录制" : "录制 " + shell.current }
                Repeater { model: shell.chips
                    Button { id: chip; objectName: "branch_" + modelData.key; checkable: true; checked: modelData.active; enabled: modelData.ok; font.pixelSize: 12; implicitHeight: 26; leftPadding: 12; rightPadding: 12
                        text: modelData.label + (modelData.state !== "" ? "  ● " + modelData.state : "")
                        ToolTip.visible: hovered && !modelData.ok; ToolTip.text: modelData.reason
                        onClicked: shell.setBranch(modelData.key)
                        contentItem: Text { text: chip.text; font: chip.font; color: !chip.enabled ? "#9aa7b4" : chip.checked ? "white" : "#243746"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        background: Rectangle { radius: 3; color: !chip.enabled ? "#e7ecf0" : chip.checked ? "#286579" : chip.hovered ? "#dfe8ee" : "#f4f7f9"; border.color: chip.checked ? "#286579" : "#c9d3db" } } }
                Text { objectName: "pairText"; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 11; color: shell.pairable ? "#2e7d4b" : "#8795a3"
                    text: shell.current === "" ? "" : shell.pairable ? "两条支线都在用，同一时钟：事件可以是“两者”" : "只用一条支线（或不同时钟）：" + shell.pairReason }
                Text { objectName: "shellMessage"; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 11; color: "#8a5a00"; text: shell.message }
            } }
        StackLayout { Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: pages.currentIndex
            Project { }
            Item {  // ② preprocessing: the EEG page, or the sEEG contacts page
                StackLayout { objectName: "prepStack"; anchors.fill: parent; currentIndex: shell.branch === "seeg" ? 1 : 0
                    Item {
                        Preprocess { anchors.fill: parent }
                        NoRecord { anchors.fill: parent; visible: !project.hasRecord }
                    }
                    Item {
                        SeegPrep { anchors.fill: parent }
                        NoSeegRecord { anchors.fill: parent; visible: !seeg.hasRecord }
                    }
                }
            }
            Item {  // ③ one viewer, one labelling page: they show the branch the switch says
                Viewer { id: viewerPage; objectName: "viewerRoot"; anchors.fill: parent }
                NoRecord { anchors.fill: parent; visible: shell.branch === "eeg" && !project.hasRecord }
                NoSeegRecord { anchors.fill: parent; visible: shell.branch === "seeg" && !seeg.hasRecord }
            }
            Item {  // ④ export
                StackLayout { objectName: "exportStack"; anchors.fill: parent; currentIndex: shell.branch === "seeg" ? 1 : 0
                    Item {
                        Export { anchors.fill: parent }
                        NoRecord { anchors.fill: parent; visible: !project.hasRecord }
                    }
                    Item {
                        SeegExport { anchors.fill: parent }
                        NoSeegRecord { anchors.fill: parent; visible: !seeg.hasRecord }
                    }
                }
            }
        }
    }
    Connections { target: project
        function onOpened(rid) { pages.currentIndex = 1 }
        function onViewRequested(rid) { pages.currentIndex = 2 }
    }
    Connections { target: shell
        function onOpened(rid) { pages.currentIndex = 1; if (shell.branch === "seeg") seeg.ensureFocus() }
        function onViewRequested(rid) { pages.currentIndex = 2 }
    }
    Connections { target: seeg
        function onShowMarks() { pages.currentIndex = 2; viewerPage.showBadTab(); backend.nextBad(1) }
    }
    Connections { target: prep
        function onCompareRequested(key) { pages.currentIndex = 2; backend.compareWithPrevious(key) }
        function onWorkingReady(key, enter) { if (enter) pages.currentIndex = 2 }
        function onResultReady() { backend.refresh() }
    }
}
