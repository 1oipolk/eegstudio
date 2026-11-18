import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// application window: ② preprocessing  |  ③ inspection (the viewer)
Rectangle {
    id: main
    color: "#f4f7f9"
    ColumnLayout { anchors.fill: parent; spacing: 0
        TabBar { id: pages; objectName: "pages"; Layout.fillWidth: true
            TabButton { text: "② 预处理"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 120 }
            TabButton { text: "③ 检查（波形）"; font.pixelSize: 13; implicitHeight: 30; implicitWidth: 140 }
            onCurrentIndexChanged: if (currentIndex === 1) { viewerPage.forceActiveFocus(); backend.refresh() }
        }
        StackLayout { Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: pages.currentIndex
            Preprocess { }
            Viewer { id: viewerPage; objectName: "viewerRoot" }
        }
    }
    Connections { target: prep
        function onCompareRequested(key) { pages.currentIndex = 1; backend.compareWithPrevious(key) }
        function onResultReady() { backend.refresh() }
    }
}
