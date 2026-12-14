import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// one parameter of a step: the label and its editor (side by side, or the label above the editor when compact)
Item {
    id: row
    property var p
    property var be: prep  // the step backend the edits go to
    property bool compact: false
    property bool showHelp: false  // the explanation is written under the row in small text (no need to hover); the step page shows it for every parameter that has one
    readonly property string err: p.error
    readonly property bool isText: p.kind === "pairs"  // a list written as text (electrode pairs)
    // the channels of a record are buttons: a click leaves one out (red, struck through), another click puts it back
    readonly property real extraH: isText ? 44 : (p.kind === "channels" || p.kind === "candidates") && chipsLoader.item ? Math.max(0, chipsLoader.item.height - 26) : 0
    readonly property int base: compact ? 46 : 30
    readonly property real helpH: showHelp && p.help !== "" ? helpText.contentHeight + 2 : 0
    // where the small text starts: under the editor (a check box is taller than the other editors: the text would run into it)
    readonly property real helpY: Math.max(base + extraH - 2, p.kind === "bool" && chipsLoader.item ? chipsLoader.y + chipsLoader.item.height - 4 : 0)
    width: parent ? parent.width : 300
    height: helpY + 2 + helpH + (err !== "" ? 16 : 0)

    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: 26; topPadding: 2; bottomPadding: 2; leftPadding: 2; rightPadding: 2 }

    Label { x: 0; y: row.compact ? 0 : 6; width: row.compact ? row.width : 200; elide: Text.ElideRight; font.pixelSize: row.compact ? 11 : 12; color: "#243746"
        text: p.label + (p.unit ? "（" + p.unit + "）" : "")
        ToolTip.visible: tip.hovered && p.help !== ""; ToolTip.text: p.help
        HoverHandler { id: tip } }
    Loader { id: chipsLoader; x: row.compact ? 0 : 210; y: row.compact ? 18 : 2
        sourceComponent: p.kind === "bool" ? boolEdit : p.kind === "choice" ? choiceEdit : p.kind === "channels" ? channelsEdit : p.kind === "candidates" ? candidatesEdit : row.isText ? pairsEdit : numberEdit }
    // a list to tick (the sEEG step ③: the contacts listed for removal, with their share of bad time and why; ticked = removed)
    Component { id: candidatesEdit
        Column { width: row.compact ? row.width : Math.max(row.width - 215, 240); spacing: 1
            Repeater { model: row.p.rows || []
                CheckBox { objectName: "cand_" + modelData.name; width: parent.width; implicitHeight: 22; topPadding: 0; bottomPadding: 0; font.pixelSize: 11
                    text: modelData.text; checked: modelData.removed; onToggled: { var r = row, k = r.p.key, n = modelData.name; r.be.toggleChannel(k, n) } } }  // (the list is rebuilt by the click)
            Text { visible: (row.p.rows || []).length === 0; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                text: "评估没有建议剔除的触点，你也还没勾（先运行质量评估；也可以在右边的触点表里选中触点后“勾选剔除”）" } } }
    Component { id: channelsEdit
        Column { width: row.compact ? row.width : Math.max(row.width - 215, 240); spacing: 3
            Flow { objectName: "channelChips_" + row.p.key; width: parent.width; spacing: 4
                Repeater { model: row.p.options
                    Button { id: chan; objectName: "chan_" + modelData; property bool off: row.p.chosen.indexOf(modelData) >= 0
                        text: modelData; font.pixelSize: 11; implicitHeight: 24; topPadding: 1; bottomPadding: 1; leftPadding: 7; rightPadding: 7
                        contentItem: Text { text: chan.text; font.pixelSize: 11; font.strikeout: chan.off; color: chan.off ? "white" : "#243746"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
                        background: Rectangle { radius: 3; color: chan.off ? "#d0364a" : chan.hovered ? "#dfe8ee" : "#eef2f5"; border.color: chan.off ? "#8a1c2c" : "#c9d3db" }
                        onClicked: row.be.toggleChannel(row.p.key, modelData) } } }
            Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                text: row.p.chosen.length === 0 ? "点一下通道＝不让它进入下一步；全部进入时不用点" : "红色划掉的不进入下一步：" + row.p.chosen.join("、") + "（再点一下恢复）" } } }
    Component { id: boolEdit
        CheckBox { objectName: "param_" + row.p.key; checked: row.p.value; onToggled: row.be.setParam(row.p.key, checked) } }
    Component { id: choiceEdit
        ComboBox { objectName: "param_" + row.p.key; implicitWidth: row.compact ? Math.min(row.width, 220) : 190; implicitHeight: 26; font.pixelSize: 12; model: row.p.choiceLabels; currentIndex: row.p.currentIndex
            onActivated: row.be.setParam(row.p.key, row.p.choices[currentIndex]) } }
    // a list of electrode pairs as text ("Fp1-F3, F3-C3"): applied when the field is left or Ctrl+Enter is pressed
    Component { id: pairsEdit
        ScrollView { width: row.compact ? row.width : Math.max(row.width - 215, 240); height: 40
            TextArea { id: pairsText; objectName: "param_" + row.p.key; font.pixelSize: 12; wrapMode: TextArea.Wrap; selectByMouse: true; text: row.p.value
                placeholderText: row.p.kind === "channels" ? "C3, T3 …（留空＝全部进入）" : "Fp1-F3, F3-C3 …"
                background: Rectangle { color: "white"; border.color: row.err !== "" ? "#d0364a" : "#9fb0bf"; radius: 2 }
                onEditingFinished: { var r = row, k = r.p.key; r.be.setParam(k, text); if (r && r.p) text = r.p.value }
                Keys.onPressed: (e) => { if ((e.key === Qt.Key_Return || e.key === Qt.Key_Enter) && (e.modifiers & Qt.ControlModifier)) { row.be.setParam(row.p.key, text); e.accepted = true } } } } }
    Component { id: numberEdit
        Row { spacing: 4
            CB { text: "−"; onClicked: row.be.setParam(row.p.key, row.p.value - row.p.step) }
            TextField { id: tf; objectName: "param_" + row.p.key; width: row.compact ? 90 : 80; height: 26; font.pixelSize: 12; topPadding: 2; bottomPadding: 2; horizontalAlignment: Text.AlignHCenter
                text: Number(row.p.value).toString(); selectByMouse: true
                background: Rectangle { color: "white"; border.color: row.err !== "" ? "#d0364a" : "#9fb0bf"; radius: 2 }
                onEditingFinished: { var r = row, k = r.p.key; r.be.setParam(k, text); if (r && r.p) text = Number(r.p.value).toString() } }  // (the rows are rebuilt by the edit: this one may be gone)
            CB { text: "＋"; onClicked: row.be.setParam(row.p.key, row.p.value + row.p.step) } } }
    Text { id: helpText; objectName: "paramHelp"; visible: row.helpH > 0; x: 0; y: row.helpY; width: row.width; font.pixelSize: 10; color: "#6b7a89"; wrapMode: Text.WordWrap; text: row.p.help }
    Text { visible: row.err !== ""; x: row.compact ? 0 : 210; y: row.helpY + 2 + row.helpH; width: row.width - (row.compact ? 0 : 210); font.pixelSize: 10; color: "#d0364a"; wrapMode: Text.WordWrap; text: row.err }
}
