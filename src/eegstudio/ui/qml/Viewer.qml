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
    property int paneCount: (backend.mode === "single" || backend.mode === "overlay") ? 1 : 2

    Keys.onPressed: (e) => {
        if (e.key === Qt.Key_Left) backend.panFraction(0, -0.1)
        else if (e.key === Qt.Key_Right) backend.panFraction(0, 0.1)
        else if (e.key === Qt.Key_Plus || e.key === Qt.Key_Equal) backend.zoomCentre(0, 1.25)
        else if (e.key === Qt.Key_Minus) backend.zoomCentre(0, 0.8)
        else if (e.key === Qt.Key_Home) backend.fitAll()
        else if (e.key === Qt.Key_BracketLeft) backend.nextBad(-1)
        else if (e.key === Qt.Key_BracketRight) backend.nextBad(1)
        else return
        e.accepted = true
    }

    // compact controls: the default Basic-style buttons are far too tall for a toolbar over 19+ waveforms
    component CB: Button { font.pixelSize: 12; implicitHeight: 24; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 8; rightPadding: 8 }
    component CK: CheckBox { font.pixelSize: 12; implicitHeight: 24; topPadding: 0; bottomPadding: 0; spacing: 4 }
    component CC: ComboBox { font.pixelSize: 12; implicitHeight: 24; topPadding: 0; bottomPadding: 0 }
    component CL: Label { font.pixelSize: 12 }
    component CT: TextField { font.pixelSize: 12; implicitHeight: 24; topPadding: 2; bottomPadding: 2 }

    component Pane: Item {
        id: pane
        property int index: 0
        property var info: backend.panes.length > index ? backend.panes[index] : null
        width: parent ? parent.width / root.paneCount : 0
        height: parent ? parent.height : 0

        Rectangle { id: titleBar; width: parent.width; height: root.titleH; color: index === 0 ? "#dfe8ee" : "#e9e2f0"
            Text { anchors.verticalCenter: parent.verticalCenter; x: 6; font.pixelSize: 12; color: "#243746"; text: pane.info ? pane.info.title : "" } }

        // label lanes: doctor / model / manual / final
        Item { id: lanes; x: 54; y: root.titleH; width: parent.width - 54; height: root.lanesH; clip: true
            Repeater { model: 4
                Rectangle { y: index * root.laneH; width: lanes.width; height: root.laneH; color: index % 2 ? "#f6f8fa" : "#eef2f5" } }
            Repeater { model: ["医生", "模型", "人工", "最终"]
                Text { y: index * root.laneH + 1; x: 2; font.pixelSize: 10; color: "#8796a5"; text: modelData } }
            Repeater { model: pane.info ? pane.info.labels : []
                Rectangle {
                    x: modelData.x; y: modelData.lane * root.laneH + 1
                    width: modelData.flag ? 3 : Math.max(modelData.w, 2); height: root.laneH - 2
                    color: modelData.color; opacity: modelData.status === "rejected" ? 0.35 : 0.9
                    Text { visible: parent.width > 30; anchors.verticalCenter: parent.verticalCenter; x: 3; width: parent.width - 6
                        elide: Text.ElideRight; font.pixelSize: 10; color: "white"; text: modelData.text }
                }
            }
        }

        // channel names, aligned with the rows of the plot
        Item { id: names; x: 0; y: root.titleH + root.lanesH; width: 54; height: parent.height - y; clip: true
            Repeater { model: pane.info ? pane.info.rows : []
                Text { y: modelData.y - height / 2; x: 2; width: 50; elide: Text.ElideRight; font.pixelSize: 10; color: "#41546a"; text: modelData.name }
            }
        }

        Item { id: plot; x: 54; y: root.titleH + root.lanesH; width: parent.width - 54; height: parent.height - y; clip: true
            // quality masks (below the traces)
            Repeater { model: pane.info ? pane.info.masks : []
                Rectangle { x: modelData.x; y: modelData.y; width: modelData.w; height: modelData.h; color: modelData.color
                    opacity: modelData.status === "invalid" ? 0.20 : 0.14 }
            }
            WaveItem { objectName: "wave_" + pane.index + "_0"; anchors.fill: parent }
            WaveItem { objectName: "wave_" + pane.index + "_1"; anchors.fill: parent; opacity: 0.8 }
            // label spans tinted over all channels, with an edge line at each end
            Repeater { model: pane.info ? pane.info.labels : []
                Item { x: modelData.x; width: Math.max(modelData.w, 1); height: plot.height
                    Rectangle { anchors.fill: parent; visible: !modelData.flag; color: modelData.color; opacity: 0.08 }
                    Rectangle { width: 1; height: parent.height; color: modelData.color; opacity: 0.7 }
                    Rectangle { x: parent.width - 1; visible: !modelData.flag; width: 1; height: parent.height; color: modelData.color; opacity: 0.7 }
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
                onPressed: (m) => { lastX = m.x; pressX = m.x; moved = false; root.forceActiveFocus() }
                onPositionChanged: (m) => {
                    if (!pressed) return
                    if (Math.abs(m.x - pressX) > 3) moved = true
                    if (backend.tool === "analysis") backend.setSelectionFraction(pane.index, Math.max(0, Math.min(pressX, m.x)) / plot.width, Math.min(plot.width, Math.max(pressX, m.x)) / plot.width)
                    else if (backend.tool === "browse") { backend.drag(pane.index, m.x - lastX, plot.width); lastX = m.x }
                }
                onReleased: (m) => { if (!moved) backend.setCursorFraction(pane.index, m.x / plot.width, 0)
                    else if (backend.tool === "analysis") { tabs.currentIndex = 2; analysis.run() } }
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
            Text { anchors.verticalCenter: parent.verticalCenter; x: 8; font.pixelSize: 12; color: "white"; text: backend.status } }

        // controls
        Flow { Layout.fillWidth: true; Layout.margins: 3; spacing: 4
            Repeater { model: [["single", "单窗"], ["split", "左右分屏"], ["overlay", "叠加"], ["diff", "差值"]]
                CB { text: modelData[1]; checkable: true; checked: backend.mode === modelData[0]; onClicked: backend.setMode(modelData[0]) } }
            CL { text: "A" }
            CC { id: stepA; implicitWidth: 150; model: backend.steps; textRole: "label"
                currentIndex: Math.max(0, backend.steps.findIndex(s => s.key === backend.paneKeys[0])); onActivated: backend.setStep(0, backend.steps[currentIndex].key) }
            CL { text: "B" }
            CC { id: stepB; implicitWidth: 150; model: backend.steps; textRole: "label"
                currentIndex: Math.max(0, backend.steps.findIndex(s => s.key === backend.paneKeys[1])); onActivated: backend.setStep(1, backend.steps[currentIndex].key) }
            CB { text: "对比上一步"; onClicked: backend.compareWithPrevious(backend.paneKeys[1]) }
            CK { text: "时间联动"; checked: backend.links.time; onToggled: backend.setLink("time", checked) }
            CK { text: "光标联动"; checked: backend.links.cursor; onToggled: backend.setLink("cursor", checked) }
            CK { text: "幅值联动"; checked: backend.links.gain; onToggled: backend.setLink("gain", checked) }
        }
        Flow { Layout.fillWidth: true; Layout.margins: 3; spacing: 4
            CL { text: "导联" }
            CC { implicitWidth: 130; model: backend.montageNames; onActivated: backend.setMontage(currentText) }
            CL { text: "显示滤波" }
            CC { implicitWidth: 150; model: backend.filterNames; onActivated: backend.setFilterPreset(currentText) }
            CL { text: "坏段" }
            CC { implicitWidth: 80; model: backend.badDisplayNames; onActivated: backend.setBadDisplay(currentText) }
            CK { text: "显示掩码"; checked: true; onToggled: backend.setShowMasks(checked) }
            CB { text: "自动增益"; checkable: true; checked: true; onClicked: backend.setGainMode(checked ? "auto" : "fixed") }
            Repeater { model: [["browse", "浏览"], ["annotate", "标注"], ["analysis", "分析/框选"]]
                CB { text: modelData[1]; checkable: true; checked: backend.tool === modelData[0]; onClicked: backend.setTool(modelData[0]) } }
            CB { text: "全程"; onClicked: backend.fitAll() }
        }

        RowLayout { Layout.fillWidth: true; Layout.fillHeight: true; spacing: 0
            Item { id: panes; Layout.fillWidth: true; Layout.fillHeight: true
                Row { anchors.fill: parent
                    Pane { index: 0 }
                    Rectangle { width: root.paneCount === 2 ? 1 : 0; height: parent.height; color: "#9fb0bf" }
                    Pane { index: 1; visible: root.paneCount === 2 }
                }
            }
            Rectangle { Layout.fillHeight: true; width: 1; color: "#c9d3db" }
            Rectangle { objectName: "drawer"; Layout.fillHeight: true; Layout.preferredWidth: 300; Layout.maximumWidth: 300; clip: true; color: "#f7f9fb"
                ColumnLayout { anchors.fill: parent; spacing: 0
                    TabBar { id: tabs; objectName: "tabs"; Layout.fillWidth: true
                        TabButton { text: "坏道清单"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 80 }
                        TabButton { text: "通道"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 80 }
                        TabButton { text: "分析"; font.pixelSize: 12; implicitHeight: 26; implicitWidth: 80 }
                    }
                    StackLayout { Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: tabs.currentIndex
                        // bad stretches
                        ColumnLayout { spacing: 2
                            RowLayout { Layout.margins: 4
                                CL { text: "操作者" }
                                CT { Layout.fillWidth: true; implicitWidth: 60; placeholderText: "姓名（决定会被记录）"; text: backend.operatorName; onTextEdited: backend.operatorName = text }
                            }
                            RowLayout { Layout.margins: 4
                                CB { text: "◀ 上一个"; onClicked: backend.nextBad(-1) }
                                CB { text: "下一个 ▶"; onClicked: backend.nextBad(1) }
                                CL { text: backend.badList.length + " 段" }
                            }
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
                            }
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
            Repeater { model: backend.overview.density ? backend.overview.density : []
                Rectangle { x: modelData.x * overview.width; width: Math.max(modelData.w * overview.width, 1); y: 0; height: 18; color: "#d0364a"; opacity: modelData.a } }
            Repeater { model: backend.overview.labels ? backend.overview.labels : []
                Rectangle { x: modelData.x * overview.width; width: Math.max(modelData.flag ? 2 : modelData.w * overview.width, 2); y: 20 + modelData.lane * 5; height: 5; color: modelData.color } }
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
