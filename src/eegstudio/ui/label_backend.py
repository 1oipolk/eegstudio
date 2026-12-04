"""Qt side of labelling and adjudication over the whole timeline: the queue, the inspector for one candidate, tracks drawn in the viewer, project switches (blind
mode, review complete, model auto decision), the audit view, and detector scans of every record on a worker thread.

The labels of all records are one ``GroupLabels`` (timeline time; every action goes to the record it falls in). Times are shown as clock times; a typed time is
read as a clock time (``MM-DD HH:MM:SS.s`` or ``HH:MM:SS.s``).

Property getters read snapshots and never raise (an exception inside a getter read from QML terminates the process); every slot that can be refused by the
rules catches ``LabelError`` and puts the reason into ``message``.
"""
from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtProperty, pyqtSignal, pyqtSlot

from ..detectors import registry
from ..detectors.scan import load_cached
from ..labels.group import GroupLabels
from ..labels.store import LabelError, LabelStore
from ..pipeline import mask_share
from ..viewer_core.timeline import Segment
from ..viewer_core.prob_curve import ProbCurve
from ..viewer_core.viewmodel import END_COLOR, START_COLOR, TRACK_COLORS, TRACK_NAMES, LabelItem

from ..labels.modality import NAMES as MODALITY_NAMES  # noqa: E402

STATUS_TEXT = dict(pending="待判读", accepted="已接受", rejected="已拒绝", uncertain="不确定", covered="内部标签（无效）")
SEIZURE_TEXT = dict(seizure="有发作（已有最终事件）", none="无发作（已审阅完成）", unknown="未知（尚未审阅完成）")
ALL_FILTERS = {"全部": None, "医生": "doctor", "自动": "auto"}
TRACK_FILTERS = {"全部": ("doctor", "model", "manual"), "医生": ("doctor",), "模型": ("model",), "人工": ("manual",)}


def fmt_time(t: float | None) -> str:
    if t is None:
        return ""
    h, r = divmod(float(t), 3600)
    m, s = divmod(r, 60)
    return f"{int(h):02d}:{int(m):02d}:{s:04.1f}"


def parse_time(text: str) -> float | None:
    """'' -> None; 'h:mm:ss.s', 'mm:ss.s' or plain seconds."""
    text = text.strip()
    if not text:
        return None
    parts = text.split(":")
    try:
        vals = [float(p) for p in parts]
    except ValueError:
        raise LabelError(f"时间格式不对：{text}（用 月-日 时:分:秒.秒，或 时:分:秒.秒）") from None
    t = 0.0
    for v in vals:
        t = t * 60 + v
    if t < 0:
        raise LabelError("时间不能为负")
    return t


