import QtQuick
import QtQuick.Controls
import QtQuick.Layouts
import QtQuick.Dialogs

// ② the sEEG branch's preprocessing over the patient's timeline, one step per page (the same workbench as the EEG branch's, bound to ``seegPrep``):
//   ① quality assessment over the timeline + the contacts removed (suggestions are not ticked; in force when confirmed)  ② bad stretches (stimulation + short stretches)
//   ③ high-pass + notch  ④ low-pass + decimation  ⑤ reference  ⑥ HFO band  ⑦ audit
//   left:  the steps and the selected step's parameters, preview / run up to it / confirm it
//   right: what the step needs to be judged: the time-frequency picture of a contact, the spectrogram wall and the contact table (①), the marks in the viewer (②),
//          the reference editor (⑤), the causality of the parameters (③④⑥⑦)
Rectangle {
    id: page
    color: "#f4f7f9"
    readonly property var ovLay: seeg.overviewLayout  // (read once per change: the layout has a row per contact, and each read from Python converts all of it again)
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    component Lbl: Text { font.pixelSize: 12; color: "#243746"; verticalAlignment: Text.AlignVCenter }
    readonly property var kindColor: ({ "causal": "#2e9b5b", "range": "#c98a00", "noncausal": "#c4552b", "note": "#8795a3" })
    readonly property string step: seegPrep.selected
    property bool showTable: false
    readonly property int pane: step === "s_corr" ? 0 : step === "s_bad" ? 1 : step === "s_ref" ? 2 : 3

    FileDialog { id: exportDialog; title: "导出 sEEG 参数"; fileMode: FileDialog.SaveFile; nameFilters: ["参数文件 (*.json)"]; defaultSuffix: "json"; onAccepted: seegPrep.exportParams(selectedFile.toString()) }
    FileDialog { id: importDialog; title: "导入 sEEG 参数"; fileMode: FileDialog.OpenFile; nameFilters: ["参数文件 (*.json)"]; onAccepted: seegPrep.importParams(selectedFile.toString()) }
    Menu { id: paramMenu; objectName: "seegParamMenu"
        Repeater { model: seegPrep.presets
            MenuItem { objectName: "preset_" + modelData.key; text: "用“" + modelData.label + "”这套默认参数" + (seegPrep.preset === modelData.key ? "（现在就是）" : ""); onTriggered: seegPrep.applyPreset(modelData.key) } }
        MenuSeparator { }
        MenuItem { objectName: "seegExportParams"; text: "导出参数…"; onTriggered: exportDialog.open() }
        MenuItem { objectName: "seegImportParams"; text: "导入参数…（这个病人的所有记录用这套）"; onTriggered: importDialog.open() }
        MenuSeparator { }
        MenuItem { objectName: "seegResetParams"; text: "恢复默认参数（剔除的触点不变）"; onTriggered: seegPrep.resetDefaults() } }

    ColumnLayout { anchors.fill: parent; spacing: 0
        // ---- header: the patient's timeline, the state of the result, the presets and the whole run
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 56; color: "#243746"
            Column { x: 10; y: 6; spacing: 2
                Text { objectName: "seegPrepTitle"; font.pixelSize: 14; font.bold: true; color: "white"; text: "② sEEG 预处理 · " + seegPrep.recordInfo }
                Row { spacing: 8
                    Rectangle { y: 3; width: 10; height: 10; radius: 5; color: seegPrep.state === "fresh" ? "#4cc27f" : seegPrep.state === "stale" ? "#e0a020" : "#9aa7b4" }
                    Text { objectName: "seegStateText"; font.pixelSize: 12; color: "#dfe8ee"
                        text: seegPrep.stateText + " · " + (seegPrep.preset === "causal" ? "参数＝“因果”这套" : seegPrep.preset === "retro" ? "参数＝“非因果”这套" : "参数：改过单项") + " · " + (seegPrep.causal ? "整体因果" : "含非因果的部分") } } }
            Row { anchors.right: parent.right; anchors.rightMargin: 8; anchors.verticalCenter: parent.verticalCenter; spacing: 6
                CB { objectName: "seegParamsButton"; text: "参数 ▾"; enabled: !seegPrep.running; onClicked: paramMenu.popup() }
                CB { objectName: "seegRunAll"; text: seegPrep.running ? "处理中…" : "全部运行"; enabled: seegPrep.canRun && !seegPrep.previewing; onClicked: seegPrep.run() }
                CB { text: "取消"; visible: seegPrep.running || seegPrep.previewing; onClicked: seegPrep.cancel() } } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: seegPrep.running || seegPrep.previewing || seegPrep.message !== "" || seeg.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: seegPrep.running || seegPrep.previewing; width: parent.width * seegPrep.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "seegPrepMessage"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"; width: parent.width - 16; elide: Text.ElideRight
                text: seegPrep.running || seegPrep.previewing ? Math.round(seegPrep.progress * 100) + " %  " + seegPrep.progressLabel : seegPrep.message !== "" ? seegPrep.message : seeg.message } }

        RowLayout { Layout.fillWidth: true; Layout.fillHeight: true; spacing: 0
            // ---------------------------------------------------------------- the steps
            Rectangle { Layout.preferredWidth: 470; Layout.fillHeight: true; color: "#eef2f5"; border.color: "#d3dbe2"
                Flickable { anchors.fill: parent; anchors.margins: 8; contentHeight: wbcol.height; clip: true
                    ScrollBar.vertical: ScrollBar { }
                    Column { id: wbcol; width: parent.width - 12; spacing: 6
                        StepWorkbench { objectName: "seegWorkbench"; width: parent.width; be: seegPrep; showChecks: false } } } }

            // ---------------------------------------------------------------- what the selected step is judged by
            ColumnLayout { Layout.fillWidth: true; Layout.fillHeight: true; spacing: 0
            StackLayout { objectName: "seegEvidence"; Layout.fillWidth: true; Layout.fillHeight: true; currentIndex: page.pane
                // 0 (①): the overview of the patient's whole timeline (every contact a row), the time-frequency pictures of the contact in focus, a record's own
                //        exceptions, and (folded) the table of the open record's numbers
                ColumnLayout { spacing: 0
                    RowLayout { objectName: "overviewBar"; Layout.fillWidth: true; Layout.leftMargin: 6; Layout.rightMargin: 6; Layout.topMargin: 4; spacing: 4
                        Lbl { font.bold: true; text: "全时间线总览（" + seegPrep.recordIds.length + " 个记录）" }
                        CB { objectName: "ovMode_band"; text: "能量带"; checkable: true; checked: seeg.overviewOptions.mode === "band"; onClicked: seeg.setOverviewOption("mode", "band") }
                        CB { objectName: "ovMode_tf"; text: "迷你时频"; checkable: true; checked: seeg.overviewOptions.mode === "tf"; onClicked: seeg.setOverviewOption("mode", "tf") }
                        ComboBox { objectName: "ovBand"; visible: seeg.overviewOptions.mode === "band"; implicitWidth: 130; implicitHeight: 24; font.pixelSize: 11
                            model: seeg.overviewOptions.bands ? seeg.overviewOptions.bands.map(b => b.label) : []
                            currentIndex: seeg.overviewOptions.bands ? Math.max(0, seeg.overviewOptions.bands.findIndex(b => b.key === seeg.overviewOptions.band)) : 0
                            onActivated: (k) => seeg.setOverviewOption("band", seeg.overviewOptions.bands[k].key) }
                        Lbl { font.pixelSize: 11; text: "行高" }
                        Repeater { model: [{ k: "fit", t: "一屏" }, { k: "6", t: "中" }, { k: "12", t: "大" }]
                            CB { objectName: "ovRows_" + modelData.k; text: modelData.t; checkable: true; checked: seeg.overviewOptions.rows === modelData.k; leftPadding: 6; rightPadding: 6
                                onClicked: seeg.setOverviewOption("rows", modelData.k) } }
                        CheckBox { objectName: "ovOverlay"; text: "叠加坏段/电刺激"; font.pixelSize: 11; checked: seeg.overviewOptions.overlay === true; onClicked: seeg.setOverviewOption("overlay", checked ? "on" : "off") }
                        Item { Layout.fillWidth: true }
                        // (a drop-down, not a button per shaft: 13-14 shafts would make the page wider than the window)
                        ComboBox { objectName: "ovShaft"; implicitWidth: 110; implicitHeight: 24; font.pixelSize: 11; model: ["全部电极轴"].concat(seeg.shafts.map(x => "电极轴 " + x))
                            currentIndex: seeg.overviewOptions.shaft === "" ? 0 : Math.max(0, seeg.shafts.indexOf(seeg.overviewOptions.shaft) + 1)
                            onActivated: (k) => seeg.setOverviewOption("shaft", k === 0 ? "" : seeg.shafts[k - 1]) } }
                    // the record boundaries and names above the picture
                    Item { Layout.fillWidth: true; Layout.preferredHeight: 16
                        Repeater { model: page.ovLay.records ? page.ovLay.records : []
                            Text { x: 6 + modelData.x0; width: modelData.x1 - modelData.x0; y: 2; elide: Text.ElideRight; font.pixelSize: 10; color: modelData.id === seeg.currentId ? "#243746" : "#6b7a89"
                                font.bold: modelData.id === seeg.currentId; text: modelData.label } } }
                    Rectangle { id: ovBox; objectName: "overviewBox"; Layout.fillWidth: true; Layout.fillHeight: true; Layout.preferredHeight: page.height * 0.42; Layout.leftMargin: 6; Layout.rightMargin: 6
                        color: "#e6ebf0"; border.color: "#c9d3db"; clip: true
                        onWidthChanged: seeg.setOverviewSize(width - 14, height - 4)
                        onHeightChanged: seeg.setOverviewSize(width - 14, height - 4)
                        Component.onCompleted: seeg.setOverviewSize(width - 14, height - 4)
                        Flickable { id: ovFlick; anchors.fill: parent; contentWidth: ovImage.implicitWidth; contentHeight: ovImage.implicitHeight; clip: true
                            ScrollBar.vertical: ScrollBar { }
                            Item { width: ovImage.implicitWidth; height: ovImage.implicitHeight
                                Image { id: ovImage; objectName: "overviewImage"; source: page.ovLay.rows && page.ovLay.rows.length > 0 ? seeg.overviewSource : ""; cache: false; fillMode: Image.Pad }
                                // the shafts' names at their first row (and every contact's name when the rows are tall enough)
                                Repeater { model: page.ovLay.row_h >= 11 ? page.ovLay.rows : page.ovLay.shafts ? page.ovLay.shafts : []
                                    Rectangle { x: 1; y: modelData.y0; width: ovName.implicitWidth + 4; height: Math.min(12, Math.max(9, page.ovLay.row_h)); color: "#b3ffffff"; radius: 2
                                        Text { id: ovName; x: 2; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 9; color: "#243746"; text: modelData.name } } }
                                // the contact in focus
                                Rectangle { objectName: "overviewFocus"; color: "transparent"; border.color: "#ffcc33"; border.width: 1; x: 0; width: ovImage.implicitWidth; height: Math.max(2, page.ovLay.row_h)
                                    property var row: page.ovLay.rows ? page.ovLay.rows.find(r => r.name === seeg.focus) : undefined
                                    visible: row !== undefined; y: row !== undefined ? row.y0 : 0 }
                                MouseArea { objectName: "overviewArea"; anchors.fill: parent; hoverEnabled: true
                                    onPositionChanged: (m) => ovHover.text = seeg.overviewInfo(m.x, m.y)
                                    onExited: ovHover.text = ""
                                    onClicked: (m) => { if (seeg.overviewClick(m.x, m.y) !== "") focusPanel.forceActiveFocus() } } } }
                        Text { visible: !(page.ovLay.rows && page.ovLay.rows.length > 0); anchors.centerIn: parent; width: parent.width - 40; wrapMode: Text.WordWrap; horizontalAlignment: Text.AlignHCenter
                            font.pixelSize: 12; color: "#6b7a89"; text: page.ovLay.empty ? page.ovLay.empty : "" } }
                    Text { id: ovHover; objectName: "overviewHover"; Layout.fillWidth: true; Layout.leftMargin: 8; Layout.preferredHeight: 16; font.pixelSize: 11; color: "#243746"; elide: Text.ElideRight; text: "" }
                    Text { Layout.fillWidth: true; Layout.leftMargin: 8; Layout.preferredHeight: 14; font.pixelSize: 10; color: "#6b7a89"; elide: Text.ElideRight
                        text: "左边的条＝坏时间占比（红＝评估建议剔除，没有替你勾上；深色边＝你勾了）；所有触点共用色标；红＝坏段，浅红＝统计异常，蓝＝电刺激；点一下看那个触点的那个时刻" }
                    SeegFocus { id: focusPanel; Layout.fillWidth: true; Layout.preferredHeight: Math.max(220, page.height * 0.30) }
                }
                // 1 (②): the statistics of the bad time per contact over the timeline (tick to remove), then the marks, judged in the viewer stretch by stretch
                Flickable { contentHeight: mcol.height + 16; clip: true
                    Column { id: mcol; x: 12; y: 10; width: parent.width - 24; spacing: 8
                        Lbl { font.bold: true; text: "坏段比例统计（这个病人的所有记录）" }
                        Lbl { objectName: "badStatsText"; font.pixelSize: 11; color: "#6b7a89"; text: seegPrep.badStats.text }
                        Row { spacing: 0; visible: badList.count > 0
                            Repeater { model: [{ w: 34, t: "剔除" }, { w: 62, t: "触点" }, { w: 150, t: "坏时间" }, { w: 70, t: "硬故障" }, { w: 280, t: "主要原因" }, { w: 120, t: "" }]
                                Lbl { width: modelData.w; font.pixelSize: 10; color: "#6b7a89"; text: modelData.t } } }
                        ListView { id: badList; objectName: "badStatsList"; width: parent.width; height: Math.min(contentHeight, Math.max(160, page.height * 0.38)); clip: true
                            model: seegPrep.badStats.rows; property string open: ""
                            ScrollBar.vertical: ScrollBar { }
                            delegate: Rectangle { objectName: "bad_" + modelData.name; width: badList.width; height: badList.open === modelData.name ? 24 + 18 * Math.ceil(modelData.perRecord.length / 4) : 24
                                color: modelData.ticked ? "#f8eadb" : modelData.name === seeg.focus ? "#fff1c7" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                MouseArea { anchors.fill: parent; onClicked: { badList.open = badList.open === modelData.name ? "" : modelData.name; seeg.setFocus(modelData.name) } }
                                Row { x: 0; y: 1; height: 22
                                    CheckBox { objectName: "badTick_" + modelData.name; width: 34; height: 22; padding: 0; checked: modelData.ticked || modelData.byCorr; enabled: !modelData.byCorr
                                        onClicked: seegPrep.toggleChannel("contacts.remove_bad", modelData.name) }
                                    Text { width: 62; height: 22; verticalAlignment: Text.AlignVCenter; font.pixelSize: 12; font.bold: modelData.candidate; text: modelData.name }
                                    Item { width: 150; height: 22
                                        Rectangle { y: 7; width: 90; height: 8; color: "#dde4ea" }
                                        Rectangle { y: 7; width: 90 * Math.min(1, modelData.share / 100); height: 8; color: modelData.candidate ? "#d0364a" : "#e0a020" }
                                        Text { x: 96; height: 22; verticalAlignment: Text.AlignVCenter; font.pixelSize: 11; text: modelData.share + " %" } }
                                    Text { width: 70; height: 22; verticalAlignment: Text.AlignVCenter; font.pixelSize: 11; color: modelData.hardShare > 0 ? "#a06a00" : "#243746"; text: modelData.hardShare + " %" }
                                    Text { width: 280; height: 22; verticalAlignment: Text.AlignVCenter; font.pixelSize: 10; elide: Text.ElideRight; text: modelData.reasons }
                                    Text { width: 120; height: 22; verticalAlignment: Text.AlignVCenter; font.pixelSize: 11; color: "#d0364a"
                                        text: modelData.byCorr ? "第 ① 步已勾" : modelData.ticked ? "勾选剔除（待确认）" : modelData.candidate ? "建议剔除" : "" } }
                                Flow { visible: badList.open === modelData.name; x: 96; y: 24; width: parent.width - 100; spacing: 12
                                    Repeater { model: modelData.perRecord
                                        Text { font.pixelSize: 10; color: "#6b7a89"; text: modelData.id + " " + modelData.share + " %" } } } } }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                            text: "点一行看每个记录的占比；勾上的触点在确认这一步时在所有记录里去掉（也可以勾任何一个触点，包括不在表里的：用下面的触点数值表）。电刺激和全部触点同时出问题的时间不计入。" }
                        Lbl { font.bold: true; text: "电刺激段和短时坏段（剔除坏触点之后剩下的触点上）" }
                        Repeater { model: seeg.marksSummary
                            Row { spacing: 6
                                Lbl { width: 110; font.bold: true; text: modelData.reason }
                                Lbl { objectName: "marks_" + modelData.key; font.pixelSize: 11; text: modelData.marks + " 段 · " + modelData.contacts + " 个触点 · " + modelData.seconds + " 秒" } } }
                        Lbl { visible: seeg.marksSummary.length === 0; font.pixelSize: 11; color: "#6b7a89"; text: "这个记录还没有标出的段（坏段要先运行这一步的评估）" }
                        CB { objectName: "checkMarks"; text: "到查看器里逐段看 →"; onClicked: seeg.checkMarks() }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#6b7a89"
                            text: "在查看器右边的“标出”标签里逐段看：可以“不是坏段”撤掉一段，也可以框选后“标出这段”；你的修改记在各自的记录里，这一步和后面步骤的确认会因此失效，要重新确认。" } } }
                // 2 (⑤): the reference, edited by clicking contacts
                ColumnLayout { spacing: 6
                    Item { Layout.preferredHeight: 6 }
                    Lbl { Layout.leftMargin: 12; font.bold: true; text: "参考：" + seeg.params.montageLabel + "；结果 " + seeg.montageRows.length + " 行" }
                    Text { Layout.leftMargin: 12; Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#8a5a00"; visible: seeg.montageDropped.length > 0
                        text: "没有行的：" + seeg.montageDropped.slice(0, 8).join("；") + (seeg.montageDropped.length > 8 ? " …" : "") }
                    Text { Layout.leftMargin: 12; Layout.fillWidth: true; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                        text: "手动设置：在下面的触点表里勾选触点，再点——双极：勾恰好两个，“加入/去掉这一对”；平均：勾若干，“放进一个新组”或“不参与平均”。Laplacian 不能手动改。改动写进这个病人的参数表（所有记录）。" }
                    Flow { Layout.leftMargin: 12; Layout.fillWidth: true; spacing: 4
                        CB { objectName: "pairButton"; text: "加入/去掉这一对"; onClicked: seeg.toggleSelectedPair() }
                        CB { objectName: "groupButton"; text: "放进一个新组"; onClicked: seeg.groupSelected() }
                        CB { objectName: "ungroupButton"; text: "不参与平均"; onClicked: seeg.ungroupSelected() }
                        CB { objectName: "resetMontage"; text: "清除手动设置"; visible: seeg.params.montageManual; onClicked: seeg.resetMontage() } }
                    ListView { id: rtable; objectName: "refContactTable"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: seeg.contacts
                        ScrollBar.vertical: ScrollBar { }
                        delegate: Rectangle { width: rtable.width; height: 24; color: modelData.removed ? "#f3dde0" : modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                            Row { x: 6; anchors.verticalCenter: parent.verticalCenter
                                CheckBox { objectName: "refCheck_" + modelData.name; width: 28; height: 22; padding: 0; checked: modelData.selected; enabled: !modelData.removed; onClicked: seeg.toggleSelect(modelData.name) }
                                Text { width: 80; font.pixelSize: 12; text: modelData.name }
                                Text { font.pixelSize: 11; color: "#d0364a"; text: modelData.removed ? "已剔除" : "" } } } } }
                // 3 (③ ④ ⑥ ⑦): what the parameters mean for the timing of the output
                Flickable { contentHeight: ccol.height + 16; clip: true
                    Column { id: ccol; x: 12; y: 10; width: parent.width - 24; spacing: 6
                        Lbl { objectName: "seegCausalOverall"; font.bold: true; color: seegPrep.causal ? "#2e9b5b" : "#c4552b"; text: seegPrep.causal ? "现在的处理：整体因果" : "现在的处理：含非因果的部分（逐项见下）" }
                        Repeater { model: seegPrep.causalityItems
                            Row { spacing: 5
                                Rectangle { width: 86; height: 16; radius: 3; color: page.kindColor[modelData.kind]
                                    Text { anchors.centerIn: parent; font.pixelSize: 9; color: "white"; text: modelData.tag } }
                                Text { objectName: "causal_" + index; width: ccol.width - 94; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#243746"; text: modelData.part + "——" + modelData.text } } }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                            text: "“预览”只算查看器里的当前窗口（前面多算 20 秒让滤波器稳定）；“运行到此步”把这一步对病人的所有记录整段算一遍存下来，之后任意缩放都能看。⑤ 的阶段只供显示：FIR 链里高通在降采样之后，最终结果由完整的链算出。" } } }
                }
                // ① ② : the contact table of the open record (tick contacts for the step on screen's list)
                        Rectangle { objectName: "exceptionsRow"; visible: (page.step === "s_corr" || page.step === "s_bad") && seeg.focus !== "" && seegPrep.recordIds.length > 1; Layout.fillWidth: true; Layout.preferredHeight: visible ? 30 : 0; color: "#e9eef2"
                            Row { x: 6; anchors.verticalCenter: parent.verticalCenter; spacing: 4
                                Lbl { text: seeg.focus + " 在单个记录里例外：" }
                                Repeater { model: seegPrep.recordIds
                                    Row { spacing: 2
                                        readonly property var ex: seegPrep.exceptions.find(e => e.record === modelData && e.contact === seeg.focus)
                                        Lbl { font.pixelSize: 11; text: modelData }
                                        CB { objectName: "exKeep_" + modelData; text: "保留"; checkable: true; checked: parent.ex !== undefined && parent.ex.action === "keep"
                                            onClicked: seegPrep.setException(modelData, seeg.focus, checked ? "keep" : "clear") }
                                        CB { objectName: "exRemove_" + modelData; text: "只这里去掉"; checkable: true; checked: parent.ex !== undefined && parent.ex.action === "remove"
                                            onClicked: seegPrep.setException(modelData, seeg.focus, checked ? "remove" : "clear") } } } } }
                        RowLayout { visible: page.pane <= 1; Layout.fillWidth: true; Layout.margins: 4; spacing: 6
                            CB { objectName: "tableToggle"; text: (page.showTable ? "▾ " : "▸ ") + "触点数值表（这个记录，" + seeg.contacts.length + " 个）"; onClicked: page.showTable = !page.showTable }
                            Item { Layout.fillWidth: true }
                            CB { visible: page.showTable; text: seeg.sortBy === "score" ? "按分数排序" : "按文件顺序"; onClicked: seeg.setSort(seeg.sortBy === "score" ? "name" : "score") }
                            CB { visible: page.showTable; text: "清除选择"; onClicked: seeg.clearSelection() }
                            CB { objectName: "removeButton"; text: seeg.selected.length > 0 ? "勾选剔除（选中的 " + seeg.selected.length + " 个）" : "勾选剔除 " + seeg.focus
                                onClicked: seeg.selected.length > 0 ? seeg.removeSelected() : seegPrep.setProposed(seeg.focus, true) }
                            CB { objectName: "restoreButton"; text: seeg.selected.length > 0 ? "取消剔除（选中的）" : "取消剔除 " + seeg.focus
                                onClicked: seeg.selected.length > 0 ? seeg.restoreSelected() : seegPrep.setProposed(seeg.focus, false) } }
                        ListView { id: ctable; objectName: "contactTable"; visible: page.showTable && page.pane <= 1; Layout.fillWidth: true; Layout.preferredHeight: visible ? Math.max(120, page.height * 0.22) : 0; clip: true; model: seeg.contacts
                            ScrollBar.vertical: ScrollBar { }
                            delegate: Rectangle { objectName: "contact_" + modelData.name; width: ctable.width; height: 24
                                color: modelData.removed ? "#f3dde0" : modelData.proposed ? "#f8eadb" : modelData.name === seeg.focus ? "#fff1c7" : modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                                MouseArea { objectName: "contactRow_" + modelData.name; anchors.fill: parent; onClicked: { seeg.setFocus(modelData.name); focusPanel.forceActiveFocus() } }
                                Row { x: 6; anchors.verticalCenter: parent.verticalCenter
                                    CheckBox { objectName: "contactCheck_" + modelData.name; width: 28; height: 22; padding: 0; checked: modelData.selected; onClicked: seeg.toggleSelect(modelData.name) }
                                    Text { width: 62; font.pixelSize: 12; font.bold: modelData.score > 0; text: modelData.name }
                                    Text { width: 40; font.pixelSize: 11; color: modelData.score >= 2 ? "#a06a00" : "#243746"; text: modelData.score }
                                    Text { width: 62; font.pixelSize: 11; text: modelData.std == null ? "—" : modelData.std }
                                    Text { width: 66; font.pixelSize: 11; text: modelData.nbcorr == null ? "—" : modelData.nbcorr }
                                    Text { width: 52; font.pixelSize: 11; text: modelData.rail == null ? "—" : modelData.rail }
                                    Text { width: 52; font.pixelSize: 11; text: modelData.flat == null ? "—" : modelData.flat }
                                    Text { width: 190; font.pixelSize: 10; color: "#8a5a00"; elide: Text.ElideRight; text: modelData.flagged }
                                    Text { width: 140; font.pixelSize: 11; color: "#d0364a"; text: modelData.removed ? "已剔除（" + modelData.removedBy + "）" : modelData.proposed ? "勾选剔除（待确认）" : modelData.suggested ? "建议剔除" : "" } } } }
            }
        }
    }
}
