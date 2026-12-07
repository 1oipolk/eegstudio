"""Qt wrapper around the view model: exposes state to QML, forwards input, pushes vertices to the wave items and runs slow
step-snapshot computations on a worker thread (the view shows "正在计算…" until they are ready, then refreshes)."""
from __future__ import annotations

import os

import numpy as np
from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, pyqtProperty, pyqtSignal, pyqtSlot

from ..viewer_core import quality_view as qv
from ..viewer_core.viewmodel import LANE_NAMES, LANES, MODES, ViewModel

FILTER_PRESETS = {"无": {}, "0.5–40 Hz": dict(highpass=0.5, lowpass=40.0), "1–70 Hz": dict(highpass=1.0, lowpass=70.0),
                  "0.5–40 Hz + 50 Hz 陷波": dict(highpass=0.5, lowpass=40.0, notch=50.0, harmonics=True), "仅 50 Hz 陷波": dict(notch=50.0, harmonics=True)}
MONTAGES = {"原样": "as_recorded", "平均参考": "average", "双极（双香蕉）": "bipolar", "ICA 成分（回顾性）": "ica", "ICA 去除后（回顾性）": "ica_clean"}
SEEG_SHORT_NAMES = {"S0": "原始", "S1": "①相关", "S2": "②坏段", "S3": "③主频带", "S4": "③HFO", "S5": "④参考", "S6": "④HFO"}  # (the sEEG steps, seeg/working.py)
SHORT_NAMES = {"S0": "原始", "S1": "质量掩码", "S2": "修复", "S3": "高通+陷波", "S4": "去伪迹", "S5": "重参考", "S6": "低通+降采样", "S7": "最终"}
ROW_HEIGHTS = ["自适应", "24", "32", "40", "56", "80", "120"]
BAD_DISPLAY = {"原样": "as_is", "置零": "zero", "隐藏": "hide"}
PERF_LOG = os.environ.get("EEGSTUDIO_PERF", "") == "1"  # print where the time of every frame goes


def record_only(what: str, span_ok: bool = True):
    """For slots that analyse a span of signal: the span must lie inside ONE record (a spectrum or an ICA over a record boundary or a gap means nothing). On the
    timeline a span that crosses a boundary is refused with the reason (via the viewer's status line). Put it below ``@pyqtSlot``; the owner needs a ``viewer``."""
    import functools

    def deco(fn):
        @functools.wraps(fn)
        def wrapper(self, *a, **k):
            if self.viewer.timeline_blocked(what, span_ok):
                return None
            return fn(self, *a, **k)
        return wrapper
    return deco


MASK_STATUSES = qv.DRAW_CLASSES  # (the drawing classes: the statuses, and in the sEEG branch the stimulation (blue) and the soft stretches (light red))
MARK_FILTERS = {"all": "全部", "bad": "坏段", "stim": "电刺激"}  # the sEEG marks list: what it shows
# What a drag on the waveform does belongs to the drawer page that is open (the scene). Every page starts with "move"; the pages of bad stretches and of judging
# have a switch the person turns on: "box" (drag a time span: for marking bad / drafting a label) and, when judging, "lines" (a click puts the start line, the next
# click the end line). The analysis page boxes at once (a drag there only makes sense as a span to analyse). Panning is always possible on the time axis, with
# Shift+drag, Shift+wheel and the arrow keys.
TOOL_HINTS = {"browse": "拖动：平移", "badbox": "拖动：框选时间段（标坏段）· Shift+拖动平移", "badlines": "单击：坏段起点，再单击：终点 · 拖动平移", "analysis": "拖动：框选并分析 · Shift+拖动平移", "analysislines": "单击：起点，再单击：终点，然后分析 · 拖动平移",
              "annotate": "拖动：框选一段＝加人工段 · Shift+拖动平移", "lines": "单击：开始线（红 ▶），再单击：结束线（蓝 ◀）＝加人工段 · 拖动平移"}
TAB_SCENES = {0: "bad", 1: "move", 2: "analysis", 3: "judge", 4: "move"}  # the drawer pages: bad stretches | channels | analysis | judging | labels
TAB_TOOLS = {0: "badbox", 1: "browse", 2: "analysis", 3: "annotate", 4: "browse"}  # the tool when the page's switch is on (or the page has none)
ARMABLE = {"bad": ("box", "lines"), "judge": ("box", "lines"), "analysis": ("box", "lines")}
LANE_H = 14  # px of one label lane (the same number as in Viewer.qml)
REASON_NAMES = {"stim": "电刺激", "removed": "触点已剔除", "proposed": "列入剔除（待确认）", "soft": "多项特征离群", "nbcorr": "与邻点不相关", "burst": "短时突发", "common": "全部触点同时", "audit": "残余复检", "flat": "平直", "saturation": "饱和", "nonfinite": "无数据", "recovery_hold": "恢复保持", "manual": "人工标坏", "composite_outlier": "综合离群", "low_std": "幅度过低",
                "line_noise": "工频", "quality_warmup": "预热"}
DENSE_LABELS = 40  # more labels than this in view: drawn as rectangles in scene-graph items instead of one QML item each (and picked by position)


class _Done(QObject):
    done = pyqtSignal(object)  # the tag of the work that is done (the others still queued stay pending: they are not asked for again)
    failed = pyqtSignal(object, str)


class _Prepare(QRunnable):
    def __init__(self, source, a, b, signals, tag=None):
        super().__init__()
        self.source, self.a, self.b, self.signals, self.tag = source, a, b, signals, tag

    def run(self):
        try:
            self.source.prepare(self.a, self.b)
            self.signals.done.emit(self.tag)
        except Exception as e:  # shown in the pane instead of failing silently
            self.signals.failed.emit(self.tag, f"{type(e).__name__}: {e}")


class Pieces:
    """The pieces of the views (viewer_core/display_window.py) that the frames want, made by a few worker threads, the most wanted first. Every frame replaces the
    list (nearest the view first): a piece that no frame wants any more is not made; one being made is finished. ``done(tag)`` is called on the worker's thread."""

    def __init__(self, threads: int, done, failed):
        import threading
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(threads)
        self.threads, self.done, self.failed = threads, done, failed
        self._lock = threading.Lock()
        self._wanted: list = []
        self._running: set = set()
        self._runners = 0

    def want(self, jobs: list) -> None:
        with self._lock:
            self._wanted = [(t, f) for t, f in jobs if t not in self._running]
            start = min(self.threads - self._runners, len(self._wanted))
            self._runners += max(start, 0)
        for _ in range(max(start, 0)):
            self.pool.start(_Runner(self))

    def clear(self) -> None:
        with self._lock:
            self._wanted = []

    def busy(self) -> bool:
        with self._lock:
            return bool(self._wanted or self._running)

    def _next(self):
        with self._lock:
            if not self._wanted:
                self._runners -= 1
                return None
            tag, fn = self._wanted.pop(0)
            self._running.add(tag)
            return tag, fn

    def _finished(self, tag) -> None:
        with self._lock:
            self._running.discard(tag)


