import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// the import settings (shown inside the records page after a scan): channel layouts -> channel table (editable) -> confirm by name -> extract
Rectangle {
    id: panel
    color: "#eef2f5"
    property var kindNames: ["头皮", "sEEG 触点", "辅助（EKG 等）", "未识别"]
    // the layout being inspected (its branch choice is shown and changed here)
    readonly property var sel: importer.layouts.find(l => l.selected) || ({ canEeg: false, canSeeg: false, branchEeg: false, branchSeeg: false, whyNotEeg: "", whyNotSeeg: "" })
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }

    ColumnLayout { anchors.fill: parent; anchors.margins: 8; spacing: 5
        Text { objectName: "importSummary"; font.pixelSize: 12; font.bold: true; color: "#243746"; text: importer.summary }
        Text { font.pixelSize: 11; color: "#41546a"; text: "通道布局（同一种布局的文件共用一次确认；点一行查看和修改它的通道分类）"; visible: importer.layouts.length > 0 }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: Math.min(importer.layouts.length, 4) * 34 + 2; visible: importer.layouts.length > 0; color: "white"; border.color: "#c9d3db"
            ListView { id: layoutView; objectName: "layoutView"; anchors.fill: parent; clip: true; model: importer.layouts
                delegate: Rectangle { objectName: "layout_" + modelData.short; width: layoutView.width; height: 34; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "white"
                    Rectangle { width: 5; height: parent.height; color: modelData.confirmed ? "#2e9b5b" : modelData.error !== "" ? "#d0364a" : "#e0a020" }
                    Row { x: 10; anchors.verticalCenter: parent.verticalCenter; spacing: 0
                        Text { width: 70; font.pixelSize: 11; font.family: "Consolas"; text: modelData.short }
                        Text { width: 60; font.pixelSize: 11; text: modelData.files + " 个文件" }
                        Text { width: 130; font.pixelSize: 11; color: "#41546a"; text: modelData.typeName }
                        Text { width: 80; font.pixelSize: 11; font.bold: true; color: "#243746"; text: modelData.branchText }
                        Text { width: 70; font.pixelSize: 11; text: modelData.fs }
                        Text { width: 270; font.pixelSize: 11; text: "头皮 " + modelData.counts.scalp + " · sEEG " + modelData.counts.seeg + " · 辅助选中 " + modelData.counts.aux + " · 不提取 " + modelData.counts.skipped }
                        Text { width: 200; font.pixelSize: 11; color: modelData.confirmed ? "#2e9b5b" : "#a06a00"; elide: Text.ElideRight
                            text: modelData.error !== "" ? "错误：" + modelData.error : modelData.status + (modelData.confirmed ? "（" + modelData.by + " " + modelData.at + "）" : "") }
                        Text { width: 230; font.pixelSize: 10; color: "#a0522d"; elide: Text.ElideRight; text: modelData.warn }
                    }
                    MouseArea { anchors.fill: parent; onClicked: importer.selectLayout(modelData.fp) } } } }

        // which branch takes the layout: EEG (the scalp leads), sEEG (the contacts, into their own records folder), or both (the file is read once for both)
        RowLayout { Layout.fillWidth: true; spacing: 12; visible: importer.selectedLayout !== ""
            Text { font.pixelSize: 12; font.bold: true; color: "#243746"; text: "这种布局交给" }
            CheckBox { objectName: "branchEeg"; text: "EEG 支线（头皮导联）"; font.pixelSize: 12; enabled: panel.sel.canEeg; checked: panel.sel.branchEeg; onToggled: importer.setBranch("eeg", checked) }
            CheckBox { objectName: "branchSeeg"; text: "sEEG 支线（触点）"; font.pixelSize: 12; enabled: panel.sel.canSeeg; checked: panel.sel.branchSeeg; onToggled: importer.setBranch("seeg", checked) }
            // a branch the layout cannot go to is unticked and greyed out, with the reason (by the channel classification as it stands: reclassifying channels can change it)
            Text { objectName: "branchWhyNot"; font.pixelSize: 10; color: "#8795a3"; visible: !panel.sel.canEeg || !panel.sel.canSeeg
                text: (!panel.sel.canEeg ? "不能走 EEG：" + panel.sel.whyNotEeg : "") + (!panel.sel.canEeg && !panel.sel.canSeeg ? "；" : "") + (!panel.sel.canSeeg ? "不能走 sEEG：" + panel.sel.whyNotSeeg : "") }
            Text { font.pixelSize: 10; color: "#6b7a89"; elide: Text.ElideMiddle; Layout.fillWidth: true; visible: panel.sel.branchSeeg; text: "sEEG 记录提取到 " + importer.seegFolder }
        }
        RowLayout { Layout.fillWidth: true; visible: importer.channels.length > 0 || importer.layouts.length > 0
            Text { font.pixelSize: 11; color: "#41546a"; text: importer.selectedLayout !== "" ? "布局 " + importer.selectedLayout.substring(0, 8) + " 的通道（类别和规范名可以改；辅助通道可勾选一并提取，如 EKG）" : "" }
            Item { Layout.fillWidth: true }
            Text { text: "显示"; font.pixelSize: 12; color: "#41546a" }
            ComboBox { objectName: "channelFilter"; implicitWidth: 150; implicitHeight: 26; font.pixelSize: 11; model: importer.channelFilters; currentIndex: Math.max(0, importer.channelFilters.indexOf(importer.channelFilter)); onActivated: importer.setChannelFilter(currentText) }
            CB { objectName: "confirmSelected"; text: "确认这种布局"; onClicked: importer.confirmSelected() }
            CB { objectName: "confirmAll"; text: "接受全部自动建议（我已看过）"; onClicked: importer.confirmAll() }
        }
        Rectangle { Layout.fillWidth: true; Layout.fillHeight: true; visible: importer.channels.length > 0; color: "white"; border.color: "#c9d3db"
            Column { anchors.fill: parent
                Rectangle { width: parent.width; height: 22; color: "#e9eef2"
                    Item { anchors.fill: parent
                        Repeater { model: [["#", 8], ["原名", 48], ["规范名", 158], ["类别", 278], ["辅助→EEG", 424], ["→sEEG", 492], ["依据", 548]]
                            Text { x: modelData[1]; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 11; font.bold: true; color: "#41546a"; text: modelData[0] } } } }
                ListView { id: chView; objectName: "importChannels"; width: parent.width; height: parent.height - 22; clip: true; model: importer.channels
                    ScrollBar.vertical: ScrollBar { }
                    delegate: Rectangle { objectName: "chrow_" + modelData.index; width: chView.width; height: 30; clip: true; color: modelData.edited ? "#fff4d6" : index % 2 ? "#f7f9fb" : "white"
                        // fixed columns and fixed control sizes: a row never grows (a taller check box used to push the rows into each other)
                        Text { x: 8; width: 32; height: 30; verticalAlignment: Text.AlignVCenter; font.pixelSize: 11; color: "#6b7a89"; text: modelData.index }
                        Text { x: 48; width: 104; height: 30; verticalAlignment: Text.AlignVCenter; elide: Text.ElideRight; font.pixelSize: 11; text: modelData.original }
                        TextField { objectName: "chname_" + modelData.index; x: 158; y: 3; width: 110; height: 24; font.pixelSize: 11; topPadding: 1; bottomPadding: 1; text: modelData.name; selectByMouse: true
                            onEditingFinished: if (text !== modelData.name) importer.setChannelName(modelData.index, text) }
                        ComboBox { objectName: "chkind_" + modelData.index; x: 278; y: 3; width: 140; height: 24; implicitHeight: 24; font.pixelSize: 11; topPadding: 0; bottomPadding: 0; model: panel.kindNames; currentIndex: modelData.kindIndex
                            onActivated: importer.setChannelKind(modelData.index, currentIndex) }
                        CheckBox { objectName: "chaux_" + modelData.index; x: 440; y: 3; width: 30; height: 24; implicitHeight: 24; padding: 0; topPadding: 0; bottomPadding: 0; visible: modelData.aux; checked: modelData.auxOn
                            onToggled: importer.setAuxOn(modelData.index, checked) }
                        CheckBox { objectName: "chauxseeg_" + modelData.index; x: 500; y: 3; width: 30; height: 24; implicitHeight: 24; padding: 0; topPadding: 0; bottomPadding: 0; visible: modelData.aux && panel.sel.branchSeeg; checked: modelData.auxSeegOn
                            onToggled: importer.setSeegAuxOn(modelData.index, checked) }
                        Text { x: 548; width: parent.width - 554; height: 30; verticalAlignment: Text.AlignVCenter; font.pixelSize: 10; color: "#6b7a89"; elide: Text.ElideRight; text: modelData.evidence }
                    } } } }

        RowLayout { Layout.fillWidth: true; spacing: 8; visible: importer.layouts.length > 0
            Text { objectName: "extractInfo"; font.pixelSize: 12; color: "#243746"; text: importer.extractInfo }
            Item { Layout.fillWidth: true }
            CheckBox { text: "逐点核验（慢约一倍，建议开）"; font.pixelSize: 11; checked: importer.verify; onToggled: importer.setVerify(checked) }
            CB { objectName: "extractButton"; text: importer.busy === "extract" ? "提取中…" : "提取已确认布局的文件"; enabled: importer.busy === "" && importer.todo > 0; onClicked: importer.extract() }
            CB { text: "取消"; visible: importer.busy !== ""; onClicked: importer.cancel() }
        }
        Text { Layout.fillWidth: true; font.pixelSize: 10; color: "#8a5a00"; wrapMode: Text.WordWrap
            text: "确认需要操作者姓名（窗口右上角的“操作者”框，或启动脚本的参数）。未确认的布局不会被提取。默认：EEG 文件和含头皮导联的 sEEG 文件交给 EEG 支线，只有触点的文件交给 sEEG 支线（提取到工作文件夹里的 records_seeg）；含头皮的 sEEG 文件要同时做 sEEG，就再勾上 sEEG 支线（文件只读一遍）。走不了的支线是灰的，旁边写原因；在通道表里改了分类，能走哪条支线会跟着变。提取可以随时取消，下次从断点继续。" }
    }
}
