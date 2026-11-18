import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// application window: ② preprocessing  |  ③ inspection (the viewer)
Rectangle {
    id: main
    color: "#f4f7f9"
    ColumnLayout { anchors.fill: parent; spacing: 0
        TabBar { id: pages; objectName: "pages"; Layout.fillWidth: true; currentIndex: project.startPage
            TabButton { objectName: "pageRecords"; text: "① 记录"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 100 }
            TabButton { objectName: "pagePrep"; text: "② 预处理"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 110 }
            TabButton { objectName: "pageView"; text: "③ 检查（波形）"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 140 }
            onCurrentIndexChanged: if (currentIndex === 2) { viewerPage.forceActiveFocus(); backend.refresh() }
        }
        StackLayout { Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: pages.currentIndex
            Project { }
            Preprocess { }
            Viewer { id: viewerPage; objectName: "viewerRoot" }
        }
    }
    Connections { target: project
        function onOpened(rid) { pages.currentIndex = 1 }
    }
    Connections { target: prep
        function onCompareRequested(key) { pages.currentIndex = 2; backend.compareWithPrevious(key) }
        function onResultReady() { backend.refresh() }
    }
}
