"""Qt wrapper around the view model: exposes state to QML, forwards input, pushes vertices to the wave items and runs slow
step-snapshot computations on a worker thread (the view shows "正在计算…" until they are ready, then refreshes)."""
from __future__ import annotations

import numpy as np
from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtProperty, pyqtSignal, pyqtSlot

from ..viewer_core import quality_view as qv
from ..viewer_core.viewmodel import MODES, TRACK_NAMES, ViewModel

FILTER_PRESETS = {"无": {}, "0.5–40 Hz": dict(highpass=0.5, lowpass=40.0), "1–70 Hz": dict(highpass=1.0, lowpass=70.0),
                  "0.5–40 Hz + 50 Hz 陷波": dict(highpass=0.5, lowpass=40.0, notch=50.0, harmonics=True), "仅 50 Hz 陷波": dict(notch=50.0, harmonics=True)}
MONTAGES = {"原样": "as_recorded", "平均参考": "average", "双极（双香蕉）": "bipolar", "ICA 成分（回顾性）": "ica", "ICA 去除后（回顾性）": "ica_clean"}
SHORT_NAMES = {"S0": "原始", "S1": "质量掩码", "S2": "修复", "S3": "高通+陷波", "S4": "去伪迹", "S5": "重参考", "S6": "低通+降采样", "S7": "最终"}
ROW_HEIGHTS = ["自适应", "24", "32", "40", "56", "80", "120"]
BAD_DISPLAY = {"原样": "as_is", "置零": "zero", "隐藏": "hide"}


def record_only(what: str):
    """For slots of the other backends that decide or analyse something: on the timeline they say so (via the viewer's status line) and do nothing.
    Put it below ``@pyqtSlot``; the owner needs a ``viewer`` attribute."""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *a, **k):
            if self.viewer.timeline_blocked(what):
                return None
            return fn(self, *a, **k)
        return wrapper
    return deco


class _Done(QObject):
    done = pyqtSignal()
    failed = pyqtSignal(str)


class _Prepare(QRunnable):
    def __init__(self, source, a, b, signals):
        super().__init__()
        self.source, self.a, self.b, self.signals = source, a, b, signals

    def run(self):
        try:
            self.source.prepare(self.a, self.b)
            self.signals.done.emit()
        except Exception as e:  # shown in the pane instead of failing silently
            self.signals.failed.emit(f"{type(e).__name__}: {e}")


