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
    property real titleH: 26
    property real probH: 44  // the strip of the detection probability under the lanes (更多 ▾, off by default)
    property real lanesH: laneH * backend.lanes.length + (backend.showProb ? probH : 0)  // the label lanes the person chose to show (更多 ▾), + the strip
    property real bandH: backend.timelineInfo.records > 1 ? 13 : 0  // the strip of records and gaps (only when there is more than one record)
    property real axisH: 22 + bandH  // time ruler (+ record strip) between the title and the label lanes
    property int paneCount: (backend.mode === "single" || backend.mode === "overlay") ? 1 : 2
    property bool vertical: backend.vertical && paneCount === 2
    property bool moreOpen: false  // the display options row under the toolbar

    Component.onCompleted: backend.setTabTool(tabs.currentIndex)
    function showBadTab() { tabs.currentIndex = 0 }  // (the sEEG window: "look at the marks" from the contact page)
    Connections { target: backend; function onLabelPicked(id) { labels.select(id) } }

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

        // the title bar: the pane's own montage and display filter; a click makes this pane the one in use (the analysis page works on it)
        Rectangle { id: titleBar; width: parent.width; height: root.titleH; color: pane.info && pane.info.active ? "#c3d7e3" : index === 0 ? "#dfe8ee" : "#e9e2f0"
            MouseArea { anchors.fill: parent; onPressed: backend.setActivePane(pane.index) }
            Row { x: 6; spacing: 4; anchors.verticalCenter: parent.verticalCenter
                Rectangle { visible: backend.mode === "overlay"; width: 9; height: 9; y: 3; color: "#286579" }
                Rectangle { visible: backend.mode === "overlay"; width: 9; height: 9; y: 3; color: "#d9822b" }
                Text { font.pixelSize: 12; font.bold: pane.info && pane.info.active; color: "#243746"; text: (pane.info && pane.info.active ? "● " : "") + (pane.info ? pane.info.title : "") } }
            Row { anchors.right: parent.right; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter; spacing: 4
                visible: backend.mode === "split" || backend.mode === "single" || index === 0
                CL { text: "导联"; font.pixelSize: 10; color: "#41546a"; anchors.verticalCenter: parent.verticalCenter }
                PaneCC { objectName: "paneMontage_" + pane.index; implicitWidth: 124; model: pane.info ? pane.info.montageChoices : backend.montageNames
                    currentIndex: pane.info ? pane.info.montageIndex : 0; onActivated: backend.setPaneMontage(pane.index, currentText) }
                CL { text: "滤波"; font.pixelSize: 10; color: "#41546a"; anchors.verticalCenter: parent.verticalCenter }
                PaneCC { objectName: "paneFilter_" + pane.index; implicitWidth: 138; model: backend.filterNames
                    currentIndex: pane.info ? Math.max(0, backend.filterNames.indexOf(pane.info.filterName)) : 0; onActivated: backend.setPaneFilter(pane.index, currentText) } } }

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

        // label lanes (the person chooses which): bad (where any channel is masked) / doctor / model / the person's (final)
        Item { id: lanes; x: 54; y: root.titleH + root.axisH; width: parent.width - 54; height: root.lanesH; clip: true
            Repeater { model: backend.lanes
                Rectangle { y: index * root.laneH; width: lanes.width; height: root.laneH; color: index % 2 ? "#f6f8fa" : "#eef2f5" } }
            // the automatic detection's probability against the time axis of this pane, with the threshold line (更多 ▾ → 模型概率曲线)
            Item { id: probStrip; objectName: "probStrip_" + pane.index; visible: backend.showProb; x: 0; y: root.laneH * backend.lanes.length; width: lanes.width; height: root.probH
                Rectangle { anchors.fill: parent; color: "#f3f0f8"; border.color: "#d8d0e6" }
                Repeater { model: pane.info && backend.showProb ? pane.info.prob : []
                    Shape { anchors.fill: probStrip
                        ShapePath { strokeColor: "#9c30e8"; strokeWidth: 1.2; fillColor: "transparent"
                            PathPolyline { path: modelData.map(p => Qt.point(p.x * probStrip.width, 3 + (1 - p.y) * (probStrip.height - 6))) } } } }
                Rectangle { objectName: "probThreshold_" + pane.index; visible: backend.probInfo.threshold >= 0; x: 0; width: parent.width; height: 1; color: "#d0364a"
                    y: 3 + (1 - backend.probInfo.threshold) * (probStrip.height - 6) }
                Text { x: 3; y: 1; font.pixelSize: 9; color: "#6b4a99"; text: backend.probInfo.available ? backend.probInfo.label + (backend.probInfo.threshold >= 0 ? " · 阈值 " + backend.probInfo.threshold.toFixed(2) : "") : "还没有模型判别结果（预处理页运行 S8，或在判读页运行自动判别）" }
            }
            MaskItem { objectName: "badLane_" + pane.index; anchors.fill: parent }  // the bad lane: one scene-graph item
            MaskItem { objectName: "laneRects_" + pane.index; anchors.fill: parent }  // many labels: drawn as rectangles
            MouseArea { anchors.fill: parent; onClicked: (m) => backend.pickLabelAt(pane.index, m.x, m.y) }  // (below the QML items of few labels: those take their own clicks)
            Repeater { model: backend.lanes
                Text { y: index * root.laneH + 1; x: 2; font.pixelSize: 10; color: "#8796a5"; text: modelData.name } }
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
                    MouseArea { anchors.fill: parent; anchors.margins: -2; onClicked: labels.select(modelData.id) }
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
                    Rectangle { anchors.fill: parent; visible: !modelData.flag; color: modelData.color; opacity: modelData.selected ? 0.28 : modelData.status === "rejected" || modelData.status === "covered" ? 0.05 : 0.16 }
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
                height: plot.height; color: "#101820"; opacity: 0.22; border.color: "#101820"; border.width: 1 }
            // the handles of a bad stretch being adjusted (drag them)
            Rectangle { objectName: "selHandle_start"; visible: backend.editingBad.id !== undefined && pane.info && pane.info.sel.length === 2; z: 21; x: visible ? pane.info.sel[0] - 3 : 0; width: 6; height: plot.height; color: "#8a1c2c"; opacity: 0.45 }
            Rectangle { objectName: "selHandle_end"; visible: backend.editingBad.id !== undefined && pane.info && pane.info.sel.length === 2; z: 21; x: visible ? pane.info.sel[1] - 3 : 0; width: 6; height: plot.height; color: "#8a1c2c"; opacity: 0.45 }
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
            MouseArea { id: ma; objectName: "waveArea_" + pane.index; anchors.fill: parent; acceptedButtons: Qt.LeftButton
                property real lastX: 0
                property real pressX: 0
                property bool moved: false
                property bool panning: false
                property string edge: ""
                function selEdgeAt(x) {  // a handle of the bad stretch being adjusted (the selection) within 6 px of x
                    if (backend.editingBad.id === undefined || !pane.info || pane.info.sel.length !== 2) return ""
                    if (Math.abs(x - pane.info.sel[0]) <= 6) return "selstart"
                    if (Math.abs(x - pane.info.sel[1]) <= 6) return "selend"
                    return ""
                }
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
                onPressed: (m) => { lastX = m.x; pressX = m.x; moved = false; panning = backend.tool === "browse" || backend.tool === "lines" || backend.tool === "badlines" || backend.tool === "analysislines" || (m.modifiers & Qt.ShiftModifier) !== 0
                    edge = selEdgeAt(m.x)
                    if (edge === "") edge = (backend.tool === "browse" || backend.tool === "annotate" || backend.tool === "lines") ? edgeAt(m.x) : ""
                    if (edge !== "") panning = false
                    root.forceActiveFocus() }
                onPositionChanged: (m) => {
                    if (pressed && (edge === "selstart" || edge === "selend")) { backend.dragSelectionEdge(edge === "selstart" ? "start" : "end", m.x - lastX, plot.width, pane.index); lastX = m.x; moved = true; return }
                    if (pressed && edge !== "") { labels.dragBoundary(edge, m.x - lastX, plot.width, pane.index); lastX = m.x; moved = true; return }
                    if (!pressed) return
                    if (Math.abs(m.x - pressX) > 3) moved = true
                    if (panning) { backend.drag(pane.index, m.x - lastX, plot.width); lastX = m.x }
                    else backend.setSelectionFraction(pane.index, Math.max(0, Math.min(pressX, m.x)) / plot.width, Math.min(plot.width, Math.max(pressX, m.x)) / plot.width)
                }
                onReleased: (m) => { if (edge !== "") { if (edge !== "selstart" && edge !== "selend") labels.commitDrag(); edge = ""; return }
                    if (!moved) { backend.setCursorFraction(pane.index, m.x / plot.width, 0); if (backend.tool === "lines") labels.markLine(); else if (backend.tool === "badlines") backend.lineClick(); else if (backend.tool === "analysislines") { if (backend.lineClick()) analysis.run() } }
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
            // the records of the work folder are one timeline: the list says which record is in view and jumps to another (dragging goes across them anyway)
            CB { objectName: "prevRecord"; visible: backend.recordList.length > 1; text: "◀"; implicitWidth: 26; leftPadding: 2; rightPadding: 2; ToolTip.visible: hovered; ToolTip.text: "上一个记录"; onClicked: backend.jumpRecord(-1) }
            CC { objectName: "recordBox"; visible: backend.recordList.length > 0; implicitWidth: 190; model: backend.recordList; textRole: "text"; currentIndex: backend.recordIndex
                ToolTip.visible: hovered; ToolTip.delay: 600; ToolTip.text: "视图中间的记录（选一个跳到它的开头；拖动波形可直接跨记录）"
                onActivated: (i) => backend.jumpToRecordIndex(i) }
            CB { objectName: "nextRecord"; visible: backend.recordList.length > 1; text: "▶"; implicitWidth: 26; leftPadding: 2; rightPadding: 2; ToolTip.visible: hovered; ToolTip.text: "下一个记录"; onClicked: backend.jumpRecord(1) }
            CL { visible: timeline.busy; text: "载入中…"; color: "#8a5a00" }
            CT { id: clockField; objectName: "clockField"; implicitWidth: 150; placeholderText: "跳到 时:分:秒 / 月-日 时:分"; selectByMouse: true; onAccepted: backend.jumpClock(text) }
            CB { objectName: "clockGo"; text: "跳转"; onClicked: backend.jumpClock(clockField.text) }
            CL { objectName: "toolHint"; text: backend.toolHint; color: "#286579"; font.pixelSize: 11 }
            CB { text: "全程"; onClicked: backend.fitAll() }
            // the height of the channel rows (also: drag up/down on the channel names, Ctrl+↑/↓, Ctrl+0 = fit)
            CB { objectName: "rowsThinnerBar"; text: "行−"; implicitWidth: 34; leftPadding: 3; rightPadding: 3; ToolTip.visible: hovered; ToolTip.delay: 500
                ToolTip.text: "通道行变矮（Ctrl+↓；在通道名上下拖动也行；双击通道名或 Ctrl+0 自适应）"; onClicked: backend.resizeRows(1 / 1.2) }
            CB { objectName: "rowsTallerBar"; text: "行＋"; implicitWidth: 34; leftPadding: 3; rightPadding: 3; ToolTip.visible: hovered; ToolTip.delay: 500
                ToolTip.text: "通道行变高（Ctrl+↑）"; onClicked: backend.resizeRows(1.2) }
            CB { objectName: "moreButton"; text: root.moreOpen ? "收起 ▴" : "更多 ▾"; onClicked: root.moreOpen = !root.moreOpen }
            CB { text: "取消"; visible: timeline.busy; onClicked: timeline.cancel() }
            CL { visible: timeline.busy; text: Math.round(timeline.progress * 100) + " %  " + timeline.progressLabel; color: "#8a5a00" }
            // a detector scan of every record runs in the background: its progress is visible from every page
            Rectangle { objectName: "scanBar"; visible: labels.scanning; width: 150; height: 18; color: "#eef2f5"; radius: 2
                Rectangle { width: parent.width * labels.scanProgress; height: parent.height; color: "#cfe0f2"; radius: 2 }
                Text { x: 4; anchors.verticalCenter: parent.verticalCenter; width: parent.width - 8; elide: Text.ElideRight; font.pixelSize: 10; color: "#243746"; text: "自动判别 " + Math.round(labels.scanProgress * 100) + " %" } }
        }
        // ---- less used: display options, unfolded right under the toolbar (not a floating page)
        Rectangle { id: moreMenu; objectName: "moreMenu"; visible: root.moreOpen; Layout.fillWidth: true; Layout.preferredHeight: visible ? moreFlow.height + 8 : 0; color: "#eef3f7"
            border.color: "#c9d3db"
            Flow { id: moreFlow; x: 6; y: 4; width: parent.width - 12; spacing: 10
                Row { spacing: 4
                    CL { text: "坏段"; color: "#41546a"; anchors.verticalCenter: parent.verticalCenter }
                    CC { implicitWidth: 76; model: backend.badDisplayNames; onActivated: backend.setBadDisplay(currentText) }
                    CK { text: "显示掩码"; checked: true; onToggled: backend.setShowMasks(checked) }
                    CK { objectName: "showFlagsBox"; text: "显示可疑标记"; checked: backend.showFlags; onToggled: { backend.setShowFlags(checked); checked = Qt.binding(function() { return backend.showFlags }) } }
                    CK { objectName: "autoGain"; text: "自动增益"; checked: false; onToggled: backend.setGainMode(checked ? "auto" : "fixed") } }
                Row { spacing: 4
                    CL { text: "行高"; color: "#41546a"; anchors.verticalCenter: parent.verticalCenter }
                    CB { objectName: "rowsThinner"; text: "−"; implicitWidth: 26; leftPadding: 2; rightPadding: 2; onClicked: backend.resizeRows(1 / 1.2) }
                    CC { objectName: "rowHeightBox"; implicitWidth: 86; model: backend.rowHeightChoices; currentIndex: Math.max(0, backend.rowHeightChoices.indexOf(backend.rowHeightLabel)); displayText: backend.rowHeightLabel; onActivated: backend.setRowHeight(currentText) }
                    CB { objectName: "rowsTaller"; text: "＋"; implicitWidth: 26; leftPadding: 2; rightPadding: 2; onClicked: backend.resizeRows(1.2) } }
                Row { spacing: 4
                    CL { text: "标签色带"; color: "#41546a"; anchors.verticalCenter: parent.verticalCenter }
                    Repeater { model: backend.laneChoices
                        CK { objectName: "lane_" + modelData.id; text: modelData.name; checked: modelData.shown
                            onToggled: { backend.setLaneShown(modelData.id, checked); checked = Qt.binding(function() { return modelData.shown }) } } } }
                Row { spacing: 4; visible: !backend.seegMode  // (the sEEG branch has no detection model)
                    CL { text: "模型"; color: "#41546a"; anchors.verticalCenter: parent.verticalCenter }
                    CK { objectName: "probBox"; text: "概率曲线与阈值线"; checked: backend.showProb; onToggled: { backend.setShowProb(checked); checked = Qt.binding(function() { return backend.showProb }) } } }
                Row { spacing: 4
                    CL { text: "医生"; color: "#41546a"; anchors.verticalCenter: parent.verticalCenter }
                    CK { objectName: "doctorSpansBox"; text: "医生开始-结束配对框"; checked: labels.doctorSpans; onToggled: { labels.setDoctorSpans(checked); checked = Qt.binding(function() { return labels.doctorSpans }) } } }
                Row { spacing: 4; visible: root.paneCount === 2
                    CL { text: "两窗联动"; color: "#41546a"; anchors.verticalCenter: parent.verticalCenter }
                    CK { text: "时间"; checked: backend.links.time; onToggled: backend.setLink("time", checked) }
                    CK { text: "光标"; checked: backend.links.cursor; onToggled: backend.setLink("cursor", checked) }
                    CK { text: "幅值"; checked: backend.links.gain; onToggled: backend.setLink("gain", checked) } }
            } }
        Text { visible: timeline.message !== "" && !timeline.busy; Layout.fillWidth: true; Layout.leftMargin: 6; Layout.rightMargin: 6; elide: Text.ElideRight; font.pixelSize: 10; color: "#6b7a89"; text: timeline.message }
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
                        TabButton { objectName: "badTabButton"; text: backend.seegMode ? "标出" : "坏道"; font.pixelSize: 12; implicitHeight: 26 }
                        TabButton { text: "通道"; font.pixelSize: 12; implicitHeight: 26 }
                        TabButton { text: "分析"; font.pixelSize: 12; implicitHeight: 26 }
                        TabButton { objectName: "judgeTab"; text: "判读"; font.pixelSize: 12; implicitHeight: 26 }
                        TabButton { objectName: "doctorTab"; text: "标签"; font.pixelSize: 12; implicitHeight: 26 }
                    }
                    StackLayout { Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: tabs.currentIndex
                        // bad stretches: the time spans of all channels together, manual marking (box or start/end clicks; all or some channels), my decisions
                        ColumnLayout { id: badTab; objectName: "badTab"; property bool showMine: false; property var picked: []  // channels chosen for marking ([] = all)
                            spacing: 2
                            RowLayout { Layout.margins: 4
                                CL { text: "操作者" }
                                CT { Layout.fillWidth: true; implicitWidth: 60; placeholderText: "姓名（决定会被记录）"; text: backend.operatorName; onTextEdited: backend.operatorName = text }
                            }
                            // what the colours mean
                            Flow { objectName: "badLegendRow"; Layout.fillWidth: true; Layout.preferredWidth: 40; Layout.leftMargin: 6; Layout.rightMargin: 4; spacing: 4  // (wraps: never wider than the panel)
                                Rectangle { visible: backend.seegMode; width: 10; height: 10; y: 2; color: "#3d8bff"; opacity: 0.55 }
                                Text { visible: backend.seegMode; font.pixelSize: 10; color: "#41546a"; text: "电刺激" }
                                Rectangle { width: 10; height: 10; y: 2; color: "#d0364a"; opacity: 0.45 }
                                Text { objectName: "badLegend"; font.pixelSize: 10; color: "#41546a"; text: backend.seegMode ? "坏段：限幅/平直/全部触点同时" : "无效（检出的坏段）" }
                                Rectangle { visible: backend.seegMode; width: 10; height: 10; y: 2; color: "#f59aa5"; opacity: 0.6 }
                                Text { visible: backend.seegMode; font.pixelSize: 10; color: "#41546a"; text: "坏段：统计异常（突发、与邻点不相关、多项离群）" }
                                Rectangle { visible: !backend.seegMode; width: 10; height: 10; y: 2; color: "#6b7a89"; opacity: 0.45 }
                                Text { visible: !backend.seegMode; font.pixelSize: 10; color: "#41546a"; text: "未知（滤波器预热/恢复期）" }
                                Text { font.pixelSize: 10; color: "#286579"; text: " ⓘ"
                                    MouseArea { id: legendHelp; anchors.fill: parent; hoverEnabled: true }
                                    ToolTip.visible: legendHelp.containsMouse; ToolTip.text: "S0/S1 显示第一轮质量检测（平直、饱和、恢复保持）；S2 以后显示处理后的掩码：第一轮的＋残余复检（S7）发现的“综合离群”等，后者在处理时已置零/插值。灰色不是坏段，是滤波器刚开始或刚越过一段置零后还没稳定的几秒。下面的清单只列无效段（第一轮＋你标的），“不是坏段”会进入预处理。" } }
                            // mark a stretch bad by hand
                            Rectangle { Layout.fillWidth: true; Layout.margins: 4; Layout.preferredHeight: manualCol.height + 10; color: "#eef3f7"; radius: 3
                                Column { id: manualCol; x: 6; y: 5; width: parent.width - 12; spacing: 4
                                    Row { spacing: 4
                                        CL { text: backend.seegMode ? "手动标出" : "手动标坏"; font.bold: true; anchors.verticalCenter: parent.verticalCenter }
                                        Chip { objectName: "boxArm"; text: "框选"; checked: backend.armed === "box"; onClicked: backend.setArmed("box") }
                                        Chip { objectName: "badLinesArm"; text: "标起止"; checked: backend.armed === "lines"; accent: "#d0364a"; onClicked: backend.setArmed("lines") } }
                                    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#41546a"
                                        text: backend.selection.length === 2 ? "选区 " + backend.selectionText : backend.armed === "lines" ? "单击波形放起点，再单击放终点" : backend.armed === "box" ? "在波形上拖出一段时间" : "先选“框选”（拖动）或“标起止”（两次单击）定一段时间" }
                                    Row { spacing: 4
                                        CB { objectName: "badChannelsButton"; text: (badTab.picked.length === 0 ? "所有通道" : badTab.picked.length + " 个通道") + " ▾"; onClicked: chMenu.open() }
                                        CB { objectName: "markBad"; text: backend.seegMode ? "标出这段" : "标为坏段"; enabled: backend.selection.length === 2
                                            onClicked: backend.addBadFromSelection(badTab.picked.length === 0 ? "*" : badTab.picked.join(",")) } }
                                    Row { spacing: 6
                                        CB { objectName: "myEdits"; text: (badTab.showMine ? "▾ " : "▸ ") + "我的修改（" + backend.overridesList.length + "）"; onClicked: badTab.showMine = !badTab.showMine }
                                        Text { anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 10; color: "#6b7a89"; text: "改了要重新预览或处理才生效" } } } }
                            Popup { id: chMenu; objectName: "badChannelMenu"; parent: Overlay.overlay; x: Math.max(4, root.width - 330); y: 150; width: 320; padding: 8; focus: true
                                closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
                                background: Rectangle { color: "#fbfcfd"; border.color: "#9fb0bf"; radius: 4 }
                                contentItem: Column { spacing: 4
                                    Row { spacing: 4
                                        CB { text: "所有通道"; onClicked: badTab.picked = [] }
                                        CL { text: badTab.picked.length === 0 ? "（现在：所有通道）" : "（现在：" + badTab.picked.length + " 个）"; anchors.verticalCenter: parent.verticalCenter } }
                                    Flow { width: 304; spacing: 2
                                        Repeater { model: backend.channels
                                            CK { objectName: "badCh_" + modelData.name; implicitWidth: 74; text: modelData.name; checked: badTab.picked.indexOf(modelData.name) >= 0
                                                onToggled: { var a = badTab.picked.slice(); var i = a.indexOf(modelData.name); if (checked && i < 0) a.push(modelData.name); if (!checked && i >= 0) a.splice(i, 1); badTab.picked = a } } } } } }
                            ListView { id: mineView; objectName: "mineView"; visible: badTab.showMine; Layout.fillWidth: true; Layout.preferredHeight: badTab.showMine ? Math.min(backend.overridesList.length, 5) * 40 + 2 : 0; clip: true; model: backend.overridesList
                                delegate: Rectangle { width: mineView.width; height: 40; color: index % 2 ? "#f7f9fb" : "#eef2f5"
                                    Rectangle { width: 4; height: parent.height; color: modelData.add ? "#d0364a" : "#2e9b5b" }
                                    Column { x: 10; y: 3
                                        Text { width: 190; elide: Text.ElideRight; font.pixelSize: 11; color: "#243746"; text: modelData.what + " · " + modelData.channel }
                                        Text { width: 190; elide: Text.ElideRight; font.pixelSize: 10; color: "#6b7a89"; text: modelData.clock + " · " + modelData.by } }
                                    CB { anchors.right: parent.right; anchors.rightMargin: 4; anchors.verticalCenter: parent.verticalCenter; text: "撤销"; implicitWidth: 50; onClicked: backend.undoOverride(modelData.index) } } }
                            // adjusting a stretch that was found: drag its two handles on the waveform, or type the times; saving makes it a decision (used from S2 on)
                            Rectangle { objectName: "badEditor"; visible: backend.editingBad.id !== undefined; Layout.fillWidth: true; Layout.margins: 4; Layout.preferredHeight: visible ? badEdCol.height + 10 : 0
                                color: "#fbeef0"; border.color: "#d9a3ab"; radius: 3
                                Column { id: badEdCol; x: 6; y: 5; width: parent.width - 12; spacing: 4
                                    property string key: backend.editingBad.id + "|" + backend.editingBad.startText + "|" + backend.editingBad.endText
                                    onKeyChanged: { badStart.text = backend.editingBad.startText ? backend.editingBad.startText : ""; badEnd.text = backend.editingBad.endText ? backend.editingBad.endText : "" }
                                    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; font.bold: true; color: "#8a1c2c"
                                        text: "调整坏段（" + backend.editingBad.n + " 个通道：" + backend.editingBad.channels + "）· " + backend.editingBad.seconds + " s" }
                                    Row { spacing: 4
                                        CL { text: "起"; anchors.verticalCenter: parent.verticalCenter }
                                        CT { id: badStart; objectName: "badStartField"; width: 128; selectByMouse: true; onAccepted: backend.setSelectionTimes(badStart.text, badEnd.text) }
                                        CL { text: "止"; anchors.verticalCenter: parent.verticalCenter }
                                        CT { id: badEnd; objectName: "badEndField"; width: 128; selectByMouse: true; onAccepted: backend.setSelectionTimes(badStart.text, badEnd.text) } }
                                    Row { spacing: 4
                                        CB { objectName: "saveBadAdjust"; text: "保存调整"; onClicked: { if (badStart.text !== backend.editingBad.startText || badEnd.text !== backend.editingBad.endText) backend.setSelectionTimes(badStart.text, badEnd.text); backend.applyBadAdjust() } }
                                        CB { text: "取消"; onClicked: backend.cancelBadAdjust() } }
                                    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "在波形上拖动这段两端的深红把手，或输入起止。通常在看 S1 时调整；保存后从 S2 起的预览和处理按新范围（要重新预览或处理）。" } } }
                            Flow { objectName: "marksFilterRow"; visible: backend.seegMode; Layout.fillWidth: true; Layout.preferredWidth: 40; Layout.leftMargin: 4; Layout.rightMargin: 4; spacing: 3
                                Repeater { model: backend.seegMode ? backend.marksFilters : []
                                    Chip { objectName: "marksFilter_" + modelData.id; text: modelData.name + " " + modelData.count; checked: backend.marksFilter === modelData.id
                                        accent: modelData.id === "stim" ? "#3d8bff" : modelData.id === "bad" ? "#d0364a" : "#286579"; onClicked: backend.setMarksFilter(modelData.id) } } }
                            RowLayout { Layout.margins: 4
                                CL { objectName: "badCount"; text: (backend.seegMode ? "标出的段 " : "坏段 ") + backend.badGroups.length + " 段（各" + (backend.seegMode ? "触点" : "通道") + "合在一起）"; font.bold: true }
                                Item { Layout.fillWidth: true }
                                CB { text: "◀"; implicitWidth: 28; onClicked: backend.nextBad(-1) }
                                CB { text: "▶"; implicitWidth: 28; onClicked: backend.nextBad(1) } }
                            ListView { id: badView; objectName: "badView"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: backend.badGroups
                                ScrollBar.vertical: ScrollBar { }
                                delegate: Rectangle { objectName: "badGroup_" + index; width: badView.width; height: backend.seegMode ? 60 : 46; color: index % 2 ? "#f7f9fb" : "#eef2f5"
                                    Rectangle { width: 4; height: parent.height; color: modelData.manual ? "#8a1c2c" : modelData.color }
                                    Column { x: 10; y: 3; spacing: 1
                                        Text { width: badView.width - 130; elide: Text.ElideRight; font.pixelSize: 12; color: "#243746"
                                            text: (backend.seegMode ? (modelData.kind === "stim" ? "电刺激 · " : "坏段 · ") : "") + (modelData.clock.length > 14 ? modelData.clock.substring(6, 14) : modelData.clock) + " · " + modelData.seconds + " s · " + modelData.n + (backend.seegMode ? " 触点" : " 通道") }
                                        Text { width: badView.width - 136; elide: Text.ElideRight; font.pixelSize: 10; color: "#6b7a89"
                                            text: (modelData.record ? modelData.record + " · " : "") + modelData.channels + (!backend.seegMode && modelData.reason ? " · " + modelData.reason : "") }
                                        Flow { visible: backend.seegMode; width: badView.width - 136; spacing: 2
                                            Repeater { model: backend.seegMode ? modelData.reasons : []
                                                Rectangle { objectName: "reasonChip_" + index; height: 14; width: rtxt.implicitWidth + 8; radius: 3; color: "#ffffff"; border.color: "#c9d3db"
                                                    Text { id: rtxt; anchors.centerIn: parent; font.pixelSize: 9; color: "#41546a"; text: modelData } } } } }
                                    MouseArea { anchors.fill: parent; anchors.rightMargin: 126; onClicked: backend.selectBadGroup(modelData.id) }
                                    Row { anchors.right: parent.right; anchors.verticalCenter: parent.verticalCenter; spacing: 3; rightPadding: 4
                                        CB { objectName: "adjustBad_" + index; text: "调整"; implicitWidth: 44; onClicked: backend.selectBadGroup(modelData.id) }
                                        CB { objectName: "notBad_" + index; text: "不是坏段"; implicitWidth: 72; leftPadding: 4; rightPadding: 4; onClicked: backend.dismissBadGroup(modelData.id) } } } }
                        }
                        // channels
                        ColumnLayout { spacing: 2
                            // electrode shafts (sEEG): one chip per shaft; a click shows that shaft only, the first chip shows all again
                            Flow { objectName: "shaftChips"; Layout.fillWidth: true; Layout.margins: 4; spacing: 4; visible: backend.channelGroups.length > 0
                                CB { text: "全部"; leftPadding: 6; rightPadding: 6; onClicked: backend.soloGroup("") }
                                Repeater { model: backend.channelGroups
                                    delegate: CB { objectName: "shaft_" + modelData.name; text: modelData.name + " " + modelData.count; leftPadding: 6; rightPadding: 6; checkable: true; checked: modelData.solo
                                        font.bold: modelData.solo; onClicked: backend.soloGroup(modelData.solo ? "" : modelData.name) } } }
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
                                CL { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#1b4f9c"; font.bold: true
                                    text: analysis.compareAB && analysis.canCompare ? "分析对象：左右两窗对比（A / B），两边都用" + (analysis.pane === 0 ? "左窗" : "右窗") + "的导联"
                                        : "分析对象：" + (backend.mode === "split" ? (analysis.pane === 0 ? "左窗 " : "右窗 ") : "") + analysis.paneTitle + "。在哪一窗的标题栏点一下，就换成那一窗。" }
                                CK { objectName: "compareAB"; visible: analysis.canCompare; text: "A/B 对比（两窗并排，默认只算当前窗）"; checked: analysis.compareAB
                                    onToggled: { analysis.setCompareAB(checked); checked = Qt.binding(function() { return analysis.compareAB }) } }
                                Row { spacing: 4
                                    CL { text: "选一段"; font.bold: true; anchors.verticalCenter: parent.verticalCenter }
                                    Chip { objectName: "anaBoxArm"; text: "框选"; checked: backend.armed === "box"; onClicked: backend.setArmed("box") }
                                    Chip { objectName: "anaLinesArm"; text: "标起止"; checked: backend.armed === "lines"; accent: "#d0364a"; onClicked: backend.setArmed("lines") }
                                    Text { anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 10; color: "#6b7a89"
                                        text: backend.armed === "box" ? "拖出一段就分析" : backend.armed === "lines" ? "单击起点、再单击终点就分析" : "不选：分析当前视图" } }
                                Flow { width: parent.width; spacing: 4
                                    CB { text: analysis.busy ? "分析中…" : "分析选区/视图"; enabled: !analysis.busy; onClicked: analysis.run() }
                                    CC { implicitWidth: 128; model: analysis.channelNames; currentIndex: analysis.channelIndex; onActivated: { analysis.setChannel(currentText); analysis.run() } }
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

                        // judging: the doctor's and the model's labels are references (look, jump); the person's segments are the final labels (add, edit, delete)
                        Flickable { id: judgeFlick; objectName: "judgeFlick"; clip: true; contentWidth: width; contentHeight: judgeCol.height + 10
                            ScrollBar.vertical: ScrollBar { }
                            Column { id: judgeCol; x: 6; y: 4; width: judgeFlick.width - 16; spacing: 5
                                property bool showAuto: false
                                property bool showAudit: false
                                // two ways to add a segment (both off until chosen: a drag then moves the time)
                                Rectangle { width: parent.width; height: markCol.height + 10; color: "#eef3f7"; radius: 3
                                    Column { id: markCol; x: 6; y: 5; width: parent.width - 12; spacing: 4
                                        Row { spacing: 6
                                            CL { text: "加人工段"; anchors.verticalCenter: parent.verticalCenter; font.bold: true; color: "#243746" }
                                            Chip { objectName: "armBox"; text: "框选一段"; checked: backend.armed === "box"; onClicked: backend.setArmed("box") }
                                            Chip { objectName: "armLines"; text: "标开始/结束线"; checked: backend.armed === "lines"; accent: "#d0364a"; onClicked: backend.setArmed("lines") } }
                                        Row { spacing: 6; visible: backend.armed === "lines"
                                            Rectangle { width: 10; height: 10; y: 4; color: "#d0364a" }
                                            CL { text: "开始 ▶"; font.pixelSize: 11 }
                                            Rectangle { width: 10; height: 10; y: 4; color: "#1f6fe0" }
                                            CL { text: "结束 ◀"; font.pixelSize: 11 }
                                            CB { objectName: "markStart"; text: "光标处开始 (S)"; onClicked: labels.flagAtCursor("start") }
                                            CB { objectName: "markEnd"; text: "结束 (E)"; onClicked: labels.flagAtCursor("end") } }
                                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                                            text: backend.armed === "lines" ? "单击波形：先放开始线，再单击放结束线，成一段。" : backend.armed === "box" ? "在波形上拖出一段，就是一个人工段。" : "人工段就是最终标签。选一种标法后，拖动/单击才会加段。" } } }
                                // status, review complete, undo
                                Rectangle { width: parent.width; height: statusText.height + 8; color: labels.status.indexOf("无发作") === 0 ? "#e1f2e7" : labels.status.indexOf("有发作") === 0 ? "#e1ecf8" : "#fff2d6"; radius: 3
                                    Text { id: statusText; objectName: "seizureStatus"; x: 6; y: 4; width: parent.width - 12; wrapMode: Text.WordWrap; font.pixelSize: 12; color: "#243746"
                                        text: (labels.recordCount > 1 ? "全部 " + labels.recordCount + " 个记录：" : "本记录：") + labels.status + " · 人工段 " + labels.manualSegments.length + (labels.unfinishedCount > 0 ? "（" + labels.unfinishedCount + " 个未完成）" : "") + (labels.recordCount > 1 ? " · 已审阅 " + labels.reviewed.done + "/" + labels.reviewed.total : "") } }
                                Flow { width: parent.width; spacing: 4
                                    CK { objectName: "reviewBox"; text: labels.recordCount > 1 ? "审阅完成（看完全部记录）" : "审阅完成（看完整条记录）"; checked: labels.reviewComplete; onToggled: { labels.setReviewComplete(checked); checked = Qt.binding(function() { return labels.reviewComplete }) } }
                                    CB { objectName: "undoButton"; text: "↶ 撤销"; enabled: labels.canUndo; onClicked: labels.undo() }
                                    CB { text: "↷ 重做"; enabled: labels.canRedo; onClicked: labels.redo() } }
                                Text { visible: labels.message !== ""; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#a0522d"; text: labels.message }
                                // the references, one column each (the doctor's marks | the model's labels), and the person's segments (the final labels) under them
                                Row { width: parent.width; height: 210; spacing: 4
                                    Column { width: (parent.width - 5) / 2; height: parent.height; spacing: 1
                                        Text { font.pixelSize: 11; font.bold: true; color: "#243746"; text: "医生（参考，" + labels.doctorReferences.length + "）" }
                                        KeepListView { id: docRefView; objectName: "doctorRefView"; width: parent.width; height: parent.height - 18; source: function () { return labels.doctorReferences }
                                            ScrollBar.vertical: ScrollBar { }
                                            delegate: Rectangle { objectName: "ref_" + modelData.id; width: docRefView.width; height: 34; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                                Rectangle { width: 5; height: parent.height; color: modelData.color }
                                                Text { x: 9; y: 2; width: parent.width - 11; elide: Text.ElideRight; font.pixelSize: 11; color: "#243746"
                                                    text: (modelData.category === "onset" ? "▶ " : modelData.category === "end" ? "◀ " : "") + modelData.timeText.substring(6, 14) + (modelData.endText ? "–" + modelData.endText.substring(0, 8) : "") + " " + modelData.text }
                                                Text { x: 9; y: 18; width: parent.width - 11; elide: Text.ElideRight; font.pixelSize: 9; color: "#6b7a89"
                                                    text: (modelData.maskText ? modelData.maskText + " · " : "") + (labels.recordCount > 1 ? modelData.record + " · " : "") + modelData.timeText.substring(0, 5) }
                                                MouseArea { id: docTip; anchors.fill: parent; hoverEnabled: true; onClicked: labels.jumpToMark(modelData.id) }
                                                ToolTip.visible: docTip.containsMouse && modelData.maskTip !== ""; ToolTip.text: modelData.maskTip; ToolTip.delay: 400 }
                                            Text { visible: labels.doctorReferences.length === 0; anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "没有医生的发作起止标记" } } }
                                    Rectangle { width: 1; height: parent.height; color: "#c9d3db" }
                                    Column { width: (parent.width - 5) / 2; height: parent.height; spacing: 1
                                        Text { font.pixelSize: 11; font.bold: true; color: "#6b4a99"; text: "模型 " + labels.detector + "（参考，" + labels.modelReferences.length + "）" }
                                        KeepListView { id: modelRefView; objectName: "modelRefView"; width: parent.width; height: parent.height - 18; source: function () { return labels.modelReferences }
                                            ScrollBar.vertical: ScrollBar { }
                                            delegate: Rectangle { objectName: "ref_" + modelData.id; width: modelRefView.width; height: 34; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                                Rectangle { width: 5; height: parent.height; color: modelData.color }
                                                Text { x: 9; y: 2; width: parent.width - 11; elide: Text.ElideRight; font.pixelSize: 11; color: "#243746"
                                                    text: modelData.timeText.substring(6, 14) + (modelData.endText ? "–" + modelData.endText.substring(0, 8) : "") + " " + modelData.scoreText }
                                                Text { x: 9; y: 18; width: parent.width - 11; elide: Text.ElideRight; font.pixelSize: 9; color: "#6b7a89"
                                                    text: (modelData.channels > 0 ? modelData.channels + " 通道 · " : "") + (modelData.maskText ? modelData.maskText + " · " : "") + (labels.recordCount > 1 ? modelData.record + " · " : "") + modelData.timeText.substring(0, 5) }
                                                MouseArea { id: modTip; anchors.fill: parent; hoverEnabled: true; onClicked: labels.jumpToMark(modelData.id) }
                                                ToolTip.visible: modTip.containsMouse && modelData.maskTip !== ""; ToolTip.text: modelData.maskTip; ToolTip.delay: 400 }
                                            Text { visible: labels.modelReferences.length === 0; anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: labels.blind ? "盲评中：模型的标签已隐藏" : "还没有模型标签" } } } }
                                    Column { width: parent.width; height: 150; spacing: 1
                                        Text { font.pixelSize: 11; font.bold: true; color: "#1b4f9c"; text: "人工（最终，" + labels.manualSegments.length + "）" }
                                        KeepListView { id: manView; objectName: "manualView"; width: parent.width; height: parent.height - 18; source: function () { return labels.manualSegments }
                                            ScrollBar.vertical: ScrollBar { }
                                            delegate: Rectangle { objectName: "man_" + modelData.id; width: manView.width; height: 34; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                                Rectangle { width: 5; height: parent.height; color: modelData.kind === "span" ? "#1b4f9c" : modelData.kind === "start" ? "#d0364a" : "#1f6fe0" }
                                                Text { x: 9; y: 2; width: parent.width - 11; elide: Text.ElideRight; font.pixelSize: 11; color: "#243746"; font.bold: modelData.selected
                                                    text: modelData.kind === "span" ? modelData.startText.substring(6) + " – " + modelData.endText.substring(6) : modelData.kind === "start" ? "▶ " + modelData.startText.substring(6) + " –（未完成）" : "（未完成）– ◀ " + modelData.endText.substring(6) }
                                                Text { x: 9; y: 18; width: parent.width - 11; elide: Text.ElideRight; font.pixelSize: 9; color: "#6b7a89"
                                                    text: (modelData.kind === "span" ? ((modelData.endT - modelData.startT).toFixed(1) + " s" + (modelData.maskText ? " · " + modelData.maskText : "")) : "缺" + (modelData.kind === "start" ? "结束" : "开始")) + (labels.recordCount > 1 ? " · " + modelData.record : "") + " · " + (modelData.kind === "span" ? modelData.startText.substring(0, 5) : "") + (modelData.badge === "model_auto" ? " · ⚙ 模型自动" : "") + (modelData.track === "manual" && modelData.kind === "span" ? " · 旧草稿：选中后“保存起止”记为最终" : "") }
                                                MouseArea { id: manTip; anchors.fill: parent; hoverEnabled: true; onClicked: labels.jumpTo(modelData.id) }
                                                ToolTip.visible: manTip.containsMouse && modelData.maskTip !== ""; ToolTip.text: modelData.maskTip; ToolTip.delay: 400 }
                                            Text { visible: labels.manualSegments.length === 0; anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "还没有人工段：在上面选“框选一段”或“标开始/结束线”" } } }
                                // the selected segment: its times, and delete
                                Rectangle { objectName: "segmentEditor"; visible: labels.selected.editable === true; width: parent.width; height: visible ? editCol.height + 12 : 0; color: "#f7f9fb"; border.color: "#c9d3db"; radius: 3
                                    Column { id: editCol; x: 6; y: 6; width: parent.width - 12; spacing: 4
                                        property string key: labels.selected.id + "|" + labels.selected.startText + "|" + labels.selected.endText
                                        onKeyChanged: { startField.text = labels.selected.startText ? labels.selected.startText : ""; endField.text = labels.selected.endText ? labels.selected.endText : "" }
                                        Text { font.pixelSize: 12; font.bold: true; color: "#243746"; text: "选中的人工段" + (labels.selected.badge === "model_auto" ? "（⚙ 模型自动）" : "") }
                                        Row { spacing: 4
                                            CL { text: "起"; anchors.verticalCenter: parent.verticalCenter }
                                            CT { id: startField; objectName: "startField"; width: 128; selectByMouse: true; placeholderText: "月-日 时:分:秒" }
                                            CL { text: "止"; anchors.verticalCenter: parent.verticalCenter }
                                            CT { id: endField; objectName: "endField"; width: 128; selectByMouse: true; placeholderText: "月-日 时:分:秒" } }
                                        Flow { width: parent.width; spacing: 4
                                            CB { objectName: "saveBounds"; text: "保存起止"; onClicked: labels.editSelected(startField.text, endField.text) }
                                            CB { text: "起=光标"; onClicked: labels.setBoundaryToCursor("start") }
                                            CB { text: "止=光标"; onClicked: labels.setBoundaryToCursor("end") }
                                            CB { objectName: "deleteSegment"; text: "删除这段"; onClicked: labels.deleteSelected() } }
                                        // what the event is about: the scalp, the contacts, or both ("both" only for a recording whose two branches are in use and share a clock)
                                        Row { objectName: "modalityRow"; visible: labels.selected.track === "final"; spacing: 4
                                            CL { text: "这个事件关于"; anchors.verticalCenter: parent.verticalCenter }
                                            Chip { objectName: "modEeg"; text: "EEG"; checked: labels.selected.modality === "eeg"; onClicked: labels.setSelectedModality("eeg") }
                                            Chip { objectName: "modSeeg"; text: "sEEG"; checked: labels.selected.modality === "seeg"; onClicked: labels.setSelectedModality("seeg") }
                                            Chip { objectName: "modBoth"; text: "两者"; checked: labels.selected.modality === "both"; enabled: labels.selected.canBoth === true; opacity: enabled ? 1.0 : 0.45
                                                ToolTip.visible: hovered && !enabled; ToolTip.text: labels.selected.bothReason ? labels.selected.bothReason : ""; onClicked: labels.setSelectedModality("both") } }
                                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "也可以在波形上拖动这段两端的把手改起止；删错了点“撤销”。" } } }
                                Text { visible: labels.selected.id !== undefined && labels.selected.editable !== true; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#5a6b7c"
                                    text: (labels.selected.trackName ? labels.selected.trackName + "：" : "") + (labels.selected.text ? labels.selected.text : "") + "（参考，不用处理；要记为发作就在这里加一个人工段）" }
                                // the model (collapsed)
                                CB { objectName: "autoToggle"; visible: labels.branchName === "eeg"; height: visible ? implicitHeight : 0; width: parent.width; text: (judgeCol.showAuto ? "▾ " : "▸ ") + "自动判别（模型）" + (labels.scanning ? " · " + Math.round(labels.scanProgress * 100) + " %" : ""); onClicked: judgeCol.showAuto = !judgeCol.showAuto }
                                Column { visible: judgeCol.showAuto && labels.branchName === "eeg"; width: parent.width; spacing: 4
                                    // which models are run (several can be ticked; the same setting as on the preprocessing page) and which one is SHOWN (one at a time)
                                    Flow { width: parent.width; spacing: 4
                                        CL { text: "运行"; height: 26; verticalAlignment: Text.AlignVCenter }
                                        Repeater { model: labels.detectorNames
                                            CK { objectName: "runBox_" + modelData; text: labels.detectorTexts[index]; checked: labels.runDetectors.indexOf(modelData) >= 0
                                                onToggled: { labels.setRunDetector(modelData, checked); checked = Qt.binding(function() { return labels.runDetectors.indexOf(modelData) >= 0 }) } } } }
                                    Flow { width: parent.width; spacing: 4
                                        CL { text: "显示"; height: 26; verticalAlignment: Text.AlignVCenter }
                                        Repeater { model: labels.detectorNames
                                            Chip { objectName: "showModel_" + modelData; text: modelData; enabled: labels.scannedDetectors.indexOf(modelData) >= 0; checked: labels.detector === modelData
                                                ToolTip.visible: hovered; ToolTip.delay: 500; ToolTip.text: enabled ? "波形上、模型栏、概率曲线和阈值都按这个模型" : "这个模型还没有扫描结果：勾上“运行”再点“全段判别”"
                                                onClicked: { labels.setDetector(modelData); checked = Qt.binding(function() { return labels.detector === modelData }) } } } }
                                    Flow { width: parent.width; spacing: 4
                                        CC { objectName: "sourceBox"; implicitWidth: 200; model: ["原始＋模型自己的预处理（推荐）", "最终信号 S7"]; currentIndex: labels.source === "final" ? 1 : 0
                                            onActivated: (i) => labels.setSource(i === 1 ? "final" : "raw") }
                                        CB { objectName: "scanAll"; text: labels.recordCount > 1 ? "全段判别（" + labels.recordCount + " 个记录）" : "全段判别"; enabled: !labels.scanning; onClicked: labels.startScan("all") }
                                        CB { objectName: "scanSel"; text: "判别选区"; enabled: !labels.scanning; onClicked: labels.startScan("selection") }
                                        CB { text: "取消"; visible: labels.scanning; onClicked: labels.cancelScan() } }
                                    Rectangle { visible: labels.scanning; width: parent.width; height: 18; color: "#eef2f5"
                                        Rectangle { width: parent.width * labels.scanProgress; height: parent.height; color: "#cfe8d8" }
                                        Text { x: 4; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 10; color: "#243746"; text: Math.round(labels.scanProgress * 100) + " %  " + labels.scanLabel } }
                                    Row { spacing: 6
                                        CL { text: "阈值"; anchors.verticalCenter: parent.verticalCenter }
                                        Slider { id: thrSlider; objectName: "thresholdSlider"; width: 120; from: 0.2; to: 0.99; value: labels.threshold; stepSize: 0.01; onMoved: labels.setThreshold(value) }
                                        CL { text: labels.threshold.toFixed(2); anchors.verticalCenter: parent.verticalCenter }
                                        CL { text: "最少通道"; anchors.verticalCenter: parent.verticalCenter }
                                        SpinBox { objectName: "minChannels"; from: 0; to: 22; value: labels.minChannels; implicitWidth: 70; implicitHeight: 24; font.pixelSize: 11; onValueModified: labels.setMinChannels(value) } }
                                    Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: labels.scanInfo + "。模型只给参考标签，不会自己变成最终标签。" }
                                    CK { objectName: "blindBox"; text: "盲评（隐藏模型的标签）"; checked: labels.blind; onToggled: { labels.setBlind(checked); checked = Qt.binding(function() { return labels.blind }) } }
                                    Rectangle { width: parent.width; height: autoCol.height + 10; color: "#fff7e6"; border.color: "#e8d3a0"; radius: 3
                                        Column { id: autoCol; x: 6; y: 5; width: parent.width - 12; spacing: 3
                                            CK { objectName: "autoBox"; text: "允许模型自动判别（极少数情况，默认关）"; checked: labels.auto.enabled === true; onToggled: { labels.setModelAuto(checked, autoThr.value); checked = Qt.binding(function() { return labels.auto.enabled === true }) } }
                                            Row { spacing: 6
                                                CL { text: "置信阈值"; anchors.verticalCenter: parent.verticalCenter }
                                                Slider { id: autoThr; width: 110; from: 0.5; to: 1.0; value: labels.auto.threshold ? labels.auto.threshold : 0.9; stepSize: 0.01 }
                                                CL { text: autoThr.value.toFixed(2); anchors.verticalCenter: parent.verticalCenter } }
                                            Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#8a5a00"; text: "开启后，显示的那个模型的、分数≥阈值且至少 3 个通道支持的事件直接成为人工（最终）栏里的一段，带“⚙ 模型自动”，随时可以改或删。" } } } }
                                // the audit log (collapsed)
                                CB { objectName: "auditToggle"; width: parent.width; text: (judgeCol.showAudit ? "▾ " : "▸ ") + "审计日志（最近 " + labels.audit.length + " 条）"; onClicked: judgeCol.showAudit = !judgeCol.showAudit }
                                Column { visible: judgeCol.showAudit; width: parent.width; spacing: 1
                                    Repeater { model: labels.audit
                                        Text { width: judgeCol.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#41546a"; text: modelData.at + " " + modelData.who + "：" + modelData.text + (modelData.blind ? "（盲评中）" : "") } } }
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
                            // which categories the LIST shows (rarely changed: a menu); the waveform only draws seizure starts / ends and what the person added
                            RowLayout { Layout.fillWidth: true; Layout.leftMargin: 4; Layout.rightMargin: 4; spacing: 4
                                CB { objectName: "catMenuButton"; text: "列表类别（" + labels.doctorCategories.filter(function (c) { return c.shown && c.count > 0 }).length + "/" + labels.doctorCategories.filter(function (c) { return c.count > 0 }).length + "）▾"
                                    onClicked: catMenu.open() }
                                Text { Layout.fillWidth: true; font.pixelSize: 10; color: "#6b7a89"; elide: Text.ElideRight; text: "波形上只画发作开始 ▶ / 结束 ◀ 和你加入的" } }
                            Popup { id: catMenu; objectName: "catMenu"; parent: Overlay.overlay; x: Math.max(4, root.width - 330); y: 120; width: 320; padding: 8; focus: true
                                closePolicy: Popup.CloseOnEscape | Popup.CloseOnPressOutside
                                background: Rectangle { color: "#fbfcfd"; border.color: "#9fb0bf"; radius: 4 }
                                contentItem: Flow { spacing: 2
                                    Repeater { model: labels.doctorCategories
                                        CK { objectName: "cat_" + modelData.id; visible: modelData.count > 0; implicitWidth: 150; text: modelData.name + " " + modelData.count; checked: modelData.shown; font.pixelSize: 10
                                            enabled: modelData.count > 0
                                            contentItem: Row { spacing: 3; leftPadding: parent.indicator ? parent.indicator.width + 4 : 0
                                                Rectangle { width: 9; height: 9; y: 5; radius: 2; color: modelData.color }
                                                Text { font.pixelSize: 10; color: modelData.count > 0 ? "#243746" : "#9aa7b4"; text: modelData.name + " " + modelData.count; elide: Text.ElideRight } }
                                            onToggled: { labels.setCategoryShown(modelData.id, checked); checked = Qt.binding(function() { return modelData.shown }) } } } } }
                            // the two columns
                            RowLayout { Layout.fillWidth: true; Layout.preferredHeight: 220; Layout.minimumHeight: 120; spacing: 4
                                ColumnLayout { Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 1; spacing: 1
                                    Text { Layout.leftMargin: 4; font.pixelSize: 11; font.bold: true; color: "#243746"; text: "医生标签（" + labels.doctorLines.length + "）" }
                                    KeepListView { id: lineView; objectName: "lineView"; Layout.fillWidth: true; Layout.fillHeight: true; source: function () { return labels.doctorLines }
                                        follow: labels.doctorLineIndex
                                        delegate: Rectangle { objectName: "line_" + modelData.id; width: lineView.width; height: 34; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                            Rectangle { width: 5; height: parent.height; color: modelData.color }
                                            Text { x: 9; y: 2; font.pixelSize: 11; color: "#243746"; font.bold: modelData.selected; width: parent.width - 78; elide: Text.ElideRight
                                                text: (modelData.role === "start" ? "▶ " : modelData.role === "end" ? "◀ " : "") + modelData.timeText.substring(0, 8) + " " + modelData.text }
                                            Text { x: 9; y: 18; font.pixelSize: 9; color: "#6b7a89"; width: parent.width - 78; elide: Text.ElideRight
                                                text: (labels.recordCount > 1 ? modelData.record + " · " : "") + modelData.categoryName + (modelData.uncertain ? " · 疑似" : "") }
                                            MouseArea { anchors.fill: parent; anchors.rightMargin: 70; onClicked: labels.jumpToLine(modelData.id) }
                                            // what this mark is: a seizure start, an end, or neither (start / end marks are drawn and listed below with the model's labels)
                                            Row { anchors.right: parent.right; anchors.rightMargin: 2; anchors.verticalCenter: parent.verticalCenter; spacing: 1
                                                Repeater { model: [{ r: "start", t: "起", c: "#d0364a" }, { r: "end", t: "止", c: "#1f6fe0" }, { r: "none", t: "无", c: "#667789" }]
                                                    Chip { objectName: "role_" + modelData.r + "_" + lineRow.mid; text: modelData.t; accent: modelData.c; implicitWidth: 22; leftPadding: 2; rightPadding: 2
                                                        checked: lineRow.role === modelData.r; onClicked: labels.setMarkRole(lineRow.mid, modelData.r) } } }
                                            property string mid: modelData.id
                                            property string role: modelData.role
                                            id: lineRow }
                                        Text { visible: labels.doctorLines.length === 0; anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "没有医生标记（或类别被隐藏）" } } }
                                Rectangle { visible: labels.branchName === "eeg"; Layout.fillHeight: true; width: 1; color: "#c9d3db" }
                                ColumnLayout { objectName: "autoColumn"; visible: labels.branchName === "eeg"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredWidth: 1; spacing: 1
                                    Text { Layout.leftMargin: 4; font.pixelSize: 11; font.bold: true; color: "#243746"; text: "自动判别（" + labels.autoLines.length + "）" }
                                    KeepListView { id: autoView; objectName: "autoView"; Layout.fillWidth: true; Layout.fillHeight: true; source: function () { return labels.autoLines }
                                        delegate: Rectangle { objectName: "auto_" + modelData.id; width: autoView.width; height: 34; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                            Rectangle { width: 5; height: parent.height; color: modelData.color }
                                            Text { x: 9; y: 2; font.pixelSize: 11; color: "#243746"; font.bold: modelData.selected; width: parent.width - 11; elide: Text.ElideRight
                                                text: modelData.timeText.substring(0, 8) + (modelData.score >= 0 ? "  " + modelData.score.toFixed(2) : "") }
                                            Text { x: 9; y: 18; font.pixelSize: 9; color: "#6b7a89"; width: parent.width - 11; elide: Text.ElideRight
                                                text: (labels.recordCount > 1 ? modelData.record + " · " : "") + "模型" + (modelData.channels > 0 ? " · " + modelData.channels + " 通道" : "") + (modelData.onWave ? "" : " · 不画") }
                                            MouseArea { anchors.fill: parent; onClicked: labels.jumpToMark(modelData.id) } }
                                        Text { visible: labels.autoLines.length === 0; anchors.centerIn: parent; width: parent.width - 10; horizontalAlignment: Text.AlignHCenter; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"; text: "还没有自动判别的标签（判读页“全段判别”，或预处理页“处理完自动全段判别”）" } } }
                            }
                            // all labels
                            Rectangle { Layout.fillWidth: true; height: 1; color: "#c9d3db" }
                            RowLayout { Layout.fillWidth: true; Layout.leftMargin: 4; Layout.rightMargin: 4; Layout.preferredHeight: 26; spacing: 4
                                Text { font.pixelSize: 11; font.bold: true; color: "#243746"; text: (labels.branchName === "eeg" ? "发作起止与自动判别（" : "发作起止（") + labels.allLabels.length + "）" }
                                Repeater { model: labels.branchName === "eeg" ? labels.allFilterNames : []
                                    Chip { objectName: "allFilter_" + modelData; text: modelData; checked: labels.allFilter === modelData; onClicked: labels.setAllFilter(modelData) } }
                                Item { Layout.fillWidth: true }
                            }
                            KeepListView { id: allView; objectName: "allView"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.minimumHeight: 150; source: function () { return labels.allLabels }
                                ScrollBar.vertical: ScrollBar { }
                                delegate: Rectangle { objectName: "all_" + modelData.id; width: allView.width; height: 44; color: modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                    Rectangle { width: 5; height: parent.height; color: modelData.color }
                                    Text { x: 9; y: 3; font.pixelSize: 11; color: "#243746"; font.bold: modelData.inTop; width: parent.width - 70; elide: Text.ElideRight
                                        text: (modelData.category === "onset" ? "▶ " : modelData.category === "end" ? "◀ " : "") + modelData.timeText.substring(0, 8) + " " + (modelData.source === "auto" ? (modelData.scoreText ? "分数 " + modelData.scoreText : modelData.text) : modelData.text) }
                                    Text { x: 9; y: 20; font.pixelSize: 10; color: "#6b7a89"; width: parent.width - 70; elide: Text.ElideRight
                                        text: modelData.sourceName + " · " + (modelData.source === "auto" ? "自动判别" : modelData.category === "onset" ? "发作开始" : "发作结束") + (labels.recordCount > 1 ? " · " + modelData.record : "") + (modelData.inTop ? "" : " · 不画") }
                                    MouseArea { anchors.fill: parent; anchors.rightMargin: 64; onClicked: labels.jumpToMark(modelData.id) }
                                    CB { objectName: "toTop_" + modelData.id; anchors.right: parent.right; anchors.rightMargin: 3; anchors.verticalCenter: parent.verticalCenter
                                        text: modelData.inTop ? "不画" : "画上"; implicitWidth: 52; implicitHeight: 24; font.pixelSize: 11; leftPadding: 4; rightPadding: 4
                                        ToolTip.visible: hovered; ToolTip.delay: 600; ToolTip.text: "画不画在波形上（只影响显示）"
                                        onClicked: labels.setMarkShown(modelData.id, !modelData.inTop) } }
                                Text { visible: labels.allLabels.length === 0; anchors.centerIn: parent; font.pixelSize: 11; color: "#6b7a89"; text: labels.branchName === "eeg" ? "没有发作起止标记或模型标签" : "没有发作起止标记" } }
                            Text { Layout.fillWidth: true; Layout.margins: 4; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                                text: "在医生栏把一条设成“起/止”，它就进到这里（并画在波形上）；“无”就拿出去。只影响显示，不是判读。" }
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
