import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// ② preprocessing page: step list on the left, the selected step's card on the right (key parameters, folded advanced ones, manual checks)
Rectangle {
    id: page
    color: "#f4f7f9"
    property int sel: 0
    property var card: prep.cards.length > sel ? prep.cards[sel] : null
    property bool showAdvanced: false
    readonly property var levelColor: ({ "error": "#d0364a", "pending": "#e0a020", "ok": "#2e9b5b", "none": "#9aa7b4" })

    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    component CL: Label { font.pixelSize: 12; color: "#243746" }

    // one parameter row
    component ParamRow: Item {
        id: row
        property var p
        width: parent ? parent.width : 300
        readonly property string err: p.error
        CL { x: 0; anchors.verticalCenter: parent.verticalCenter; width: 200; elide: Text.ElideRight; text: p.label + (p.unit ? "（" + p.unit + "）" : "")
            ToolTip.visible: tip.hovered && p.help !== ""; ToolTip.text: p.help
            HoverHandler { id: tip } }
        Loader { x: 210; anchors.verticalCenter: parent.verticalCenter
            sourceComponent: p.kind === "bool" ? boolEdit : p.kind === "choice" ? choiceEdit : numberEdit }
        Component { id: boolEdit
            CheckBox { objectName: "param_" + row.p.key; checked: row.p.value; onToggled: prep.setParam(row.p.key, checked) } }
        Component { id: choiceEdit
            ComboBox { objectName: "param_" + row.p.key; implicitWidth: 190; implicitHeight: 26; font.pixelSize: 12; model: row.p.choiceLabels; currentIndex: row.p.currentIndex
                onActivated: prep.setParam(row.p.key, row.p.choices[currentIndex]) } }
        Component { id: numberEdit
            Row { spacing: 4
                CB { text: "−"; implicitWidth: 26; leftPadding: 2; rightPadding: 2; onClicked: prep.setParam(row.p.key, row.p.value - row.p.step) }
                TextField { id: tf; objectName: "param_" + row.p.key; width: 80; height: 26; font.pixelSize: 12; topPadding: 2; bottomPadding: 2; horizontalAlignment: Text.AlignHCenter
                    text: Number(row.p.value).toString(); selectByMouse: true
                    background: Rectangle { color: "white"; border.color: row.err !== "" ? "#d0364a" : "#9fb0bf"; radius: 2 }
                    onEditingFinished: { prep.setParam(row.p.key, text); text = Number(row.p.value).toString() } }
                CB { text: "＋"; implicitWidth: 26; leftPadding: 2; rightPadding: 2; onClicked: prep.setParam(row.p.key, row.p.value + row.p.step) } } }
        Text { visible: row.err !== ""; x: 210; y: 28; width: parent.width - 210; font.pixelSize: 10; color: "#d0364a"; text: row.err }
        height: err !== "" ? 44 : 30
    }

    RowLayout { anchors.fill: parent; spacing: 0
        // ----------------------------------------------------------------- left: steps
        Rectangle { Layout.fillHeight: true; Layout.preferredWidth: 210; color: "#e9eef2"
            Column { anchors.fill: parent; anchors.margins: 6; spacing: 4
                Text { text: "步骤（点击查看参数与检查项）"; font.pixelSize: 11; color: "#6b7a89" }
                Repeater { model: prep.cards
                    Rectangle { objectName: "step_" + modelData.name; width: parent.width; height: 44; radius: 3; color: index === page.sel ? "white" : "transparent"; border.color: index === page.sel ? "#9fb0bf" : "transparent"
                        Rectangle { x: 6; y: 15; width: 12; height: 12; radius: 6; color: page.levelColor[modelData.level]; opacity: modelData.enabled ? 1.0 : 0.35 }
                        Text { x: 26; y: 5; width: parent.width - 30; elide: Text.ElideRight; font.pixelSize: 12; color: modelData.enabled ? "#243746" : "#9aa7b4"; text: modelData.title }
                        Text { x: 26; y: 24; width: parent.width - 30; elide: Text.ElideRight; font.pixelSize: 10; color: "#6b7a89"
                            text: !modelData.enabled ? "已关闭" : modelData.level === "error" ? "参数有错误" : modelData.pending > 0 ? modelData.pending + " 项待人工确认" : modelData.items.length > 0 ? "检查项已确认" : "—" }
                        MouseArea { anchors.fill: parent; onClicked: { page.sel = index; page.showAdvanced = false } }
                    } }
                Item { width: 1; height: 8 }
                Text { text: "步骤顺序（高级）"; font.pixelSize: 11; color: "#6b7a89" }
                ComboBox { objectName: "orderBox"; width: parent.width; implicitHeight: 26; font.pixelSize: 11; model: prep.orderLabels; currentIndex: prep.orderIndex; onActivated: prep.setOrderIndex(currentIndex) }
                Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "默认是旧引擎的顺序。其他顺序请先在消融台比较，ASR 必须在高通之后。" }
            }
        }
        // ----------------------------------------------------------------- right: header + card
        ColumnLayout { Layout.fillWidth: true; Layout.fillHeight: true; spacing: 0
            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 62; color: "#243746"
                Column { x: 10; y: 6; spacing: 2
                    Text { font.pixelSize: 14; color: "white"; font.bold: true; text: "② 预处理 · " + prep.recordInfo }
                    Row { spacing: 8
                        Rectangle { y: 3; width: 10; height: 10; radius: 5; color: prep.state === "fresh" ? "#4cc27f" : prep.state === "stale" ? "#e0a020" : "#9aa7b4" }
                        Text { objectName: "stateText"; font.pixelSize: 12; color: "#dfe8ee"; text: prep.stateText + (prep.state !== "none" ? " · " + (prep.pending > 0 ? prep.pending + " 个检查项待确认" : "检查项已全部确认") : "") + " · 全程因果" }
                    }
                }
                Row { anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                    CL { color: "white"; text: "操作者"; anchors.verticalCenter: parent.verticalCenter }
                    TextField { objectName: "operatorField"; width: 110; height: 26; font.pixelSize: 12; topPadding: 2; bottomPadding: 2; placeholderText: "姓名"; text: prep.operatorName; onTextEdited: prep.operatorName = text }
                    CB { text: "恢复默认"; enabled: !prep.running; onClicked: prep.resetDefaults() }
                    CB { objectName: "runButton"; text: prep.running ? "处理中…" : prep.state === "fresh" ? "重新运行" : "运行"; enabled: prep.canRun; onClicked: prep.run() }
                    CB { objectName: "cancelButton"; text: "取消"; visible: prep.running; onClicked: prep.cancel() }
                }
            }
            Rectangle { Layout.fillWidth: true; Layout.preferredHeight: prep.running || prep.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
                Rectangle { visible: prep.running; width: parent.width * prep.progress; height: parent.height; color: "#cfe8d8" }
                Text { objectName: "messageText"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"
                    text: prep.running ? Math.round(prep.progress * 100) + " %  " + prep.progressLabel : prep.message } }
            Flickable { id: flick; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; contentWidth: width; contentHeight: cardCol.height + 20
                ScrollBar.vertical: ScrollBar { }
                Column { id: cardCol; x: 14; y: 10; width: flick.width - 40; spacing: 8
                    visible: page.card !== null
                    RowLayout { width: parent.width
                        Text { objectName: "cardTitle"; font.pixelSize: 16; font.bold: true; color: "#243746"; text: page.card ? page.card.title : "" }
                        Item { Layout.fillWidth: true }
                        CheckBox { visible: page.card && page.card.hasSwitch; font.pixelSize: 12; text: "启用"; checked: page.card ? page.card.enabled : false; enabled: !prep.running
                            onToggled: prep.setSwitch(page.card.name, checked) }
                        CB { objectName: "compareButton"; text: "与上一步对比 ▸"; enabled: prep.state !== "none"; onClicked: prep.compare(page.card.name) }
                    }
                    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 12; color: "#5a6b7c"; text: page.card ? page.card.summary : "" }
                    // problems with this step's parameters
                    Repeater { model: page.card ? page.card.issues : []
                        Rectangle { width: cardCol.width; height: msg.height + 8; radius: 3; color: modelData.level === "error" ? "#fbe3e6" : modelData.level === "warning" ? "#fff2d6" : "#e4eef8"
                            Text { id: msg; x: 8; y: 4; width: parent.width - 16; wrapMode: Text.WordWrap; font.pixelSize: 11
                                color: modelData.level === "error" ? "#a1243a" : modelData.level === "warning" ? "#8a5a00" : "#2a5a8a"
                                text: (modelData.level === "error" ? "错误：" : modelData.level === "warning" ? "注意：" : "说明：") + modelData.text } } }
                    // key parameters
                    Column { width: parent.width; spacing: 2; enabled: !prep.running
                        Repeater { model: page.card ? page.card.key : []; ParamRow { p: modelData } } }
                    CB { visible: page.card && page.card.advanced.length > 0; text: page.showAdvanced ? "▾ 高级参数" : "▸ 高级参数（" + (page.card ? page.card.advanced.length : 0) + "）"; onClicked: page.showAdvanced = !page.showAdvanced }
                    Column { width: parent.width; spacing: 2; visible: page.showAdvanced; enabled: !prep.running
                        Repeater { model: page.card && page.showAdvanced ? page.card.advanced : []; ParamRow { p: modelData } } }
                    // manual checks
                    Rectangle { width: parent.width; height: 1; color: "#c9d3db" }
                    Text { font.pixelSize: 13; font.bold: true; color: "#243746"; text: "人工检查项" }
                    Text { visible: page.card && page.card.items.length === 0; font.pixelSize: 12; color: "#6b7a89"; text: prep.state === "none" ? "运行后在此显示检查项。" : "这一步没有检查项。" }
                    Repeater { model: page.card ? page.card.items : []
                        Rectangle { objectName: "item_" + modelData.id; width: cardCol.width; height: itemCol.height + 12; radius: 3; color: "white"; border.color: modelData.needs ? "#e0a020" : "#d4dde5"
                            Rectangle { x: 0; y: 0; width: 4; height: parent.height; color: modelData.status === "review" ? (modelData.confirmed ? "#2e9b5b" : "#e0a020") : modelData.status === "ok" ? "#2e9b5b" : "#9aa7b4" }
                            Column { id: itemCol; x: 12; y: 6; width: parent.width - 24; spacing: 2
                                RowLayout { width: parent.width
                                    Text { font.pixelSize: 12; font.bold: true; color: "#243746"; text: modelData.title }
                                    Item { Layout.fillWidth: true }
                                    Text { font.pixelSize: 12; color: "#243746"; text: modelData.value }
                                }
                                Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: modelData.detail }
                                RowLayout { width: parent.width; visible: modelData.status === "review"
                                    Text { font.pixelSize: 11; color: modelData.confirmed ? "#2e9b5b" : "#a06a00"; text: modelData.confirmed ? "已由 " + modelData.by + " 确认（" + modelData.at.substring(0, 16).replace("T", " ") + "）" : "需要人工确认" }
                                    Item { Layout.fillWidth: true }
                                    CB { objectName: "confirm_" + modelData.id; text: modelData.confirmed ? "再次确认" : "我已检查，确认"; onClicked: prep.confirm(modelData.id) }
                                }
                            }
                        } }
                }
            }
        }
    }
}
