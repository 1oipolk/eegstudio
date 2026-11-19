import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Shapes
import EegStudio 1.0

Rectangle {
    id: root
    color: "#ffffff"
    focus: true
    property real laneH: 14
    property real titleH: 18
    property real lanesH: laneH * 4
    property real bandH: backend.timelineInfo.records > 1 ? 13 : 0  // the strip of records and gaps (only when there is more than one record)
    property real axisH: 22 + bandH  // time ruler (+ record strip) between the title and the label lanes
    property int paneCount: (backend.mode === "single" || backend.mode === "overlay") ? 1 : 2
    property bool vertical: backend.vertical && paneCount === 2

    Component.onCompleted: backend.setTabTool(tabs.currentIndex)
    Connections { target: backend; function onLabelPicked(id) { if (backend.scope === "timeline") backend.pickMark(id); else labels.select(id) } }

    Keys.onPressed: (e) => {
        if (e.key === Qt.Key_Left) backend.panFraction(0, -0.1)
        else if (e.key === Qt.Key_Right) backend.panFraction(0, 0.1)
        else if (e.key === Qt.Key_Plus || e.key === Qt.Key_Equal) backend.zoomCentre(0, 1.25)
        else if (e.key === Qt.Key_Minus) backend.zoomCentre(0, 0.8)
        else if (e.key === Qt.Key_Home) backend.fitAll()
        else if (e.key === Qt.Key_Up && (e.modifiers & Qt.ControlModifier)) backend.resizeRows(1.2)
        else if (e.key === Qt.Key_Down && (e.modifiers & Qt.ControlModifier)) backend.resizeRows(1 / 1.2)
        else if (e.key === Qt.Key_0 && (e.modifiers & Qt.ControlModifier)) backend.fitRows()
        else if (e.key === Qt.Key_PageUp) backend.scrollPage(-1)
        else if (e.key === Qt.Key_PageDown) backend.scrollPage(1)
        else if (e.key === Qt.Key_BraceLeft) backend.nextBad(-1)
        else if (e.key === Qt.Key_BraceRight) backend.nextBad(1)
        else if (e.key === Qt.Key_Comma) labels.nextLine(-1)
        else if (e.key === Qt.Key_Period) labels.nextLine(1)
        else if (e.key === Qt.Key_BracketLeft) labels.selectNext(-1)
        else if (e.key === Qt.Key_BracketRight) labels.selectNext(1)
        else if (e.key === Qt.Key_S && !(e.modifiers & Qt.ControlModifier)) labels.flagAtCursor("start")
        else if (e.key === Qt.Key_E && !(e.modifiers & Qt.ControlModifier)) labels.flagAtCursor("end")
        else if (e.key === Qt.Key_Z && (e.modifiers & Qt.ControlModifier)) labels.undo()
        else if (e.key === Qt.Key_Y && (e.modifiers & Qt.ControlModifier)) labels.redo()
        else return
        e.accepted = true
    }

    // compact controls: the default Basic-style buttons are far too tall for a toolbar over 19+ waveforms
    component CB: Button { font.pixelSize: 12; implicitHeight: 24; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 8; rightPadding: 8 }
    component CK: CheckBox { font.pixelSize: 12; implicitHeight: 24; topPadding: 0; bottomPadding: 0; spacing: 4 }
    component CC: ComboBox { font.pixelSize: 12; implicitHeight: 24; topPadding: 0; bottomPadding: 0 }
    component CL: Label { font.pixelSize: 12 }
    component Chip: Button { id: chip; property color accent: "#286579"; checkable: true; font.pixelSize: 11; implicitHeight: 24; topPadding: 1; bottomPadding: 1; leftPadding: 8; rightPadding: 8
        implicitWidth: implicitContentWidth + leftPadding + rightPadding
        contentItem: Text { text: chip.text; font: chip.font; color: chip.checked ? "white" : "#243746"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 3; color: chip.checked ? chip.accent : chip.hovered ? "#dfe8ee" : "#eef2f5"; border.color: chip.checked ? chip.accent : "#c9d3db" } }
    component CT: TextField { font.pixelSize: 12; implicitHeight: 24; topPadding: 2; bottomPadding: 2 }

    component Pane: Item {
        id: pane
        property int index: 0
        property var info: backend.panes.length > index ? backend.panes[index] : null
        width: parent ? (root.vertical ? parent.width : parent.width / root.paneCount) : 0
        height: parent ? (root.vertical ? parent.height / root.paneCount : parent.height) : 0

        Rectangle { id: titleBar; width: parent.width; height: root.titleH; color: index === 0 ? "#dfe8ee" : "#e9e2f0"
            Row { x: 6; spacing: 4; anchors.verticalCenter: parent.verticalCenter
                Rectangle { visible: backend.mode === "overlay"; width: 9; height: 9; y: 3; color: "#286579" }
                Rectangle { visible: backend.mode === "overlay"; width: 9; height: 9; y: 3; color: "#d9822b" }
                Text { font.pixelSize: 12; color: "#243746"; text: pane.info ? pane.info.title : "" } } }

        // time axis: clock-time ruler (and, on the timeline, the strip of records and gaps). Drag = pan, wheel = zoom, click = cursor.
        Item { id: axis; objectName: "timeAxis" + pane.index; x: 54; y: root.titleH; width: parent.width - 54; height: root.axisH; clip: true
            Rectangle { anchors.fill: parent; color: "#f1f4f7" }
            Repeater { model: pane.info ? pane.info.bands : []
                Rectangle { x: modelData.f0 * axis.width; width: Math.max((modelData.f1 - modelData.f0) * axis.width, 1); y: 0; height: root.bandH
                    color: modelData.kind === "gap" ? "#ecd9b8" : index % 2 ? "#cfe3ea" : "#d9e8d4"; border.color: "#ffffff"; border.width: 1
                    Text { anchors.verticalCenter: parent.verticalCenter; x: 3; width: parent.width - 6; elide: Text.ElideRight; font.pixelSize: 10; color: "#41546a"; text: modelData.label } } }
            Repeater { model: pane.info ? pane.info.ticks : []
                Item { x: modelData.f * axis.width; y: root.bandH; height: 22
                    Rectangle { width: 1; height: modelData.major ? 9 : 5; y: 22 - height; color: "#7d8fa0" }
                    Text { x: 3; y: 1; font.pixelSize: 10; color: modelData.major ? "#243746" : "#6b7a89"; text: modelData.label } } }
            MouseArea { id: axisMouse; anchors.fill: parent; property real lastX: 0; property bool moved: false; hoverEnabled: true
                ToolTip.visible: containsMouse && !pressed; ToolTip.delay: 700; ToolTip.text: "时间轴：左右拖动平移，滚轮缩放，点击放置光标"
                onPressed: (m) => { lastX = m.x; moved = false; root.forceActiveFocus() }
                onPositionChanged: (m) => { if (!pressed) return; if (Math.abs(m.x - lastX) > 0) moved = true; backend.drag(pane.index, m.x - lastX, axis.width); lastX = m.x }
                onReleased: (m) => { if (!moved) backend.setCursorFraction(pane.index, m.x / axis.width, 0) }
                onWheel: (w) => backend.wheel(pane.index, w.angleDelta.y, w.angleDelta.x, w.pixelDelta.y, w.pixelDelta.x, true, false, false, Math.max(0, Math.min(1, w.x / axis.width))) }
        }

        // label lanes: doctor / model / manual / final
        Item { id: lanes; x: 54; y: root.titleH + root.axisH; width: parent.width - 54; height: root.lanesH; clip: true
            Repeater { model: 4
                Rectangle { y: index * root.laneH; width: lanes.width; height: root.laneH; color: index % 2 ? "#f6f8fa" : "#eef2f5" } }
            MaskItem { objectName: "laneRects_" + pane.index; anchors.fill: parent }  // many labels: drawn as rectangles
            MouseArea { anchors.fill: parent; onClicked: (m) => backend.pickLabelAt(pane.index, m.x, m.y) }  // (below the QML items of few labels: those take their own clicks)
            Repeater { model: ["医生", "模型", "人工", "最终"]
                Text { y: index * root.laneH + 1; x: 2; font.pixelSize: 10; color: "#8796a5"; text: modelData } }
            Repeater { model: pane.info ? pane.info.labels : []
                Rectangle {
                    objectName: "lab_" + modelData.id
                    x: modelData.x; y: modelData.lane * root.laneH + 1
                    width: modelData.kind === "line" ? (modelData.selected ? 4 : 2) : modelData.flag ? 5 : Math.max(modelData.w, 3); height: root.laneH - 2
                    color: modelData.color
                    opacity: modelData.status === "rejected" || modelData.status === "covered" ? 0.3 : modelData.status === "pending" || modelData.status === "uncertain" ? 0.72 : 0.95
                    border.width: modelData.kind === "line" ? 0 : modelData.selected ? 2 : modelData.status === "uncertain" ? 1 : 0; border.color: modelData.selected ? "#101820" : "#ffd24d"
                    Text { visible: modelData.kind !== "line" && parent.width > 30; anchors.verticalCenter: parent.verticalCenter; x: 3; width: parent.width - 6
                        elide: Text.ElideRight; font.pixelSize: 10; color: "white"; text: (modelData.badge === "model_auto" ? "⚙ " : "") + (modelData.glyph ? modelData.glyph + " " : "") + modelData.text }
                    Text { visible: modelData.kind === "line" && modelData.room > 26; anchors.verticalCenter: parent.verticalCenter; x: 5; width: Math.min(modelData.room - 8, 170)
                        elide: Text.ElideRight; font.pixelSize: 10; font.bold: modelData.selected; color: modelData.color; text: (modelData.glyph ? modelData.glyph + " " : "") + modelData.text }
                    MouseArea { anchors.fill: parent; anchors.margins: -2; onClicked: backend.scope === "timeline" ? backend.pickMark(modelData.id) : labels.select(modelData.id) }
                }
            }
        }

        // channel names, aligned with the rows of the plot
        Item { id: names; objectName: "namesColumn"; x: 0; y: root.titleH + root.axisH + root.lanesH; width: 54; height: parent.height - y; clip: true
            Repeater { model: pane.info ? pane.info.rows : []
                Text { y: modelData.y - height / 2; x: 2; width: 50; elide: Text.ElideRight; font.pixelSize: 10; color: "#41546a"; text: modelData.name }
            }
            // quick row height: drag up/down on the channel names (down = taller), double click = fit all rows
            MouseArea { id: namesDrag; anchors.fill: parent; anchors.rightMargin: 6; property real lastY: 0; cursorShape: Qt.SizeVerCursor
                ToolTip.visible: containsMouse && !pressed; ToolTip.delay: 600; ToolTip.text: "上下拖动：调行高；双击：自适应（Ctrl+↑/↓、Ctrl+Shift+滚轮同样）"; hoverEnabled: true
                onPressed: (m) => { lastY = m.y }
                onPositionChanged: (m) => { if (!pressed) return; backend.resizeRows(Math.exp((m.y - lastY) * 0.01)); lastY = m.y }
                onDoubleClicked: backend.fitRows() }
        }

        // scroll bar of the rows (only when there are more rows than fit)
        Rectangle { id: vbar; visible: backend.scroll.visible === true; x: 49; y: root.titleH + root.axisH + root.lanesH; width: 5; height: parent.height - y; color: "#e3e9ee"
            Rectangle { id: thumb; width: parent.width; radius: 2; color: "#7d8fa0"; height: Math.max(20, parent.height * backend.scroll.size); y: parent.height * backend.scroll.pos }
            MouseArea { anchors.fill: parent; anchors.margins: -4
                onPressed: (m) => backend.setScrollFraction((m.y - thumb.height / 2) / Math.max(1, vbar.height - thumb.height))
                onPositionChanged: (m) => { if (pressed) backend.setScrollFraction((m.y - thumb.height / 2) / Math.max(1, vbar.height - thumb.height)) } } }

        Item { id: plot; x: 54; y: root.titleH + root.axisH + root.lanesH; width: parent.width - 54; height: parent.height - y; clip: true
            // quality masks (below the traces): one scene-graph item per pane, however many there are
            MaskItem { objectName: "masks_" + pane.index; anchors.fill: parent }
            MaskItem { objectName: "lineRects_" + pane.index; anchors.fill: parent; z: 5 }  // many labels: the lines through the traces
            WaveItem { objectName: "wave_" + pane.index + "_0"; anchors.fill: parent }
            WaveItem { objectName: "wave_" + pane.index + "_1"; anchors.fill: parent; opacity: 0.8 }
            // label spans tinted over all channels, with an edge line at each end
            Repeater { model: pane.info ? pane.info.labels : []
                Item { visible: modelData.through !== false; x: modelData.x; width: Math.max(modelData.w, 1); height: plot.height
                    Rectangle { anchors.fill: parent; visible: !modelData.flag; color: modelData.color; opacity: modelData.selected ? 0.18 : modelData.status === "rejected" || modelData.status === "covered" ? 0.03 : 0.08 }
                    // the two edges of a span the person marked: the start line red, the end line blue (as flags are)
                    Rectangle { x: modelData.kind === "line" && modelData.selected ? -1 : 0; width: modelData.kind === "line" && modelData.selected ? 3 : modelData.track === "manual" && !modelData.flag ? 2 : 1; height: parent.height
                        color: modelData.track === "manual" && modelData.kind === "span" ? "#d0364a" : modelData.color
                        opacity: modelData.kind === "line" ? (modelData.selected ? 0.95 : 0.6) : 0.7 }
                    Rectangle { x: parent.width - (modelData.track === "manual" ? 2 : 1); visible: !modelData.flag; width: modelData.track === "manual" ? 2 : 1; height: parent.height
                        color: modelData.track === "manual" && modelData.kind === "span" ? "#1f6fe0" : modelData.color; opacity: 0.7 }
                }
            }
            // edge handles of the selected editable block (manual draft / final event); the MouseArea below moves them (a press near an edge grabs it)
            Repeater { model: pane.info ? pane.info.labels : []
                Item { visible: modelData.selected && modelData.editable; z: 20; x: modelData.x; width: Math.max(modelData.w, 1); height: plot.height
                    Rectangle { objectName: "handle_start"; x: -3; width: 6; height: parent.height; color: "#101820"; opacity: 0.28; visible: modelData.kind !== "end" }
                    Rectangle { objectName: "handle_end"; x: parent.width - 3; width: 6; height: parent.height; color: "#101820"; opacity: 0.28; visible: !modelData.flag }
                }
            }
            // region selection (analysis tool)
            Rectangle { visible: pane.info && pane.info.sel.length === 2; x: visible ? pane.info.sel[0] : 0; width: visible ? pane.info.sel[1] - pane.info.sel[0] : 0
                height: plot.height; color: "#188c91"; opacity: 0.18; border.color: "#188c91"; border.width: 1 }
            // cursor
            Rectangle { visible: pane.info && pane.info.cursorX >= 0; x: visible ? pane.info.cursorX : 0; width: 1; height: plot.height; color: "#167e83" }
            Rectangle { visible: pane.info && pane.info.notice !== ""; anchors.fill: parent; color: "#f4f7f9"; opacity: 0.92
                Text { anchors.centerIn: parent; width: parent.width - 40; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap
                    font.pixelSize: 13; color: "#5a6b7c"; text: pane.info ? pane.info.notice : "" } }

            HoverHandler { id: hover }
            WheelHandler {
                orientation: Qt.Vertical
                onWheel: (e) => backend.wheel(pane.index, e.angleDelta.y, e.angleDelta.x, e.pixelDelta.y, e.pixelDelta.x,
                    (e.modifiers & Qt.ControlModifier) !== 0, (e.modifiers & Qt.ShiftModifier) !== 0, (e.modifiers & Qt.AltModifier) !== 0,
                    Math.max(0, Math.min(1, hover.point.position.x / plot.width)))
            }
            WheelHandler {
                orientation: Qt.Horizontal
                onWheel: (e) => backend.wheel(pane.index, e.angleDelta.y, e.angleDelta.x, e.pixelDelta.y, e.pixelDelta.x,
                    (e.modifiers & Qt.ControlModifier) !== 0, (e.modifiers & Qt.ShiftModifier) !== 0, (e.modifiers & Qt.AltModifier) !== 0,
                    Math.max(0, Math.min(1, hover.point.position.x / plot.width)))
            }
            MouseArea { id: ma; anchors.fill: parent; acceptedButtons: Qt.LeftButton
                property real lastX: 0
                property real pressX: 0
                property bool moved: false
                property bool panning: false
                property string edge: ""
                function edgeAt(x) {  // the selected editable block's edge within 6 px of x
                    var labs = pane.info ? pane.info.labels : []
                    for (var i = 0; i < labs.length; i++) {
                        var l = labs[i]
                        if (!l.selected || !l.editable) continue
                        if (!l.flag && Math.abs(x - (l.x + l.w)) <= 6) return "end"
                        if (l.kind !== "end" && Math.abs(x - l.x) <= 6) return "start"
                        if (l.kind === "end" && Math.abs(x - l.x) <= 6) return "end"
                    }
                    return ""
                }
                onPressed: (m) => { lastX = m.x; pressX = m.x; moved = false; panning = backend.tool === "browse" || backend.tool === "lines" || (m.modifiers & Qt.ShiftModifier) !== 0
                    edge = (backend.tool === "browse" || backend.tool === "annotate" || backend.tool === "lines") ? edgeAt(m.x) : ""; root.forceActiveFocus() }
                onPositionChanged: (m) => {
                    if (pressed && edge !== "") { labels.dragBoundary(edge, m.x - lastX, plot.width, pane.index); lastX = m.x; moved = true; return }
                    if (!pressed) return
                    if (Math.abs(m.x - pressX) > 3) moved = true
                    if (panning) { backend.drag(pane.index, m.x - lastX, plot.width); lastX = m.x }
                    else backend.setSelectionFraction(pane.index, Math.max(0, Math.min(pressX, m.x)) / plot.width, Math.min(plot.width, Math.max(pressX, m.x)) / plot.width)
                }
                onReleased: (m) => { if (edge !== "") { edge = ""; return }
                    if (!moved) { backend.setCursorFraction(pane.index, m.x / plot.width, 0); if (backend.tool === "lines") labels.markLine() }
                    else if (panning) return
                    else if (backend.tool === "analysis") analysis.run()
                    else if (backend.tool === "annotate") labels.draftFromSelection() }
            }
            PinchHandler { id: pinch; target: null
                property real prev: 1
                onActiveChanged: if (active) prev = 1
                onActiveScaleChanged: { backend.pinch(pane.index, activeScale / prev, Math.max(0, Math.min(1, centroid.position.x / plot.width))); prev = activeScale }
            }
        }
    }

    ColumnLayout {
        anchors.fill: parent
        spacing: 0

        Rectangle { Layout.fillWidth: true; height: 24; color: "#243746"
            Text { anchors.verticalCenter: parent.verticalCenter; x: 8; width: parent.width - 16; elide: Text.ElideRight; font.pixelSize: 12; color: "white"; text: backend.status } }

        // ---- the toolbar: what is needed all the time; everything else is under "更多"
        Flow { Layout.fillWidth: true; Layout.margins: 3; spacing: 4
            CC { objectName: "layoutBox"; implicitWidth: 104; model: ["单窗", "左右分屏", "上下分屏", "叠加", "差值 A−B"]
                currentIndex: backend.mode === "single" ? 0 : backend.mode === "overlay" ? 3 : backend.mode === "diff" ? 4 : backend.vertical ? 2 : 1
                onActivated: (i) => { if (i === 0) backend.setMode("single"); else if (i === 1) { backend.setVertical(false); backend.setMode("split") } else if (i === 2) { backend.setVertical(true); backend.setMode("split") }
                    else if (i === 3) backend.setMode("overlay"); else backend.setMode("diff") } }
            Chip { objectName: "scopeTimeline"; text: timeline.busy ? "载入中…" : "全部记录"; checked: backend.scope === "timeline"; enabled: !timeline.busy
                ToolTip.visible: hovered; ToolTip.delay: 600; ToolTip.text: "这个工作文件夹里的所有记录按时间排成一条（只看；判读、分析在“当前记录”里做）"
                onClicked: { if (backend.scope !== "timeline") timeline.enter(); else checked = true } }
            Chip { objectName: "scopeRecord"; text: "当前记录"; checked: backend.scope === "record"
                onClicked: { if (backend.scope === "timeline") timeline.leaveToRecord(); else checked = true } }
            CB { objectName: "prevRecord"; visible: backend.scope === "timeline"; text: "◀ 记录"; ToolTip.visible: hovered; ToolTip.text: "上一个记录"; onClicked: backend.jumpRecord(-1) }
            CB { objectName: "nextRecord"; visible: backend.scope === "timeline"; text: "记录 ▶"; ToolTip.visible: hovered; ToolTip.text: "下一个记录"; onClicked: backend.jumpRecord(1) }
            CT { id: clockField; objectName: "clockField"; implicitWidth: 150; placeholderText: "跳到 时:分:秒 / 月-日 时:分"; selectByMouse: true; onAccepted: backend.jumpClock(text) }
            CB { objectName: "clockGo"; text: "跳转"; onClicked: backend.jumpClock(clockField.text) }
            CL { objectName: "toolHint"; text: backend.toolHint; color: "#286579"; font.pixelSize: 11 }
            CB { text: "全程"; onClicked: backend.fitAll() }
            CB { objectName: "moreButton"; text: "更多 ▾"; onClicked: moreMenu.open() }
            CB { text: "取消"; visible: timeline.busy; onClicked: timeline.cancel() }
            CL { visible: timeline.busy; text: Math.round(timeline.progress * 100) + " %  " + timeline.progressLabel; color: "#8a5a00" }
        }
        Text { visible: timeline.message !== "" && !timeline.busy && backend.scope === "timeline"; Layout.fillWidth: true; Layout.leftMargin: 6; Layout.rightMargin: 6; elide: Text.ElideRight; font.pixelSize: 10; color: "#6b7a89"; text: timeline.message }
        // the stages of the processing: A (and B when two are compared); a stage that has not been worked out yet is locked
        Flow { Layout.fillWidth: true; Layout.leftMargin: 3; Layout.rightMargin: 3; spacing: 4
            CL { text: backend.mode === "single" ? "阶段" : "A"; color: "#286579"; font.bold: true }
            Repeater { model: backend.steps
                Chip { objectName: "stageA_" + modelData.key; text: modelData.short; accent: "#286579"; checked: backend.paneKeys[0] === modelData.key
                    enabled: backend.lockedStages.indexOf(modelData.key) < 0; opacity: enabled ? 1.0 : 0.4
                    ToolTip.visible: !enabled && hovered; ToolTip.text: "还没处理：先确认前面的步骤，或在预处理里点“预览”"
                    onClicked: backend.setStep(0, modelData.key) } }
        }
        Flow { Layout.fillWidth: true; Layout.leftMargin: 3; Layout.rightMargin: 3; spacing: 4; visible: backend.mode !== "single"
            CL { text: "B"; color: "#d9822b"; font.bold: true }
            Repeater { model: backend.steps
                Chip { objectName: "stageB_" + modelData.key; text: modelData.short; accent: "#d9822b"; checked: backend.paneKeys[1] === modelData.key
                    enabled: backend.lockedStages.indexOf(modelData.key) < 0; opacity: enabled ? 1.0 : 0.4
                    ToolTip.visible: !enabled && hovered; ToolTip.text: "还没处理：先确认前面的步骤，或在预处理里点“预览”"
                    onClicked: backend.setStep(1, modelData.key) } }
            CB { text: "对比上一步"; onClicked: backend.compareWithPrevious(backend.paneKeys[1]) }
        }

        // ---- less used: display options
        Popup { id: moreMenu; objectName: "moreMenu"; parent: Overlay.overlay; x: Math.max(4, root.width - 380); y: 70; width: 370; padding: 10; modal: false; focus: true
            closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
            background: Rectangle { color: "#fbfcfd"; border.color: "#9fb0bf"; radius: 4 }
            contentItem: Column { spacing: 6
                Text { text: "显示选项"; font.pixelSize: 13; font.bold: true; color: "#243746" }
                Flow { width: parent.width; spacing: 6
                    CL { text: "导联"; color: "#41546a" }
                    CC { implicitWidth: 150; model: backend.montageNames; currentIndex: backend.montageIndex; onActivated: backend.setMontage(currentText) }
                    CL { text: "显示滤波"; color: "#41546a" }
                    CC { implicitWidth: 150; model: backend.filterNames; onActivated: backend.setFilterPreset(currentText) } }
                Flow { width: parent.width; spacing: 6
                    CL { text: "坏段"; color: "#41546a" }
                    CC { implicitWidth: 80; model: backend.badDisplayNames; onActivated: backend.setBadDisplay(currentText) }
                    CK { text: "显示掩码"; checked: true; onToggled: backend.setShowMasks(checked) }
                    CK { text: "自动增益"; checked: true; onToggled: backend.setGainMode(checked ? "auto" : "fixed") } }
                Flow { width: parent.width; spacing: 6
                    CL { text: "行高"; color: "#41546a" }
                    CB { objectName: "rowsThinner"; text: "−"; implicitWidth: 26; leftPadding: 2; rightPadding: 2; onClicked: backend.resizeRows(1 / 1.2) }
                    CC { objectName: "rowHeightBox"; implicitWidth: 86; model: backend.rowHeightChoices; currentIndex: Math.max(0, backend.rowHeightChoices.indexOf(backend.rowHeightLabel)); displayText: backend.rowHeightLabel; onActivated: backend.setRowHeight(currentText) }
                    CB { objectName: "rowsTaller"; text: "＋"; implicitWidth: 26; leftPadding: 2; rightPadding: 2; onClicked: backend.resizeRows(1.2) }
                    Text { text: "（通道名上下拖动、Ctrl+↑/↓ 也行）"; font.pixelSize: 10; color: "#6b7a89"; anchors.verticalCenter: parent.verticalCenter } }
                Flow { width: parent.width; spacing: 8; visible: root.paneCount === 2
                    CL { text: "两个窗口联动"; color: "#41546a" }
                    CK { text: "时间"; checked: backend.links.time; onToggled: backend.setLink("time", checked) }
                    CK { text: "光标"; checked: backend.links.cursor; onToggled: backend.setLink("cursor", checked) }
                    CK { text: "幅值"; checked: backend.links.gain; onToggled: backend.setLink("gain", checked) } }
            } }

        RowLayout { Layout.fillWidth: true; Layout.fillHeight: true; spacing: 0
            Item { id: panes; Layout.fillWidth: true; Layout.fillHeight: true
                Grid { anchors.fill: parent; columns: root.vertical ? 1 : 3
                    Pane { index: 0 }
                    Rectangle { width: root.paneCount === 2 ? (root.vertical ? parent.width : 1) : 0; height: root.paneCount === 2 ? (root.vertical ? 1 : parent.height) : 0; color: "#9fb0bf" }
                    Pane { index: 1; visible: root.paneCount === 2 }
                }
            }
            Rectangle { Layout.fillHeight: true; width: 1; color: "#c9d3db" }
            Rectangle { objectName: "drawer"; Layout.fillHeight: true; Layout.preferredWidth: 340; Layout.maximumWidth: 340; clip: true; color: "#f7f9fb"
                ColumnLayout { anchors.fill: parent; spacing: 0
                    TabBar { id: tabs; objectName: "tabs"; Layout.fillWidth: true; currentIndex: 1; onCurrentIndexChanged: backend.setTabTool(currentIndex)
                        TabButton { text: "坏道"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 44 }
                        TabButton { text: "通道"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 44 }
                        TabButton { text: "分析"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 44 }
                        TabButton { objectName: "judgeTab"; text: "判读"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 44 }
                        TabButton { objectName: "doctorTab"; text: "标记"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 44 }
                        TabButton { objectName: "tuneTab"; text: "调参"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 44 }
                        TabButton { objectName: "timelineTab"; text: "时间线"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 56 }
                    }
                    StackLayout { Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: tabs.currentIndex
                        // bad stretches
                        ColumnLayout { id: badTab; property bool showMine: false; spacing: 2
                            RowLayout { Layout.margins: 4
                                CL { text: "操作者" }
                                CT { Layout.fillWidth: true; implicitWidth: 60; placeholderText: "姓名（决定会被记录）"; text: backend.operatorName; onTextEdited: backend.operatorName = text }
                            }
                            RowLayout { Layout.margins: 4
                                CB { text: "◀ 上一个"; onClicked: backend.nextBad(-1) }
                                CB { text: "下一个 ▶"; onClicked: backend.nextBad(1) }
                                CL { text: backend.badList.length + " 段" }
                            }
                            // mark a stretch bad by hand: select a time span with the box tool, choose the channel
                            Rectangle { Layout.fillWidth: true; Layout.margins: 4; Layout.preferredHeight: manualCol.height + 10; color: "#eef3f7"; radius: 3
                                Column { id: manualCol; x: 6; y: 5; width: parent.width - 12; spacing: 4
                                    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#41546a"
                                        text: backend.selection.length === 2 ? "选区 " + backend.selection[0].toFixed(1) + "–" + backend.selection[1].toFixed(1) + " s：" : "手动标坏：点“框选”，在波形上拖出一段时间，再选通道" }
                                    Row { spacing: 4
                                        Chip { objectName: "boxArm"; text: "框选"; checked: backend.armed === "box"; onClicked: backend.setArmed("box") }
                                        CC { id: badCh; objectName: "badChannelBox"; implicitWidth: 100; model: ["所有通道"].concat(backend.channels.map(function (c) { return c.name })) }
                                        CB { objectName: "markBad"; text: "标为坏段"; enabled: backend.selection.length === 2
                                            onClicked: backend.addBadFromSelection(badCh.currentIndex === 0 ? "*" : badCh.currentText) } }
                                    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "标了以后，预览和处理都把这段当坏段（置零/插值）；“不是坏段”同理。需要重新预览或处理才生效。" }
                                    Row { spacing: 6
                                        CB { objectName: "myEdits"; text: (badTab.showMine ? "▾ " : "▸ ") + "我的修改（" + backend.overridesList.length + "）"; onClicked: badTab.showMine = !badTab.showMine } } } }
                            ListView { id: mineView; objectName: "mineView"; visible: badTab.showMine; Layout.fillWidth: true; Layout.preferredHeight: badTab.showMine ? Math.min(backend.overridesList.length, 5) * 40 + 2 : 0; clip: true; model: backend.overridesList
                                delegate: Rectangle { width: mineView.width; height: 40; color: index % 2 ? "#f7f9fb" : "#eef2f5"
                                    Rectangle { width: 4; height: parent.height; color: modelData.add ? "#d0364a" : "#2e9b5b" }
                                    Column { x: 10; y: 3
                                        Text { width: 190; elide: Text.ElideRight; font.pixelSize: 11; color: "#243746"; text: modelData.what + " · " + modelData.channel }
                                        Text { width: 190; elide: Text.ElideRight; font.pixelSize: 10; color: "#6b7a89"; text: modelData.clock + " · " + modelData.by } }
                                    CB { anchors.right: parent.right; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter; text: "撤销"; implicitWidth: 50; onClicked: backend.undoOverride(modelData.index) } } }
                            ListView { id: badView; objectName: "badView"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: backend.badList
                                delegate: Rectangle { width: badView.width; height: 46; color: index % 2 ? "#f7f9fb" : "#eef2f5"
                                    Rectangle { width: 4; height: parent.height; color: modelData.color }
                                    Column { x: 10; y: 3; spacing: 1
                                        Text { width: 170; elide: Text.ElideRight; font.pixelSize: 12; color: "#243746"; text: modelData.channel + "  " + modelData.start.toFixed(1) + "–" + modelData.end.toFixed(1) + " s" }
                                        Text { width: 170; elide: Text.ElideRight; font.pixelSize: 10; color: "#6b7a89"; text: modelData.statusName + " · " + modelData.reason }
                                    }
                                    Row { anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; spacing: 3; rightPadding: 4
                                        CB { text: "跳转"; implicitWidth: 44; onClicked: backend.jumpTo((modelData.start + modelData.end) / 2) }
                                        CB { text: "不是坏段"; implicitWidth: 62; onClicked: backend.dismissBad(modelData.id) }
                                    }
                                }
                            }
                        }
                        // channels
                        ColumnLayout { spacing: 2
                            RowLayout { Layout.margins: 4
                                CB { text: "全部显示"; leftPadding: 4; rightPadding: 4; onClicked: backend.showAllChannels() }
                                CB { text: "临床顺序"; leftPadding: 4; rightPadding: 4; onClicked: backend.setOrder("clinical") }
                                CB { text: "文件顺序"; leftPadding: 4; rightPadding: 4; onClicked: backend.setOrder("file") }
                            }
                            ListView { id: chView; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: backend.channels
                                delegate: Rectangle { width: chView.width; height: 30; color: index % 2 ? "#f7f9fb" : "#eef2f5"
                                    Row { anchors.verticalCenter: parent.verticalCenter; x: 4; spacing: 4
                                        CK { checked: !modelData.hidden; onClicked: backend.toggleHidden(modelData.name) }
                                        CL { width: 44; text: modelData.name; font.bold: modelData.solo }
                                        CB { text: "独显"; implicitWidth: 44; checkable: true; checked: modelData.solo; onClicked: backend.toggleSolo(modelData.name) }
                                        CB { text: "−"; implicitWidth: 28; onClicked: backend.scaleChannel(modelData.name, 0.8) }
                                        CB { text: "＋"; implicitWidth: 28; onClicked: backend.scaleChannel(modelData.name, 1.25) }
                                        CL { text: "×" + modelData.gain.toFixed(2); font.pixelSize: 10 }
                                    }
                                }
                            }
                        }

                        // selection analysis: PSD (A/B), spectrograms, band table
                        Flickable { id: anaFlick; objectName: "analysisTab"; clip: true; contentWidth: width; contentHeight: anaCol.height + 8
                            ScrollBar.vertical: ScrollBar { }
                            Column { id: anaCol; x: 6; y: 4; width: anaFlick.width - 16; spacing: 4
                                Flow { width: parent.width; spacing: 4
                                    CB { text: analysis.busy ? "分析中…" : "分析选区/视图"; enabled: !analysis.busy; onClicked: analysis.run() }
                                    CC { implicitWidth: 128; model: analysis.channelNames; onActivated: { analysis.setChannel(currentText); analysis.run() } }
                                    CL { text: "窗" }
                                    CC { implicitWidth: 72; model: analysis.windowChoices; currentIndex: 1; onActivated: { analysis.setParam("window", currentText); analysis.run() } }
                                    CL { text: "≤Hz" }
                                    CC { implicitWidth: 78; model: analysis.fmaxChoices; currentIndex: 1; onActivated: { analysis.setParam("fmax", currentText); analysis.run() } }
                                }
                                Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#41546a"; text: analysis.message }
                                Item { id: psdBox; width: parent.width; height: analysis.data.sides ? 170 : 0; visible: height > 0
                                    Rectangle { id: psdFrame; x: 30; y: 4; width: parent.width - 36; height: 140; color: "white"; border.color: "#c9d3db"
                                        Repeater { model: analysis.data.yTicks ? analysis.data.yTicks : []
                                            Item { y: psdFrame.height * (1 - modelData.f); width: psdFrame.width
                                                Rectangle { width: parent.width; height: 1; color: "#eef2f5" }
                                                Text { x: -28; y: -7; width: 26; horizontalAlignment: Text.AlignRight; font.pixelSize: 9; color: "#6b7a89"; text: modelData.v.toFixed(0) } } }
                                        Repeater { model: analysis.data.xTicks ? analysis.data.xTicks : []
                                            Item { x: psdFrame.width * modelData.f
                                                Rectangle { width: 1; height: psdFrame.height; color: "#eef2f5" }
                                                Text { y: psdFrame.height + 1; x: -8; font.pixelSize: 9; color: "#6b7a89"; text: modelData.v.toFixed(0) } } }
                                        Repeater { model: analysis.data.sides ? analysis.data.sides : []
                                            Shape { anchors.fill: parent
                                                ShapePath { strokeColor: modelData.color; strokeWidth: 1.5; fillColor: "transparent"
                                                    PathPolyline { path: modelData.points.map(p => Qt.point(p.x * psdFrame.width, (1 - p.y) * psdFrame.height)) } } } }
                                    }
                                    Text { x: 30; y: 154; font.pixelSize: 9; color: "#6b7a89"; text: "Hz  ·  " + (analysis.data.unit ? analysis.data.unit : "") }
                                }
                                Repeater { model: analysis.data.sides ? analysis.data.sides : []
                                    Column { width: anaCol.width; spacing: 1
                                        Row { spacing: 4
                                            Rectangle { width: 10; height: 10; y: 2; color: modelData.color }
                                            Text { font.pixelSize: 11; color: "#243746"; text: modelData.label + " · " + modelData.rows + " 通道 · 时频图（" + modelData.specRange[0].toFixed(0) + "…" + modelData.specRange[1].toFixed(0) + " dB）" } }
                                        Image { width: parent.width; height: 90; fillMode: Image.Stretch; smooth: false; cache: false; source: modelData.specSource }
                                    } }
                                Rectangle { width: parent.width; height: analysis.data.table ? (analysis.data.table.length + 1) * 20 : 0; visible: height > 0; color: "#f7f9fb"; border.color: "#c9d3db"
                                    Column { anchors.fill: parent
                                        Row { height: 20; Text { width: 92; x: 4; text: "指标"; font.pixelSize: 11; font.bold: true }
                                            Text { width: 58; text: "A"; font.pixelSize: 11; font.bold: true }
                                            Text { width: 58; text: analysis.data.two ? "B" : ""; font.pixelSize: 11; font.bold: true }
                                            Text { width: 58; text: analysis.data.two ? "B−A" : ""; font.pixelSize: 11; font.bold: true } }
                                        Repeater { model: analysis.data.table ? analysis.data.table : []
                                            Row { height: 20; Text { width: 92; x: 4; text: modelData.name; font.pixelSize: 11; color: "#243746" }
                                                Text { width: 58; text: modelData.a; font.pixelSize: 11 }
                                                Text { width: 58; text: modelData.b; font.pixelSize: 11 }
                                                Text { width: 58; text: modelData.delta; font.pixelSize: 11; color: "#a0522d" } } }
                                    } }
                                Text { visible: analysis.data.table !== undefined; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                                    text: "频带功率为 dB（re 1 µV²）；RMS 为 µV；工频占比 = 50 Hz 及倍频带内功率 / 1 Hz 以上总功率。分析用各信号源原样的数据（含当前导联），不含显示滤波。" }
                                Repeater { model: analysis.data.notes ? analysis.data.notes : []
                                    Text { width: anaCol.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#a0522d"; text: modelData } }
                                CB { text: analysis.overviewProgress >= 0 ? "频谱概览计算中 " + Math.round(analysis.overviewProgress * 100) + " %（点击取消）" : "计算全程频谱概览"
                                    onClicked: analysis.overviewProgress >= 0 ? analysis.cancelOverview() : analysis.runOverview() }
                                Text { visible: analysis.overviewInfo !== ""; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: analysis.overviewInfo }
                                // quick ICA of the selection: for looking only
                                Rectangle { width: parent.width; height: 1; color: "#c9d3db" }
                                Text { font.pixelSize: 12; font.bold: true; color: "#243746"; text: "ICA（简易，回顾性：仅显示、不保存）" }
                                Flow { width: parent.width; spacing: 4
                                    CB { objectName: "icaFit"; text: analysis.ica.busy ? "拟合中…" : "对选区做 ICA"; enabled: !analysis.ica.busy; onClicked: analysis.fitIca() }
                                    CB { objectName: "icaShowComponents"; text: "看成分"; visible: analysis.ica.fitted; onClicked: analysis.showIca("components") }
                                    CB { objectName: "icaShowClean"; text: "看去除后"; visible: analysis.ica.fitted; onClicked: analysis.showIca("clean") }
                                    CB { text: "回到原样"; visible: analysis.ica.fitted; onClicked: analysis.showIca("recorded") }
                                    CB { text: "丢弃"; visible: analysis.ica.fitted; onClicked: analysis.clearIca() }
                                }
                                Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: analysis.ica.message }
                                Repeater { model: analysis.ica.comps ? analysis.ica.comps : []
                                    Rectangle { objectName: "ic_" + modelData.index; width: anaCol.width; height: 54; color: modelData.removed ? "#fbe9e7" : "#f7f9fb"; border.color: "#d4dde5"; radius: 3
                                        Image { x: 4; y: 5; width: 44; height: 44; smooth: true; cache: false; source: modelData.topo }
                                        Text { x: 54; y: 4; font.pixelSize: 12; font.bold: true; color: modelData.hint === "脑电样" ? "#243746" : "#a0522d"; text: modelData.name + " · " + modelData.hint }
                                        Text { x: 54; y: 21; width: parent.width - 120; elide: Text.ElideRight; font.pixelSize: 10; color: "#5a6b7c"; text: "方差 " + modelData.variance + " % · 峰度 " + modelData.kurtosis }
                                        Text { x: 54; y: 35; width: parent.width - 120; elide: Text.ElideRight; font.pixelSize: 9; color: "#8796a5"; text: modelData.detail }
                                        CK { objectName: "icRemove_" + modelData.index; x: parent.width - 66; y: 14; text: "去除"; checked: modelData.removed
                                            onToggled: { analysis.toggleIcaComponent(modelData.index); checked = Qt.binding(function() { return modelData.removed }) } } } }
                                Text { visible: analysis.ica.fitted === true; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#8a5a00"
                                    text: "提示：“疑似…”只是按头皮分布和频谱做的粗略提示，请对照波形自己判断。ICA 用了整段选区（包括“未来”的数据），所以只能用来辅助看波形和标签，不会写进任何结果。" }
                            }
                        }

                        // labelling and adjudication
                        Flickable { id: judgeFlick; objectName: "judgeFlick"; clip: true; contentWidth: width; contentHeight: judgeCol.height + 10
                            ScrollBar.vertical: ScrollBar { }
                            Column { id: judgeCol; x: 6; y: 4; width: judgeFlick.width - 16; spacing: 5
                                // two different ways to mark on the waveform (both off until chosen: a drag then moves the time)
                                Rectangle { width: parent.width; height: markCol.height + 10; color: "#eef3f7"; radius: 3
                                    Column { id: markCol; x: 6; y: 5; width: parent.width - 12; spacing: 4
                                        Row { spacing: 6
                                            CL { text: "在波形上标注"; anchors.verticalCenter: parent.verticalCenter; font.bold: true; color: "#243746" }
                                            Chip { objectName: "armBox"; text: "框选一段"; checked: backend.armed === "box"; onClicked: backend.setArmed("box") }
                                            Chip { objectName: "armLines"; text: "标开始/结束线"; checked: backend.armed === "lines"; accent: "#d0364a"; onClicked: backend.setArmed("lines") } }
                                        Row { spacing: 6; visible: backend.armed === "lines"
                                            Rectangle { width: 10; height: 10; y: 4; color: "#d0364a" }
                                            CL { text: "开始线 ▶"; font.pixelSize: 11 }
                                            Rectangle { width: 10; height: 10; y: 4; color: "#1f6fe0" }
                                            CL { text: "结束线 ◀"; font.pixelSize: 11 }
                                            CB { objectName: "markStart"; text: "光标处标开始 (S)"; onClicked: labels.flagAtCursor("start") }
                                            CB { objectName: "markEnd"; text: "标结束 (E)"; onClicked: labels.flagAtCursor("end") } }
                                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                                            text: backend.armed === "lines" ? "单击波形：先放开始线，再单击放结束线，两条线成一段草稿；之后可拖线的边缘调整。" : backend.armed === "box" ? "在波形上拖动框出一段，直接成为草稿。" : "两种标法：框选一段（拖动），或标开始线/结束线（单击）。选一种后才会改变拖动的含义。" } } }
                                Flow { width: parent.width; spacing: 4
                                    CB { objectName: "undoButton"; text: "↶ 撤销"; enabled: labels.canUndo; onClicked: labels.undo() }
                                    CB { text: "↷ 重做"; enabled: labels.canRedo; onClicked: labels.redo() }
                                    CK { objectName: "blindBox"; text: "盲评（隐藏模型）"; checked: labels.blind; onToggled: { labels.setBlind(checked); checked = Qt.binding(function() { return labels.blind }) } }
                                }
                                Rectangle { width: parent.width; height: statusText.height + 8; color: labels.status.indexOf("无发作") === 0 ? "#e1f2e7" : labels.status.indexOf("有发作") === 0 ? "#e1ecf8" : "#fff2d6"; radius: 3
                                    Text { id: statusText; objectName: "seizureStatus"; x: 6; y: 4; width: parent.width - 12; wrapMode: Text.WordWrap; font.pixelSize: 12; color: "#243746"; text: "本记录：" + labels.status + " · 待判读 " + labels.pending } }
                                CK { objectName: "reviewBox"; text: "审阅完成（我已看完整条记录）"; checked: labels.reviewComplete; onToggled: { labels.setReviewComplete(checked); checked = Qt.binding(function() { return labels.reviewComplete }) } }
                                Text { visible: labels.message !== ""; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#a0522d"; text: labels.message }
                                // inspector
                                Rectangle { visible: labels.selected.id !== undefined; width: parent.width; height: inspCol.height + 12; color: "#f7f9fb"; border.color: "#c9d3db"; radius: 3
                                    Column { id: inspCol; x: 6; y: 6; width: parent.width - 12; spacing: 4
                                        property string key: labels.selected.id + "|" + labels.selected.startText + "|" + labels.selected.endText
                                        onKeyChanged: { startField.text = labels.selected.startText ? labels.selected.startText : ""; endField.text = labels.selected.endText ? labels.selected.endText : "" }
                                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 12; font.bold: true; color: "#243746"
                                            text: (labels.selected.trackName ? labels.selected.trackName : "") + (labels.selected.categoryName ? " · " + labels.selected.categoryName : "") + " · " + (labels.selected.statusText ? labels.selected.statusText : "") + (labels.selected.badge === "model_auto" ? " · ⚙ 模型自动" : "") }
                                        Text { visible: labels.selected.text !== ""; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#5a6b7c"; text: labels.selected.text ? labels.selected.text : "" }
                                        Row { spacing: 4
                                            CL { text: "起"; anchors.verticalCenter: parent.verticalCenter }
                                            CT { id: startField; objectName: "startField"; width: 92; selectByMouse: true }
                                            CL { text: "止"; anchors.verticalCenter: parent.verticalCenter }
                                            CT { id: endField; objectName: "endField"; width: 92; selectByMouse: true } }
                                        CT { id: noteField; objectName: "noteField"; width: parent.width; placeholderText: "备注（可选）"; selectByMouse: true }
                                        Flow { width: parent.width; spacing: 4
                                            CB { objectName: "acceptButton"; text: "接受为最终"; visible: labels.selected.judgeable === true; enabled: labels.selected.status !== "accepted" && labels.selected.status !== "covered"; onClicked: labels.accept(startField.text, endField.text, noteField.text) }
                                            CB { objectName: "rejectButton"; text: "拒绝"; visible: labels.selected.judgeable === true; enabled: labels.selected.status !== "accepted"; onClicked: labels.reject(noteField.text) }
                                            CB { text: "不确定"; visible: labels.selected.judgeable === true; enabled: labels.selected.status !== "accepted"; onClicked: labels.markUncertain(noteField.text) }
                                            CB { text: "恢复待判读"; visible: labels.selected.judgeable === true && (labels.selected.status === "rejected" || labels.selected.status === "uncertain" || labels.selected.status === "accepted"); onClicked: labels.resetSelected() }
                                            CB { objectName: "saveBounds"; text: "保存边界"; visible: labels.selected.editable === true; onClicked: labels.editSelected(startField.text, endField.text) }
                                            CB { text: "起=游标"; visible: labels.selected.editable === true; onClicked: labels.setBoundaryToCursor("start") }
                                            CB { text: "止=游标"; visible: labels.selected.editable === true; onClicked: labels.setBoundaryToCursor("end") }
                                            CB { text: "起 −0.5s"; visible: labels.selected.editable === true; onClicked: labels.nudge("start", -0.5) }
                                            CB { text: "起 +0.5s"; visible: labels.selected.editable === true; onClicked: labels.nudge("start", 0.5) }
                                            CB { text: "止 −0.5s"; visible: labels.selected.editable === true; onClicked: labels.nudge("end", -0.5) }
                                            CB { text: "止 +0.5s"; visible: labels.selected.editable === true; onClicked: labels.nudge("end", 0.5) }
                                            CB { objectName: "pairButton"; text: "与下一个终点配对"; visible: labels.selected.kind === "start" && labels.selected.judgeable === true; onClicked: labels.pairWithNextEnd() }
                                            CB { text: "删除草稿"; visible: labels.selected.track === "manual"; onClicked: labels.deleteDraft() }
                                            CB { objectName: "revokeButton"; text: "撤销这条最终事件"; visible: labels.selected.track === "final"; onClicked: labels.revoke(labels.selected.id) }
                                            CB { text: "取消配对"; visible: labels.selected.track === "final" && labels.selected.kind === "span"; onClicked: labels.unpair(labels.selected.id) }
                                        } } }
                                // queue
                                Flow { width: parent.width; spacing: 4
                                    CC { objectName: "queueFilter"; implicitWidth: 76; model: labels.filterNames; onActivated: labels.setFilter(currentText) }
                                    CC { implicitWidth: 86; model: ["按时间", "按分数"]; onActivated: labels.setSort(currentIndex === 1 ? "score" : "time") }
                                    CB { objectName: "prevPending"; text: "◀ [" ; onClicked: labels.selectNext(-1) }
                                    CB { objectName: "nextPending"; text: "] ▶"; onClicked: labels.selectNext(1) }
                                }
                                Rectangle { width: parent.width; height: 150; color: "white"; border.color: "#c9d3db"
                                    ListView { id: queueView; objectName: "queueView"; anchors.fill: parent; clip: true; model: labels.queue
                                        delegate: Rectangle { objectName: "q_" + modelData.id; width: queueView.width; height: 24; color: modelData.id === labels.selected.id ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "white"
                                            Rectangle { x: 0; width: 4; height: parent.height; color: modelData.color }
                                            Text { x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 11; color: "#243746"; width: parent.width - 12; elide: Text.ElideRight
                                                text: modelData.trackName + " " + modelData.label + (modelData.score >= 0 ? " · " + modelData.score.toFixed(2) : "") + (modelData.status === "uncertain" ? " · 不确定" : "") }
                                            MouseArea { anchors.fill: parent; onClicked: labels.jumpTo(modelData.id) } } }
                                    Text { visible: labels.queue.length === 0; anchors.centerIn: parent; font.pixelSize: 11; color: "#6b7a89"; text: "没有待判读的候选" } }
                                // finals
                                Text { font.pixelSize: 12; font.bold: true; color: "#243746"; text: "最终事件（" + labels.finals.length + "）" }
                                Repeater { model: labels.finals
                                    Rectangle { objectName: "f_" + modelData.id; width: judgeCol.width; height: 24; color: modelData.id === labels.selected.id ? "#dbe9f6" : "#eef2f5"
                                        Rectangle { width: 4; height: parent.height; color: "#1b4f9c" }
                                        Text { x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 11; color: "#243746"; width: parent.width - 12; elide: Text.ElideRight
                                            text: modelData.label + (modelData.badge === "model_auto" ? "  ⚙ 模型自动" : "") }
                                        MouseArea { anchors.fill: parent; onClicked: labels.jumpTo(modelData.id) } } }
                                // model scans
                                Rectangle { width: parent.width; height: 1; color: "#c9d3db" }
                                Text { font.pixelSize: 12; font.bold: true; color: "#243746"; text: "自动模型（只给候选，不会自动变成最终标签）" }
                                Flow { width: parent.width; spacing: 4
                                    CC { objectName: "detectorBox"; implicitWidth: 110; model: labels.detectorNames; currentIndex: Math.max(0, labels.detectorNames.indexOf(labels.detector)); onActivated: labels.setDetector(currentText) }
                                    CB { objectName: "scanAll"; text: "扫描全程"; enabled: !labels.scanning; onClicked: labels.startScan("all") }
                                    CB { objectName: "scanSel"; text: "扫描选区"; enabled: !labels.scanning; onClicked: labels.startScan("selection") }
                                    CB { text: "取消"; visible: labels.scanning; onClicked: labels.cancelScan() }
                                }
                                Rectangle { visible: labels.scanning; width: parent.width; height: 18; color: "#eef2f5"
                                    Rectangle { width: parent.width * labels.scanProgress; height: parent.height; color: "#cfe8d8" }
                                    Text { x: 4; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 10; color: "#243746"; text: Math.round(labels.scanProgress * 100) + " %  " + labels.scanLabel } }
                                Row { spacing: 6
                                    CL { text: "阈值"; anchors.verticalCenter: parent.verticalCenter }
                                    Slider { id: thrSlider; objectName: "thresholdSlider"; width: 120; from: 0.2; to: 0.99; value: labels.threshold; stepSize: 0.01; onMoved: labels.setThreshold(value) }
                                    CL { text: labels.threshold.toFixed(2); anchors.verticalCenter: parent.verticalCenter }
                                    CL { text: "最少通道"; anchors.verticalCenter: parent.verticalCenter }
                                    SpinBox { objectName: "minChannels"; from: 0; to: 22; value: labels.minChannels; implicitWidth: 70; implicitHeight: 24; font.pixelSize: 11; onValueModified: labels.setMinChannels(value) } }
                                Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: labels.scanInfo }
                                // automatic decisions (off by default)
                                Rectangle { width: parent.width; height: autoCol.height + 10; color: "#fff7e6"; border.color: "#e8d3a0"; radius: 3
                                    Column { id: autoCol; x: 6; y: 5; width: parent.width - 12; spacing: 3
                                        CK { objectName: "autoBox"; text: "允许模型自动判别（极少数情况，默认关）"; checked: labels.auto.enabled === true; onToggled: { labels.setModelAuto(checked, autoThr.value); checked = Qt.binding(function() { return labels.auto.enabled === true }) } }
                                        Row { spacing: 6
                                            CL { text: "置信阈值" ; anchors.verticalCenter: parent.verticalCenter }
                                            Slider { id: autoThr; width: 110; from: 0.5; to: 1.0; value: labels.auto.threshold ? labels.auto.threshold : 0.9; stepSize: 0.01 }
                                            CL { text: autoThr.value.toFixed(2); anchors.verticalCenter: parent.verticalCenter } }
                                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#8a5a00"; text: "开启后，分数≥阈值且至少 3 个通道支持的模型事件会被记为最终事件（带“模型自动”徽标，数据集里单独统计），人工随时可以覆盖。" } } }
                                // audit
                                Text { font.pixelSize: 12; font.bold: true; color: "#243746"; text: "审计日志（最近 " + labels.audit.length + " 条）" }
                                Repeater { model: labels.audit
                                    Text { width: judgeCol.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#41546a"; text: modelData.at + " " + modelData.who + "：" + modelData.text + (modelData.blind ? "（盲评中）" : "") } }
                            }
                        }

                        // the marks: two columns (the doctor's, the automatic ones) of what is on the waveform, and the table of ALL labels to put more into them
                        ColumnLayout { objectName: "doctorTabContent"; spacing: 3
                            Flow { Layout.fillWidth: true; Layout.margins: 4; spacing: 4
                                CB { objectName: "prevLine"; text: "◀ ,"; onClicked: labels.nextLine(-1) }
                                CB { objectName: "nextLine"; text: ". ▶"; onClicked: labels.nextLine(1) }
                                CK { objectName: "onlyView"; text: "仅当前视图"; checked: labels.doctorOnlyView; onToggled: { labels.setDoctorOnlyView(checked); checked = Qt.binding(function() { return labels.doctorOnlyView }) } }
                                CT { objectName: "lineSearch"; implicitWidth: 120; placeholderText: "搜索文字/类别"; onTextEdited: labels.setDoctorSearch(text) }
                            }
                            Flow { Layout.fillWidth: true; Layout.leftMargin: 4; Layout.rightMargin: 4; spacing: 2
                                Repeater { model: labels.doctorCategories
                                    CK { objectName: "cat_" + modelData.id; visible: modelData.count > 0; implicitWidth: 138; text: modelData.name + " " + modelData.count; checked: modelData.shown; font.pixelSize: 10
                                        enabled: modelData.count > 0
                                        contentItem: Row { spacing: 3; leftPadding: parent.indicator ? parent.indicator.width + 4 : 0
                                            Rectangle { width: 9; height: 9; y: 5; radius: 2; color: modelData.color }
                                            Text { font.pixelSize: 10; color: modelData.count > 0 ? "#243746" : "#9aa7b4"; text: modelData.name + " " + modelData.count; elide: Text.ElideRight } }
                                        onToggled: { labels.setCategoryShown(modelData.id, checked); checked = Qt.binding(function() { return modelData.shown }) } } }
                            }
                            // the two columns
                            RowLayout { Layout.fillWidth: true; Layout.preferredHeight: 150; Layout.minimumHeight: 100; spacing: 4
                                ColumnLayout { Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 1; spacing: 1
                                    Text { Layout.leftMargin: 4; font.pixelSize: 11; font.bold: true; color: "#243746"; text: "医生标签（" + labels.doctorLines.length + "）" }
                                    ListView { id: lineView; objectName: "lineView"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: labels.doctorLines
                                        onCountChanged: if (labels.doctorLineIndex >= 0) positionViewAtIndex(labels.doctorLineIndex, ListView.Contain)
                                        Connections { target: labels; function onChanged() { if (labels.doctorLineIndex >= 0) lineView.positionViewAtIndex(labels.doctorLineIndex, ListView.Contain) } }
                                        delegate: Rectangle { objectName: "line_" + modelData.id; width: lineView.width; height: 34; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                            Rectangle { width: 5; height: parent.height; color: modelData.color }
                                            Text { x: 9; y: 2; font.pixelSize: 11; color: "#243746"; font.bold: modelData.selected; width: parent.width - 11; elide: Text.ElideRight
                                                text: (modelData.category === "onset" ? "▶ " : modelData.category === "end" ? "◀ " : "") + modelData.timeText.substring(0, 8) + " " + modelData.text }
                                            Text { x: 9; y: 18; font.pixelSize: 9; color: "#6b7a89"; width: parent.width - 11; elide: Text.ElideRight
                                                text: modelData.categoryName + (modelData.candidate ? " · " + modelData.statusText : "") + (modelData.uncertain ? " · 疑似" : "") }
                                            MouseArea { anchors.fill: parent; onClicked: labels.jumpToLine(modelData.id) } }
                                        Text { visible: labels.doctorLines.length === 0; anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "没有医生标记（或类别被隐藏）" } } }
                                Rectangle { Layout.fillHeight: true; width: 1; color: "#c9d3db" }
                                ColumnLayout { Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 1; spacing: 1
                                    Text { Layout.leftMargin: 4; font.pixelSize: 11; font.bold: true; color: "#243746"; text: "自动判别（" + labels.autoLines.length + "）" }
                                    ListView { id: autoView; objectName: "autoView"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: labels.autoLines
                                        delegate: Rectangle { objectName: "auto_" + modelData.id; width: autoView.width; height: 34; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                            Rectangle { width: 5; height: parent.height; color: modelData.color }
                                            Text { x: 9; y: 2; font.pixelSize: 11; color: "#243746"; font.bold: modelData.selected; width: parent.width - 11; elide: Text.ElideRight
                                                text: modelData.timeText.substring(0, 8) + (modelData.score >= 0 ? "  " + modelData.score.toFixed(2) : "") }
                                            Text { x: 9; y: 18; font.pixelSize: 9; color: "#6b7a89"; width: parent.width - 11; elide: Text.ElideRight
                                                text: modelData.statusText + (modelData.channels > 0 ? " · " + modelData.channels + " 通道" : "") + (modelData.categoryName ? " · " + modelData.categoryName : "") }
                                            MouseArea { anchors.fill: parent; onClicked: labels.jumpToMark(modelData.id) } }
                                        Text { visible: labels.autoLines.length === 0; anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "还没有自动判别的标签（判读页签里“扫描”）" } } }
                            }
                            // all labels
                            Rectangle { Layout.fillWidth: true; height: 1; color: "#c9d3db" }
                            Flow { Layout.fillWidth: true; Layout.leftMargin: 4; Layout.rightMargin: 4; spacing: 4
                                Text { font.pixelSize: 11; font.bold: true; color: "#243746"; text: "所有标签（" + labels.allLabels.length + "）"; anchors.verticalCenter: parent.verticalCenter }
                                Repeater { model: labels.allFilterNames
                                    Chip { objectName: "allFilter_" + modelData; text: modelData; checked: labels.allFilter === modelData; onClicked: labels.setAllFilter(modelData) } }
                            }
                            ListView { id: allView; objectName: "allView"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 150; clip: true; model: labels.allLabels
                                ScrollBar.vertical: ScrollBar { }
                                delegate: Rectangle { objectName: "all_" + modelData.id; width: allView.width; height: 44; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                    Rectangle { width: 5; height: parent.height; color: modelData.color }
                                    Text { x: 9; y: 3; font.pixelSize: 11; color: "#243746"; font.bold: modelData.inTop; width: parent.width - 170; elide: Text.ElideRight
                                        text: (modelData.category === "onset" ? "▶ " : modelData.category === "end" ? "◀ " : "") + modelData.timeText.substring(0, 8) + " " + modelData.text }
                                    Text { x: 9; y: 20; font.pixelSize: 10; color: "#6b7a89"; width: parent.width - 170; elide: Text.ElideRight
                                        text: modelData.sourceName + " · " + modelData.categoryName + (modelData.scoreText ? " · " + modelData.scoreText : "") + (modelData.inTop ? " · 在上栏" : "") }
                                    MouseArea { anchors.fill: parent; anchors.rightMargin: 164; onClicked: labels.jumpToMark(modelData.id) }
                                    Row { anchors.right: parent.right; anchors.rightMargin: 3; anchors.verticalCenter: parent.verticalCenter; spacing: 3
                                        // the colour of the line: a category (start of a seizure red ▶, end blue ◀ ...)
                                        CC { objectName: "color_" + modelData.id; width: 92; implicitHeight: 24; font.pixelSize: 10; model: labels.markCategories; textRole: "name"
                                            displayText: modelData.categoryName
                                            currentIndex: { for (var i = 0; i < labels.markCategories.length; i++) if (labels.markCategories[i].id === modelData.category) return i; return -1 }
                                            onActivated: (i) => labels.setMarkCategory(modelData.id, labels.markCategories[i].id) }
                                        CB { objectName: "toTop_" + modelData.id; text: modelData.inTop ? "移出" : "加入"; implicitWidth: 52; implicitHeight: 24; font.pixelSize: 11; leftPadding: 4; rightPadding: 4
                                            onClicked: labels.setMarkShown(modelData.id, !modelData.inTop) } } }
                                Text { visible: labels.allLabels.length === 0; anchors.centerIn: parent; font.pixelSize: 11; color: "#6b7a89"; text: "没有标签" } }
                            Text { Layout.fillWidth: true; Layout.margins: 4; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                                text: "上两栏画在波形上（竖线颜色＝类别：发作开始红 ▶，发作结束蓝 ◀）。下面是所有标签：加入/移出＝画不画，下拉＝改竖线颜色（只影响显示）。" }
                        }
                        // step-by-step preprocessing next to the waveform: change a parameter, see the comparison update
                        Flickable { id: tuneFlick; objectName: "tunePage"; clip: true; contentWidth: width; contentHeight: tune.height + 20
                            ScrollBar.vertical: ScrollBar { }
                            StepWorkbench { id: tune; x: 8; y: 8; width: tuneFlick.width - 22; compact: true; showChecks: false }
                        }
                        // the timeline: every record of the patient, and the marks of all of them with their real times
                        ColumnLayout { objectName: "timelinePage"; spacing: 2
                            Text { visible: backend.scope !== "timeline"; Layout.fillWidth: true; Layout.margins: 6; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"
                                text: "切到上面的“时间线”后，这里列出这位患者所有记录，以及所有记录里医生的标记和最终事件（带真实时间）。点一条跳过去；“进入此记录”到那个记录里判读。时间线里只看、不改——判读、分析、标坏段都在单个记录里做。" }
                            Text { visible: backend.scope === "timeline"; Layout.margins: 4; font.pixelSize: 11; font.bold: true; color: "#243746"; text: "记录（点一行跳到它的开头）" }
                            ListView { id: recView; objectName: "recordsView"; visible: backend.scope === "timeline"; Layout.fillWidth: true; Layout.preferredHeight: Math.min(timeline.records.length, 5) * 22 + 2; clip: true; model: timeline.records
                                delegate: Rectangle { width: recView.width; height: 22; color: index % 2 ? "#f7f9fb" : "#eef2f5"
                                    Row { x: 6; anchors.verticalCenter: parent.verticalCenter; spacing: 8
                                        Text { width: 76; font.pixelSize: 11; font.bold: true; color: "#243746"; text: modelData.id }
                                        Text { width: 120; font.pixelSize: 11; color: "#41546a"; text: modelData.clock }
                                        Text { font.pixelSize: 11; color: "#6b7a89"; text: modelData.minutes + " 分钟" } }
                                    MouseArea { anchors.fill: parent; onClicked: backend.jumpToTime(modelData.offset) } } }
                            RowLayout { visible: backend.scope === "timeline"; Layout.margins: 4
                                CT { objectName: "markSearch"; Layout.fillWidth: true; implicitWidth: 80; placeholderText: "搜索标记（文字/记录/时间）"; text: timeline.search; onTextEdited: timeline.setSearch(text) }
                                CK { text: "只看重要"; checked: timeline.onlyImportant; onToggled: timeline.setOnlyImportant(checked) } }
                            Text { visible: backend.scope === "timeline"; Layout.leftMargin: 6; font.pixelSize: 10; color: "#6b7a89"; text: "共 " + timeline.markTotal + " 个标记" + (timeline.marks.length < timeline.markTotal ? "，列出 " + timeline.marks.length : "") }
                            ListView { id: markView; objectName: "markView"; visible: backend.scope === "timeline"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: timeline.marks
                                ScrollBar.vertical: ScrollBar { }
                                delegate: Rectangle { objectName: "mark_" + modelData.id; width: markView.width; height: 40; color: index % 2 ? "#f7f9fb" : "#eef2f5"
                                    Rectangle { width: 5; height: parent.height; color: modelData.color }
                                    Text { x: 10; y: 2; width: parent.width - 100; elide: Text.ElideRight; font.pixelSize: 11; color: "#243746"; text: modelData.timeText + "  " + modelData.text }
                                    Text { x: 10; y: 21; width: parent.width - 100; elide: Text.ElideRight; font.pixelSize: 10; color: "#6b7a89"; text: modelData.record + " · " + modelData.categoryName + (modelData.uncertain ? " · 疑似" : "") }
                                    CB { anchors.right: parent.right; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter; text: "进入此记录"; implicitHeight: 22; font.pixelSize: 11; onClicked: timeline.openMark(modelData.id) }
                                    MouseArea { anchors.fill: parent; anchors.rightMargin: 96; onClicked: timeline.jumpMark(modelData.id) } } }
                        }
                    }
                }
            }
        }

        // overview of the whole record: mask density, label blocks, current view
        Image { id: specStrip; Layout.fillWidth: true; Layout.preferredHeight: visible ? 30 : 0; visible: analysis.overviewRevision > 0; fillMode: Image.Stretch; smooth: false; cache: false
            source: analysis.overviewRevision > 0 ? "image://analysis/ov_" + analysis.overviewRevision : ""
            Text { x: 3; y: 1; font.pixelSize: 9; color: "white"; text: "频谱概览（上：γ … 下：δ，各频带分别着色）" } }
        Item { id: overview; Layout.fillWidth: true; height: 44
            Rectangle { anchors.fill: parent; color: "#eef2f5" }
            MaskItem { objectName: "overviewRects"; anchors.fill: parent }  // mask density, label blocks, record blocks: one item, rebuilt only when they change
            Rectangle { visible: backend.overview.view !== undefined; x: backend.overview.view ? backend.overview.view.x * overview.width : 0
                width: backend.overview.view ? Math.max(backend.overview.view.w * overview.width, 3) : 0; y: 0; height: parent.height
                color: "#2f7fb0"; opacity: 0.25; border.color: "#2f7fb0"; border.width: 1 }
            Rectangle { visible: backend.overview.cursor !== undefined && backend.overview.cursor >= 0; x: backend.overview.cursor ? backend.overview.cursor * overview.width : 0; width: 1; height: parent.height; color: "#167e83" }
            Text { x: 4; y: 28; font.pixelSize: 9; color: "#6b7a89"; text: "全程概览：红=被遮蔽的通道比例 · 彩条=标签 · 蓝框=当前视图（点击/拖动跳转）" }
            MouseArea { anchors.fill: parent
                onPressed: (m) => backend.jumpOverview(m.x / overview.width)
                onPositionChanged: (m) => { if (pressed) backend.jumpOverview(Math.max(0, Math.min(1, m.x / overview.width))) } }
        }
    }
}