class _Signals(QObject):
    progress = pyqtSignal(float, str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()


class _Scan(QRunnable):
    def __init__(self, job, signals, flag):
        super().__init__()
        self.job, self.signals, self.flag = job, signals, flag

    def run(self):
        try:
            res = registry.run_job(self.job, progress=lambda f, m: self.signals.progress.emit(float(f), m), cancelled=lambda: self.flag["cancel"])
            self.signals.done.emit(res)
        except InterruptedError:
            self.signals.cancelled.emit()
        except Exception as e:
            self.signals.failed.emit(f"{type(e).__name__}: {e}")


def single_group(store: LabelStore, rid: str = "rec") -> GroupLabels:
    """One record on its own (offset 0)."""
    return GroupLabels([(Segment(rid, "", store.duration, 0.0), store)])


SOURCES = {"raw": "原始＋模型自己的预处理（推荐）", "final": "最终信号 S7"}


class LabelBackend(QObject):
    changed = pyqtSignal()
    scanFinished = pyqtSignal()
    operatorNeeded = pyqtSignal()  # a decision wants the operator's name and there is none: the window points at the field
    optionsChanged = pyqtSignal()  # the person changed the model / its input here: the preprocessing page's S8 follows

    def __init__(self, viewer, store, record_path: str = "", record_kind: str = "scalp", masks_path: str | None = None, cache_dir: str | Path = ".", operator: str = "",
                 records: list[dict] | None = None):
        """``store``: a ``GroupLabels`` (with ``records``: [dict(id, path, kind, masks, cache)] for the detector scans) or one record's ``LabelStore`` (with its
        path, masks and detector cache)."""
        super().__init__()
        self.viewer = viewer
        self.branch = "eeg"  # which branch the window shows: the detectors are scalp models, a sEEG view offers none
        self.pair_guard = lambda rid: (False, "")  # (record id) -> (can an event be about both branches?, why not): set by the window (``recordings.Recording.pairable``)
        self._drag = None  # a handle that is being dragged: dict(id, s, e) until the mouse is released
        self._mask_cache: dict = {}  # record id -> ((masks file, its stamp), mask_share.MaskIndex or None)
        self._selected: str = ""  # what the inspector shows (a candidate, a final event, or a plain doctor mark)
        self._line: str = ""  # the doctor mark that was clicked (highlighted in the list and on the waveform)
        self._only_view, self._search = False, ""
        self._doctor_spans = True  # the doctor's start-end pairs drawn as blocks on the waveform (the "更多" menu)
        viewer.paneInfoChanged.connect(self._view_moved)
        self._filter, self._sort = "全部", "time"
        self._message = ""
        self._snap: dict = {}
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals()
        self._sig.progress.connect(self._on_progress)
        self._sig.done.connect(self._on_scan_done)
        self._sig.failed.connect(self._on_scan_failed)
        self._sig.cancelled.connect(self._on_scan_cancelled)
        self._flag = {"cancel": False}
        self._scanning, self._progress, self._scan_label = False, 0.0, ""
        self._job_records: list[str] = []
        self._all_filter = "全部"
        self._run = ["EventNet"]  # the models S8 runs (several can be ticked; the setting is shared with the preprocessing page)
        self._detector = "EventNet"  # the model whose results are SHOWN (one at a time: the labels on the waveform, the model column, the probability curve, the threshold)
        self._params = {n: registry.defaults(n) for n in registry.NAMES}  # per model: (threshold, minimum channels)
        self._all_scans: dict[str, dict] = {}  # model -> {record id -> ScanResult}
        self._queue: list[tuple[str, dict]] = []  # the models still to run in this scan (one worker process each: the model is loaded once per model)
        self._job_detector, self._jobs_done, self._jobs_total, self._job_errors = "", 0, 0, []
        self._scan_source = "raw"  # the input of the scans that are shown
        self._dets: dict = {}
        self.store, self.records = self._wrap(store, record_path, record_kind, masks_path, cache_dir, records)
        self.store.operator = operator
        self._restore_scan()
        self._refresh()

    def _wrap(self, store, record_path, record_kind, masks_path, cache_dir, records):
        if isinstance(store, GroupLabels):
            return store, list(records or [])
        segs = getattr(getattr(self.viewer.vm, "timeline", None), "segments", None) or []
        rid = segs[0].id if len(segs) == 1 and segs[0].id else "rec"
        group = single_group(store, rid)
        return group, [dict(id=rid, path=record_path, kind=record_kind, masks=masks_path, cache=str(cache_dir))]

    def rebind(self, store, record_path: str = "", masks_path: str | None = None, cache_dir=".", records: list[dict] | None = None, record_kind: str = "scalp") -> None:
        """Other records (another work folder, new results): their labels, detector caches and masks."""
        operator = self.store.operator
        self.store, self.records = self._wrap(store, record_path, record_kind, masks_path, cache_dir, records)
        self.store.operator = operator
        self._selected, self._line, self._message = "", "", ""
        self._all_scans = {}
        self._restore_scan()
        self._refresh()
        self.changed.emit()

    @property
    def _scans(self) -> dict:
        """The scans of the model that is shown (record id -> ScanResult)."""
        return self._all_scans.setdefault(self._detector, {})

    @_scans.setter
    def _scans(self, value: dict) -> None:
        self._all_scans[self._detector] = value

    @property
    def _threshold(self) -> float:
        return self._params[self._detector][0]

    @_threshold.setter
    def _threshold(self, v) -> None:
        self._params[self._detector] = (float(v), self._params[self._detector][1])

    @property
    def _min_channels(self) -> int:
        return self._params[self._detector][1]

    @_min_channels.setter
    def _min_channels(self, v) -> None:
        self._params[self._detector] = (self._params[self._detector][0], int(v))

    @property
    def cache_dir(self) -> Path:
        return Path(self.records[0]["cache"]) if self.records else Path(".")

    def set_masks(self, masks: dict) -> None:
        """{record id: path of the masks (fitted.json)} after a new run."""
        for r in self.records:
            if r["id"] in masks:
                r["masks"] = masks[r["id"]]

    def set_inputs(self, records: list[dict]) -> None:
        """After a new run: each record's masks and result folder (what a scan reads)."""
        by = {r["id"]: r for r in records}
        for r in self.records:
            if r["id"] in by:
                r["masks"], r["result"] = by[r["id"]].get("masks"), by[r["id"]].get("result")

    # ------------------------------------------------------------------ time on the clock
    def _tl(self):
        return self.viewer.vm.timeline

    def _clock(self, t: float | None, date: bool = False) -> str:
        """'HH:MM:SS.s' (with ``date``: 'MM-DD HH:MM:SS.s') of a timeline time; '+h:mm:ss' inside a record without a clock."""
        if t is None:
            return ""
        try:
            tl = self._tl()
            text = tl.clock_text(float(t))
            if len(text) > 11 and text[4] == "-":
                return text[5:] if date else text[11:]
            seg, rt = tl.locate(float(t))  # a record without a clock: the time inside it
            return fmt_time(rt if seg is not None else t)
        except Exception:  # pragma: no cover - defensive (a getter's data path)
            return fmt_time(t)

    def _parse(self, text: str, ref: float | None = None) -> float | None:
        """A typed time -> timeline seconds: a clock time (on the day of ``ref`` when no date is given), '+h:mm:ss' inside the record of ``ref``, or plain seconds."""
        text = text.strip()
        if not text:
            return None
        tl = self._tl()
        if text.startswith("+") or not any(s.start for s in tl.segments):  # a time inside the record of ``ref`` (records without a clock)
            seg = tl.locate(ref)[0] if ref is not None else None
            seg = seg or (tl.nearest(ref) if ref is not None else None) or (tl.segments[0] if tl.segments else None)
            return (seg.offset if seg else 0.0) + parse_time(text.lstrip("+"))
        if ":" in text:
            if " " not in text and ref is not None:
                d = tl.clock(ref)
                if d is not None:
                    for day in (d, d.replace(hour=0, minute=0, second=0, microsecond=0)):
                        t = tl.find_clock(f"{day:%Y-%m-%d} {text}")
                        if t is not None:
                            return t
            t = tl.find_clock(text)
            if t is not None:
                return t
            parse_time(text.split()[-1])  # (a malformed time says so)
            raise LabelError(f"没有记录覆盖时间“{text}”（用 月-日 时:分:秒.秒）")
        return parse_time(text)

    # ------------------------------------------------------------------ snapshot
    def _refresh(self) -> None:
        try:
            st = self.store
            q = st.queue(TRACK_FILTERS[self._filter], self._sort, include_judged=False)
            items = st.track_items(doctor_spans=self._doctor_spans)
            cand = st.candidate_items() + st.final_items()
            lines_all = st.line_items("list")
            sel = next((i for i in cand if i["id"] == self._selected), None) or next((i for i in items + lines_all if i["id"] == self._selected), None)
            done, total = st.review_counts()
            self._snap = dict(
                queue=[self._row(i) for i in q], selected=self._row(sel) if sel else {}, pending=len(st.pending()), status=SEIZURE_TEXT[st.seizure_status()],
                reviewed=dict(done=done, total=total),
                finals=[self._row(i) for i in st.final_items()],
                audit=[dict(at=e["at"][5:16].replace("T", " "), who=e["operator"], text=(f"{e['record']} " if total > 1 else "") + (e["summary"] or e["action"]), blind=not e["model_visible"])
                       for e in reversed(st.audit()[-40:])],
                review=st.review_complete, blind=st.blind, auto=dict(st.model_auto), can_undo=st.can_undo, can_redo=st.can_redo,
                categories=st.categories(), lines_all=lines_all, auto_all=st.auto_items(), table_all=st.all_items(),
                manual=[self._row(i) for i in st.manual_items()], unfinished=len(st.unfinished()))
            self._sync_viewer(items)
            self._lines()
        except Exception as e:  # pragma: no cover - defensive: never raise from a getter's data path
            import traceback
            traceback.print_exc()
            self._message = f"刷新失败：{type(e).__name__}: {e}"

    def _lines(self) -> None:
        """The doctor list: ticked categories, optionally only the marks inside the left pane's view, optionally filtered by text."""
        vp = self.viewer.vm.vp(0)
        needle = self._search.strip().lower()

        def keep(t, text, cat, rec=""):
            if self._only_view and not (vp.t0 <= t <= vp.t1):
                return False
            return not needle or needle in text.lower() or needle in str(cat).lower() or needle in rec.lower() or needle in self._clock(t)

        rows = []
        for i in self._snap.get("lines_all", []):
            if keep(i["start"], i["text"], i["categoryName"], i.get("record", "")):
                rows.append(dict(self._row(i), selected=i["id"] == self._line))
        self._snap["lines"] = rows
        self._snap["line_index"] = next((k for k, r in enumerate(rows) if r["selected"]), -1)
        auto = []  # the right column: the model's labels
        for i in self._snap.get("auto_all", []):
            t = i["start"] if i["start"] is not None else i["end"]
            if keep(t, i["text"], i.get("categoryName", ""), i.get("record", "")):
                auto.append(dict(self._row(i), selected=i["id"] in (self._line, self._selected)))
        self._snap["auto_col"] = auto
        table = []  # all labels (doctor and automatic), filtered by source, text and the view
        want = ALL_FILTERS[self._all_filter] if self.branch == "eeg" else None  # (the sEEG branch: no model, no filter)
        for r in self._snap.get("table_all", []):
            if want and r["source"] != want:
                continue
            t = r["start"] if r["start"] is not None else r["end"]
            if not keep(t, r["text"], r["categoryName"], r.get("record", "")):
                continue
            table.append(dict(r, time=t, timeText=self._clock(t), sourceName="医生" if r["source"] == "doctor" else "自动", selected=r["id"] in (self._line, self._selected),
                              scoreText="" if r["score"] is None else f"{r['score']:.2f}"))
        self._snap["table"] = table
        refs = []  # the judging page's left column: every doctor start / end and model label (no filters: it is the reference for judging)
        for x in self._snap.get("table_all", []):
            t = x["start"] if x["start"] is not None else x["end"]
            refs.append(dict(x, time=t, timeText=self._clock(t, True), endText=self._clock(x["end"]) if x["start"] is not None and x["end"] is not None else "",
                             sourceName="医生" if x["source"] == "doctor" else "模型", scoreText="" if x["score"] is None else f"{x['score']:.2f}",
                             selected=x["id"] in (self._line, self._selected),
                             **self._mask_fields(x.get("record", ""), x["start"], x["end"] if x["end"] is not None else x.get("pair_end"))))
        self._snap["refs"] = refs

    def _view_moved(self) -> None:
        if self._only_view:
            self._lines()
            self.changed.emit()

    def _row(self, i: dict) -> dict:
        s, e = i["start"], i["end"]
        t = i["start"] if i["start"] is not None else i["end"]
        if i["kind"] == "line":
            label = f"{self._clock(t)}  {i['text']}"
        else:  # (the date with the first time: a timeline may span days)
            label = (f"{self._clock(s, True)} – {self._clock(e)}" if i["kind"] == "span" else f"起 {self._clock(s, True)}" if i["kind"] == "start" else f"止 {self._clock(e, True)}")
        return dict(id=i["id"], track=i["track"], trackName=TRACK_NAMES.get(i["track"], i["track"]), color=i.get("color") or TRACK_COLORS.get(i["track"], "#667789"), kind=i["kind"],
                    startText=self._clock(s, date=True), endText=self._clock(e, date=True), startT=-1.0 if s is None else float(s), endT=-1.0 if e is None else float(e),
                    time=t, timeText=self._clock(t), label=label, status=i["status"], statusText=STATUS_TEXT.get(i["status"], i["status"]),
                    score=-1.0 if i.get("score") is None else float(i["score"]), text=i.get("text", ""), channels=len(i.get("channels", [])), uncertain=bool(i.get("uncertain")),
                    badge=i.get("badge", ""), editable=bool(i.get("editable")), judgeable=i["track"] != "final" and i["status"] != "info", category=i.get("category", ""),
                    categoryName=i.get("categoryName", ""), candidate=bool(i.get("candidate")), record=i.get("record", ""), onWave=bool(i.get("onWave", True)),
                    role=i.get("role", ""), modality=i.get("modality", ""), modalityName=MODALITY_NAMES.get(i.get("modality", ""), ""), contacts=" ".join(i.get("contacts") or []),
                    **self._both(i), **self._mask_fields(i.get("record", ""), s, e))

    def _both(self, i: dict) -> dict:
        """Can the event be set to 'both'? Only a final event of a recording whose two branches are in use and share a clock (``pair_guard``)."""
        if i.get("track") != "final":
            return dict(canBoth=False, bothReason="")
        ok, why = self.pair_guard(i.get("record", ""))
        return dict(canBoth=bool(ok), bothReason="" if ok else why)

    # ------------------------------------------------------------------ how much of a seizure the quality masks take away
    def _mask_index(self, rid: str):
        """The first round's masks of a record (read again only when the file changed; None while it is missing or being written)."""
        path = next((r.get("masks") for r in self.records if r["id"] == rid), None)
        if not path:
            return None
        try:
            st = Path(path).stat()
        except OSError:
            return None
        stamp = (st.st_mtime_ns, st.st_size)
        hit = self._mask_cache.get(rid)
        if hit is None or hit[0] != (path, stamp):
            hit = ((path, stamp), mask_share.load_index(path))
            self._mask_cache[rid] = hit
        return hit[1]

    def _mask_fields(self, rid: str, s: float | None, e: float | None) -> dict:
        """``maskText`` / ``maskTip`` of a seizure (timeline times ``s``..``e``): the share of it that the first quality round masked; empty when it has no
        two ends or its record has not been processed."""
        empty = dict(maskText="", maskTip="", maskShare=-1.0)
        if s is None or e is None or e <= s:
            return empty
        try:
            seg = next((g for g, _ in self.store.parts if g.id == rid), None)
            idx = self._mask_index(rid) if seg is not None else None
            if idx is None:
                return empty
            st = mask_share.stretch(idx, max(0.0, s - seg.offset), min(seg.duration, e - seg.offset))
            short, tip = mask_share.text(st)
            return dict(maskText=short, maskTip=tip, maskShare=float(st["masked"]))
        except Exception:  # pragma: no cover - a row without the number is better than a broken page
            return empty

    def _sync_viewer(self, items: list[dict]) -> None:
        labs = []
        for i in items:
            s, e = i["start"], i["end"]
            sel = i["id"] == self._selected or i["id"] == self._line
            common = dict(id=i["id"], selected=sel, badge=i.get("badge", ""), editable=bool(i.get("editable")), color=i.get("color", ""), category=i.get("category", ""))
            if i["track"] in ("manual", "final") and not common["color"]:  # a start line and an end line are told apart by colour (and by the arrow)
                common["color"] = START_COLOR if i["kind"] == "start" else END_COLOR if (i["kind"] == "end" or s is None) else ""
            if s is None:  # end-only flag at the end time
                labs.append(LabelItem(i["track"], e, None, i["text"], i["status"], kind="end", **common))
            else:
                labs.append(LabelItem(i["track"], s, e, i["text"], i["status"], kind=i["kind"], **common))
        self.viewer.vm.labels = labs
        self._sync_prob()
        self.viewer.refresh()

    def _sync_prob(self) -> None:
        """The detection probability (and the threshold line) the viewer can show: the scans of the records on the timeline; hidden in blind mode, like the model's labels."""
        vm, sig = self.viewer.vm, self.viewer.stateChanged
        key = (self.store.blind, self._detector, tuple((rid, id(res)) for rid, res in self._scans.items()), vm.timeline.segments and tuple((s.id, s.offset) for s in vm.timeline.segments))
        if key != getattr(self, "_prob_key", None):
            self._prob_key = key
            curve = None
            if not self.store.blind and self._scans:
                segs = {s.id: s for s in vm.timeline.segments}
                for rid, res in self._scans.items():
                    pr = res.probability()
                    if pr is None or (rid not in segs and not (len(segs) == 1 and len(self._scans) == 1)):
                        continue
                    seg = segs.get(rid) or next(iter(segs.values()))
                    t0, dt, values, kind = pr
                    curve = curve or ProbCurve(res.meta.get("detector", self._detector), kind)
                    curve.add(seg.offset + t0, dt, values)
            vm.prob_curve = curve
            sig.emit()
        thr = None if vm.prob_curve is None else float(self._threshold)
        if thr != vm.prob_threshold:
            vm.prob_threshold = thr
            sig.emit()

    def _changed(self, message: str = "") -> None:
        if message:
            self._message = message
        self._refresh()
        self.changed.emit()

    def _guard(self, fn, ok: str = ""):
        try:
            fn()
            self._changed(ok)
            return True
        except LabelError as e:
            if str(e) == "需要操作者姓名":  # (the field is at the top right of the window: say so, and the window points at it)
                self._changed("没有记下：请先在窗口右上角填写“操作者”姓名，再重做这一步")
                self.operatorNeeded.emit()
            else:
                self._changed(str(e))
            return False

    # ------------------------------------------------------------------ properties
    def _g(self, key, default):
        return self._snap.get(key, default)

    @pyqtProperty("QVariantList", notify=changed)
    def queue(self):
        return self._g("queue", [])

    @pyqtProperty("QVariantList", notify=changed)
    def doctorLines(self):
        return self._g("lines", [])

    @pyqtProperty("QVariantList", notify=changed)
    def doctorCategories(self):
        return self._g("categories", [])

    @pyqtProperty("QVariantList", notify=changed)
    def autoLines(self):
        return self._g("auto_col", [])

    @pyqtProperty("QVariantList", notify=changed)
    def allLabels(self):
        return self._g("table", [])

    @pyqtProperty("QVariantList", notify=changed)
    def references(self):
        """The judging page's left column: the doctor's seizure starts / ends and the model's labels (to look at; nothing to do with them)."""
        return self._g("refs", [])

    @pyqtProperty("QVariantList", notify=changed)
    def doctorReferences(self):
        """The judging page's doctor column: the doctor's seizure starts / ends."""
        return [r for r in self._g("refs", []) if r["source"] != "auto"]

    @pyqtProperty("QVariantList", notify=changed)
    def modelReferences(self):
        """The judging page's model column: the model's labels (empty in a blind review)."""
        return [r for r in self._g("refs", []) if r["source"] == "auto"]

    @pyqtProperty("QVariantList", notify=changed)
    def manualSegments(self):
        """The judging page's right column: the person's segments, which are the final labels (unfinished ones lack an end)."""
        return [dict(r, selected=r["id"] == self._selected) for r in self._g("manual", [])]

    @pyqtProperty(int, notify=changed)
    def unfinishedCount(self):
        return self._g("unfinished", 0)

    @pyqtProperty("QStringList", constant=True)
    def allFilterNames(self):
        return list(ALL_FILTERS)

    @pyqtProperty(str, notify=changed)
    def allFilter(self):
        return self._all_filter

    @pyqtProperty("QVariantList", notify=changed)
    def markCategories(self):
        """The colours a line can take: the categories of the list (start of a seizure red, end of a seizure blue ...)."""
        return [dict(id=c["id"], name=c["name"], color=c["color"]) for c in self._g("categories", [])]

    @pyqtProperty(int, notify=changed)
    def doctorLineIndex(self):
        return self._g("line_index", -1)

    @pyqtProperty(bool, notify=changed)
    def doctorOnlyView(self):
        return self._only_view

    @pyqtProperty(bool, notify=changed)
    def doctorSpans(self):
        return self._doctor_spans

    @pyqtProperty("QVariantMap", notify=changed)
    def selected(self):
        return self._g("selected", {})

    @pyqtProperty(str, notify=changed)
    def branchName(self):
        """Which branch the window shows (the detectors are scalp models: the model section is hidden in the sEEG branch)."""
        return self.branch

    @pyqtProperty("QVariantList", notify=changed)
    def finals(self):
        return self._g("finals", [])

    @pyqtProperty("QVariantList", notify=changed)
    def audit(self):
        return self._g("audit", [])

    @pyqtProperty(int, notify=changed)
    def pending(self):
        return self._g("pending", 0)

    @pyqtProperty(str, notify=changed)
    def status(self):
        return self._g("status", "")

    @pyqtProperty("QVariantMap", notify=changed)
    def reviewed(self):
        return self._g("reviewed", dict(done=0, total=0))

    @pyqtProperty(str, notify=changed)
    def message(self):
        return self._message

    @pyqtProperty(bool, notify=changed)
    def reviewComplete(self):
        return self._g("review", False)

    @pyqtProperty(bool, notify=changed)
    def blind(self):
        return self._g("blind", False)

    @pyqtProperty("QVariantMap", notify=changed)
    def auto(self):
        return self._g("auto", {})

    @pyqtProperty(bool, notify=changed)
    def canUndo(self):
        return self._g("can_undo", False)

    @pyqtProperty(bool, notify=changed)
    def canRedo(self):
        return self._g("can_redo", False)

    @pyqtProperty("QStringList", constant=True)
    def filterNames(self):
        return list(TRACK_FILTERS)

    @pyqtProperty("QStringList", constant=True)
    def detectorNames(self):
        return list(registry.NAMES)

    @pyqtProperty("QStringList", constant=True)
    def detectorTexts(self):
        """detectorNames for the drop-down: “（未安装）” after a model whose files are missing."""
        return registry.display_names()

    @pyqtProperty(bool, notify=changed)
    def scanning(self):
        return self._scanning

    @pyqtProperty(float, notify=changed)
    def scanProgress(self):
        return self._progress

    @pyqtProperty(str, notify=changed)
    def scanLabel(self):
        return self._scan_label

    @pyqtProperty(float, notify=changed)
    def threshold(self):
        return self._threshold

    @pyqtProperty(int, notify=changed)
    def minChannels(self):
        return self._min_channels

    @pyqtProperty(str, notify=changed)
    def detector(self):
        """The model whose results are shown."""
        return self._detector

    @pyqtProperty("QStringList", notify=changed)
    def runDetectors(self):
        """The models S8 runs."""
        return list(self._run)

    @pyqtProperty("QStringList", notify=changed)
    def scannedDetectors(self):
        """The models that have a scan to show (in the order of the models)."""
        return [n for n in registry.NAMES if self._all_scans.get(n)]

    @pyqtProperty("QVariantList", notify=changed)
    def scanSummary(self):
        """One entry per model that has been scanned: name, text, how many records, the raw detections, and whether it is the one shown."""
        return [dict(name=n, records=len(s), raw=sum(len(x.detections) for x in s.values()), shown=n == self._detector) for n, s in ((n, self._all_scans.get(n)) for n in registry.NAMES) if s]

    @pyqtProperty(str, notify=changed)
    def scanInfo(self):
        others = [f"{n} {len(s)}/{len(self.records)} 个记录" for n, s in self._all_scans.items() if n != self._detector and s]
        extra = f"（另有 {'、'.join(others)}）" if others else ""
        if not self._scans:
            return ("显示的 " + self._detector + " 还没有扫描结果" + extra) if others else "还没有模型扫描结果"
        n = len(self.records)
        raw = sum(len(s.detections) for s in self._scans.values())
        name = next(iter(self._scans.values())).meta.get("detector", self._detector)
        if n == 1:
            res = next(iter(self._scans.values()))
            span = f" · 范围 {self._clock(res.meta['range'][0])}–{self._clock(res.meta['range'][1])}" if res.meta.get("range") else ""
            return f"{name}（输入：{SOURCES.get(self._scan_source, self._scan_source)}）{span} · 原始检测 {raw} · 当前事件 {len(self.store.model_candidates)}{extra}"
        return f"{name}（输入：{SOURCES.get(self._scan_source, self._scan_source)}）· 已扫描 {len(self._scans)}/{n} 个记录 · 原始检测 {raw} · 当前事件 {len(self.store.model_candidates)}{extra}"

    @pyqtProperty(int, notify=changed)
    def scannedRecords(self):
        return len(self._scans)  # (of the model that is shown)

    @pyqtProperty(int, notify=changed)
    def recordCount(self):
        return len(self.records)

    @pyqtProperty(str, notify=changed)
    def operatorName(self):
        return self.store.operator

    @operatorName.setter
    def operatorName(self, v):
        self.store.operator = v
        self.changed.emit()

    def _focus(self, t: float) -> None:
        """Centre the view on t; when the view is wider than two minutes (a whole record, typically) zoom in to two minutes so that the mark can be seen."""
        vm = self.viewer.vm
        vm.jump_to(t, span=min(vm.vp(0).span, 120.0))

    # ------------------------------------------------------------------ queue and selection
    @pyqtSlot(str)
    def setFilter(self, name):
        if name in TRACK_FILTERS:
            self._filter = name
            self._changed()

    @pyqtSlot(str)
    def setSort(self, how):
        self._sort = "score" if how == "score" else "time"
        self._changed()

    @pyqtSlot(str)
    def select(self, cid):
        """Select by id (a click on a lane mark, a list row, a queue row): a mark that belongs to a candidate selects the candidate."""
        owner = self.store.candidate_for_line(cid)
        self._line = cid if any(i["id"] == cid for i in self._snap.get("lines_all", []) + self.store.line_items("wave")) else ""
        self._selected = owner or cid
        self._changed()

    @pyqtSlot(str, bool)
    def setCategoryShown(self, cid, shown):
        try:
            self.store.set_category_shown(cid, shown)
        except LabelError as e:
            self._message = str(e)
        self._changed()

    @pyqtSlot(str)
    def setAllFilter(self, name):
        if name in ALL_FILTERS:
            self._all_filter = name
            self._lines()
            self.changed.emit()

    @pyqtSlot(str, bool)
    def setMarkShown(self, mid, shown):
        """Draw a label of the table on the waveform or take it away. Display only."""
        try:
            self.store.set_mark_view(mid, show=shown)
        except LabelError as e:
            self._message = str(e)
        self._changed()

    @pyqtSlot(str, str)
    def setMarkRole(self, mid, role):
        """A doctor mark is a seizure start, a seizure end, or neither ("start" / "end" / "none"): starts and ends are drawn and listed with the model's labels."""
        try:
            self.store.set_mark_role(mid, role)
        except LabelError as e:
            self._message = str(e)
        self._changed()

    @pyqtSlot(str, str)
    def setMarkCategory(self, mid, category):
        """Give a label's line the colour of a category ("" = its own again). Display only (a doctor line made a seizure start / end is drawn on the waveform)."""
        try:
            self.store.set_mark_view(mid, category=category)
        except LabelError as e:
            self._message = str(e)
        self._changed()

    @pyqtSlot(str)
    def jumpToMark(self, mid):
        """A click on a row of the table or of the automatic column: cursor on it, brought to the middle of the view, selected."""
        row = next((r for r in self._g("table", []) + self._g("auto_col", []) + self._g("refs", []) if r["id"] == mid), None)
        if row is None:
            return
        t = row.get("time", row["start"] if row.get("start") is not None else row.get("end"))
        self.viewer.vm.set_cursor(t)
        self._focus(t)
        self.select(mid)

    @pyqtSlot(bool)
    def setDoctorOnlyView(self, on):
        self._only_view = bool(on)
        self._changed()

    @pyqtSlot(bool)
    def setDoctorSpans(self, on):
        self._doctor_spans = bool(on)
        self._changed()

    @pyqtSlot(str)
    def setDoctorSearch(self, text):
        self._search = text
        self._changed()

    @pyqtSlot(str)
    def jumpToLine(self, cid):
        """A click on a list row: select, put the cursor on the mark and bring it to the middle of the view (the zoom stays)."""
        row = next((r for r in self._g("lines", []) if r["id"] == cid), None)
        if row is None:
            return
        self.viewer.vm.set_cursor(row["time"])
        self._focus(row["time"])
        self.select(cid)

    @pyqtSlot(int)
    def nextLine(self, direction):
        rows = self._g("lines", [])
        if not rows:
            return
        cur = self.viewer.vm.cursor if self.viewer.vm.cursor is not None else (self.viewer.vm.vp(0).t0 + self.viewer.vm.vp(0).t1) / 2
        if self._line:
            cur = next((r["time"] for r in rows if r["id"] == self._line), cur)
        pool = [r for r in rows if r["time"] > cur + 1e-6] if direction >= 0 else [r for r in reversed(rows) if r["time"] < cur - 1e-6]
        if not pool:
            self._changed("没有更多医生标记了")
            return
        self.jumpToLine(pool[0]["id"])

    @pyqtSlot(int)
    def selectNext(self, direction):
        vm = self.viewer.vm
        cur = self._g("selected", {}).get("time") if self._selected else None
        t = cur if cur is not None else (vm.cursor if vm.cursor is not None else (vm.vp(0).t0 + vm.vp(0).t1) / 2)
        nxt = self.store.next_pending(t, direction)
        if nxt is None:
            self._changed("没有更多待判读的候选")
            return
        self._focus(nxt["start"] if nxt["start"] is not None else nxt["end"])
        self.select(nxt["id"])

    @pyqtSlot(str)
    def jumpTo(self, cid):
        row = next((r for r in self._g("queue", []) + self._g("finals", []) + self._g("manual", []) + self._g("lines", []) if r["id"] == cid), None)
        if row:
            self._focus(row["time"])
            self.select(cid)

    # ------------------------------------------------------------------ judging
    @pyqtSlot(str, str, str)
    def accept(self, start_text, end_text, note):
        def go():
            sel = self._selected
            c = self.store.candidate(sel)
            s = self._parse(start_text, c.time) if start_text.strip() else c.start
            e = self._parse(end_text, c.time) if end_text.strip() else c.end
            self.store.accept(sel, s, e, note)

        self._guard(go, "已接受为最终事件")

    @pyqtSlot(str)
    def reject(self, note):
        self._guard(lambda: self.store.reject(self._selected, note), "已拒绝")

    @pyqtSlot(str)
    def markUncertain(self, note):
        self._guard(lambda: self.store.mark_uncertain(self._selected, note), "标为不确定")

    @pyqtSlot()
    def resetSelected(self):
        self._guard(lambda: self.store.reset(self._selected), "已恢复为待判读")

    @pyqtSlot(str)
    def revoke(self, fid):
        self._guard(lambda: self.store.revoke(fid), "已撤销这条最终事件")

    def _edit(self, sel: str, s: float | None, e: float | None) -> None:
        if self.store.is_final(sel):
            self.store.edit_final(sel, s, e)
        elif s is not None and e is not None and self.store.is_draft(sel):  # an unfinished segment that now has both ends: final
            self._selected = self.store.add_manual(s, e, draft=sel)
        else:
            self.store.edit_draft(sel, s, e)

    @pyqtSlot(str, str)
    def editSelected(self, start_text, end_text):
        """Set the boundaries of the selected editable item (a manual draft or a final event) from typed clock times."""
        row = self._g("selected", {})
        ref = row.get("time") if row else None

        def go():
            self._edit(self._selected, self._parse(start_text, ref), self._parse(end_text, ref))

        self._guard(go, "已修改边界")

    def _bounds(self) -> tuple[dict, float | None, float | None] | None:
        row = self._g("selected", {})
        if not row or not row.get("editable"):
            self._changed("只有“人工”草稿和“最终”事件可以修改边界")
            return None
        s = row["startT"] if row["startT"] >= 0 else None
        e = row["endT"] if row["endT"] >= 0 else None
        return row, s, e

    @pyqtSlot(str)
    def setBoundaryToCursor(self, which):
        vm = self.viewer.vm
        if vm.cursor is None:
            self._changed("先在波形上点一下放置游标")
            return
        got = self._bounds()
        if got is None:
            return
        _, s, e = got
        if which == "start":
            s = vm.cursor
        else:
            e = vm.cursor
        self._guard(lambda: self._edit(self._selected, s, e), "已修改边界")

    @pyqtSlot(str, float)
    def nudge(self, which, delta):
        got = self._bounds()
        if got is None:
            return
        _, s, e = got
        if which == "start" and s is not None:
            s += delta
        elif which == "end" and e is not None:
            e += delta
        self._guard(lambda: self._edit(self._selected, s, e), "已修改边界")

    @pyqtSlot(str, float, float, int)
    def dragBoundary(self, which, dx_px, width_px, pane):
        """A handle of the selected block is being dragged by dx pixels in a pane of the given width. Only the picture follows (the block moves on the waveform); the
        store gets ONE edit when the mouse is released (``commitDrag``): one undo step and one line in the audit log for a drag, not one for every mouse move."""
        row = self._g("selected", {})
        if not row or not row.get("editable") or width_px <= 0:
            return
        if self._drag is None or self._drag["id"] != self._selected:
            got = self._bounds()
            if got is None:
                return
            self._drag = dict(id=self._selected, s=got[1], e=got[2])
        dt = dx_px / width_px * self.viewer.vm.vp(pane).span
        d = self._drag
        if which == "start" and d["s"] is not None:
            d["s"] = d["s"] + dt if d["e"] is None else min(d["s"] + dt, d["e"] - 0.05)
        elif which == "end" and d["e"] is not None:
            d["e"] = d["e"] + dt if d["s"] is None else max(d["e"] + dt, d["s"] + 0.05)
        for lab in self.viewer.vm.labels:
            if lab.id == d["id"]:
                if lab.kind == "end":  # (an end-only flag is drawn at its time, which is ``start`` for the viewer)
                    lab.start = d["e"]
                else:
                    lab.start = d["s"] if d["s"] is not None else lab.start
                    lab.end = d["e"]
        self.viewer.refresh()

    @pyqtSlot()
    def commitDrag(self):
        """The mouse was released after dragging a handle: the new boundaries go to the store as one edit (a refusal puts the block back and says why)."""
        d, self._drag = self._drag, None
        if d is None:
            return
        self._guard(lambda: self._edit(d["id"], d["s"], d["e"]), "已修改边界")

    # ------------------------------------------------------------------ the person's own annotations
    @pyqtSlot()
    def draftFromSelection(self):
        sel = self.viewer.vm.selection
        if sel is None or sel[1] - sel[0] < 0.2:
            self._changed("在“判读”页打开“框选一段”后，在波形上拖出一段时间")
            return

        def go():
            self._selected = self.store.add_manual(sel[0], sel[1])
            self.viewer.vm.set_selection(None)
            self.viewer.selectionChanged.emit()

        self._guard(go, "已加人工段（就是最终标签；可在右栏改起止或删除）")

    def _open_start(self, t: float):
        """The latest pending start-only draft before ``t`` in the same record (a click / an E key completes it)."""
        rid = self.store.record_at(t)
        open_ = [c for c in self.store.unfinished() if c.end is None and c.start is not None and c.start < t and rid is not None and self.store.record_of(c.id) == rid]
        return max(open_, key=lambda c: c.start) if open_ else None

    @pyqtSlot(str)
    def flagAtCursor(self, role):
        """S / E keys: a start flag at the cursor; an end key completes the latest start-only draft (of the same record) or makes an end-only flag."""
        vm = self.viewer.vm
        if vm.cursor is None:
            self._changed("先在波形上点一下放置游标")
            return
        t = vm.cursor

        def go():
            if role == "start":
                self._selected = self.store.add_manual(t, None, "S")
                self._message = "已放开始线：再单击（或按 E）放结束线"
            else:
                d = self._open_start(t)
                if d is not None:
                    self._selected = self.store.add_manual(d.start, t, draft=d.id)
                    self._message = "已加人工段（就是最终标签；可在右栏改起止或删除）"
                else:
                    self._selected = self.store.add_manual(None, t, "E")
                    self._message = "已放结束线（这一段还没有起点）"

        self._guard(go)

    @pyqtSlot()
    def markLine(self):
        """A click in the lines mode: the first puts the start line, the next (after it, in the same record) the end line."""
        vm = self.viewer.vm
        if vm.cursor is None:
            return
        self.flagAtCursor("end" if self._open_start(vm.cursor) is not None else "start")

    @pyqtSlot()
    def deleteSelected(self):
        """Delete the selected segment of the person's (final or unfinished); undoable."""
        def go():
            self.store.remove_manual(self._selected)
            self._selected = ""

        self._guard(go, "已删除人工段（可撤销）")

    @pyqtSlot(str)
    def setSelectedModality(self, modality):
        """What the selected final event is about: eeg | seeg | both. 'both' only where the recording's two branches are both in use and share a clock."""
        from ..labels.modality import BOTH, MODALITIES, norm
        m = norm(modality)
        row = next((r for r in self._g("finals", []) if r["id"] == self._selected), None)
        if row is None:
            self._changed("先选一个最终事件")
            return
        if m not in MODALITIES:
            self._changed(f"模态要是 {MODALITIES} 之一")
            return
        if m == BOTH and not row.get("canBoth"):
            self._changed("不能改成“两者”：" + (row.get("bothReason") or "这个录制不是两条支线都在用"))
            return
        self._guard(lambda: self.store.set_event_modality(self._selected, m), f"这个事件现在是关于：{MODALITY_NAMES[m]}（可撤销）")

    @pyqtSlot()
    def deleteDraft(self):  # (the old name)
        self.deleteSelected()

    @pyqtSlot()
    def pairWithNextEnd(self):
        """Pair the selected start candidate with the nearest following unpaired end candidate of the same record."""
        def go():
            a = self.store.candidate(self._selected)
            rid = a.id.split("|", 1)[0]
            ends = [c for c in self.store.all_candidates() if c.start is None and c.end is not None and c.end > (a.start or 0) and self.store.status_of(c.id) == "pending"
                    and c.id.split("|", 1)[0] == rid]
            if not ends:
                raise LabelError("这个记录里后面没有可配对的终点标签")
            self.store.pair(a.id, min(ends, key=lambda c: c.end).id)

        self._guard(go, "已手动配对")

    @pyqtSlot(str)
    def unpair(self, fid):
        self._guard(lambda: self.store.unpair(fid), "已取消配对（拆成单起点和单终点）")

    # ------------------------------------------------------------------ project switches
    @pyqtSlot(bool)
    def setBlind(self, on):
        self._guard(lambda: self.store.set_blind(on), "盲评：模型轨道已隐藏" if on else "模型轨道已显示")

    @pyqtSlot(bool)
    def setReviewComplete(self, on):
        self._guard(self.store.mark_review_complete if on else self.store.clear_review, "已标记审阅完成（全部记录）" if on else "已取消审阅完成")

    @pyqtSlot(bool, float)
    def setModelAuto(self, enabled, threshold):
        def go():
            self.store.configure_model_auto(enabled, threshold, max(self._min_channels, 3), self._detector if enabled else "")
            if enabled:
                made = self.store.apply_model_auto()
                self._message = f"模型自动判别已开启：本次自动判别 {len(made)} 个事件（带“模型自动”徽标，可随时人工覆盖）"

        self._guard(go)

    @pyqtSlot()
    def undo(self):
        try:
            what = self.store.undo()
            self._changed(f"已撤销：{what}")
        except LabelError as e:
            self._changed(str(e))

    @pyqtSlot()
    def redo(self):
        try:
            what = self.store.redo()
            self._changed(f"已重做：{what}")
        except LabelError as e:
            self._changed(str(e))

    # ------------------------------------------------------------------ detector scans
    @pyqtSlot(str)
    def setDetector(self, name):
        """The model whose results are shown (one at a time). The labels on the waveform, the model column, the probability curve and the threshold follow."""
        if name in registry.NAMES and name != self._detector:
            self._detector = name
            self._apply_scan(f"显示 {name} 的结果")
            self._save_pointer()

    @pyqtSlot(str, bool)
    def setRunDetector(self, name, on):
        """Tick or untick a model of S8 (at least one stays ticked)."""
        if name not in registry.NAMES:
            return
        new = [n for n in registry.NAMES if (n in self._run and n != name) or (n == name and on)]
        if new and new != self._run:
            self.set_scan_options(detectors=new, source=self._source)
            self.optionsChanged.emit()

    _source = "raw"  # what the model reads: "raw" (the record with the first-round masks; the model's own preprocessing) | "final" (the final signal S7)

    def set_scan_options(self, detector: str | None = None, source: str | None = None, detectors: list[str] | None = None) -> None:
        """The models S8 runs and their input (the S8 settings of the preprocessing page). ``detector`` alone: that model only (and it is the one shown)."""
        if detector in registry.NAMES:
            detectors = [detector]
        if detectors is not None:
            new = [n for n in registry.NAMES if n in detectors] or list(self._run)
            self._run = new
            if detector in registry.NAMES or (self._detector not in new and not self._all_scans.get(self._detector)):
                self._detector = detector if detector in registry.NAMES else new[0]  # (the model shown has to be one that is run, or one that has results)
        if source in SOURCES:
            self._source = source
        self._changed()

    @pyqtProperty(str, notify=changed)
    def source(self):
        return self._source

    @pyqtProperty(str, notify=changed)
    def sourceName(self):
        return SOURCES.get(self._source, self._source)

    @pyqtSlot(str)
    def setSource(self, source):
        if source in SOURCES:
            self.set_scan_options(None, source)
            self.optionsChanged.emit()

    @pyqtSlot(float)
    def setThreshold(self, v):
        self._threshold = max(0.2, min(float(v), 0.99))
        self._apply_scan()

    @pyqtSlot(int)
    def setMinChannels(self, n):
        self._min_channels = max(0, int(n))
        self._apply_scan()

    def _job_record(self, r: dict, a: float = 0.0, b: float | None = None) -> dict:
        return dict(id=r["id"], record=r["path"], kind=r.get("kind", "scalp"), masks=r.get("masks"), cache=str(r["cache"]), a=a, b=b, source=self._source,
                    result=r.get("result"))

    @pyqtSlot(str)
    def startScan(self, scope):
        """scope: 'all' (every record, whole length; the model is loaded once) or 'selection' (the box selection in the viewer, inside one record, with the detector's
        own context)."""
        if self._scanning:
            return
        if self.branch != "eeg":
            self._changed("这里没有可用的自动检测模型：sEEG 触点上没有评估过的模型（现有模型都是头皮模型）；对齐视图里请到 EEG 支线扫描")
            return
        if not self.records:
            self._changed("没有可扫描的记录")
            return
        names, skipped = [], []
        for n in self._run:
            ok, why = registry.available(n)
            if not ok:
                skipped.append(f"{n} 未安装（{why}）")
                continue
            if self._source == "final":  # the final signal of a bipolar run is pairs: a model that builds its own reference from electrodes cannot read it
                from ..detectors.base import result_rows
                problem = ""
                for r in self.records:
                    try:
                        rows = result_rows(json.loads((Path(r["result"]) / "fitted.json").read_text(encoding="utf-8"))) if r.get("result") else []
                    except (OSError, ValueError, KeyError):
                        rows = []
                    problem = registry.final_problem(n, rows)
                    if problem:
                        skipped.append(f"{n}：{r['id']}：{problem}")
                        break
                if problem:
                    continue
            names.append(n)
        if not names:
            self._changed("；".join(skipped) + "；见技术手册第 8 章" if skipped else "没有可运行的模型")
            return
        if scope == "selection":
            sel = self.viewer.vm.selection
            if sel is None:
                self._changed("先框选一段（判读页“框选一段”或分析页）")
                return
            seg = self._tl().locate((sel[0] + sel[1]) / 2)[0]
            r = next((r for r in self.records if seg is not None and r["id"] == seg.id), None) or (self.records[0] if len(self.records) == 1 else None)
            if r is None:
                self._changed("选区落在记录之间的间隔里")
                return
            off = seg.offset if seg is not None else 0.0
            a, b = max(0.0, sel[0] - off - 30.0), min(seg.duration if seg is not None else self.viewer.vm.duration, sel[1] - off + 30.0)
            jobs = [(n, dict(detector=n, params={}, chunk_s=3600.0, records=[self._job_record(r, a, b)])) for n in names]
        else:
            jobs = [(n, dict(detector=n, params={}, chunk_s=1200.0, records=[self._job_record(r) for r in self.records])) for n in names]
        self._job_source = self._source
        self._queue, self._jobs_done, self._jobs_total, self._job_errors = list(jobs), 0, len(jobs), list(skipped)
        self._scanning, self._progress, self._scan_label = True, 0.0, "启动检测环境…"
        self._flag["cancel"] = False
        self._message = ""
        self.changed.emit()
        self._next_job()

    def _next_job(self) -> None:
        """Start the next model of the scan (each in its own worker process, so each model is loaded once); finish when there is none left."""
        if not self._queue:
            self._finish_scan()
            return
        self._job_detector, job = self._queue.pop(0)
        self._job_records = [r["id"] for r in job["records"]]
        self._scan_label = f"{self._job_detector}：启动检测环境…" if self._jobs_total > 1 else "启动检测环境…"
        self._pool.start(_Scan(job, self._sig, self._flag))

    def _finish_scan(self, cancelled: bool = False) -> None:
        self._queue = []
        self._scanning = False
        if not self._all_scans.get(self._detector):  # the model shown has nothing: show one that has
            have = [n for n in registry.NAMES if self._all_scans.get(n)]
            if have:
                self._detector = have[0]
        errors = list(self._job_errors)
        self._apply_scan(self._scan_message + (("；" + "；".join(errors)) if errors else "") if not cancelled else "扫描已取消（已完成的记录和模型会保留，再点一次继续）")
        if not cancelled and self.store.model_auto.get("enabled"):
            try:
                made = self.store.apply_model_auto()
                if made:
                    self._changed(self._message + f"；模型自动判别 {len(made)} 个事件")
            except LabelError as e:
                self._changed(str(e))
        self.scanFinished.emit()

    @pyqtSlot()
    def cancelScan(self):
        self._flag["cancel"] = True
        self._scan_label = "正在取消…（已完成的记录和分块会保留，下次继续）"
        self.changed.emit()

    def _on_progress(self, f, label):
        self._progress = (self._jobs_done + f) / max(self._jobs_total, 1)
        self._scan_label = f"{self._job_detector}：{label}" if self._jobs_total > 1 else label
        self.changed.emit()

    _scan_message = ""

    def _on_scan_done(self, res):
        name = self._job_detector or self._detector
        results = res.get("results") if "results" in res else [dict(id=self._job_records[0] if self._job_records else "", folder=res.get("folder"))]
        got, raw = 0, 0
        for r in results:
            scan = load_cached(r["folder"]) if r.get("folder") else None
            rec = next((x for x in self.records if x["id"] == r["id"]), None)
            if scan is None or rec is None:
                continue
            self._all_scans.setdefault(name, {})[r["id"]] = scan
            got += 1
            raw += len(scan.detections)
            self._scan_source = getattr(self, "_job_source", self._source)
        failed = res.get("failed") or []
        note = f"（{len(failed)} 个记录失败：{'；'.join(f['id'] + ' ' + f['error'][:60] for f in failed[:3])}）" if failed else ""
        done = f"{name}：{got} 个记录，{raw} 个原始检测{note}"
        self._scan_message = (self._scan_message + "；" if self._jobs_done else "扫描完成：") + done
        self._jobs_done += 1
        if not self._queue:
            self._scan_message += "。拖动阈值可实时更新，不需要重算"
        self._save_pointer()
        self._next_job()

    def _on_scan_failed(self, msg):
        name = self._job_detector or self._detector
        self._job_errors.append(f"{name} 扫描失败：{msg}")
        self._jobs_done += 1
        self._scan_message = self._scan_message or "扫描完成："
        self._next_job()

    def _on_scan_cancelled(self):
        self._finish_scan(cancelled=True)

    def _detector_for(self, name: str):
        if name not in self._dets:
            self._dets[name] = registry.make_detector(name)
        return self._dets[name]

    def _apply_scan(self, message: str = "") -> None:
        """The labels of the model that is SHOWN (its scans at its threshold); a record that this model has not scanned has none."""
        for r in self.records:
            res = self._scans.get(r["id"])
            if res is None:
                self.store.set_model_candidates(r["id"], [], {})
                continue
            det = self._detector_for(res.meta["detector"])
            events = res.events(det, self._threshold, self._min_channels)
            self.store.set_model_candidates(r["id"], registry.to_candidates(det, events, self._threshold, res.meta.get("weights_hash", "")), dict(res.meta))
        self._changed(message)

    def _save_pointer(self) -> None:
        """Next to each record's scans: which scan of each model, the thresholds, which model is shown (read again when the work folder is opened)."""
        for rec in self.records:
            scans = {n: str(s[rec["id"]].folder) for n, s in self._all_scans.items() if rec["id"] in s and getattr(s[rec["id"]], "folder", None)}
            if not scans:
                continue
            try:
                Path(rec["cache"]).mkdir(parents=True, exist_ok=True)
                (Path(rec["cache"]) / "last_scan.json").write_text(json.dumps(dict(
                    scans=scans, shown=self._detector, source=self._scan_source,
                    params={n: dict(threshold=t, min_channels=c) for n, (t, c) in self._params.items()},
                    # (the shown model again, as the file had it before there were several: what an older reader and the export of one model look for)
                    folder=scans.get(self._detector, next(iter(scans.values()))), threshold=self._threshold, min_channels=self._min_channels)), encoding="utf-8")
            except OSError:
                pass

    def _restore_scan(self) -> None:
        shown, source = "", "raw"
        for r in self.records:
            p = Path(r["cache"]) / "last_scan.json"
            try:
                if not p.exists():
                    continue
                d = json.loads(p.read_text(encoding="utf-8"))
                scans = d.get("scans") or ({"": d["folder"]} if d.get("folder") else {})
                for n, folder in scans.items():
                    scan = load_cached(folder)
                    if scan:
                        name = scan.meta["detector"]
                        self._all_scans.setdefault(name, {})[r["id"]] = scan
                        if name in registry.NAMES:
                            shown = shown or d.get("shown") or name
                for n, v in (d.get("params") or {}).items():
                    if n in self._params:
                        self._params[n] = (float(v.get("threshold", self._params[n][0])), int(v.get("min_channels", self._params[n][1])))
                if not d.get("params") and d.get("folder"):  # a pointer of before there were several models: its threshold belongs to the model of its scan
                    scan = load_cached(d["folder"])
                    if scan and scan.meta["detector"] in self._params:
                        self._params[scan.meta["detector"]] = (float(d.get("threshold", self._params[scan.meta["detector"]][0])), int(d.get("min_channels", 0)))
                source = d.get("source", source)
            except Exception:  # a damaged pointer must not stop the application
                continue
        self._scan_source = source
        have = [n for n in registry.NAMES if self._all_scans.get(n)]
        if have:
            self._detector = shown if shown in have else have[0]
            self._run = [n for n in registry.NAMES if n in self._run or n in have] or self._run
            try:
                self._apply_scan_quiet()
            except Exception:
                self._all_scans = {}

    def _apply_scan_quiet(self) -> None:
        for r in self.records:
            res = self._scans.get(r["id"])
            if res is not None:
                det = self._detector_for(res.meta["detector"])
                self.store.set_model_candidates(r["id"], registry.to_candidates(det, res.events(det, self._threshold, self._min_channels), self._threshold, res.meta.get("weights_hash", "")),
                                                dict(res.meta))

    def wait_idle(self, timeout_ms: int = 600000) -> bool:
        return self._pool.waitForDone(timeout_ms)
