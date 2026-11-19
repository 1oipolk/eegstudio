import QtQuick

// shown over a page while no record is open
Rectangle {
    color: "#f4f7f9"
    MouseArea { anchors.fill: parent; hoverEnabled: true }  // swallow input
    Text { anchors.centerIn: parent; width: parent.width - 80; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; font.pixelSize: 16; color: "#5a6b7c"
        text: "还没有打开记录。\n请先在“① 记录”页导入 NKT 文件夹、提取，然后点某条记录的“打开”。" }
}
