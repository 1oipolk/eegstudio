import QtQuick
import QtQuick.Controls
import QtQuick.Dialogs
import QtQuick.Layouts

// import an NKT folder: scan -> look at / edit the channel classification of every layout -> confirm by name -> extract the scalp channels
Rectangle {
    id: panel
    color: "#f4f7f9"
    property var kindNames: ["头皮", "sEEG 触点", "辅助（EKG 等）", "未识别"]
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }

    FolderDialog { id: dialog; title: "选择 NKT 文件夹"; onAccepted: importer.setFolderUrl(selectedFolder.toString()) }

    ColumnLayout { anchors.fill: parent; anchors.margins: 8; spacing: 6
        // 1. folder + scan
        RowLayout { Layout.fillWidth: true; spacing: 6
            Text { text: "NKT 文件夹"; font.pixelSize: 12; color: "#243746" }
            TextField { id: folderField; objectName: "folderField"; Layout.fillWidth: true; implicitHeight: 28; font.pixelSize: 12; selectByMouse: true; text: importer.folder
                placeholderText: "含 .EEG / .PNT / .LOG 的文件夹（可以是包含子文件夹的上级目录）"; onTextEdited: importer.setFolder(text); onAccepted: importer.scan() }
            CB { objectName: "browseButton"; text: "浏览…"; enabled: importer.busy === ""; onClicked: dialog.open() }
            CB { objectName: "scanButton"; text: importer.busy === "scan" ? "扫描中…" : "扫描"; enabled: importer.busy === ""; onClicked: importer.scan() }
        }
        Text { Layout.fillWidth: true; font.pixelSize: 11; color: "#6b7a89"; wrapMode: Text.WordWrap
            text: "只读取这个文件夹（不会修改）；提取出的头皮记录写到 " + importer.recordsFolder + "。扫描只读文件头和 LOG/PNT 侧车文件，几百个文件通常不到一分钟。" }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: importer.busy !== "" || importer.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: importer.busy !== ""; width: parent.width * importer.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "importMessage"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"; width: parent.width - 16; elide: Text.ElideRight
                text: importer.busy !== "" ? Math.round(importer.progress * 100) + " %  " + importer.progressLabel : importer.message } }
        Text { objectName: "importSummary"; font.pixelSize: 12; font.bold: true; color: "#243746"; text: importer.summary }

        // 2. layouts
        Text { font.pixelSize: 12; color: "#41546a"; text: "通道布局（同一种布局的文件共用一次确认；点一行查看和修改它的通道分类）"; visible: importer.layouts.length > 0 }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: Math.min(importer.layouts.length, 4) * 34 + 2; visible: importer.layouts.length > 0; color: "white"; border.color: "#c9d3db"
            ListView { id: layoutView; objectName: "layoutView"; anchors.fill: parent; clip: true; model: importer.layouts
                delegate: Rectangle { objectName: "layout_" + modelData.short; width: layoutView.width; height: 34; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "white"
                    Rectangle { width: 5; height: parent.height; color: modelData.confirmed ? "#2e9b5b" : modelData.error !== "" ? "#d0364a" : "#e0a020" }
                    Row { x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                        Text { width: 70; font.pixelSize: 11; font.family: "Consolas"; text: modelData.short }
                        Text { width: 60; font.pixelSize: 11; text: modelData.files + " 个文件" }
                        Text { width: 130; font.pixelSize: 11; color: "#41546a"; text: modelData.typeName }
                        Text { width: 70; font.pixelSize: 11; text: modelData.fs }
                        Text { width: 270; font.pixelSize: 11; text: "头皮 " + modelData.counts.scalp + " · sEEG " + modelData.counts.seeg + " · 辅助选中 " + modelData.counts.aux + " · 不提取 " + modelData.counts.skipped }
                        Text { width: 200; font.pixelSize: 11; color: modelData.confirmed ? "#2e9b5b" : "#a06a00"; elide: Text.ElideRight
                            text: modelData.error !== "" ? "错误：" + modelData.error : modelData.status + (modelData.confirmed ? "（" + modelData.by + " " + modelData.at + "）" : "") }
                        Text { width: 230; font.pixelSize: 10; color: "#a0522d"; elide: Text.ElideRight; text: modelData.warn }
                    }
                    MouseArea { anchors.fill: parent; onClicked: importer.selectLayout(modelData.fp) } } } }

        // 3. channels of the selected layout
        RowLayout { Layout.fillWidth: true; visible: importer.channels.length > 0
            Text { font.pixelSize: 12; color: "#41546a"; text: "布局 " + importer.selectedLayout.substring(0, 8) + " 的通道（类别和规范名可以改；辅助通道可勾选一并提取，如 EKG）" }
            Item { Layout.fillWidth: true }
            Text { text: "显示"; font.pixelSize: 12; color: "#41546a" }
            ComboBox { objectName: "channelFilter"; implicitWidth: 150; implicitHeight: 26; font.pixelSize: 11; model: importer.channelFilters; currentIndex: Math.max(0, importer.channelFilters.indexOf(importer.channelFilter)); onActivated: importer.setChannelFilter(currentText) }
            CB { objectName: "confirmSelected"; text: "确认这种布局"; onClicked: importer.confirmSelected() }
            CB { objectName: "confirmAll"; text: "接受全部自动建议（我已看过）"; onClicked: importer.confirmAll() }
        }
        Rectangle { Layout.fillWidth: true; Layout.fillHeight: true; visible: importer.channels.length > 0; color: "white"; border.color: "#c9d3db"
            Column { anchors.fill: parent
                Rectangle { width: parent.width; height: 22; color: "#e9eef2"
                    Row { x: 8; anchors.verticalCenter: parent.verticalCenter
                        Repeater { model: [["#", 40], ["原名", 110], ["规范名", 120], ["类别", 140], ["提取辅助", 70], ["依据", 400]]
                            Text { width: modelData[1]; font.pixelSize: 11; font.bold: true; color: "#41546a"; text: modelData[0] } } } }
                ListView { id: chView; objectName: "importChannels"; width: parent.width; height: parent.height - 22; clip: true; model: importer.channels
                    ScrollBar.vertical: ScrollBar { }
                    delegate: Rectangle { width: chView.width; height: 28; color: modelData.edited ? "#fff4d6" : index % 2 ? "#f7f9fb" : "white"
                        Row { x: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                            Text { width: 40; font.pixelSize: 11; color: "#6b7a89"; text: modelData.index }
                            Text { width: 110; font.pixelSize: 11; text: modelData.original }
                            TextField { objectName: "chname_" + modelData.index; width: 110; height: 24; font.pixelSize: 11; topPadding: 1; bottomPadding: 1; text: modelData.name; selectByMouse: true
                                onEditingFinished: if (text !== modelData.name) importer.setChannelName(modelData.index, text) }
                            Item { width: 10; height: 1 }
                            ComboBox { objectName: "chkind_" + modelData.index; width: 130; height: 24; font.pixelSize: 11; model: panel.kindNames; currentIndex: modelData.kindIndex; onActivated: importer.setChannelKind(modelData.index, currentIndex) }
                            Item { width: 10; height: 1 }
                            CheckBox { objectName: "chaux_" + modelData.index; width: 60; visible: modelData.aux; checked: modelData.auxOn; onToggled: importer.setAuxOn(modelData.index, checked) }
                            Item { width: 10; height: 1; visible: !modelData.aux }
                            Text { width: 400; font.pixelSize: 10; color: "#6b7a89"; elide: Text.ElideRight; text: modelData.evidence }
                        } } } } }

        // 4. extraction
        RowLayout { Layout.fillWidth: true; spacing: 8; visible: importer.layouts.length > 0
            Text { objectName: "extractInfo"; font.pixelSize: 12; color: "#243746"; text: importer.extractInfo }
            Item { Layout.fillWidth: true }
            CheckBox { text: "逐点核验（慢约一倍，建议开）"; font.pixelSize: 11; checked: importer.verify; onToggled: importer.setVerify(checked) }
            CB { objectName: "extractButton"; text: importer.busy === "extract" ? "提取中…" : "提取已确认布局的文件"; enabled: importer.busy === "" && importer.todo > 0; onClicked: importer.extract() }
            CB { text: "取消"; visible: importer.busy !== ""; onClicked: importer.cancel() }
        }
        Text { Layout.fillWidth: true; font.pixelSize: 10; color: "#8a5a00"; wrapMode: Text.WordWrap
            text: "确认需要操作者姓名（窗口右上角的“操作者”框，或启动脚本的参数）。未确认的布局不会被提取；仅含 sEEG 触点的文件只登记，不提取。提取可以随时取消，下次从断点继续。" }
    }
}