class _Runner(QRunnable):
    def __init__(self, pieces: Pieces):
        super().__init__()
        self.pieces = pieces

    def run(self):
        while True:
            got = self.pieces._next()
            if got is None:
                return
            tag, fn = got
            try:
                fn()
                self.pieces._finished(tag)
                self.pieces.done(tag)
            except Exception as e:  # shown in the pane instead of failing silently
                self.pieces._finished(tag)
                self.pieces.failed(tag, f"{type(e).__name__}: {e}")


class ViewerBackend(QObject):
    paneInfoChanged = pyqtSignal()
    statusChanged = pyqtSignal()
    operatorNeeded = pyqtSignal()  # a decision wants the operator's name and there is none: the window points at the field
    overviewChanged = pyqtSignal()
    badListChanged = pyqtSignal()
    channelsChanged = pyqtSignal()
    stateChanged = pyqtSignal()
    selectionChanged = pyqtSignal()
    labelPicked = pyqtSignal(str)  # a label drawn densely was clicked
    overridesChanged = pyqtSignal()  # the person marked a stretch bad / not bad: the preview and the results depend on it
    recordRequested = pyqtSignal(str)  # the person chose a record in the record list (another patient's record needs a new timeline)

    def __init__(self, vm: ViewModel, steps: list[tuple[str, str]], overrides=None, operator: str = "", on_overrides=None):
        super().__init__()
        self.vm, self._steps = vm, steps
        self.items: list[list] = []
        self.mask_items: list = []
        self.overview_item = None
        self._ov_sig = None
        self.lane_items: list = []  # per pane: (items in the label lanes, items over the plot) for densely drawn labels
        self._dense: list = [None, None]
        self._scheduled = False
        self._pane_info: list = []
        self._overview: dict = {}
        self._bad: list = []
        self._status = ""
        self._note = ""  # said after the status line until the next change of stage / montage (the status line itself is rebuilt at every frame)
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
        self._piece_signals = _Done()  # (a piece is done: one frame for all that are done meanwhile)
        self._piece_signals.done.connect(lambda tag: self.schedule())
        self._piece_signals.failed.connect(self._prepare_failed)
        self._pieces = Pieces(2, self._piece_signals.done.emit, self._piece_signals.failed.emit)
        self._errors: dict[str, str] = {}
        self.render_ms = 0.0
        self.perf: dict = {}
        self.refreshes = 0  # (how many frames were made: a measurement counts them)
        self._bad = self._bad_rows()
        self._scroll = dict(visible=False, pos=0.0, size=1.0)
        self._vertical = False
        self._tab = None  # the open drawer page (None: not told yet)
        self._armed = ""
        self._locked: list[str] = []  # stages that do not exist yet (step-by-step preprocessing): shown, but not selectable
        self._scope = "record"  # "timeline": all records of the patient in one view (the viewer's only scope once the records are loaded; "record" = the start / no records)

    def rebind(self, vm: ViewModel, steps: list[tuple[str, str]], overrides=None, on_overrides=None, base_masks=None) -> None:
        """Show another state (e.g. after a new processing run) in the same window. ``base_masks``: the quality masks WITHOUT the person's decisions (the pipeline's
        masks already contain them; they are kept apart so a decision can be taken back)."""
        self.vm, self._steps = vm, steps
        self._allow_lanes()
        if self._tab is not None:
            self._apply_tool()  # (a new state keeps the tool of the open page)
        self._locked = []
        self.original_masks = qv.apply_overrides(list(vm.masks_raw if base_masks is None else base_masks), [])
        vm.masks_raw = list(self.original_masks)
        self.overrides = list(overrides or [])
        if self.overrides:
            vm.masks_raw = qv.apply_overrides(self.original_masks, self.overrides)
        self.on_overrides = on_overrides
        self._scope = "record"  # whoever shows a timeline says so after rebinding
        self._pending.clear()
        self._pieces.clear()
        self._errors.clear()
        self._bad = self._bad_rows()
        self.badListChanged.emit()
        self.channelsChanged.emit()
        self.selectionChanged.emit()
        self.stateChanged.emit()
        self.refresh()

    # ------------------------------------------------------------------ wiring
    def set_items(self, items: list[list]) -> None:
        self.items = items
        for layers in items:
            for it in layers:
                it.widthChanged.connect(self.schedule)  # (one frame for a resize: the four items' width and height changes used to draw it eight times)
                it.heightChanged.connect(self.schedule)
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
        names = SEEG_SHORT_NAMES if self.seegMode else SHORT_NAMES
        return [dict(key=k, label=f"{k} {lab}", short=f"{k} {names.get(k, lab)}") for k, lab in self._steps]

    @pyqtProperty("QVariantList", notify=badListChanged)
    def badList(self):
        return self._bad

    @pyqtProperty("QVariantList", notify=badListChanged)
    def badGroups(self):
        """One row per bad time span of all channels together (start clock, length, channels, reasons)."""
        return getattr(self, "_bad_g", [])

    @pyqtProperty("QVariantList", notify=channelsChanged)
    def channels(self):
        return [dict(name=n, hidden=n in self.vm.hidden, solo=n in self.vm.solo, gain=self.vm.channel_gain.get(n, 1.0)) for n in self.vm.display_rows()]

    @pyqtProperty("QVariantList", notify=channelsChanged)
    def channelGroups(self):
        """Electrode shafts of the rows shown (sEEG: 13-14 shafts of 8-18 contacts; a pair row ``A'1-A'2`` belongs to shaft A). Empty when the rows are not on shafts
        (the scalp EEG), so the EEG channel list is unchanged."""
        from ..seeg.shafts import shaft_of
        by: dict[str, list[str]] = {}
        for n in self.vm.display_rows():
            s = shaft_of(n.split("·")[-1].split("-")[0])  # (the aligned view puts a branch prefix before the name: sEEG·A'1)
            if s:
                by.setdefault(s, []).append(n)
        if len(by) < 2:
            return []
        return [dict(name=s, count=len(v), solo=bool(self.vm.solo) and set(v) == set(self.vm.solo), hidden=all(n in self.vm.hidden for n in v)) for s, v in by.items()]

    @pyqtSlot(str)
    def soloGroup(self, shaft):
        """Show one electrode shaft only (an empty name: all rows again)."""
        from ..seeg.shafts import shaft_of
        rows = [n for n in self.vm.display_rows() if shaft and shaft_of(n.split("·")[-1].split("-")[0]) == shaft]
        self.vm.solo = set(rows)
        self.channelsChanged.emit()
        self.refresh()

    @pyqtSlot(str)
    def toggleGroupHidden(self, shaft):
        from ..seeg.shafts import shaft_of
        rows = [n for n in self.vm.display_rows() if shaft_of(n.split("·")[-1].split("-")[0]) == shaft]
        if rows and all(n in self.vm.hidden for n in rows):
            self.vm.hidden -= set(rows)
        else:
            self.vm.hidden |= set(rows)
        self.channelsChanged.emit()
        self.refresh()

    @pyqtProperty(bool, notify=stateChanged)
    def seegMode(self):
        """The viewer shows the sEEG branch: contacts are removed on the sEEG page (whole record); the "bad stretches" tab is the list of the marked stretches (S1)."""
        return bool(getattr(self, "_seeg_mode", False))

    def set_seeg_mode(self, on: bool) -> None:
        self._seeg_mode = bool(on)
        self._allow_lanes()
        self.stateChanged.emit()

    def _allow_lanes(self) -> None:
        """The sEEG branch has no detection model: no model lane (and no probability strip) in its views; it has a lane of its own for the electrical stimulation
        (the bad lane then holds the bad stretches only). The EEG branch has no stimulation lane."""
        seeg = self.seegMode
        self.vm.lanes_allowed = tuple(l for l in LANES if l != ("model" if seeg else "stim"))
        self.vm.lane_split = seeg
        if seeg:
            self.vm.show_prob = False

    @pyqtProperty("QVariantList", notify=selectionChanged)
    def selection(self):
        s = self.vm.selection
        return [] if s is None else [float(s[0]), float(s[1])]

    @pyqtProperty(str, notify=selectionChanged)
    def selectionText(self):
        """The selection as clock times and its length (the bad-stretch page)."""
        s = self.vm.selection
        if s is None:
            return ""
        a, b = self._clock(s[0]), self._clock(s[1])
        return f"{a} – {b[6:] if a[:5] == b[:5] and len(b) > 6 else b}（{s[1] - s[0]:.1f} 秒）"

    @pyqtProperty(str, notify=stateChanged)
    def mode(self):
        return self.vm.mode

    @pyqtProperty("QStringList", notify=stateChanged)
    def lockedStages(self):
        return list(self._locked)

    def set_locked(self, keys) -> None:
        """Lock the buttons of stages that have not been worked out yet; a pane that shows one falls back to the last open stage before it."""
        keys = [k for k in keys if k in {k2 for k2, _ in self._steps}]
        if keys == self._locked:
            return
        self._locked = keys
        order = [k for k, _ in self._steps]
        for p in (0, 1):
            if self.vm.pane_keys[p] in keys:
                open_before = [k for k in order[:order.index(self.vm.pane_keys[p])] if k not in keys]
                self.vm.pane_keys[p] = open_before[-1] if open_before else order[0]
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot(int, str)
    def setStep(self, pane, key):
        if key in self._locked:
            self._status = "这个阶段还没有处理：先在预处理里确认前面的步骤，或点“预览”"
            self.statusChanged.emit()
            return
        self._note = self.vm.set_step(pane, key)  # (a montage that makes no sense for this stage went back to the rows as they are)
        self.channelsChanged.emit()
        self.stateChanged.emit()
        self.refresh()

    @pyqtProperty(str, notify=stateChanged)
    def scope(self):
        return self._scope

    def set_scope(self, scope: str) -> None:
        self._scope = scope if scope in ("record", "timeline") else "record"
        self.stateChanged.emit()

    def span_record(self):
        """The record that holds the whole selection (else the whole view) on the timeline, or None when it crosses a boundary or lies in a gap."""
        vm = self.vm
        a, b = vm.selection if vm.selection is not None else (vm.vp(0).t0, vm.vp(0).t1)
        tl = vm.timeline
        sa, sb = tl.locate(a)[0], tl.locate(max(a, b - 1e-6))[0]
        return sa if sa is not None and sa is sb else None

    def timeline_blocked(self, what: str = "这个操作", span_ok: bool = True) -> bool:
        """An analysis needs a span inside ONE record: say so instead of acting when the selection (or the view) crosses a record boundary or lies in a gap."""
        if self._scope != "timeline" or len(self.vm.timeline.segments) < 2:
            return False
        if span_ok and self.span_record() is not None:
            return False
        self._status = f"{what}的范围跨了记录边界或落在间隔里：请在一个记录内框选（或放大到一个记录里）"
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
        self.schedule()

    @pyqtProperty("QVariantList", notify=stateChanged)
    def recordList(self):
        """The records on the timeline (the record list of the toolbar): id, start clock time, length."""
        out = []
        for s in self.vm.timeline.segments:
            clock = s.start[5:16].replace("T", " ") if s.start else ""
            out.append(dict(id=s.id, clock=clock, hours=round(s.duration / 3600, 1), text=f"{s.id}  {clock}  {s.duration / 3600:.1f} h"))
        return out

    @pyqtProperty(int, notify=paneInfoChanged)
    def recordIndex(self):
        """The record under the middle of the left window (the nearest one in a gap)."""
        vp = self.vm.vp(0)
        seg = self.vm.timeline.nearest((vp.t0 + vp.t1) / 2)
        return -1 if seg is None else self.vm.timeline.segments.index(seg)

    @pyqtSlot(int)
    def jumpToRecordIndex(self, i):
        """The record list: the start of that record (the zoom stays, at most ten minutes)."""
        segs = self.vm.timeline.segments
        if 0 <= i < len(segs):
            seg = segs[i]
            span = min(max(self.vm.vp(0).span, 30.0), 600.0, seg.duration)
            self.vm.jump_to(seg.offset + span / 2, span=span)
            self.stateChanged.emit()
            self.refresh()

    @pyqtProperty(bool, notify=stateChanged)
    def vertical(self):
        return self._vertical

    @pyqtSlot(bool)
    def setVertical(self, on):
        """Two windows stacked (True) or side by side (False)."""
        self._vertical = bool(on)
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot(int)
    def setTabTool(self, tab):
        """The drawer page that is open decides what a drag on the waveform does (and a page's own switch starts off)."""
        self._tab = tab
        self._armed = ""
        self._apply_tool()

    def _apply_tool(self) -> None:
        scene = TAB_SCENES.get(self._tab, "move")
        if scene == "analysis":
            tool = {"box": "analysis", "lines": "analysislines"}.get(self._armed, "browse")
        elif scene == "bad":
            tool = {"box": "badbox", "lines": "badlines"}.get(self._armed, "browse")
        elif scene == "judge":
            tool = {"box": "annotate", "lines": "lines"}.get(self._armed, "browse")
        else:
            tool = "browse"
        self.vm.tool = tool
        self.stateChanged.emit()

    @pyqtSlot(str)
    def setArmed(self, mode):
        """Turn on / off a page's switch ("box", "lines"); the same one again turns it off."""
        if mode in ARMABLE.get(TAB_SCENES.get(self._tab, "move"), ()):
            self._armed = "" if self._armed == mode else mode
            self._bad_start = None
            self._apply_tool()

    _bad_start = None

    @pyqtSlot(result=bool)
    def lineClick(self):
        """The start/end mode of the bad and analysis pages: the first click (at the cursor) is the start of the span, the next one its end; the span becomes the
        selection ("标为坏段" / the analysis use it). True when the span is complete."""
        t = self.vm.cursor
        if t is None:
            return False
        done = False
        if self._bad_start is None or t <= self._bad_start:
            self._bad_start = t
            self.vm.set_selection(None)
            self._status = f"起点 {self._clock(t)}：再单击终点"
        else:
            self.vm.set_selection(self._bad_start, t)
            self._bad_start = None
            done = True
            what = "选好通道后点“标为坏段”" if TAB_SCENES.get(self._tab) == "bad" else "分析这一段"
            self._status = f"已选 {self._clock(self.vm.selection[0])}，{self.vm.selection[1] - self.vm.selection[0]:.1f} 秒：{what}"
        self.selectionChanged.emit()
        self.statusChanged.emit()
        self.schedule()
        return done

    @pyqtSlot()
    def badLineClick(self):  # (the bad page's name for it)
        self.lineClick()

    # ------------------------------------------------------------------ adjusting a bad stretch that was found (usually when looking at S1): the decision feeds S2 on
    _edit_group: str = ""

    @pyqtProperty("QVariantMap", notify=selectionChanged)
    def editingBad(self):
        """The bad stretch being adjusted: its id, channels, and the selection's start / end as clock times ({} when none)."""
        g = getattr(self, "_groups", {}).get(self._edit_group)
        if g is None:
            return {}
        sel = self.vm.selection or (g["start"], g["end"])
        return dict(id=self._edit_group, n=len(g["channels"]), channels="、".join(g["channels"][:8]) + ("…" if len(g["channels"]) > 8 else ""),
                    startText=self._clock(sel[0]), endText=self._clock(sel[1]), seconds=round(sel[1] - sel[0], 1), changed=abs(sel[0] - g["start"]) > 1e-6 or abs(sel[1] - g["end"]) > 1e-6)

    @pyqtSlot(str)
    def selectBadGroup(self, gid):
        """A row of the bad list: show that stretch as the selection (its edges can be dragged or typed), centred in the view."""
        g = getattr(self, "_groups", {}).get(gid)
        if g is None:
            return
        self._edit_group = gid
        self.vm.set_selection(g["start"], g["end"])
        span = max(self.vm.vp(0).span if self.vm.vp(0).span < 600 else 0.0, (g["end"] - g["start"]) * 3, 20.0)
        self.vm.jump_to((g["start"] + g["end"]) / 2, span=span)
        self.selectionChanged.emit()
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot()
    def cancelBadAdjust(self):
        self._edit_group = ""
        self.vm.set_selection(None)
        self.selectionChanged.emit()
        self.refresh()

    @pyqtSlot(str, float, float, int)
    def dragSelectionEdge(self, which, dx_px, width_px, pane):
        """A handle of the selection was dragged by dx pixels (which: "start" | "end")."""
        sel = self.vm.selection
        if sel is None or width_px <= 0:
            return
        dt = dx_px / width_px * self.vm.vp(pane).span
        a, b = sel
        if which == "start":
            a = min(a + dt, b - 0.05)
        else:
            b = max(b + dt, a + 0.05)
        self.vm.set_selection(max(a, 0.0), min(b, self.vm.duration))
        self.selectionChanged.emit()
        self.schedule()

    def _parse_clock(self, text: str, ref: float) -> float | None:
        text = text.strip()
        if not text:
            return None
        tl = self.vm.timeline
        if " " not in text and tl.clock(ref) is not None:
            t = tl.find_clock(f"{tl.clock(ref):%Y-%m-%d} {text}")
            if t is not None:
                return t
        return tl.find_clock(text)

    @pyqtSlot(str, str, result=bool)
    def setSelectionTimes(self, start_text, end_text):
        """Typed clock times for the selection's start and end (MM-DD HH:MM:SS.s, or HH:MM:SS.s on the same day)."""
        sel = self.vm.selection
        ref = sel[0] if sel else (self.vm.vp(0).t0 + self.vm.vp(0).t1) / 2
        a, b = self._parse_clock(start_text, ref), self._parse_clock(end_text, ref)
        if a is None or b is None or b <= a:
            self._status = "时间不对：用 月-日 时:分:秒.秒（或同一天的 时:分:秒.秒），终点要晚于起点"
            self.statusChanged.emit()
            return False
        self.vm.set_selection(a, b)
        self.selectionChanged.emit()
        self.refresh()
        return True

    @pyqtSlot(result=bool)
    def applyBadAdjust(self):
        """Save the adjusted stretch: its masks are taken back and the same channels are marked bad over the new start / end (decisions of the person, kept with
        the record; the preview and the processing use them from S2 on, the stored results become stale)."""
        g = getattr(self, "_groups", {}).get(self._edit_group)
        sel = self.vm.selection
        if g is None or sel is None:
            return False
        if not self._operator.strip():
            self._status = "请先在窗口右上角填写“操作者”姓名"
            self.statusChanged.emit()
            self.operatorNeeded.emit()
            return False
        for m in g["members"]:
            self.overrides.append(qv.QcOverride("dismiss", m["channel"], m["start"], m["end"], by=self._operator, target=qv.mask_id(m), status=m.get("status", "invalid"),
                                                note="adjusted in the viewer (old extent)"))
        for ch in g["channels"]:
            self.overrides.append(qv.QcOverride("add", ch, sel[0], sel[1], by=self._operator, note="adjusted in the viewer (new extent)"))
        self._edit_group = ""
        self._overrides_changed()
        self._status = f"已调整坏段：{self._clock(sel[0])} 起 {sel[1] - sel[0]:.1f} 秒（{len(g['channels'])} 个通道）；从 S2 起的预览和处理用新的范围（需要重新预览或处理）"
        self.selectionChanged.emit()
        self.statusChanged.emit()
        return True

    @pyqtProperty(str, notify=stateChanged)
    def armed(self):
        return self._armed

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

    def _clock(self, t: float) -> str:
        c = self.vm.timeline.clock_text(t)
        return c[5:] if len(c) > 11 and c[4] == "-" else c

    def _bad_groups(self):
        """The bad stretches of all channels as one list of time spans (the bad page): several channels usually go bad together. In the sEEG branch the electrical
        stimulation and the bad stretches are grouped apart (``kind``), every row names ALL its reasons, and the list can show one kind (``marksFilter``)."""
        tl = self.vm.timeline
        many = len(tl.segments) > 1
        masks = [m for m in self.vm.masks_raw if m.get("status", "invalid") == "invalid"]
        if self.seegMode:
            parts = [("stim", [m for m in masks if qv.draw_of(m) == "stim"]), ("bad", [m for m in masks if qv.draw_of(m) != "stim"])]
            want = getattr(self, "_marks_filter", "all")
            parts = [(k, ms) for k, ms in parts if want in ("all", k)]
        else:
            parts = [("bad", masks)]
        groups = []
        for kind, ms in parts:
            groups += [(kind, g) for g in qv.bad_groups(ms, ("invalid",))]
        groups.sort(key=lambda kg: kg[1]["start"])
        out = []
        for kind, g in groups:
            seg = tl.locate(g["start"])[0] if many else None
            ch = g["channels"]
            hard = kind == "bad" and any(qv.draw_of(m) == "invalid" for m in g["members"])
            names = [REASON_NAMES.get(r, r) for r in g["reasons"]]
            out.append(dict(id=g["id"], start=g["start"], end=g["end"], seconds=round(g["duration"], 1), clock=self._clock(g["start"]), record=seg.id if seg is not None else "",
                            n=len(ch), channels=("全部通道" if len(ch) == len(self.vm.names) else "、".join(ch[:6]) + (f" 等 {len(ch)} 个" if len(ch) > 6 else "")),
                            reason="、".join(names if self.seegMode else names[:3]), reasons=names, manual="manual" in g["reasons"], kind=kind,
                            color=qv.STATUS_COLORS["stim"] if kind == "stim" else qv.STATUS_COLORS["invalid"] if hard or not self.seegMode else qv.STATUS_COLORS["soft"]))
        self._groups = {g["id"]: g for _, g in groups}
        return out

    @pyqtProperty(str, notify=badListChanged)
    def marksFilter(self):
        return getattr(self, "_marks_filter", "all")

    @pyqtProperty("QVariantList", notify=badListChanged)
    def marksFilters(self):
        """The sEEG marks list's filter: every kind with its count of rows (all of them, whatever is shown)."""
        masks = [m for m in self.vm.masks_raw if m.get("status", "invalid") == "invalid"]
        n_stim = len(qv.bad_groups([m for m in masks if qv.draw_of(m) == "stim"], ("invalid",)))
        n_bad = len(qv.bad_groups([m for m in masks if qv.draw_of(m) != "stim"], ("invalid",)))
        return [dict(id=k, name=v, count={"all": n_stim + n_bad, "bad": n_bad, "stim": n_stim}[k]) for k, v in MARK_FILTERS.items()]

    @pyqtSlot(str)
    def setMarksFilter(self, kind):
        if kind in MARK_FILTERS and kind != self.marksFilter:
            self._marks_filter = kind
            self._bad_g = self._bad_groups()
            self.badListChanged.emit()

    def _bad_rows(self):
        self._bad_g = self._bad_groups()
        rows = qv.bad_list(self.vm.masks_raw, statuses=("invalid",))  # warm-up / recovery states are processing facts, not decisions for a person
        tl = self.vm.timeline
        many = len(tl.segments) > 1
        out = []
        for r in rows:
            seg = tl.locate(r["start"])[0] if many else None
            out.append(dict(r, statusName=qv.STATUS_NAMES.get(r["status"], r["status"]), color=qv.STATUS_COLORS.get(r["status"], "#667789"),
                            clock=self._clock(r["start"]), record=seg.id if seg is not None else "", seconds=round(r["end"] - r["start"], 1)))
        return out

    bad_lane_items: list = []

    def set_bad_lane_items(self, items: list) -> None:
        """The scene-graph items of the "bad" label lane (one per pane)."""
        self.bad_lane_items = items
        self.refresh()

    def _draw_bad_lane(self, p: int, pane) -> None:
        it = self.bad_lane_items[p] if p < len(self.bad_lane_items) else None
        if it is None:
            return
        lane, stim_lane = self.vm.lane_of("bad"), self.vm.lane_of("stim")
        if (lane < 0 and stim_lane < 0) or not pane.bad_spans:
            it.set_rects({}, {})
            return
        rects: dict[str, list] = {}
        least = 2.0 if self.seegMode else 1.0  # (a 1 s stretch of a 4 h timeline is far below a pixel: drawn at least this wide)
        for x0, x1, st in pane.bad_spans:
            at = stim_lane if st == "stim" else lane
            if at >= 0:
                rects.setdefault(st, []).append((x0, at * LANE_H + 2, max(x1 - x0, least), LANE_H - 4))
        it.set_rects({k: np.array(v, np.float32) for k, v in rects.items()}, {k: (qv.STATUS_COLORS.get(k, "#667789"), 0.85 if k == "invalid" else 0.6) for k in rects})

    @pyqtProperty("QVariantList", notify=stateChanged)
    def lanes(self):
        """The label lanes that are shown, top to bottom (id, name)."""
        return [dict(id=l, name=self._lane_name(l)) for l in self.vm.lanes_drawn]

    def _lane_name(self, lane: str) -> str:
        return "坏段" if lane == "bad" and self.seegMode else LANE_NAMES[lane]

    @pyqtProperty("QVariantList", notify=stateChanged)
    def laneChoices(self):
        return [dict(id=l, name=self._lane_name(l), shown=l in self.vm.lanes_shown) for l in self.vm.lanes_allowed]

    @pyqtSlot(str, bool)
    def setLaneShown(self, lane, on):
        shown = set(self.vm.lanes_shown)
        (shown.add if on else shown.discard)(lane)
        self.vm.set_lanes(shown)
        self.stateChanged.emit()
        self.refresh()

    def set_mask_items(self, items: list, lane_items: list | None = None, overview_item=None) -> None:
        self.mask_items = items
        self.lane_items = lane_items or []
        self.overview_item = overview_item
        self._ov_sig = None
        if overview_item is not None:
            overview_item.normalized = True
            overview_item.widthChanged.connect(overview_item.update)
        self.refresh()

    def _draw_overview(self, ov: dict) -> None:
        """Mask density, label blocks and record blocks of the overview bar in ONE scene-graph item, rebuilt only when they changed (the view box and the cursor move
        at every frame, these do not; a few hundred QML rectangles recreated per frame cost 16 ms)."""
        it = self.overview_item
        if it is None:
            return
        d = ov["density"]
        bins = ov["bins"]
        sig = (d.tobytes(), tuple((b["x0"], b["x1"], b["lane"], b["color"], b["flag"]) for b in ov["labels"]), tuple((r["x0"], r["x1"], r["kind"]) for r in ov.get("records", [])))
        if sig == self._ov_sig:
            return
        self._ov_sig = sig
        rects: dict[str, list] = {}
        colors: dict[str, tuple] = {}
        for i in np.flatnonzero(d > 0):
            a = float(min(1.0, d[i] * 3 + 0.15))
            k = f"d{int(a * 6)}"  # density in a few opacity steps: few nodes
            rects.setdefault(k, []).append((i / bins, 0.0, 1.0 / bins, 18.0, 1.0))
            colors[k] = ("#d0364a", min(1.0, round(int(a * 6) / 6 + 0.08, 2)))  # (all contacts masked at once: 1.0, not 1.08)
        for j, r in enumerate(ov.get("records", [])):
            k = "gap" if r["kind"] == "gap" else f"rec{j % 2}"
            rects.setdefault(k, []).append((r["x0"], 39.0, r["x1"] - r["x0"], 5.0, 1.0))
            colors[k] = ("#e0a020" if k == "gap" else "#7fb0c2" if k == "rec1" else "#8cc08a", 1.0)
        for b in ov["labels"]:
            k = "l" + b["color"]
            rects.setdefault(k, []).append((b["x0"], 20.0 + b["lane"] * 5, max(b["x1"] - b["x0"], 0.0), 5.0, 2.0 if b["flag"] else 2.0))
            colors[k] = (b["color"], 1.0)
        it.set_rects({k: np.array(v, np.float32) for k, v in rects.items()}, colors)

    def _draw_labels(self, p: int, pane, plot_h: float) -> list:
        """Few labels: the list for QML items (text, clicks, handles). Many: rectangles in two scene-graph items (the lane marks and the lines through the traces),
        and the clicks are resolved here by position (``pickLabelAt``). Returns the list QML builds items from."""
        pair = self.lane_items[p] if p < len(self.lane_items) else None
        labels = pane.labels
        if pair is None or len(labels) <= DENSE_LABELS:
            self._dense[p] = None
            if pair is not None:
                pair[0].set_rects({}, {})
                pair[1].set_rects({}, {})
            return labels
        lane_r: dict[str, list] = {}
        line_r: dict[str, list] = {}
        colors_lane: dict[str, tuple] = {}
        colors_line: dict[str, tuple] = {}
        for l in labels:
            sel = bool(l["selected"])
            op = 0.3 if l["status"] in ("rejected", "covered") else 0.72 if l["status"] in ("pending", "uncertain") else 0.95
            wlane = (4 if sel else 2) if l["kind"] == "line" else 5 if l["flag"] else max(l["w"], 3.0)
            k = f"{l['color']}|{op}"
            lane_r.setdefault(k, []).append((l["x"], l["lane"] * LANE_H + 1, wlane, LANE_H - 2))
            colors_lane[k] = (l["color"], op)
            if l.get("through", True):
                kk = l["color"]
                if l["kind"] == "line" or l["flag"]:
                    line_r.setdefault(kk + "|l", []).append((l["x"] - (1 if sel else 0), 0.0, 3 if sel else 1, plot_h))
                    colors_line[kk + "|l"] = (l["color"], 0.95 if sel else 0.6)
                else:
                    line_r.setdefault(kk + "|s", []).append((l["x"], 0.0, max(l["w"], 1.0), plot_h))
                    colors_line[kk + "|s"] = (l["color"], 0.18 if sel else 0.08)
                    line_r.setdefault(kk + "|e", []).append((l["x"], 0.0, 1, plot_h))
                    line_r.setdefault(kk + "|e", []).append((l["x"] + l["w"] - 1, 0.0, 1, plot_h))
                    colors_line[kk + "|e"] = (l["color"], 0.7)
        arr = lambda d: {k: np.array(v, np.float32) for k, v in d.items()}  # noqa: E731
        pair[0].set_rects(arr(lane_r), colors_lane)
        pair[1].set_rects(arr(line_r), colors_line)
        self._dense[p] = dict(id=[l["id"] for l in labels], x=np.array([l["x"] for l in labels]), w=np.array([max(l["w"], 3.0) for l in labels]), lane=np.array([l["lane"] for l in labels]))
        return [l for l in labels if l["selected"]]  # (the selected ones stay QML items: their edges can be dragged)

    @pyqtSlot(int, float, float)
    def pickLabelAt(self, pane, x, y):
        """A click in the label lanes while the labels are drawn as rectangles: the nearest label of that lane within a few pixels."""
        d = self._dense[pane] if 0 <= pane < len(self._dense) else None
        if d is None:
            return
        lane = int(y // LANE_H)
        near = np.flatnonzero((d["lane"] == lane) & (d["x"] - 4 <= x) & (x <= d["x"] + d["w"] + 4))
        if len(near):
            k = near[np.argmin(np.abs(d["x"][near] + d["w"][near] / 2 - x))]
            self.labelPicked.emit(d["id"][int(k)])
    def _draw_masks(self, p: int, pane, w: float, h: float, row_h: float) -> None:
        """The masks of a pane as pixel rectangles in one MaskItem: touching ones merged, the ones scrolled out of the window left out."""
        it = self.mask_items[p] if p < len(self.mask_items) else None
        if it is None:
            return
        masks = pane.masks
        if not masks:
            it.set_rects({}, {})
            return
        row = np.fromiter((m["row"] for m in masks), np.int64, len(masks))
        x0 = np.fromiter((m["x0"] for m in masks), np.float64, len(masks)) * w
        x1 = np.fromiter((m["x1"] for m in masks), np.float64, len(masks)) * w
        order = list(MASK_STATUSES)
        st = np.fromiter((order.index(m["status"]) if m["status"] in order else 0 for m in masks), np.int64, len(masks))
        y = row * row_h - pane.v_offset
        keep = (y + row_h > 0) & (y < h)
        row, x0, x1, st = qv.merge_pixel_rects(row[keep], x0[keep], x1[keep], st[keep])
        if self.seegMode:  # (short stretches stay visible at any zoom)
            x1 = np.maximum(x1, x0 + 2.0)
        y = row * row_h - pane.v_offset
        rects = {}
        for k, name in enumerate(order):
            sel = st == k
            if sel.any():
                rects[name] = np.stack([x0[sel], y[sel], x1[sel] - x0[sel], np.full(int(sel.sum()), row_h)], 1)
        it.set_rects(rects, {n: (qv.STATUS_COLORS.get(n, "#667789"), qv.MASK_TINT.get(n, 0.14)) for n in order})

    def schedule(self) -> None:
        """Ask for a frame. Input arrives faster than frames can be shown (a wheel or a mouse sends hundreds of events a second): everything that comes before the
        event loop gets to run is drawn once. Without a window (tests) it draws at once."""
        if not self.items:
            self.refresh()
            return
        if not self._scheduled:
            self._scheduled = True
            QTimer.singleShot(0, self._scheduled_refresh)

    def _scheduled_refresh(self) -> None:
        self._scheduled = False
        self.refresh()

    @pyqtSlot()
    def refresh(self):
        import time
        w, h = self._size()
        if w < 8 or h < 8:
            return
        t = time.perf_counter()
        pk = self.vm.render(w, h)
        t_render = time.perf_counter()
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
            self._draw_masks(p, pane, w, h, row_h)
            self._draw_bad_lane(p, pane)
            mp = p if self.vm.mode == "split" else 0
            choices = [label for label, kind in MONTAGES.items() if kind in self.vm.available_montages(mp)]  # (only what makes sense for the stage the pane shows)
            info.append(dict(title=pane.title, active=self.vm.active_pane == p, montageChoices=choices,
                             montageIndex=max(0, choices.index(next(l for l, k in MONTAGES.items() if k == self.vm.effective_montage(mp)))),
                             filterName=self._filter_name(self.vm.pane_filter[mp]), notice=self._errors.get(pane.layers[0]["key"] if pane.layers else "", "") or pane.notice,
                             rows=[dict(name=n, y=c) for n, c in zip(pane.rows, pane.centres) if -row_h < c < pane.v_height + row_h], maskCount=len(pane.masks), labels=self._draw_labels(p, pane, pane.v_height),
                             cursorX=-1.0 if pane.cursor_x is None else float(pane.cursor_x), sel=[] if pane.selection is None else list(pane.selection),
                             t0=pane.t0, t1=pane.t1, ticks=pane.ticks, bands=pane.bands,
                             prob=[[dict(x=f, y=v) for f, v in line] for line in pane.prob]))
        self._pane_info = info
        ov = pk.overview
        self._draw_overview(ov)
        self._overview = dict(density=int((ov["density"] > 0).sum()), labels=len(ov["labels"]),
                              view=dict(x=ov["view"][0], w=ov["view"][1] - ov["view"][0]), cursor=-1.0 if ov["cursor"] is None else ov["cursor"],
                              records=[dict(x=r["x0"], w=max(r["x1"] - r["x0"], 0.001), kind=r["kind"], label=r["label"]) for r in ov.get("records", [])])
        self._status = pk.status + (f"    ⚠ {self._note}" if self._note else "")
        t_draw = time.perf_counter()
        self.render_ms = (t_draw - t) * 1000
        for key, a, b in pk.needs:
            tag = (key, round(a, 3), round(b, 3))
            if tag not in self._pending:
                self._pending.add(tag)
                self._pool.start(_Prepare(self.vm.sources[key], a, b, self._signals, tag))
        self._pieces.want(pk.jobs)  # (the pieces the views want now, nearest first; the ones no view wants any more are dropped)
        self.paneInfoChanged.emit()
        self.overviewChanged.emit()
        self.statusChanged.emit()
        t_end = time.perf_counter()
        # where the time of one frame goes (tools/seeg_perf.py reads it; EEGSTUDIO_PERF=1 also logs it): the view model (envelopes, vertices), handing the result to
        # the items and building the panes' info, and the QML bindings and delegates that the three signals set off (they run inside emit)
        self.perf = dict(render=(t_render - t) * 1000, draw=(t_draw - t_render) * 1000, qml=(t_end - t_draw) * 1000, total=(t_end - t) * 1000,
                         rows=sum(len(p.rows) for p in pk.panes), layers=sum(len(p.layers) for p in pk.panes))
        self.refreshes += 1
        if PERF_LOG:
            print("perf refresh " + " ".join(f"{k}={v:.1f}" if isinstance(v, float) else f"{k}={v}" for k, v in self.perf.items()), flush=True)

    def _prepared(self, tag=None):
        self._pending.discard(tag)
        self.refresh()

    def _prepare_failed(self, tag, msg):
        self._pending.discard(tag)
        for k in self.vm.pane_keys:
            self._errors[k] = msg
        self.refresh()

    def wait_idle(self, timeout_ms: int = 60000) -> bool:
        return self._pool.waitForDone(timeout_ms) and self._pieces.pool.waitForDone(timeout_ms)

    def busy(self) -> bool:
        """Work the views asked for is still being done (a computation, a piece)."""
        return bool(self._pending) or self._pool.activeThreadCount() > 0 or self._pieces.busy()

    # ------------------------------------------------------------------ input from QML
    @pyqtSlot(int, float, float, float, float, bool, bool, bool, float)
    def wheel(self, pane, angle_dy, angle_dx, pixel_dy, pixel_dx, ctrl, shift, alt, anchor_frac):
        self.vm.wheel(pane, angle_dy, angle_dx, pixel_dy, pixel_dx, ctrl=ctrl, shift=shift, alt=alt, anchor_frac=anchor_frac)
        self.schedule()

    @pyqtSlot(int, float, float)
    def drag(self, pane, dx_px, width_px):
        if width_px > 0:
            vp = self.vm.vp(pane)
            self.vm.split.pan("left" if pane == 0 else "right", -dx_px / width_px * vp.span)
            self.schedule()

    @pyqtSlot(int, float, float)
    def pinch(self, pane, factor, anchor_frac):
        vp = self.vm.vp(pane)
        self.vm.split.zoom_at("left" if pane == 0 else "right", factor, vp.t0 + anchor_frac * vp.span)
        self.schedule()

    @pyqtSlot(int, float)
    def panFraction(self, pane, fraction):
        self.vm.split.pan("left" if pane == 0 else "right", fraction * self.vm.vp(pane).span)
        self.schedule()

    @pyqtSlot(int, float)
    def zoomCentre(self, pane, factor):
        vp = self.vm.vp(pane)
        self.vm.split.zoom_at("left" if pane == 0 else "right", factor, (vp.t0 + vp.t1) / 2)
        self.schedule()

    @pyqtSlot()
    def fitAll(self):
        for p in (0, 1):
            self.vm.vp(p).fit()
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
        if tool in TOOL_HINTS:
            self.vm.tool = tool
            self.stateChanged.emit()

    @pyqtProperty(str, notify=stateChanged)
    def tool(self):
        return self.vm.tool

    @pyqtProperty(str, notify=stateChanged)
    def toolHint(self):
        scene = TAB_SCENES.get(self._tab, "move")
        if self.vm.tool == "browse" and scene in ARMABLE:
            return "拖动：平移 · " + {"bad": "点“框选”或“标起止”选一段时间", "analysis": "点“框选”或“标起止”选一段来分析"}.get(scene, "点“框选一段”或“标开始/结束线”加人工段")
        return TOOL_HINTS.get(self.vm.tool, "")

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
        self.schedule()

    @pyqtSlot()
    def fitRows(self):
        self.vm.set_row_height(None)
        self.stateChanged.emit()
        self.schedule()

    @pyqtSlot(float)
    def scrollRows(self, dpx):
        self.vm.scroll_rows(dpx)
        self.schedule()

    @pyqtSlot(float)
    def setScrollFraction(self, f):
        self.vm.set_v_fraction(f)
        self.schedule()

    @pyqtSlot(int)
    def scrollPage(self, direction):
        """PageUp / PageDown: one screen of rows."""
        page = self._size()[1] * 0.9 if self.vm._v_range > 0 else 0.0
        self.vm.scroll_rows(direction * page)
        self.schedule()

    @pyqtSlot(str)
    def setGainMode(self, mode):
        self.vm.gain_mode = "fixed" if mode == "fixed" else "auto"
        self.refresh()

    @pyqtSlot(str)
    def setMontage(self, label):
        self._note = ""
        try:
            self.vm.set_montage(MONTAGES[label])
        except ValueError as e:  # e.g. an ICA view without a fitted model: say so, do not raise inside a slot
            self._note = str(e)
        self.channelsChanged.emit()
        self.stateChanged.emit()
        self.refresh()

    @pyqtProperty(int, notify=stateChanged)
    def montageIndex(self):
        return self._montage_index(self.vm.montage)

    @staticmethod
    def _montage_index(kind: str) -> int:
        kinds = list(MONTAGES.values())
        return kinds.index(kind) if kind in kinds else 0

    @staticmethod
    def _filter_name(f) -> str:
        from ..viewer_core.display import DisplayFilter
        return next((k for k, v in FILTER_PRESETS.items() if DisplayFilter(**v) == f), "自定义")

    @pyqtSlot(str)
    def setFilterPreset(self, label):
        self.vm.set_filter(**FILTER_PRESETS[label])
        self.refresh()

    @pyqtSlot(int, str)
    def setPaneMontage(self, pane, label):
        """The montage of one pane (split view). The analysis page follows the pane in use."""
        self._note = ""
        try:
            self.vm.set_pane_montage(pane, MONTAGES[label])
        except ValueError as e:
            self._note = str(e)
        self.channelsChanged.emit()
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot(int, str)
    def setPaneFilter(self, pane, label):
        self.vm.set_pane_filter(pane, **FILTER_PRESETS[label])
        self.stateChanged.emit()
        self.refresh()

    @pyqtProperty(int, notify=stateChanged)
    def activePane(self):
        return self.vm.active_pane

    @pyqtSlot(int)
    def setActivePane(self, pane):
        if pane != self.vm.active_pane and pane in (0, 1):
            self.vm.set_active_pane(pane)
            self.channelsChanged.emit()
            self.stateChanged.emit()
            self.refresh()

    @pyqtSlot(str)
    def setBadDisplay(self, label):
        self.vm.set_bad_display(BAD_DISPLAY[label])
        self.refresh()

    @pyqtProperty(bool, notify=stateChanged)
    def showProb(self):
        return bool(self.vm.show_prob)

    @pyqtSlot(bool)
    def setShowProb(self, on):
        """The detection probability strip under the label lanes (更多 ▾; off by default)."""
        self.vm.show_prob = bool(on)
        self.stateChanged.emit()
        self.refresh()

    @pyqtProperty("QVariantMap", notify=stateChanged)
    def probInfo(self):
        """What the strip says: whether there is a curve, what it is, and the threshold line (0..1)."""
        c = self.vm.prob_curve
        kind = "" if not c else ("模型逐点概率" if c.kind == "model" else "检测框分数包络")
        return dict(available=bool(c), label=(c.label + " " + kind).strip() if c else "", threshold=-1.0 if self.vm.prob_threshold is None else float(self.vm.prob_threshold))

    @pyqtProperty(bool, notify=stateChanged)
    def showFlags(self):
        return bool(self.vm.show_flags)

    @pyqtSlot(bool)
    def setShowFlags(self, on):
        """The suspect marks of the final result in the rows (the common-mode flag, the residual check's soft findings): masks that gate nothing (更多 ▾)."""
        self.vm.show_flags = bool(on)
        self.stateChanged.emit()
        self.refresh()

    @pyqtSlot(bool)
    def setShowMasks(self, on):
        self.vm.show_masks = on
        self.refresh()

    @pyqtSlot(int, float, float)
    def setCursorFraction(self, pane, frac, _unused=0.0):
        vp = self.vm.vp(pane)
        self.vm.set_cursor(vp.t0 + frac * vp.span)
        self.schedule()

    @pyqtSlot(int, float, float)
    def setSelectionFraction(self, pane, f0, f1):
        vp = self.vm.vp(pane)
        self.vm.set_selection(vp.t0 + f0 * vp.span, vp.t0 + f1 * vp.span)
        self.selectionChanged.emit()
        self.schedule()

    @pyqtSlot()
    def clearSelection(self):
        self.vm.set_selection(None)
        self.selectionChanged.emit()
        self.refresh()

    @pyqtSlot(float)
    def jumpTo(self, t):
        self.vm.jump_to(t)
        self.schedule()

    @pyqtSlot(float)
    def jumpOverview(self, frac):
        self.vm.jump_to(frac * self.vm.duration)
        self.schedule()

    @pyqtSlot(int)
    def nextBad(self, direction):
        t = self.vm.next_bad(direction)
        if t is not None:
            self.vm.jump_to(t)
            self.schedule()

    # ------------------------------------------------------------------ the person's decisions on bad stretches
    def _overrides_changed(self) -> None:
        self.vm.masks_raw = qv.apply_overrides(self.original_masks, self.overrides)
        self._bad = self._bad_rows()
        if self.on_overrides:
            self.on_overrides(self.overrides)
        self.badListChanged.emit()
        self.overridesChanged.emit()
        self.refresh()

    def _record_override(self, o: qv.QcOverride) -> None:
        self.overrides.append(o)
        self._overrides_changed()

    @pyqtProperty("QVariantList", notify=badListChanged)
    def overridesList(self):
        """The person's own decisions, in the order taken, each can be taken back."""
        tl = self.vm.timeline
        return [dict(index=i, add=o.action == "add", what=("标为坏段" if o.action == "add" else "不是坏段"), channel=o.channel, start=o.start, end=o.end, by=o.by,
                     at=o.at[:16].replace("T", " "), clock=tl.clock_text(o.start)[:19]) for i, o in enumerate(self.overrides)]

    @pyqtSlot(int)
    def undoOverride(self, i):
        if 0 <= i < len(self.overrides):
            del self.overrides[i]
            self._overrides_changed()

    @pyqtSlot(str, result=bool)
    def dismissBad(self, mask_id):
        row = next((r for r in self._bad if r["id"] == mask_id), None)
        if row is None or not self._operator.strip():
            self._status = "请先在窗口右上角填写“操作者”姓名" if row is not None else "没有这条坏段"
            self.statusChanged.emit()
            if row is not None:
                self.operatorNeeded.emit()
            return False
        self._record_override(qv.QcOverride("dismiss", row["channel"], row["start"], row["end"], by=self._operator, target=mask_id, status=row["status"],
                                            note="not a bad stretch (dismissed in the viewer)"))
        return True

    @pyqtSlot(str, result=bool)
    def dismissBadGroup(self, group_id):
        """"不是坏段" on a row of the list: every channel's mask in that time span is taken back (one decision per mask, each can be undone)."""
        g = getattr(self, "_groups", {}).get(group_id)
        if g is None or not self._operator.strip():
            self._status = "请先在窗口右上角填写“操作者”姓名" if g is not None else "没有这一段"
            self.statusChanged.emit()
            if g is not None:
                self.operatorNeeded.emit()
            return False
        for m in g["members"]:
            self.overrides.append(qv.QcOverride("dismiss", m["channel"], m["start"], m["end"], by=self._operator, target=qv.mask_id(m), status=m.get("status", "invalid"),
                                                note="not a bad stretch (dismissed in the viewer, whole span)"))
        self._overrides_changed()
        self._status = f"已撤掉 {self._clock(g['start'])} 起 {g['duration']:.1f} 秒的坏段（{len(g['channels'])} 个通道）：重新预览或处理后生效"
        self.statusChanged.emit()
        return True

    @pyqtSlot(str, result=bool)
    def addBadFromSelection(self, channel):
        """Mark the selected time span bad on one channel (``"*"``: on every channel: a stretch of bad signal for the whole recording)."""
        sel = self.vm.selection
        chans = list(self.vm.names) if channel == "*" else [c for c in channel.split(",") if c]
        if sel is None or not self._operator.strip() or not chans or any(c not in self.vm.names for c in chans):
            self._status = "请先框选时间段（工具选“分析/框选”后在波形上拖动）并在窗口右上角填写“操作者”姓名" if sel is None or not self._operator.strip() else "未知通道"
            self.statusChanged.emit()
            if not self._operator.strip():
                self.operatorNeeded.emit()
            return False
        for ch in chans:
            self.overrides.append(qv.QcOverride("add", ch, sel[0], sel[1], by=self._operator, note="marked bad in the viewer"))
        self._overrides_changed()
        self._status = f"已把 {self._clock(sel[0])} 起 {sel[1] - sel[0]:.1f} 秒标为坏段（{'所有通道' if len(chans) == len(self.vm.names) else '、'.join(chans)}）：重新预览或处理后生效"
        self.statusChanged.emit()
        return True
