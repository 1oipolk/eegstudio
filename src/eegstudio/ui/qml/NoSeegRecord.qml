import QtQuick

// shown over a page while there is no sEEG record
Rectangle {
    color: "#f4f7f9"
    MouseArea { anchors.fill: parent; hoverEnabled: true }  // swallow input
    Text { anchors.centerIn: parent; width: parent.width - 80; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; font.pixelSize: 16; color: "#5a6b7c"
        text: "还没有 sEEG 记录。\n请在 EEG 窗口的“① 记录”页导入 NKT 文件夹，给含触点的布局勾选“sEEG 支线”并提取（记录在工作文件夹的 records_seeg 里），然后回到这里。" }
}
