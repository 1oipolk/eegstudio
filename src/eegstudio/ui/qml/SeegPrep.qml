import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// ② contacts and processing of the open sEEG record
//   left:  S1 (what is marked) and S2 (what is done with the marks), the chain's parameters (main band and its filter, reference, HFO band) and the run
//   right: the time-frequency picture of the contact in focus (switch contact by buttons, keys, the wall or the table), the spectrogram wall, the per-contact numbers and the
//          decisions (remove a contact for the whole record, put it back)
Rectangle {
    id: page
    color: "#f4f7f9"
    component CB: Button { font.pixelSize: 12; implicitHeight: 26; implicitWidth: Math.max(implicitContentWidth + leftPadding + rightPadding, 28); topPadding: 2; bottomPadding: 2; leftPadding: 10; rightPadding: 10 }
    component CK: CheckBox { font.pixelSize: 12; implicitHeight: 26; topPadding: 0; bottomPadding: 0; spacing: 4 }
    component Lbl: Text { font.pixelSize: 12; color: "#243746"; verticalAlignment: Text.AlignVCenter }
    component Num: TextField { implicitHeight: 24; implicitWidth: 62; font.pixelSize: 12; topPadding: 2; bottomPadding: 2; selectByMouse: true; inputMethodHints: Qt.ImhFormattedNumbersOnly }
    component Chip: Button { id: chip; property color accent: "#286579"; checkable: true; font.pixelSize: 12; implicitHeight: 26; leftPadding: 10; rightPadding: 10
        contentItem: Text { text: chip.text; font: chip.font; color: chip.checked ? "white" : "#243746"; horizontalAlignment: Text.AlignHCenter; verticalAlignment: Text.AlignVCenter }
        background: Rectangle { radius: 3; color: chip.checked ? chip.accent : chip.hovered ? "#dfe8ee" : "#eef2f5"; border.color: chip.checked ? chip.accent : "#c9d3db" } }
    readonly property var p: seeg.params
    readonly property var kindColor: ({ "causal": "#2e9b5b", "range": "#c98a00", "noncausal": "#c4552b", "note": "#8795a3" })
    // what can be done with a marked stretch: key, text, causal or not (the tag is part of the chip: the person sees it where the choice is made)
    readonly property var handlingModel: [["keep", "保留 · 因果"], ["zero", "置零 · 范围事后定"], ["hold", "保持上一个值 · 范围事后定"], ["neighbours", "邻点插值 · 范围事后定"], ["linear", "线性插值 · 非因果"]]
    readonly property var stateColor: ({ "没有": "#9aa7b4", "最新": "#2e9b5b", "已过期": "#e0a020" })

    ColumnLayout { anchors.fill: parent; spacing: 0
        // ---- header: the record, the state of the aids and the result, the two actions
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: 44; color: "#243746"
            RowLayout { anchors.fill: parent; anchors.margins: 8; spacing: 10
                Text { font.pixelSize: 14; font.bold: true; color: "white"; text: "② 触点与处理 · " + seeg.currentId }
                Text { font.pixelSize: 11; color: "#dfe8ee"; text: "触点辅助：" + seeg.qualityName + "    处理结果：" + seeg.resultName }
                Item { Layout.fillWidth: true }
                CB { objectName: "qualityButton"; text: seeg.busy === "quality" ? "计算中…" : "计算触点辅助"; enabled: seeg.busy === ""; onClicked: seeg.computeQuality() }
                CB { objectName: "runButton"; text: seeg.busy === "process" ? "处理中…" : "处理"; enabled: seeg.busy === ""; onClicked: seeg.run() }
                CB { text: "取消"; visible: seeg.busy !== ""; onClicked: seeg.cancel() } } }
        Rectangle { Layout.fillWidth: true; Layout.preferredHeight: seeg.busy !== "" || seeg.message !== "" ? 24 : 0; visible: Layout.preferredHeight > 0; color: "#fff7e0"
            Rectangle { visible: seeg.busy !== ""; width: parent.width * seeg.progress; height: parent.height; color: "#cfe8d8" }
            Text { objectName: "seegPrepMessage"; x: 8; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 12; color: "#243746"; width: parent.width - 16; elide: Text.ElideRight
                text: seeg.busy !== "" ? Math.round(seeg.progress * 100) + " %  " + seeg.progressLabel : seeg.message } }
        Text { Layout.fillWidth: true; Layout.margins: 4; font.pixelSize: 11; color: "#41546a"; elide: Text.ElideRight; text: "处理结果：" + seeg.resultSummary }

        RowLayout { Layout.fillWidth: true; Layout.fillHeight: true; spacing: 0
            // ---------------------------------------------------------------- parameters
            Rectangle { Layout.preferredWidth: 400; Layout.fillHeight: true; color: "#eef2f5"; border.color: "#d3dbe2"
                Flickable { anchors.fill: parent; anchors.margins: 8; contentHeight: pcol.height; clip: true
                    ScrollBar.vertical: ScrollBar { }
                    Column { id: pcol; width: parent.width - 12; spacing: 8
                        // ---- the start: a set of defaults, causal or not; then every choice below can be changed on its own
                        Rectangle { width: parent.width; height: pre.height + 12; color: "white"; border.color: "#c9d3db"; radius: 3
                            Column { id: pre; x: 8; y: 6; width: parent.width - 16; spacing: 4
                                Lbl { font.bold: true; text: "处理方式：先选一套默认参数，再单独改" }
                                Flow { width: parent.width; spacing: 4
                                    Repeater { model: seeg.presetInfo
                                        Chip { objectName: "preset_" + modelData.key; text: modelData.label + (modelData.key === "causal" ? "（只用过去）" : "（回顾性，离线）"); checked: page.p.preset === modelData.key
                                            onClicked: seeg.setPreset(modelData.key) } } }
                                Text { objectName: "presetText"; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#41546a"
                                    text: page.p.preset === "" ? "现在的参数不是任何一套预设（你改过单项）。" : seeg.presetInfo[page.p.preset === "causal" ? 0 : 1].text }
                                Text { objectName: "causalOverall"; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 12; font.bold: true; color: page.p.causalOverall ? "#2e9b5b" : "#c4552b"
                                    text: page.p.causalOverall ? "现在的处理：整体因果" : "现在的处理：含非因果的部分（见下）" }
                                Repeater { model: seeg.causalityItems
                                    Row { spacing: 5
                                        Rectangle { width: 74; height: 16; radius: 3; color: page.kindColor[modelData.kind]
                                            Text { anchors.centerIn: parent; font.pixelSize: 9; color: "white"; text: modelData.tag } }
                                        Text { objectName: "causal_" + index; width: pre.width - 82; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#243746"; text: modelData.part + "——" + modelData.text } } } } }
                        // ---- S1: what is marked
                        Rectangle { width: parent.width; height: s1col.height + 12; color: "white"; border.color: "#c9d3db"; radius: 3
                            Column { id: s1col; x: 8; y: 6; width: parent.width - 16; spacing: 4
                                Lbl { font.bold: true; text: "S1 标出（只标出，不改信号）" }
                                Repeater { model: seeg.marksSummary
                                    Row { spacing: 6
                                        Lbl { width: 92; font.bold: true; text: modelData.reason }
                                        Lbl { objectName: "marks_" + modelData.key; font.pixelSize: 11; text: modelData.marks + " 段 · " + modelData.contacts + " 个触点 · " + modelData.seconds + " 秒" } } }
                                Lbl { visible: seeg.marksSummary.length === 0; font.pixelSize: 11; color: "#6b7a89"; text: "还没有标出的段" }
                                Text { visible: seeg.marksNeedAids; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#8a5a00"
                                    text: "限幅和平直要先点上面的“计算触点辅助”才会标出；电刺激来自日志，现在就有。" }
                                CB { objectName: "checkMarks"; text: "到波形里检查 →"; onClicked: seeg.checkMarks() }
                                Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                                    text: "在波形页的“标出”标签里逐段看：可以“不是坏段”撤掉一个标出，也可以框选后“标出这段”；你的修改记在这条记录里。" } } }
                        // ---- S2: what is done with the marks
                        Rectangle { width: parent.width; height: s2col.height + 12; color: "white"; border.color: "#c9d3db"; radius: 3
                            Column { id: s2col; x: 8; y: 6; width: parent.width - 16; spacing: 4
                                Lbl { font.bold: true; text: "S2 处理方法（对标出的段）" }
                                Flow { width: parent.width; spacing: 4
                                    Lbl { width: 70; height: 26; text: "电刺激段" }
                                    Repeater { model: page.handlingModel
                                        Chip { objectName: "stim_" + modelData[0]; text: modelData[1]; checked: page.p.stimHandling === modelData[0]; onClicked: seeg.setParam("stimHandling", modelData[0]) } } }
                                Flow { width: parent.width; spacing: 4; visible: page.p.stimHandling !== "keep"
                                    Lbl { width: 70; height: 26; text: "影响范围" }
                                    Chip { objectName: "scopeMarked"; text: "已标出的触点"; checked: page.p.stimScope === "marked"; onClicked: seeg.setParam("stimScope", "marked") }
                                    Chip { objectName: "scopeNear"; text: "＋同轴 ±2"; checked: page.p.stimScope === "near2"; onClicked: seeg.setParam("stimScope", "near2") }
                                    Chip { objectName: "scopeAll"; text: "全部触点"; checked: page.p.stimScope === "all"; onClicked: seeg.setParam("stimScope", "all") } }
                                Flow { width: parent.width; spacing: 4
                                    Lbl { width: 70; height: 26; text: "其他标出段" }
                                    Repeater { model: page.handlingModel
                                        Chip { objectName: "bad_" + modelData[0]; text: modelData[1]; checked: page.p.badHandling === modelData[0]; onClicked: seeg.setParam("badHandling", modelData[0]) } } }
                                Text { objectName: "handlingText"; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; font.bold: true; color: "#243746"; text: seeg.handlingText }
                                Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                                    text: "保留：信号不变，导出的 masks 表里写“kept”。置零：这一段的输出恒为 0，这个触点此刻不进参考（平均里不含它，含它的双极对/Laplacian 行为 0），原始段先保持上一个值，滤波器不受饱和影响。保持上一个值：原始段换成段前最后一个好值。邻点插值：换成同轴相邻触点（同一时刻，自己也被标的邻点不用）的平均，接上本触点段前的水平；邻点都不可用就保持上一个值。线性插值：换成两端采样之间的直线（用到段后的采样）。以上都在滤波之前做；导出里写所用的方法。“范围事后定”＝取值只用过去，但哪些段要处理是事后判定的（平直要看到 1 秒才知道、限幅段合并 0.25 秒、刺激窗口含开始前 1 秒）。刺激的影响范围按实测：被刺激的一对约 95% 限幅；同轴 ±2 以内的触点 15–50% 幅度超过 3 倍（多半不限幅）；其他轴大多不受影响（有一条记录几乎全部触点都受影响）。" } } }

                        Rectangle { width: parent.width; height: 1; color: "#c9d3db" }
                        Lbl { font.bold: true; text: "主频带（默认 0.5–120 Hz，输出 500 Hz）" }
                        Row { spacing: 6
                            CK { objectName: "hpOn"; text: "高通"; checked: page.p.highpassOn; onToggled: seeg.setParam("highpassOn", checked) }
                            Num { objectName: "hpField"; enabled: page.p.highpassOn; text: page.p.highpass; onEditingFinished: seeg.setParam("highpass", parseFloat(text)) }
                            Lbl { text: "Hz" }
                            Item { width: 10; height: 1 }
                            Lbl { text: "低通" }
                            Num { objectName: "lpField"; text: page.p.lowpass; onEditingFinished: seeg.setParam("lowpass", parseFloat(text)) }
                            Lbl { text: "Hz" } }
                        Row { spacing: 6
                            Lbl { text: "输出采样率" }
                            Num { objectName: "outFsField"; text: page.p.outFs; onEditingFinished: seeg.setParam("outFs", parseFloat(text)) }
                            Lbl { text: "Hz（要能整除记录采样率）" } }
                        Flow { width: parent.width; spacing: 4
                            Lbl { width: 70; height: 26; text: "滤波器" }
                            Chip { objectName: "mainIir"; text: "Butterworth IIR · 因果"; checked: page.p.mainFilter === "iir"; onClicked: seeg.setParam("mainFilter", "iir") }
                            Chip { objectName: "mainIirZp"; text: "零相位 IIR · 非因果"; checked: page.p.mainFilter === "iir_zp"; onClicked: seeg.setParam("mainFilter", "iir_zp") }
                            Chip { objectName: "mainFir"; text: "线性相位 FIR · 非因果"; checked: page.p.mainFilter === "fir"; onClicked: seeg.setParam("mainFilter", "fir") } }
                        Text { objectName: "mainFilterText"; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                            text: page.p.mainFilter === "fir" ? "FIR（非因果）：线性相位，滤波器的延迟事后拿掉，棘波的时刻不被滤波器移动；用到几秒的“将来”，不能实时，尖锐瞬态前后都有振铃。−3 dB 点在设定频率，阻带 60 dB；高通 0.5 Hz 的过渡带约 0.5 Hz，滤波器约 3600 点（500 Hz 下）。" :
                                  page.p.mainFilter === "iir_zp" ? "零相位 IIR（非因果）：同样的 Butterworth 前后各滤一遍，没有延迟、没有相位失真；每个输出用到将来约 10 秒内的拖尾。截止频率已校正，−3 dB 点仍在设定频率。" :
                                  "因果 IIR：Butterworth（高通 2 阶、低通 6 阶），只往前滤一遍，只用过去的信号；相位有失真，棘波会略晚。" }
                        Row { spacing: 6
                            CK { objectName: "notchOn"; text: "50 Hz 陷波"; checked: page.p.notchOn; onToggled: seeg.setParam("notchOn", checked) }
                            CK { objectName: "notchHarm"; text: "含谐波"; enabled: page.p.notchOn; checked: page.p.notchHarmonics; onToggled: seeg.setParam("notchHarmonics", checked) } }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                            text: "陷波默认关：这批触点基本没有 50 Hz 峰（ACNS、Landré：先看不加陷波的记录）；触点辅助里的“50 Hz 峰比”会提示有线噪的触点。" }

                        Rectangle { width: parent.width; height: 1; color: "#c9d3db" }
                        Lbl { font.bold: true; text: "参考" }
                        Flow { width: parent.width; spacing: 4
                            Chip { objectName: "refBipolar"; text: "双极（同轴相邻）"; checked: page.p.montageKind === "bipolar"; onClicked: seeg.setParam("montageKind", "bipolar") }
                            Chip { objectName: "refAverage"; text: "平均"; checked: page.p.montageKind === "average"; onClicked: seeg.setParam("montageKind", "average") }
                            Chip { objectName: "refLaplacian"; text: "Laplacian（减两邻点平均）"; checked: page.p.montageKind === "laplacian"; onClicked: seeg.setParam("montageKind", "laplacian") }
                            Chip { objectName: "refMono"; text: "单极（不重参考）"; checked: page.p.montageKind === "monopolar"; onClicked: seeg.setParam("montageKind", "monopolar") } }
                        Row { spacing: 4; visible: page.p.montageKind === "average"
                            Lbl { text: "平均范围" }
                            Chip { objectName: "scopeShaft"; text: "同轴"; checked: page.p.montageScope === "shaft"; onClicked: seeg.setParam("montageScope", "shaft") }
                            Chip { objectName: "scopeGlobal"; text: "全部触点"; checked: page.p.montageScope === "global"; onClicked: seeg.setParam("montageScope", "global") } }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#243746"; text: page.p.montageLabel + "；结果 " + seeg.montageRows.length + " 行" }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#8a5a00"; visible: seeg.montageDropped.length > 0
                            text: "没有行的：" + seeg.montageDropped.slice(0, 6).join("；") + (seeg.montageDropped.length > 6 ? " …" : "") }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                            text: "手动设置：在右边触点表里勾选触点，再点——双极：勾恰好两个触点，“加入/去掉这一对”；平均：勾若干触点，“放进一个新组”或“不参与平均”。Laplacian 不能手动改（邻点由电极轴决定；轴的两端和被去掉触点旁边的触点没有行）。去掉的触点不参与任何参考。参考都是逐采样的，因果。" }
                        Flow { width: parent.width; spacing: 4
                            CB { objectName: "pairButton"; text: "加入/去掉这一对"; onClicked: seeg.toggleSelectedPair() }
                            CB { objectName: "groupButton"; text: "放进一个新组"; onClicked: seeg.groupSelected() }
                            CB { objectName: "ungroupButton"; text: "不参与平均"; onClicked: seeg.ungroupSelected() }
                            CB { objectName: "resetMontage"; text: "清除手动设置"; visible: page.p.montageManual; onClicked: seeg.resetMontage() } }

                        Rectangle { width: parent.width; height: 1; color: "#c9d3db" }
                        Lbl { font.bold: true; text: "HFO 频带（开启就存盘，通道数翻倍，单独窗格看）" }
                        CK { objectName: "hfoOn"; text: "开启 HFO（原信号走另一个带通）"; checked: page.p.hfoOn; onToggled: seeg.setParam("hfoOn", checked) }
                        Row { spacing: 4; enabled: page.p.hfoOn
                            Repeater { model: seeg.hfoPresets
                                Chip { objectName: "hfo_" + modelData; text: seeg.hfoPresetTexts[index]; checked: page.p.hfoPreset === modelData; onClicked: seeg.setParam("hfoPreset", modelData) } } }
                        Flow { width: parent.width; spacing: 4; enabled: page.p.hfoOn
                            Lbl { width: 70; height: 26; text: "滤波器" }
                            Chip { objectName: "hfoFilter_fir_causal"; text: "FIR 延迟保留 · 因果"; checked: page.p.hfoFilter === "fir_causal"; onClicked: seeg.setParam("hfoFilter", "fir_causal") }
                            Chip { objectName: "hfoFilter_fir"; text: "FIR 延迟拿掉 · 非因果"; checked: page.p.hfoFilter === "fir"; onClicked: seeg.setParam("hfoFilter", "fir") }
                            Chip { objectName: "hfoFilter_iir"; text: "Butterworth · 因果"; checked: page.p.hfoFilter === "iir"; onClicked: seeg.setParam("hfoFilter", "iir") }
                            Chip { objectName: "hfoFilter_iir_zp"; text: "零相位 Butterworth · 非因果"; checked: page.p.hfoFilter === "iir_zp"; onClicked: seeg.setParam("hfoFilter", "iir_zp") } }
                        Row { spacing: 6; visible: page.p.hfoOn && page.p.hfoPreset === "custom"
                            Lbl { text: "自定义" }
                            Num { objectName: "hfoLo"; text: page.p.hfoLo; onEditingFinished: seeg.setParam("hfoLo", parseFloat(text)) }
                            Lbl { text: "–" }
                            Num { objectName: "hfoHi"; text: page.p.hfoHi; onEditingFinished: seeg.setParam("hfoHi", parseFloat(text)) }
                            Lbl { text: "Hz" } }
                        Row { spacing: 6; enabled: page.p.hfoOn
                            Lbl { text: "输出采样率" }
                            Num { objectName: "hfoOutFs"; text: page.p.hfoOutFs; onEditingFinished: seeg.setParam("hfoOutFs", parseFloat(text)) }
                            Lbl { text: "Hz" } }
                        Text { objectName: "hfoFilterText"; width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                            text: ({ "fir_causal": "因果 FIR：线性相位 FIR 不拿掉延迟，只用过去，但输出比信号晚一个滤波器延迟（约 0.2 s，处理结果里记着）。",
                                     "fir": "非因果 FIR：线性相位，延迟事后拿掉，涟波的时刻对准信号；用到约 0.2 s 的将来（回顾性）。",
                                     "iir": "因果 Butterworth 带通：只用过去，延迟小，但相位有失真，尖锐瞬态后振铃更大，更容易出假涟波（Bénar 2010）。",
                                     "iir_zp": "非因果：Butterworth 带通前后各滤一遍，没有延迟和相位失真，用到将来；仍是 IIR，振铃比 FIR 的对称。" })[page.p.hfoFilter] + " 看到的 HFO 要和原波形对照（Bénar 2010）。" }
                    } } }

            // ---------------------------------------------------------------- the aids and the decisions
            ColumnLayout { Layout.fillWidth: true; Layout.fillHeight: true; spacing: 0
                SeegFocus { id: focusPanel; Layout.fillWidth: true; Layout.preferredHeight: Math.max(260, page.height * 0.40) }
                RowLayout { Layout.fillWidth: true; Layout.margins: 6; spacing: 6
                    Lbl { font.bold: true; text: "谱图墙（点一格＝看那个触点）" }
                    Item { Layout.fillWidth: true }
                    CB { text: "全部电极轴"; checkable: true; checked: seeg.wallShaft === ""; onClicked: seeg.setWallShaft("") }
                    Repeater { model: seeg.shafts
                        CB { objectName: "wallShaft_" + modelData; text: modelData; checkable: true; checked: seeg.wallShaft === modelData; onClicked: seeg.setWallShaft(modelData) } } }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: Math.max(110, page.height * 0.20); color: "#e6ebf0"; border.color: "#c9d3db"
                    Flickable { id: wallFlick; anchors.fill: parent; contentWidth: wall.implicitWidth; contentHeight: wall.implicitHeight; clip: true
                        ScrollBar.vertical: ScrollBar { }
                        ScrollBar.horizontal: ScrollBar { }
                        Item { width: wall.implicitWidth; height: wall.implicitHeight
                            Image { id: wall; objectName: "wallImage"; source: seeg.qualityName === "没有" ? "" : seeg.wallSource; cache: false; fillMode: Image.Pad }
                            // the contact's name in every cell (the picture itself has none)
                            Repeater { model: seeg.qualityName === "没有" ? [] : seeg.wallLayout.rows
                                delegate: Item { id: wallRow; property int r: index
                                    Repeater { model: modelData.names
                                        Rectangle { objectName: "wallLabel_" + modelData; x: index * seeg.wallLayout.cw + 2; y: wallRow.r * seeg.wallLayout.ch + 2; width: cellName.implicitWidth + 4; height: 13; color: "#99000000"; radius: 2
                                            Text { id: cellName; x: 2; anchors.verticalCenter: parent.verticalCenter; font.pixelSize: 9; color: "white"; text: modelData } } } } }
                            Rectangle { id: focusCell; objectName: "wallFocus"; visible: x >= 0; color: "transparent"; border.color: "white"; border.width: 2
                                width: seeg.wallLayout.cw; height: seeg.wallLayout.ch
                                property var at: { var rows = seeg.wallLayout.rows; for (var r = 0; r < rows.length; r++) { var c = rows[r].names.indexOf(seeg.focus); if (c >= 0) return [r, c] } return [-1, -1] }
                                x: at[1] >= 0 ? at[1] * seeg.wallLayout.cw : -1000
                                y: at[0] >= 0 ? at[0] * seeg.wallLayout.ch : -1000 }
                            MouseArea { objectName: "wallArea"; anchors.fill: parent; onClicked: function (m) { var n = seeg.wallContactAt(m.x, m.y); if (n !== "") { seeg.setFocus(n); focusPanel.forceActiveFocus() } } } } }
                    Text { visible: seeg.qualityName === "没有"; anchors.centerIn: parent; font.pixelSize: 12; color: "#6b7a89"; text: "谱图墙要先点上面的“计算触点辅助”（上面的时频图不需要）" } }
                RowLayout { Layout.fillWidth: true; Layout.margins: 6; spacing: 6
                    Lbl { font.bold: true; text: "触点（" + seeg.contacts.length + "）" }
                    Lbl { font.pixelSize: 11; color: "#6b7a89"; text: "只是线索，不是判定：持续异常也可能只是位置不同；发作时幅度会整体升高——看邻点相关和谱图，不要只看幅度" }
                    Item { Layout.fillWidth: true }
                    CB { text: seeg.sortBy === "score" ? "按分数排序" : "按文件顺序"; onClicked: seeg.setSort(seeg.sortBy === "score" ? "name" : "score") }
                    CB { text: "清除选择"; onClicked: seeg.clearSelection() }
                    CB { objectName: "removeButton"; text: "去掉选中的触点（整段记录）"; onClicked: seeg.removeSelected() }
                    CB { objectName: "restoreButton"; text: "恢复选中的"; onClicked: seeg.restoreSelected() } }
                Row { Layout.leftMargin: 6; Layout.preferredHeight: 22
                    Repeater { model: [["", 28], ["触点", 62], ["分数", 40], ["标准差", 62], ["邻点相关", 66], ["50Hz峰比", 66], ["斜率", 46], ["限幅%", 52], ["平直%", 52], ["线索", 200], ["状态", 110]]
                        Text { width: modelData[1]; height: 22; verticalAlignment: Text.AlignVCenter; font.pixelSize: 11; font.bold: true; color: "#41546a"; text: modelData[0] } } }
                ListView { id: ctable; objectName: "contactTable"; Layout.fillWidth: true; Layout.fillHeight: true; clip: true; model: seeg.contacts
                    ScrollBar.vertical: ScrollBar { }
                    delegate: Rectangle { objectName: "contact_" + modelData.name; width: ctable.width; height: 24
                        color: modelData.removed ? "#f3dde0" : modelData.name === seeg.focus ? "#fff1c7" : modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                        MouseArea { objectName: "contactRow_" + modelData.name; anchors.fill: parent; onClicked: { seeg.setFocus(modelData.name); focusPanel.forceActiveFocus() } }
                        Row { x: 6; anchors.verticalCenter: parent.verticalCenter
                            CheckBox { objectName: "contactCheck_" + modelData.name; width: 28; height: 22; padding: 0; checked: modelData.selected; onClicked: seeg.toggleSelect(modelData.name) }
                            Text { width: 62; font.pixelSize: 12; font.bold: modelData.score > 0; text: modelData.name }
                            Text { width: 40; font.pixelSize: 11; color: modelData.score >= 2 ? "#a06a00" : "#243746"; text: modelData.score }
                            Text { width: 62; font.pixelSize: 11; text: modelData.std == null ? "—" : modelData.std }
                            Text { width: 66; font.pixelSize: 11; text: modelData.nbcorr == null ? "—" : modelData.nbcorr }
                            Text { width: 66; font.pixelSize: 11; text: modelData.line50 == null ? "—" : modelData.line50 }
                            Text { width: 46; font.pixelSize: 11; text: modelData.slope == null ? "—" : modelData.slope }
                            Text { width: 52; font.pixelSize: 11; text: modelData.rail == null ? "—" : modelData.rail }
                            Text { width: 52; font.pixelSize: 11; text: modelData.flat == null ? "—" : modelData.flat }
                            Text { width: 200; font.pixelSize: 10; color: "#8a5a00"; elide: Text.ElideRight; text: modelData.flagged }
                            Text { width: 110; font.pixelSize: 11; color: "#d0364a"; text: modelData.removed ? "已去掉（" + modelData.removedBy + "）" : "" }
                        } } } } }
    }
}
