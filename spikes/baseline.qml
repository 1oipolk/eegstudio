import QtQuick
Rectangle {
    width: 1400; height: 900; color: "white"
    Rectangle { id: r; width: 200; height: 200; color: "#286579"; y: 300
        NumberAnimation on x { from: 0; to: 1200; duration: 2000; loops: Animation.Infinite } }
}
