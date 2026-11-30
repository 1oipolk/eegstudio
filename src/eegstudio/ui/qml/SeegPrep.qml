import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

// ② contacts and processing of the open sEEG record
//   left:  the chain's parameters (main band, reference, HFO band) and the run
//   right: the aids for judging contacts (spectrogram wall, per-contact numbers) and the decisions (remove a contact for the whole record, put it back)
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
                            Chip { objectName: "refMono"; text: "单极（不重参考）"; checked: page.p.montageKind === "monopolar"; onClicked: seeg.setParam("montageKind", "monopolar") } }
                        Row { spacing: 4; visible: page.p.montageKind === "average"
                            Lbl { text: "平均范围" }
                            Chip { objectName: "scopeShaft"; text: "同轴"; checked: page.p.montageScope === "shaft"; onClicked: seeg.setParam("montageScope", "shaft") }
                            Chip { objectName: "scopeGlobal"; text: "全部触点"; checked: page.p.montageScope === "global"; onClicked: seeg.setParam("montageScope", "global") } }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 11; color: "#243746"; text: page.p.montageLabel + "；结果 " + seeg.montageRows.length + " 行" }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#8a5a00"; visible: seeg.montageDropped.length > 0
                            text: "没有行的：" + seeg.montageDropped.slice(0, 6).join("；") + (seeg.montageDropped.length > 6 ? " …" : "") }
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                            text: "手动设置：在右边触点表里勾选触点，再点——双极：勾恰好两个触点，“加入/去掉这一对”；平均：勾若干触点，“放进一个新组”或“不参与平均”。去掉的触点不参与任何参考。" }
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
                        Text { width: parent.width; wrapMode: Text.WordWrap; font.pixelSize: 10; color: "#6b7a89"
                            text: "HFO 用线性相位 FIR（IIR 在尖锐瞬态上更容易产生假涟波）；它用到将来的约半个滤波器长度，所以标记为“回顾性”。看到的 HFO 要和原波形对照（Bénar 2010）。" }
                    } } }

            // ---------------------------------------------------------------- the aids and the decisions
            ColumnLayout { Layout.fillWidth: true; Layout.fillHeight: true; spacing: 0
                RowLayout { Layout.fillWidth: true; Layout.margins: 6; spacing: 6
                    Lbl { font.bold: true; text: "谱图墙（每个触点一格，全记录，纵轴 0.5–500 Hz 对数，横轴时间）" }
                    Item { Layout.fillWidth: true }
                    CB { text: "全部电极轴"; checkable: true; checked: seeg.wallShaft === ""; onClicked: seeg.setWallShaft("") }
                    Repeater { model: seeg.shafts
                        CB { objectName: "wallShaft_" + modelData; text: modelData; checkable: true; checked: seeg.wallShaft === modelData; onClicked: seeg.setWallShaft(modelData) } } }
                Rectangle { Layout.fillWidth: true; Layout.preferredHeight: Math.max(120, page.height * 0.30); color: "#e6ebf0"; border.color: "#c9d3db"
                    Flickable { anchors.fill: parent; contentWidth: wall.implicitWidth; contentHeight: wall.implicitHeight; clip: true
                        ScrollBar.vertical: ScrollBar { }
                        ScrollBar.horizontal: ScrollBar { }
                        Image { id: wall; objectName: "wallImage"; source: seeg.qualityName === "没有" ? "" : seeg.wallSource; cache: false; fillMode: Image.Pad } }
                    Text { visible: seeg.qualityName === "没有"; anchors.centerIn: parent; font.pixelSize: 12; color: "#6b7a89"; text: "先点上面的“计算触点辅助”" } }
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
                        color: modelData.removed ? "#f3dde0" : modelData.selected ? "#dbe9f6" : index % 2 ? "#f7f9fb" : "#eef2f5"
                        Row { x: 6; anchors.verticalCenter: parent.verticalCenter
                            CheckBox { width: 28; height: 22; padding: 0; checked: modelData.selected; onClicked: seeg.toggleSelect(modelData.name) }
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