class ViewerBackend(QObject):
    paneInfoChanged = pyqtSignal()
    statusChanged = pyqtSignal()
    overviewChanged = pyqtSignal()
    badListChanged = pyqtSignal()
    channelsChanged = pyqtSignal()
    stateChanged = pyqtSignal()
    openRecordAt = pyqtSignal(str, float, str)  # (record id, time inside that record, mark id): the person picked a mark of another record on the timeline

    def __init__(self, vm: ViewModel, steps: list[tuple[str, str]], overrides=None, operator: str = "", on_overrides=None):
        super().__init__()
        self.vm, self._steps = vm, steps
        self.items: list[list] = []
        self._pane_info: list = []
        self._overview: dict = {}
        self._bad: list = []
        self._status = ""
        self._operator = operator
        self.original_masks = qv.apply_overrides(list(vm.masks_raw), [])  # touching one-second pieces become continuous stretches: one list row each
        vm.masks_raw = list(self.original_masks)
        self.overrides: list[qv.QcOverride] = list(overrides or [])
        if self.overrides:
            vm.masks_raw = qv.apply_overrides(self.original_masks, self.overrides)
        self.on_overrides = on_overrides
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._pending: set = set()
        self._signals = _Done()
        self._signals.done.connect(self._prepared)
        self._signals.failed.connect(self._prepare_failed)
        self._errors: dict[str, str] = {}
        self.render_ms = 0.0
        self._bad = self._bad_rows()
        self._scroll = dict(visible=False, pos=0.0, size=1.0)
        self._vertical = False
        self._scope = "record"  # "timeline": all records of the patient in one view (look and navigate only; deciding and analysing are done inside one record)

    def rebind(self, vm: ViewModel, steps: list[tuple[str, str]], overrides=None, on_overrides=None) -> None:
        """Show another state (e.g. after a new processing run) in the same window."""
        self.vm, self._steps = vm, steps
        self.original_masks = qv.apply_overrides(list(vm.masks_raw), [])
        vm.masks_raw = list(self.original_masks)
        self.overrides = list(overrides or [])
        if self.overrides:
            vm.masks_raw = qv.apply_overrides(self.original_masks, self.overrides)
        self.on_overrides = on_overrides
        self._scope = "record"  # whoever shows a timeline says so after rebinding
        self._pending.clear()
        self._errors.clear()
        self._bad = self._bad_rows()
        self.badListChanged.emit()
        self.channelsChanged.emit()
        self.stateChanged.emit()
        self.refresh()

    # ------------------------------------------------------------------ wiring
    def set_items(self, items: list[list]) -> None:
        self.items = items
        for layers in items:
            for it in layers:
                it.widthChanged.connect(self.refresh)
                it.heightChanged.connect(self.refresh)
        self._bad = self._bad_rows()
        self.refresh()

    # ------------------------------------------------------------------ properties
    @pyqtProperty("QVariantList", notify=paneInfoChanged)
    def panes(self):
        return self._pane_info

    @pyqtProperty(str, notify=statusChanged)
    def status(self):
        return self._status

    @pyqtProperty("QVariantMap", notify=paneInfoChanged)
    def scroll(self):
        return self._scroll

    @pyqtProperty(str, notify=stateChanged)
    def rowHeightLabel(self):
        return "自适应" if self.vm.row_px is None else f"{self.vm.row_px:.0f}"

    @pyqtProperty("QStringList", constant=True)
    def rowHeightChoices(self):
        return list(ROW_HEIGHTS)

    @pyqtProperty("QVariantMap", notify=overviewChanged)
    def overview(self):
        return self._overview

    @pyqtProperty("QVariantList", notify=stateChanged)
    def steps(self):
        return [dict(key=k, label=f"{k} {lab}", short=f"{k} {SHORT_NAMES.get(k, lab)}") for k, lab in self._steps]

    @pyqtProperty("QVariantList", notify=badListChanged)
    def badList(self):
        return self._bad

    @pyqtProperty("QVariantList", notify=channelsChanged)
    def channels(self):
        return [dict(name=n, hidden=n in self.vm.hidden, solo=n in self.vm.solo, gain=self.vm.channel_gain.get(n, 1.0)) for n in self.vm.names]

    @pyqtProperty(str, notify=stateChanged)
    def mode(self):
        return self.vm.mode

    @pyqtProperty(str, notify=stateChanged)
    def scope(self):
        return self._scope

    def set_scope(self, scope: str) -> None:
        self._scope = scope if scope in ("record", "timeline") else "record"
        self.stateChanged.emit()

    def timeline_blocked(self, what: str = "这个操作") -> bool:
        """In the timeline nothing is decided or analysed (a decision belongs to one record): say so instead of acting."""
        if self._scope != "timeline":
            return False
        self._status = f"{what}要在单个记录里做：点波形上的标记或“进入此记录”，或切到“当前记录”"
        self.statusChanged.emit()
        return True

    @pyqtProperty("QVariantMap", notify=stateChanged)
    def timelineInfo(self):
        tl = self.vm.timeline
        return dict(records=len(tl.segments), overlaps=[dict(a=a, b=b, seconds=sec) for a, b, sec in tl.overlaps],
                    first=tl.clock_text(0.0) if tl.segments else "", last=tl.clock_text(max(tl.total - 0.1, 0.0)) if tl.segments else "")

    @pyqtSlot(str, result=bool)
    def jumpClock(self, text):
        """Go to a time of day typed by the person ("HH:MM[:SS]", or with a date)."""
        if self.vm.jump_clock(text, span=self.vm.vp(0).span):
            self.stateChanged.emit()
            self.refresh()
            return True
        self._status = f"没有记录覆盖“{text.strip()}”（格式：时:分[:秒]，也可加日期，如 2025-12-01 10:02:10）"
        self.statusChanged.emit()
        return False

    @pyqtSlot(int)
    def jumpRecord(self, direction):
        if not self.vm.jump_record(direction):
            self._status = "已经是最后一个记录" if direction > 0 else "已经是第一个记录"
            self.statusChanged.emit()
            return
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot(float)
    def jumpToTime(self, t):
        """Centre on a time (timeline seconds) and put the cursor there (a mark of the list)."""
        self.vm.jump_to(t)
        self.vm.cursor = t
        self.refresh()

    @pyqtSlot(str)
    def pickMark(self, mark_id):
        """A mark on the timeline: its record is opened at that moment (the record holds the decisions about it)."""
        lab = next((l for l in self.vm.labels if l.id == mark_id), None)
        if lab is None or "|" not in mark_id:
            return
        rid = mark_id.split("|", 1)[0]
        seg = self.vm.timeline.segment(rid)
        if seg is not None:
            self.openRecordAt.emit(rid, lab.start - seg.offset, mark_id.split("|", 1)[1])

    @pyqtProperty(bool, notify=stateChanged)
    def vertical(self):
        return self._vertical

    @pyqtSlot(bool)
    def setVertical(self, on):
        """Two windows stacked (True) or side by side (False)."""
        self._vertical = bool(on)
        self.stateChanged.emit()
        self.refresh()

    @pyqtProperty(str, notify=stateChanged)
    def tool(self):
        return self.vm.tool

    @pyqtProperty("QVariantMap", notify=stateChanged)
    def links(self):
        return dict(self.vm.split.link)

    @pyqtProperty("QVariantList", notify=stateChanged)
    def paneKeys(self):
        return list(self.vm.pane_keys)

    @pyqtProperty(str, notify=stateChanged)
    def operatorName(self):
        return self._operator

    @operatorName.setter
    def operatorName(self, v):
        self._operator = v
        self.stateChanged.emit()

    @pyqtProperty("QStringList", constant=True)
    def filterNames(self):
        return list(FILTER_PRESETS)

    @pyqtProperty("QStringList", constant=True)
    def montageNames(self):
        return list(MONTAGES)

    @pyqtProperty("QStringList", constant=True)
    def badDisplayNames(self):
        return list(BAD_DISPLAY)

    # ------------------------------------------------------------------ rendering
    def _size(self):
        it = self.items[0][0] if self.items and self.items[0] else None
        return (int(it.width()), float(it.height())) if it is not None else (0, 0.0)

    def _bad_rows(self):
        rows = qv.bad_list(self.vm.masks_raw, statuses=("invalid",))  # warm-up / recovery states are processing facts, not decisions for a person
        return [dict(r, statusName=qv.STATUS_NAMES.get(r["status"], r["status"]), color=qv.STATUS_COLORS.get(r["status"], "#667789")) for r in rows]

    @pyqtSlot()
    def refresh(self):
        import time
        w, h = self._size()
        if w < 8 or h < 8:
            return
        t = time.perf_counter()
        pk = self.vm.render(w, h)
        info = []
        self._scroll = dict(visible=pk.panes[0].v_total > pk.panes[0].v_height + 0.5, pos=pk.panes[0].v_offset / max(pk.panes[0].v_total, 1.0), size=min(1.0, pk.panes[0].v_height / max(pk.panes[0].v_total, 1.0)))
        for p, pane in enumerate(pk.panes):
            row_h = pane.row_h
            layers = self.items[p] if p < len(self.items) else []
            for li, it in enumerate(layers):
                if li < len(pane.layers):
                    it.set_vertices(pane.layers[li]["vertices"], [pane.layers[li]["color"]])
                else:
                    it.set_vertices(np.zeros((0, 0, 2), np.float32))
            masks = [dict(x=m["x0"] * w, w=max((m["x1"] - m["x0"]) * w, 1.0), y=m["row"] * row_h - pane.v_offset, h=row_h, color=qv.STATUS_COLORS.get(m["status"], "#667789"),
                          status=m["status"]) for m in pane.masks]
            info.append(dict(title=pane.title, notice=self._errors.get(pane.layers[0]["key"] if pane.layers else "", "") or pane.notice,
                             rows=[dict(name=n, y=c) for n, c in zip(pane.rows, pane.centres)], masks=masks, labels=pane.labels,
                             cursorX=-1.0 if pane.cursor_x is None else float(pane.cursor_x), sel=[] if pane.selection is None else list(pane.selection),
                             t0=pane.t0, t1=pane.t1, ticks=pane.ticks, bands=pane.bands))
        self._pane_info = info
        ov = pk.overview
        d = ov["density"]
        dens = [dict(x=i / ov["bins"], w=1.0 / ov["bins"], a=float(min(1.0, v * 3 + 0.15))) for i, v in enumerate(d) if v > 0]
        self._overview = dict(density=dens, labels=[dict(x=b["x0"], w=max(b["x1"] - b["x0"], 0.002), color=b["color"], lane=b["lane"], flag=b["flag"]) for b in ov["labels"]],
                              view=dict(x=ov["view"][0], w=ov["view"][1] - ov["view"][0]), cursor=-1.0 if ov["cursor"] is None else ov["cursor"],
                              records=[dict(x=r["x0"], w=max(r["x1"] - r["x0"], 0.001), kind=r["kind"], label=r["label"]) for r in ov.get("records", [])])
        self._status = pk.status
        self.render_ms = (time.perf_counter() - t) * 1000
        for key, a, b in pk.needs:
            tag = (key, round(a, 3), round(b, 3))
            if tag not in self._pending:
                self._pending.add(tag)
                self._pool.start(_Prepare(self.vm.sources[key], a, b, self._signals))
        self.paneInfoChanged.emit()
        self.overviewChanged.emit()
        self.statusChanged.emit()

    def _prepared(self):
        self._pending.clear()
        self.refresh()

    def _prepare_failed(self, msg):
        self._pending.clear()
        for k in self.vm.pane_keys:
            self._errors[k] = msg
        self.refresh()

    def wait_idle(self, timeout_ms: int = 60000) -> bool:
        return self._pool.waitForDone(timeout_ms)

    # ------------------------------------------------------------------ input from QML
    @pyqtSlot(int, float, float, float, float, bool, bool, bool, float)
    def wheel(self, pane, angle_dy, angle_dx, pixel_dy, pixel_dx, ctrl, shift, alt, anchor_frac):
        self.vm.wheel(pane, angle_dy, angle_dx, pixel_dy, pixel_dx, ctrl=ctrl, shift=shift, alt=alt, anchor_frac=anchor_frac)
        self.refresh()

    @pyqtSlot(int, float, float)
    def drag(self, pane, dx_px, width_px):
        if width_px > 0:
            vp = self.vm.vp(pane)
            self.vm.split.pan("left" if pane == 0 else "right", -dx_px / width_px * vp.span)
            self.refresh()

    @pyqtSlot(int, float, float)
    def pinch(self, pane, factor, anchor_frac):
        vp = self.vm.vp(pane)
        self.vm.split.zoom_at("left" if pane == 0 else "right", factor, vp.t0 + anchor_frac * vp.span)
        self.refresh()

    @pyqtSlot(int, float)
    def panFraction(self, pane, fraction):
        self.vm.split.pan("left" if pane == 0 else "right", fraction * self.vm.vp(pane).span)
        self.refresh()

    @pyqtSlot(int, float)
    def zoomCentre(self, pane, factor):
        vp = self.vm.vp(pane)
        self.vm.split.zoom_at("left" if pane == 0 else "right", factor, (vp.t0 + vp.t1) / 2)
        self.refresh()

    @pyqtSlot()
    def fitAll(self):
        for p in (0, 1):
            self.vm.vp(p).fit()
        self.refresh()

    @pyqtSlot(int, str)
    def setStep(self, pane, key):
        self.vm.set_step(pane, key)
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot(str)
    def compareWithPrevious(self, key):
        order = [k for k, _ in self._steps]
        if key in order and order.index(key) > 0:
            self.vm.compare_with_previous(key, order)
            self.stateChanged.emit()
            self.refresh()

    @pyqtSlot(str)
    def setMode(self, mode):
        if mode in MODES:
            self.vm.set_mode(mode)
            self.stateChanged.emit()
            self.refresh()

    @pyqtSlot(str)
    def setTool(self, tool):
        if tool in ("browse", "annotate", "analysis"):
            self.vm.tool = tool
            self.stateChanged.emit()

    @pyqtSlot(str, bool)
    def setLink(self, aspect, on):
        self.vm.split.set_link(aspect, on)
        if on and aspect == "time":
            self.vm.split.align("left")
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot(str)
    def toggleHidden(self, name):
        self.vm.toggle_hidden(name)
        self.channelsChanged.emit()
        self.refresh()

    @pyqtSlot(str)
    def toggleSolo(self, name):
        self.vm.toggle_solo(name)
        self.channelsChanged.emit()
        self.refresh()

    @pyqtSlot(str, float)
    def scaleChannel(self, name, factor):
        self.vm.set_channel_gain(name, min(max(self.vm.channel_gain.get(name, 1.0) * factor, 0.05), 50.0))
        self.channelsChanged.emit()
        self.refresh()

    @pyqtSlot()
    def showAllChannels(self):
        self.vm.hidden.clear()
        self.vm.solo.clear()
        self.channelsChanged.emit()
        self.refresh()

    @pyqtSlot(str)
    def setOrder(self, kind):
        self.vm.set_order(kind)
        self.refresh()

    @pyqtSlot(str)
    def setRowHeight(self, label):
        """'自适应' fits every row in the window (rows never thinner than 18 px); a number fixes the row height in px and the rows scroll."""
        try:
            self.vm.set_row_height(None if label == "自适应" else float(label))
        except ValueError as e:
            self._status = str(e)
            self.statusChanged.emit()
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot(float)
    def resizeRows(self, factor):
        """Quick row height: the names column (drag), Ctrl+Up/Down, the +/- buttons."""
        self.vm.resize_rows(max(0.2, min(float(factor), 5.0)))
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot()
    def fitRows(self):
        self.vm.set_row_height(None)
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot(float)
    def scrollRows(self, dpx):
        self.vm.scroll_rows(dpx)
        self.refresh()

    @pyqtSlot(float)
    def setScrollFraction(self, f):
        self.vm.set_v_fraction(f)
        self.refresh()

    @pyqtSlot(int)
    def scrollPage(self, direction):
        """PageUp / PageDown: one screen of rows."""
        page = self._size()[1] * 0.9 if self.vm._v_range > 0 else 0.0
        self.vm.scroll_rows(direction * page)
        self.refresh()

    @pyqtSlot(str)
    def setGainMode(self, mode):
        self.vm.gain_mode = "fixed" if mode == "fixed" else "auto"
        self.refresh()

    @pyqtSlot(str)
    def setMontage(self, label):
        try:
            self.vm.set_montage(MONTAGES[label])
        except ValueError as e:  # e.g. an ICA view without a fitted model: say so, do not raise inside a slot
            self._status = str(e)
            self.statusChanged.emit()
        self.stateChanged.emit()
        self.refresh()

    @pyqtProperty(int, notify=stateChanged)
    def montageIndex(self):
        kinds = list(MONTAGES.values())
        return kinds.index(self.vm.montage) if self.vm.montage in kinds else 0

    @pyqtSlot(str)
    def setFilterPreset(self, label):
        self.vm.set_filter(**FILTER_PRESETS[label])
        self.refresh()

    @pyqtSlot(str)
    def setBadDisplay(self, label):
        self.vm.set_bad_display(BAD_DISPLAY[label])
        self.refresh()

    @pyqtSlot(bool)
    def setShowMasks(self, on):
        self.vm.show_masks = on
        self.refresh()

    @pyqtSlot(int, float, float)
    def setCursorFraction(self, pane, frac, _unused=0.0):
        vp = self.vm.vp(pane)
        self.vm.set_cursor(vp.t0 + frac * vp.span)
        self.refresh()

    @pyqtSlot(int, float, float)
    def setSelectionFraction(self, pane, f0, f1):
        vp = self.vm.vp(pane)
        self.vm.set_selection(vp.t0 + f0 * vp.span, vp.t0 + f1 * vp.span)
        self.refresh()

    @pyqtSlot()
    def clearSelection(self):
        self.vm.set_selection(None)
        self.refresh()

    @pyqtSlot(float)
    def jumpTo(self, t):
        self.vm.jump_to(t)
        self.refresh()

    @pyqtSlot(float)
    def jumpOverview(self, frac):
        self.vm.jump_to(frac * self.vm.duration)
        self.refresh()

    @pyqtSlot(int)
    def nextBad(self, direction):
        t = self.vm.next_bad(direction)
        if t is not None:
            self.vm.jump_to(t)
            self.refresh()

    # ------------------------------------------------------------------ the person's decisions on bad stretches
    def _record_override(self, o: qv.QcOverride) -> None:
        self.overrides.append(o)
        self.vm.masks_raw = qv.apply_overrides(self.original_masks, self.overrides)
        self._bad = self._bad_rows()
        if self.on_overrides:
            self.on_overrides(self.overrides)
        self.badListChanged.emit()
        self.refresh()

    @pyqtSlot(str, result=bool)
    def dismissBad(self, mask_id):
        if self.timeline_blocked("改坏段"):
            return False
        row = next((r for r in self._bad if r["id"] == mask_id), None)
        if row is None or not self._operator.strip():
            self._status = "请先在右侧填写操作者姓名" if row is not None else "没有这条坏段"
            self.statusChanged.emit()
            return False
        self._record_override(qv.QcOverride("dismiss", row["channel"], row["start"], row["end"], by=self._operator, target=mask_id, status=row["status"],
                                            note="not a bad stretch (dismissed in the viewer)"))
        return True

    @pyqtSlot(str, result=bool)
    def addBadFromSelection(self, channel):
        if self.timeline_blocked("标坏段"):
            return False
        sel = self.vm.selection
        if sel is None or not self._operator.strip() or channel not in self.vm.names:
            self._status = "请先框选时间段并填写操作者姓名" if sel is None or not self._operator.strip() else "未知通道"
            self.statusChanged.emit()
            return False
        self._record_override(qv.QcOverride("add", channel, sel[0], sel[1], by=self._operator, note="marked bad in the viewer"))
        return True
