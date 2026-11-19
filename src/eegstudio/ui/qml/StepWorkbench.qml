import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// The preprocessing steps as a palette (include / leave out each step or part of a step), and the selected step's parameters with the
// step-by-step actions: preview against the step before, confirm. Used on page ② (wide) and in the viewer's drawer (compact).
Column {
    id: wb
    property bool compact: false
    property bool showChecks: true
    property bool showAdvanced: false
    readonly property int idx: { for (var i = 0; i < prep.cards.length; i++) if (prep.cards[i].name === prep.selected) return i; return 0 }
    readonly property var card: prep.cards.length > 0 ? prep.cards[idx] : null
    spacing: 8

    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }

    // one step in the palette: the box includes it / leaves it out, the name selects it
    component Chip: Rectangle {
        id: chip
        property var c
        readonly property bool sel: prep.selected === c.name
        readonly property bool some: c.hasSwitch && c.enabled && c.parts.length > 1 && c.parts.some(function (q) { return !q.on })
        height: 28; width: chipRow.width + 18; radius: 14
        color: sel ? "white" : c.enabled ? "#e9eef2" : "#f1f3f5"
        border.color: sel ? "#286579" : "#c9d3db"; border.width: sel ? 2 : 1
        MouseArea { objectName: "step_" + chip.c.name; anchors.fill: parent; onClicked: prep.select(chip.c.name) }
        Row { id: chipRow; x: 9; anchors.verticalCenter: parent.verticalCenter; spacing: 6
            Rectangle { objectName: "include_" + chip.c.name; width: 16; height: 16; radius: 3; anchors.verticalCenter: parent.verticalCenter
                color: !chip.c.hasSwitch ? "#9aa7b4" : chip.c.enabled ? "#286579" : "white"; border.color: chip.c.hasSwitch ? "#286579" : "#9aa7b4"
                Text { anchors.centerIn: parent; font.pixelSize: 11; font.bold: true; color: "white"; text: !chip.c.hasSwitch ? "●" : chip.some ? "–" : chip.c.enabled ? "✓" : "" }
                MouseArea { anchors.fill: parent; anchors.margins: -3; enabled: chip.c.hasSwitch && !prep.running
                    onClicked: prep.setSwitch(chip.c.name, !chip.c.enabled) } }
            Text { anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; font.strikeout: !chip.c.enabled; color: chip.c.enabled ? "#243746" : "#9aa7b4"; text: chip.c.title }
            Text { visible: chip.c.confirmed; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; font.bold: true; color: "#2e9b5b"; text: "✓" }
        }
    }

    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"
        text: "勾选＝加入这一步，去掉勾＝跳过它（质量检测一直保留）。点名字查看和调整它的参数。" }
    Flow { objectName: "stepChips"; width: parent.width; spacing: 6
        Repeater { model: prep.cards; Chip { c: modelData } } }
    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#41546a"
        text: prep.workText + " · 已确认 " + prep.reviewed + " / " + prep.stepCount + " 步" + (prep.workActive ? " · 视图显示的是当前参数的预览" : "") }
    Rectangle { visible: prep.previewing || prep.running; width: parent.width; height: 20; color: "#fff7e0"
        Rectangle { width: parent.width * prep.progress; height: parent.height; color: "#cfe8d8" }
        Text { x: 6; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 11; color: "#243746"; text: Math.round(prep.progress * 100) + " %  " + prep.progressLabel } }
    Text { visible: prep.message !== "" && wb.compact; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#8a5a00"; text: prep.message }
    Rectangle { width: parent.width; height: 1; color: "#c9d3db" }

    // ---------------------------------------------------------------- the selected step
    Text { objectName: "cardTitle"; width: parent.width; font.pixelSize: wb.compact ? 14 : 16; font.bold: true; color: "#243746"; wrapMode: Text.WordWrap; text: wb.card ? wb.card.title : "" }
    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#5a6b7c"; text: wb.card ? wb.card.summary : "" }
    Flow { width: parent.width; spacing: 10; visible: wb.card !== null && wb.card.parts.length > 1
        Repeater { model: wb.card ? wb.card.parts : []
            CheckBox { objectName: "part_" + modelData.key; font.pixelSize: 12; text: modelData.label; checked: modelData.on; enabled: !prep.running; onToggled: prep.setPart(modelData.key, checked) } } }
    Rectangle { visible: wb.card !== null && wb.card.hasSwitch && !wb.card.enabled; width: parent.width; height: leftText.height + 8; radius: 3; color: "#eceff2"
        Text { id: leftText; x: 8; y: 4; width: parent.width - 16; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#5a6b7c"; text: "这一步已去除，处理时跳过它。点上面名字前的方框可以重新加入。" } }

    Flow { width: parent.width; spacing: 6
        CB { objectName: "previewButton"; text: prep.previewing ? "准备预览…" : "预览：与上一步对比 ▸"; enabled: !prep.previewing && !prep.running && wb.card !== null; onClicked: prep.preview(wb.card.name) }
        CB { objectName: "confirmStepButton"; enabled: wb.card !== null && !prep.previewing
            text: wb.card && wb.card.confirmed ? "再次确认此步" : wb.idx + 1 < prep.stepCount ? "确认此步，下一步 ▸" : "确认此步"
            onClicked: { var was = wb.idx; if (prep.confirmStep(wb.card.name) && was + 1 < prep.stepCount) prep.select(prep.cards[was + 1].name) } }
        CB { objectName: "stopPreview"; text: "取消"; visible: prep.previewing; onClicked: prep.cancel() }
    }
    Text { objectName: "stepConfirmText"; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: wb.card && wb.card.confirmed ? "#2e9b5b" : "#a06a00"
        text: wb.card && wb.card.confirmed ? "✓ 已由 " + wb.card.confirmedBy + " 确认（" + wb.card.confirmedAt + "）" : "未确认（这一步或它之前的参数一改，确认就失效）" }

    Text { visible: wb.showChecks && wb.card !== null && wb.card.pending > 0; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#a06a00"
        text: wb.card ? wb.card.pending + " 项人工检查等你确认（见页面最下方的“人工检查项”）" : "" }
    Repeater { model: wb.card ? wb.card.issues : []
        Rectangle { width: wb.width; height: msg.height + 8; radius: 3; color: modelData.level === "error" ? "#fbe3e6" : modelData.level === "warning" ? "#fff2d6" : "#e4eef8"
            Text { id: msg; x: 8; y: 4; width: parent.width - 16; wrapMode: Text.WordWrap; font.pixelSize: 11
                color: modelData.level === "error" ? "#a1243a" : modelData.level === "warning" ? "#8a5a00" : "#2a5a8a"
                text: (modelData.level === "error" ? "错误：" : modelData.level === "warning" ? "注意：" : "说明：") + modelData.text } } }

    Column { width: parent.width; spacing: 2; opacity: wb.card && wb.card.hasSwitch && !wb.card.enabled ? 0.45 : 1.0
        Repeater { model: wb.card ? wb.card.key : []; ParamRow { p: modelData; compact: wb.compact; enabled: !prep.running } } }
    CB { visible: wb.card !== null && wb.card.advanced.length > 0; text: wb.showAdvanced ? "▾ 高级参数" : "▸ 高级参数（" + (wb.card ? wb.card.advanced.length : 0) + "）"; onClicked: wb.showAdvanced = !wb.showAdvanced }
    Column { width: parent.width; spacing: 2; visible: wb.showAdvanced
        Repeater { model: wb.card && wb.showAdvanced ? wb.card.advanced : []; ParamRow { p: modelData; compact: wb.compact; enabled: !prep.running } } }

    // ---------------------------------------------------------------- order of the middle steps
    Rectangle { visible: !wb.compact; width: parent.width; height: 1; color: "#c9d3db" }
    Row { visible: !wb.compact; spacing: 8
        Text { anchors.verticalCenter: parent.verticalCenter; text: "步骤顺序（高级）"; font.pixelSize: 12; color: "#41546a" }
        ComboBox { objectName: "orderBox"; implicitWidth: 260; implicitHeight: 26; font.pixelSize: 11; model: prep.orderLabels; currentIndex: prep.orderIndex; onActivated: prep.setOrderIndex(currentIndex) } }
    Text { visible: !wb.compact; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "默认是旧引擎的顺序。其他顺序请先在消融台比较，ASR 必须在高通之后。" }

    // ---------------------------------------------------------------- manual checks of the stored result
    Rectangle { visible: wb.showChecks; width: parent.width; height: 1; color: "#c9d3db" }
    Text { visible: wb.showChecks; font.pixelSize: 13; font.bold: true; color: "#243746"; text: "人工检查项（对已存的处理结果）" }
    Text { visible: wb.showChecks && wb.card !== null && wb.card.items.length === 0; font.pixelSize: 12; color: "#6b7a89"; text: prep.state === "none" ? "“全部自动运行”之后在此显示检查项。" : "这一步没有检查项。" }
    Repeater { model: wb.showChecks && wb.card ? wb.card.items : []
        Rectangle { objectName: "item_" + modelData.id; width: wb.width; height: itemCol.height + 12; radius: 3; color: "white"; border.color: modelData.needs ? "#e0a020" : "#d4dde5"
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
