"""Qt side of the sEEG branch's own pages (records and contacts, processing, export): one workspace of sEEG records and the session of the open record.

The contact page shows, for the contact in focus, its time-frequency picture (the whole record, and a window of it in detail; computed on demand from the record) with
buttons and keys to switch the contact, and the S1 marks and S2 handling of the chain. The pages: ① records (the extracted sEEG records of the work folder; extraction itself is on the common import page, which has the branch switch), ② contacts and
processing (the aids for judging contacts, removing contacts for the whole record, the main band, the reference, the HFO band, run), ③ the viewer (the generic viewer, bound
by the application's window, ``ui/shell.py``), ④ export. Every decision is the person's (a name is needed); nothing here judges a contact by itself.
"""
from __future__ import annotations

import gc
from collections import OrderedDict
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QTimer, pyqtProperty, pyqtSignal, pyqtSlot

from ..seeg import marks as mk
from ..seeg import montage as mt
from ..seeg import tf as tfm
from ..seeg.export import export_records
from ..seeg.process import FILTER_CAUSAL, FILTER_TEXT, HFO_PRESETS, PRESETS, ProcessParams, apply_preset, causality, preset_of
from ..recordings import branch_used
from ..seeg.record import SeegRecord, list_records
from ..seeg.session import DecisionError, SeegSession
from .analysis_backend import Images


class _Signals(QObject):
    progress = pyqtSignal(float, str)
    done = pyqtSignal(str, object)  # job name, result
    failed = pyqtSignal(str, str)


class _Job(QRunnable):
    def __init__(self, name, fn, signals):
        super().__init__()
        self.name, self.fn, self.signals = name, fn, signals

    def run(self):
        try:
            self.signals.done.emit(self.name, self.fn())
        except Exception as e:  # noqa: BLE001 - shown to the person
            self.signals.failed.emit(self.name, f"{type(e).__name__}: {e}")


class _TfSignals(QObject):
    done = pyqtSignal(int, object)  # request number, result (dict) or an error text


STATE_NAMES = {"none": "没有", "fresh": "最新", "stale": "已过期"}
REASON_TEXT = {"stim": "电刺激", "saturation": "限幅（饱和）", "flat": "平直", "soft": "多项特征离群", "nbcorr": "与邻点不相关", "burst": "短时突发",
               "common": "全部触点同时", "manual": "人工标出", "audit": "残余复检"}
DETAIL_SPANS = [30, 120, 600, 1800]  # seconds of the detail picture
TIME_STEPS = [1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400]
PRESET_NAMES = {"ripple": "涟波 80–240 Hz", "fast_ripple": "快涟波 250–490 Hz", "custom": "自定义"}


class SeegBackend(QObject):
    changed = pyqtSignal()
    operatorNeeded = pyqtSignal()
    aboutToProcess = pyqtSignal()  # the viewer must let go of the stored result first (Windows cannot replace files that are mapped)
    resultReady = pyqtSignal()
    recordOpened = pyqtSignal(str)
    wallChanged = pyqtSignal()
    tfChanged = pyqtSignal()
    showMarks = pyqtSignal()  # the person wants to look at the marks in the viewer: the window goes to the viewer page
    overviewChanged = pyqtSignal()
    overviewOptionsChanged = pyqtSignal()  # (the controls follow at once; the picture after the short delay)
    openRequested = pyqtSignal(str)  # a click on the overview in another record: the window opens it (the shell keeps its current recording)
    focusChanged = pyqtSignal()  # the contact in focus (also sent with ``changed``): moving the focus changes nothing else, so the tables and lists are not rebuilt

    def __init__(self, records_dir: str | Path, work_root: str | Path, operator: str = ""):
        super().__init__()
        self.changed.connect(self.focusChanged)
        self.records_dir, self.work_root = Path(records_dir), Path(work_root)
        self.operator = operator
        self.prep = None  # the step page's backend (``SeegPrepBackend``) when the window has one: its patient's session wires the records' sessions
        self.images = Images()
        self._busy, self._progress, self._label, self._message = "", 0.0, "", ""
        self._rec: SeegRecord | None = None
        self._ses: SeegSession | None = None
        self._selected: list[str] = []
        self._sort = "score"
        self._wall_shaft = ""
        self._nonce = 0
        self._group_no = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals()
        self._sig.progress.connect(self._on_progress)
        self._sig.done.connect(self._on_done)
        self._sig.failed.connect(self._on_failed)
        self._flag = {"cancel": False}
        self._export_dir = str(self.work_root / "export")
        self._export_fmt = "edf"
        self._export_opts = dict(main=True, hfo=True, doctor=True, masks=True, stim=True)
        self._snap: dict = {}
        self._focus = ""
        self._tf_cache: OrderedDict = OrderedDict()
        self._tf_range: dict[str, tuple[float, float]] = {}
        self._tf_color = "common"  # common (one range for the whole record: contacts are comparable) | own (this contact's own range)
        self._detail = [0.0, 600.0]  # start, span (s) of the detail picture
        self._tf_req = 0
        self._tf_info: dict = {}
        self._tf_busy = False
        self._tf_error = ""
        self._tf_pool = QThreadPool(self)
        self._tf_pool.setMaxThreadCount(1)
        self._tf_sig = _TfSignals()
        self._tf_sig.done.connect(self._on_tf)
        # the overview of step ① (the patient's whole timeline; ``seeg/overview.py``)
        self._ov = dict(mode="band", band="1-80", rows="fit", overlay=True, shaft="", w=900, h=320)
        self._ov_layout: dict = {}
        self._ov_hover = ""
        self._ov_key = None
        self._ov_parts: list = []
        self._ov_timer = QTimer(self)
        self._ov_timer.setSingleShot(True)
        self._ov_timer.setInterval(120)
        self._ov_timer.timeout.connect(self._put_overview)
        first = next(iter(list_records(self.records_dir)), None)
        if first is not None:
            self.open(first.name)
        else:
            self._refresh()

    # ------------------------------------------------------------------ records
    def _dirs(self) -> list[Path]:
        return [d for d in list_records(self.records_dir) if branch_used(self.work_root, d.name, "seeg")]  # (the person may leave a recording out of this branch)

    def rebind(self, records_dir: str | Path, work_root: str | Path) -> None:
        """Another work folder: its sEEG records, sessions and decisions replace the current ones."""
        if self._rec is not None:
            self._rec.close()
        self.records_dir, self.work_root = Path(records_dir), Path(work_root)
        self._rec = self._ses = None
        self._selected, self._focus, self._message = [], "", ""
        self._tf_cache.clear()
        self._tf_range = {}
        self._tf_req += 1
        self._tf_info, self._tf_busy, self._tf_error = {}, False, ""
        self.rescan()

    @pyqtSlot()
    def rescan(self) -> None:
        """The records of the folder changed (an import, another branch choice): list them again; when none is open, open the first."""
        if self._rec is not None and not any(d.name == self._rec.id for d in self._dirs()):
            self._rec.close()
            self._rec = self._ses = None
        first = next(iter(self._dirs()), None)
        if self._rec is None and first is not None:
            self.open(first.name)
        else:
            self._put_wall()
            self._changed()

    def _group(self, rec: SeegRecord):
        g = getattr(self.prep, "session", None) if self.prep is not None else None
        return g if g is not None and rec.id in getattr(g, "sessions", {}) else None

    def _wired(self, rec: SeegRecord, groups: dict | None = None) -> SeegSession:
        """The record's session as its patient's timeline wires it (marks of the assessment, the table's handling): what the step page processes."""
        from ..seeg.prep import group_for, wired_session
        g = self._group(rec)
        if g is None and groups is not None:  # (a list of records: one patient's session for all of its records)
            pk = rec.meta.get("patient_key", "")
            if pk not in groups:
                groups[pk] = group_for(self.work_root, self.records_dir, rec, self.operator, jobs=1)
            g = groups[pk]
        return wired_session(self.work_root, self.records_dir, rec, self.operator, group=g)

    def entries(self) -> list[tuple[SeegRecord, SeegSession]]:
        groups: dict = {}
        out = []
        for d in self._dirs():
            r = SeegRecord(d)
            s = self._wired(r, groups)
            out.append((s.record, s))
        return out

    @pyqtSlot(str)
    def open(self, rid: str) -> None:
        d = self.records_dir / rid
        if not (d / "done.json").exists():
            self._set_message(f"没有这个记录：{rid}")
            return
        if self._rec is not None:
            self._rec.close()
        self._rec = SeegRecord(d)
        self._ses = self._wired(self._rec)
        self._selected = []
        self._wall_shaft = ""
        self._message = ""
        self._tf_cache.clear()
        self._tf_range = {}
        self._focus = ""
        self._detail[0] = 0.0
        self._tf_req += 1  # (a picture still being computed for the old record is dropped)
        self._tf_info, self._tf_busy, self._tf_error = {}, False, ""
        self._put_wall()
        self._refresh()
        self.recordOpened.emit(rid)
        self.overview_dirty()
        self.changed.emit()

    @property
    def session(self) -> SeegSession | None:
        return self._ses

    def rewire(self) -> None:
        """The step page's patient changed (or its table): the open record's session is taken from it again."""
        if self._rec is not None:
            self._ses = self._wired(self._rec)
        self._changed()
        self.overview_dirty()

    @property
    def record(self) -> SeegRecord | None:
        return self._rec

    def _set_message(self, m: str) -> None:
        self._message = m
        self.changed.emit()

    # ------------------------------------------------------------------ the displayed picture
    def _refresh(self) -> None:
        try:
            recs = []
            groups: dict = {}
            for d in self._dirs():
                r = SeegRecord(d)
                s = self._wired(r, groups)
                recs.append(dict(id=r.id, start=r.start_local.replace("T", " ")[:16], hours=round(r.duration / 3600, 2), fs=f"{r.fs:g} Hz", contacts=len(r.contacts), shafts=len(r.shafts),
                                 stim=r.meta.get("stim", {}).get("total", 0), quality=s.quality_state(), qualityName=STATE_NAMES[s.quality_state()], result=s.result_state(),
                                 resultName=STATE_NAMES[s.result_state()], removed=len(s.removed), current=self._rec is not None and r.id == self._rec.id, patient=r.meta.get("patient_key", "")[:6]))
                r.close()
            rows, shafts = [], []
            proposed = set(self.prep.proposed) if self.prep is not None else set()
            suggested = set(self.prep.session.suggested()) if self.prep is not None and hasattr(self.prep.session, "suggested") else set()
            if self._rec is not None and self._ses is not None:
                q = self._ses.quality() if self._ses.quality_state() != "none" else None
                table = {t["contact"]: t for t in q.table("name")} if q is not None else {}
                order = [t["contact"] for t in q.table("score")] if (q is not None and self._sort == "score") else self._rec.contacts
                shafts = [s.name for s in self._rec.shafts]
                for c in order:
                    t = table.get(c)
                    removed = self._ses.removal_info(c)
                    rows.append(dict(name=c, shaft=c.split("'")[0], selected=c in self._selected, removed=removed is not None, removedBy=removed["by"] if removed else "",
                                     proposed=c in proposed, suggested=c in suggested,
                                     score=t["score"] if t else 0, flagged=", ".join(t["persistent"] + t["hard"]) if t else "",
                                     std=round(t["m_std"], 1) if t else None, nbcorr=round(t["m_nbcorr"], 2) if t and t["m_nbcorr"] == t["m_nbcorr"] else None,
                                     line50=round(t["m_line50"], 1) if t and t["m_line50"] == t["m_line50"] else None, slope=round(t["m_slope"], 2) if t and t["m_slope"] == t["m_slope"] else None,
                                     rail=round(q.rows[c]["hard"]["rail"] * 100, 2) if q else None, flat=round(q.rows[c]["hard"]["flat"] * 100, 2) if q else None))
            marks_now, summary = [], []
            if self._ses is not None:
                marks_now = self._ses.marks()
                for r, d in mk.counts(marks_now).items():
                    summary.append(dict(reason=REASON_TEXT.get(r, r), key=r, marks=d["marks"], contacts=d["contacts"], seconds=d["seconds"]))
                summary.sort(key=lambda d: list(REASON_TEXT).index(d["key"]) if d["key"] in REASON_TEXT else 99)
            self._snap = dict(records=recs, contacts=rows, shafts=shafts, marks=summary)
        except Exception as e:  # pragma: no cover - defensive
            self._message = f"刷新失败：{type(e).__name__}: {e}"

    def _changed(self, message: str = "") -> None:
        if message:
            self._message = message
        self._refresh()
        self.changed.emit()

    def _g(self, k, d):
        return self._snap.get(k, d)

    @pyqtProperty("QVariantList", notify=changed)
    def records(self):
        return self._g("records", [])

    @pyqtProperty("QVariantList", notify=changed)
    def contacts(self):
        return self._g("contacts", [])

    @pyqtProperty("QStringList", notify=changed)
    def shafts(self):
        return self._g("shafts", [])

    @pyqtProperty(str, notify=changed)
    def currentId(self):
        return self._rec.id if self._rec else ""

    @pyqtProperty(bool, notify=changed)
    def hasRecord(self):
        return self._rec is not None

    @pyqtProperty(str, notify=changed)
    def message(self):
        return self._message

    @pyqtProperty(str, notify=changed)
    def busy(self):
        return self._busy

    @pyqtProperty(float, notify=changed)
    def progress(self):
        return self._progress

    @pyqtProperty(str, notify=changed)
    def progressLabel(self):
        return self._label

    @pyqtProperty(str, notify=changed)
    def qualityName(self):
        return STATE_NAMES[self._ses.quality_state()] if self._ses else ""

    @pyqtProperty(str, notify=changed)
    def resultName(self):
        return STATE_NAMES[self._ses.result_state()] if self._ses else ""

    @pyqtProperty(str, notify=changed)
    def resultSummary(self):
        info = self._ses.result_info() if self._ses else None
        if not info:
            return "还没有处理结果"
        h = info.get("hfo")
        m = info["main"]
        hf = ""
        if h:
            how = {"fir": f"FIR，延迟 {h.get('delay_s', 0) * 1000:.0f} ms 已校正，非因果", "fir_causal": f"因果 FIR，输出比信号晚 {h.get('lag_s', 0) * 1000:.0f} ms", "iir": "因果 IIR",
                   "iir_zp": "零相位 IIR，非因果"}.get(h.get("filter", "fir"), "")
            hf = f" · HFO {h['passband'][0]:g}–{h['passband'][1]:g} Hz，{h['out_fs']:g} Hz（{how}）"
        kind = {"iir": "因果 IIR", "iir_zp": "零相位 IIR", "fir": "线性相位 FIR"}.get(m.get("filter_kind", "iir" if m.get("causal", True) else "fir"), "")
        return (f"{len(info['rows'])} 行 · {info['montage']} · 主频带 {m['band'][0] or 0:g}–{m['band'][1]:g} Hz，{m['fs']:g} Hz，{kind}" + hf
                + f" · {'整体因果' if info.get('causal_overall') else '含非因果部分'}" + (f" · 已去掉 {len(info['left_out'])} 个触点" if info["left_out"] else ""))

    @pyqtProperty(str, notify=changed)
    def operatorName(self):
        return self.operator

    @operatorName.setter
    def operatorName(self, v):
        self.operator = v
        if self._ses is not None:
            self._ses.operator = v
        self.changed.emit()

    @pyqtProperty(str, notify=changed)
    def sortBy(self):
        return self._sort

    @pyqtSlot(str)
    def setSort(self, how):
        if how in ("score", "name"):
            self._sort = how
            self._changed()

    # ------------------------------------------------------------------ contacts: selection and decisions
    @pyqtSlot(str)
    def toggleSelect(self, name):
        if self._rec is None or name not in self._rec.contacts:
            return
        (self._selected.remove if name in self._selected else self._selected.append)(name)
        self._selection_changed()

    @pyqtSlot(str)
    def selectShaft(self, shaft):
        if self._rec is None:
            return
        mine = [c for c in self._rec.contacts if c.split("'")[0] == shaft]
        self._selected = [] if all(c in self._selected for c in mine) and mine else [c for c in self._rec.contacts if c in self._selected or c in mine]
        self._selection_changed()

    @pyqtSlot()
    def clearSelection(self):
        self._selected = []
        self._selection_changed()

    def _selection_changed(self) -> None:
        """Ticking contacts changes only their ``selected`` in the table: the rows are not read again (every record's state, the quality table: for nothing at every tick)."""
        rows = self._snap.get("contacts")
        if not rows:
            self._changed()
            return
        sel = set(self._selected)
        self._snap = dict(self._snap, contacts=[r if r["selected"] == (r["name"] in sel) else dict(r, selected=r["name"] in sel) for r in rows])
        self.changed.emit()

    @pyqtProperty("QStringList", notify=changed)
    def selected(self):
        return list(self._selected)

    def _decide(self, fn, verb: str, names: list[str] | None = None) -> None:
        names = list(self._selected if names is None else names)
        if self._ses is None or not names:
            self._changed("先在触点表里选触点")
            return
        self._ses.operator = self.operator
        try:
            done = fn(names)
        except DecisionError as e:
            if "操作者" in str(e):
                self.operatorNeeded.emit()
            self._changed(f"不能{verb}：{e}")
            return
        self._selected = [c for c in self._selected if c not in names]
        self._changed(f"已{verb} {len(done)} 个触点（整段记录）：{', '.join(done[:8])}" + (" …" if len(done) > 8 else "") + "；处理结果因此已过期，重新处理后生效" if done else f"这些触点已经{verb}过了")

    def _propose(self, names: list[str], on: bool) -> None:
        """With the step page: the contacts go on step ③'s list (or off it); removed for the whole timeline when the person confirms that step."""
        if not names:
            self._changed("先在触点表里选触点")
            return
        for n in names:
            self.prep.setProposed(n, on)
        self._selected = [c for c in self._selected if c not in names]
        self._changed(("已勾选剔除" if on else "已取消剔除") + f"：{', '.join(names[:8])}" + (" …" if len(names) > 8 else "") + "（确认第 ① 步时在这个病人的所有记录里生效）")

    @pyqtSlot()
    def removeSelected(self):
        """Take the selected contacts out (with the step page: on step ③'s list; alone: out of the record for good, a person's decision)."""
        if self.prep is not None and self._group(self._rec) is not None:
            return self._propose(list(self._selected), True)
        self._decide(lambda c: self._ses.remove(c, "from the contact table"), "去掉")

    @pyqtSlot()
    def restoreSelected(self):
        if self.prep is not None and self._group(self._rec) is not None:
            return self._propose(list(self._selected), False)
        self._decide(lambda c: self._ses.restore(c), "恢复")

    @pyqtProperty(bool, notify=changed)
    def stepped(self):
        """The open record is on the step page's patient timeline: removing a contact ticks it for step ① (in force on confirming the step)."""
        return self.prep is not None and self._rec is not None and self._group(self._rec) is not None

    @pyqtSlot()
    def removeFocus(self):
        """Take the contact whose picture is shown out (see ``removeSelected``)."""
        if self.prep is not None and self._group(self._rec) is not None:
            return self._propose([self._focus] if self._focus else [], True)
        self._decide(lambda c: self._ses.remove(c, "from the time-frequency picture"), "去掉", [self._focus] if self._focus else [])

    @pyqtSlot()
    def restoreFocus(self):
        if self.prep is not None and self._group(self._rec) is not None:
            return self._propose([self._focus] if self._focus else [], False)
        self._decide(lambda c: self._ses.restore(c), "恢复", [self._focus] if self._focus else [])

    def _set_montage(self, spec) -> None:
        """A reference edited by clicking: into the patient's table when the step page has one (step ⑦ for every record), else into this record's parameters."""
        g = self._group(self._rec) if self._rec is not None else None
        if g is None:
            self._ses.set_montage(spec)
            return
        import copy
        cfg = copy.deepcopy(g.cfg)
        cfg["reference"].update(kind=spec.kind, scope=spec.scope, pairs=copy.deepcopy(spec.pairs), groups=copy.deepcopy(spec.groups))
        g.set_table(cfg)
        self.prep.external_change()
        self._ses = self._wired(self._rec)

    # ------------------------------------------------------------------ parameters
    def _p(self) -> ProcessParams:
        return self._ses.params if self._ses else ProcessParams()

    @pyqtProperty("QVariantMap", notify=changed)
    def params(self):
        p = self._p()
        return dict(highpass=p.highpass_hz or 0.0, highpassOn=p.highpass_hz is not None, lowpass=p.lowpass_hz, outFs=p.out_fs, notchOn=p.notch_hz is not None, notchHz=p.notch_hz or 50.0,
                    notchHarmonics=p.notch_harmonics, montageKind=p.montage.kind, montageScope=p.montage.scope, montageManual=bool(p.montage.pairs is not None or p.montage.groups),
                    hfoOn=p.hfo_enabled, hfoPreset=p.hfo_preset, hfoLo=(p.hfo_band or (100.0, 200.0))[0], hfoHi=(p.hfo_band or (100.0, 200.0))[1], hfoOutFs=p.hfo_out_fs,
                    montageLabel=p.montage.label(), mainFilter=p.main_filter, hfoFilter=p.hfo_filter, preset=preset_of(p), causalOverall=causality(p)["causal"], stimHandling=p.stim_handling, stimScope=p.stim_scope, badHandling=p.bad_handling)

    @pyqtProperty("QStringList", constant=True)
    def hfoPresets(self):
        return list(HFO_PRESETS) + ["custom"]

    @pyqtProperty("QStringList", constant=True)
    def hfoPresetTexts(self):
        return [PRESET_NAMES[k] for k in list(HFO_PRESETS) + ["custom"]]

    @pyqtSlot(str, "QVariant")
    def setParam(self, key, value):
        """One parameter of the chain; refused (message, nothing changed) when the whole table would not be valid for this record."""
        if self._ses is None:
            return
        p = ProcessParams.from_json(self._ses.params.to_json())
        try:
            if key == "highpassOn":
                p.highpass_hz = 0.5 if value else None
            elif key == "highpass":
                p.highpass_hz = float(value) if float(value) > 0 else None
            elif key == "lowpass":
                p.lowpass_hz = float(value)
            elif key == "outFs":
                p.out_fs = float(value)
            elif key == "notchOn":
                p.notch_hz = 50.0 if value else None
            elif key == "notchHz":
                p.notch_hz = float(value)
            elif key == "notchHarmonics":
                p.notch_harmonics = bool(value)
            elif key == "hfoOn":
                p.hfo_enabled = bool(value)
            elif key == "hfoPreset":
                p.hfo_preset = str(value)
                if value == "custom" and not p.hfo_band:
                    p.hfo_band = (100.0, 200.0)
            elif key in ("hfoLo", "hfoHi"):
                lo, hi = p.hfo_band or (100.0, 200.0)
                p.hfo_band = (float(value), hi) if key == "hfoLo" else (lo, float(value))
                p.hfo_preset = "custom"
            elif key == "hfoOutFs":
                p.hfo_out_fs = float(value)
            elif key == "mainFilter":
                p.main_filter = str(value)
            elif key == "hfoFilter":
                p.hfo_filter = str(value)
            elif key == "stimHandling":
                p.stim_handling = str(value)
            elif key == "stimScope":
                p.stim_scope = str(value)
            elif key == "badHandling":
                p.bad_handling = str(value)
            elif key == "montageKind":
                p.montage = mt.MontageSpec(str(value), p.montage.scope)
            elif key == "montageScope":
                p.montage = mt.MontageSpec("average", str(value))
            else:
                self._changed(f"不认识的参数 {key}")
                return
        except (ValueError, TypeError) as e:
            self._changed(f"参数不合法：{e}")
            return
        problems = self._ses.set_params(p)
        self._changed("；".join(problems) if problems else "")

    # ---- causal or not, and the two presets of defaults
    @pyqtProperty("QVariantList", constant=True)
    def presetNames(self):
        return list(PRESETS)

    @pyqtProperty("QVariantList", constant=True)
    def presetInfo(self):
        return [dict(key=k, label=d["label"], text=d["text"]) for k, d in PRESETS.items()]

    @pyqtSlot(str)
    def setPreset(self, name):
        """Start from a preset of defaults (causal / non-causal): the filters, the band, the sampling and the S2 choices change; the reference, HFO on/off and band stay."""
        if self._ses is None or name not in PRESETS:
            return
        problems = self._ses.set_params(apply_preset(self._ses.params, name))
        self._changed("；".join(problems) if problems else f"已换成“{PRESETS[name]['label']}”预设的默认参数（滤波器、频带、采样率、标出段的处理）；参考、HFO 开关和频带没变。之后可以单独改任何一项。")

    @pyqtProperty("QVariantList", notify=changed)
    def causalityItems(self):
        """Which parts of the chain in force are causal: [{part, kind (causal | range | noncausal | note), tag, text}]."""
        if self._ses is None:
            return []
        tags = dict(causal="因果", range="值因果·范围事后定", noncausal="非因果", note="事后决定")
        return [dict(i, tag=tags[i["kind"]]) for i in causality(self._ses.params)["items"]]

    @pyqtProperty("QVariantMap", constant=True)
    def filterTags(self):
        return {k: ("因果" if c else "非因果") for k, c in FILTER_CAUSAL.items()}

    # ---- S1: what is marked; S2: what will be done with it
    @pyqtProperty("QVariantList", notify=changed)
    def marksSummary(self):
        return self._g("marks", [])

    @pyqtProperty(bool, notify=changed)
    def marksNeedAids(self):
        """Saturation and flat stretches come from the aids' pass: without it only the stimulation is marked."""
        if self._ses is None:
            return False
        q = self._ses.quality()
        return q is None or q.marks() is None

    @pyqtProperty(str, notify=changed)
    def handlingText(self):
        if self._ses is None:
            return ""
        p = self._ses.params
        if p.stim_handling == "keep" and p.bad_handling == "keep":
            return "S2 现在不改信号：标出的段只标出（也写进导出的 masks 表）"
        try:
            iv = self._ses.intervals()
        except ValueError as e:
            return f"处理方法不合法：{e}"
        sec = sum(e - s for v in iv.values() for s, e, _ in v) / self._ses.record.fs
        by: dict[str, int] = {}
        for v in iv.values():
            for _, _, m in v:
                by[m] = by.get(m, 0) + 1
        what = "、".join(f"{mk.HANDLING_TEXT[m]} {k} 段" for m, k in by.items())
        return f"S2 会处理 {len(iv)} 个触点的 {sum(len(v) for v in iv.values())} 段（共 {sec:.0f} 触点·秒）：{what}" if iv else "S2 选了处理方法，但现在没有要处理的段"

    @pyqtSlot()
    def checkMarks(self):
        """Go and look at the marks in the viewer (the window shows the viewer page)."""
        self.showMarks.emit()

    @pyqtSlot()
    def marksEdited(self):
        """The person dismissed / added a mark in the viewer (the viewer saved it per record): the marks in force and possibly the result's freshness changed."""
        p = self._ses.params if self._ses is not None else None
        handled = p is not None and (p.stim_handling != "keep" or p.bad_handling != "keep")
        stale = handled and self._ses.result_state() == "stale"
        self._changed("标出的段有改动" + ("；S2 要处理标出的段，处理结果已过期，重新处理后生效" if stale else "；S2 要处理标出的段，现在的结果不受影响" if handled else "（S2 现在不改信号，不影响处理结果）"))

    # ---- reference editing by clicking (no typing of contact names)
    @pyqtProperty("QStringList", notify=changed)
    def montageRows(self):
        if self._ses is None or self._rec is None:
            return []
        return mt.build(self._ses.params.montage, self._rec.contacts, self._rec.shafts, self._ses.removed).names

    @pyqtProperty("QStringList", notify=changed)
    def montageDropped(self):
        if self._ses is None or self._rec is None:
            return []
        return mt.build(self._ses.params.montage, self._rec.contacts, self._rec.shafts, self._ses.removed).dropped

    @pyqtSlot()
    def toggleSelectedPair(self):
        """With two contacts selected: add the bipolar pair (first, second) to the list, or take it out when it is in it (the first edit starts from the adjacent pairs)."""
        if self._ses is None or len(self._selected) != 2:
            self._changed("双极配对：请在触点表里恰好选两个触点")
            return
        a, b = self._selected
        self._set_montage(mt.toggle_pair(self._ses.params.montage if self._ses.params.montage.kind == "bipolar" else mt.MontageSpec("bipolar"), a, b, self._rec.shafts, self._ses.removed))
        self._selected = []
        self._changed(f"双极配对 {a}–{b} 已加入或去掉；现在是手动配对")

    @pyqtSlot()
    def groupSelected(self):
        """Put the selected contacts into one new average group (the first edit starts from the grouping of the scope)."""
        if self._ses is None or len(self._selected) < 2:
            self._changed("平均分组：请在触点表里至少选两个触点")
            return
        self._group_no += 1
        spec = self._ses.params.montage if self._ses.params.montage.kind == "average" else mt.MontageSpec("average", "shaft")
        self._set_montage(mt.set_group(spec, self._selected, f"g{self._group_no}", self._rec.contacts, self._rec.shafts))
        n = len(self._selected)
        self._selected = []
        self._changed(f"{n} 个触点已放进一个新的平均组；现在是手动分组")

    @pyqtSlot()
    def ungroupSelected(self):
        if self._ses is None or not self._selected:
            return
        spec = self._ses.params.montage if self._ses.params.montage.kind == "average" else mt.MontageSpec("average", "shaft")
        self._set_montage(mt.set_group(spec, self._selected, None, self._rec.contacts, self._rec.shafts))
        self._selected = []
        self._changed("选中的触点已从平均里去掉（不参与任何平均组）")

    @pyqtSlot()
    def resetMontage(self):
        if self._ses is None:
            return
        m = self._ses.params.montage
        self._set_montage(mt.MontageSpec(m.kind, m.scope))
        self._changed("手动配对/分组已清除")

    # ------------------------------------------------------------------ jobs
    def _start(self, name: str, label: str, fn) -> None:
        if self._busy:
            self._set_message("正在做别的事，等它完成或取消")
            return
        self._busy, self._progress, self._label, self._message = name, 0.0, label, ""
        self._flag["cancel"] = False
        self.changed.emit()
        self._pool.start(_Job(name, fn, self._sig))

    def _on_progress(self, f, label):
        self._progress = f
        if label:
            self._label = label
        self.changed.emit()

    def _on_done(self, name, result):
        self._busy = ""
        if name == "quality":
            self._put_wall()
            self.overview_dirty()
            self._changed("判断触点用的辅助已算好：按分数排序，只是线索，是否去掉由你定")
            if self.prep is not None:
                self.prep.external_change()
        elif name == "process":
            self._changed("处理完成（" + self.resultSummary + "）")
            self.resultReady.emit()
        elif name == "export":
            self._changed(f"导出完成：{result['records'] and len(result['records'])} 条记录 → {self._export_dir}" + (f"；跳过 {len(result['skipped'])} 条（{result['skipped'][0]['reason']}）" if result["skipped"] else ""))
        else:
            self._changed()

    def _on_failed(self, name, msg):
        self._busy = ""
        self._changed(("已取消" if "cancel" in msg.lower() or "Cancelled" in msg else "失败：" + msg))

    @pyqtSlot()
    def cancel(self):
        self._flag["cancel"] = True
        self._label = "正在取消…"
        self.changed.emit()

    @pyqtSlot()
    def computeQuality(self):
        if self._ses is None:
            return
        ses = self._ses
        gc.collect()  # (let go of the old aids' memory maps: on Windows a folder with a mapped file cannot be replaced)
        g = ses.group
        if g is not None:  # a record of a patient's timeline: the aids of every record of the patient, and the assessment over the timeline (step ②)
            self._start("quality", "质量评估：这个病人所有记录的辅助（约 1–3 分钟/小时）…",
                        lambda: g.ensure_working(progress=lambda f, label="": self._sig.progress.emit(float(f), label), cancelled=lambda: self._flag["cancel"]))
            return
        self._start("quality", "计算触点辅助（整段记录，约 1–3 分钟/小时）…",
                    lambda: ses.compute_quality(progress=lambda f: self._sig.progress.emit(float(f), ""), cancelled=lambda: self._flag["cancel"]))

    @pyqtSlot()
    def run(self):
        """Process the record with the parameters and the decisions in force (the viewer lets go of the stored result first)."""
        if self._ses is None:
            return
        ses = self._ses
        problems = ses.params.problems(ses.record.fs)
        if problems:
            self._changed("参数不合法：" + "；".join(problems))
            return
        self.aboutToProcess.emit()
        gc.collect()
        self._start("process", "处理（主频带" + ("＋HFO" if ses.params.hfo_enabled else "") + "）…", lambda: ses.run(progress=lambda f: self._sig.progress.emit(float(f), ""), cancelled=lambda: self._flag["cancel"]))

    def wait_idle(self, timeout_ms: int = 3600000) -> bool:
        return self._pool.waitForDone(timeout_ms) and self._tf_pool.waitForDone(timeout_ms)

    # ------------------------------------------------------------------ the spectrogram wall
    def _put_wall(self) -> None:
        self._nonce += 1
        q = self._ses.quality() if self._ses is not None and self._ses.quality_state() != "none" else None
        self._wall_layout = dict(cw=150, ch=44, rows=[])
        if q is None:
            self.images.put("wall", np.full((1, 1, 3), 225, np.uint8))
        else:
            img, order = q.wall(self._wall_shaft or None, cell=(150, 44))
            self.images.put("wall", img)
            rows: dict[str, list[str]] = {}
            for c in order:
                rows.setdefault(q.rows[c]["shaft"], []).append(c)
            self._wall_layout = dict(cw=150, ch=44, rows=[dict(shaft=k, names=v) for k, v in rows.items()])
        self.wallChanged.emit()

    @pyqtProperty("QVariantMap", notify=wallChanged)
    def wallLayout(self):
        return getattr(self, "_wall_layout", dict(cw=150, ch=44, rows=[]))

    @pyqtSlot(float, float, result=str)
    def wallContactAt(self, x, y):
        """The contact whose cell of the wall is at (x, y) pixels of the wall picture ("" outside)."""
        lay = self.wallLayout
        r, c = int(y // lay["ch"]), int(x // lay["cw"])
        if x < 0 or y < 0 or r >= len(lay["rows"]) or c >= len(lay["rows"][r]["names"]):
            return ""
        return lay["rows"][r]["names"][c]

    # ------------------------------------------------------------------ the overview of step ①: the patient's whole timeline, every contact one row
    def overview_dirty(self) -> None:
        """Draw the overview again soon (several changes in a row are drawn once)."""
        self._ov_timer.start()

    def _put_overview(self) -> None:
        from ..seeg import overview as ov
        from ..seeg.shafts import parse_contact
        from ..seeg.working import record_masks
        g = self._group(self._rec) if self._rec is not None else None
        self._nonce += 1
        if g is None or not g.ids:
            self.images.put("overview", np.full((1, 1, 3), 236, np.uint8))
            self._ov_layout = dict(rows=[], records=[], empty="没有这个病人的 sEEG 记录")
            self.overviewChanged.emit()
            return
        key = tuple((rid, g.sessions[rid].quality_state(), g.sessions[rid].quality_key()) for rid in g.ids)
        if key != self._ov_key:  # (the aids changed: their spectrograms are read again)
            self._ov_parts, self._ov_key = ov.parts_of(g), key
        parts = self._ov_parts
        if not parts:
            self.images.put("overview", np.full((1, 1, 3), 236, np.uint8))
            self._ov_layout = dict(rows=[], records=[], empty="总览在“运行质量评估”之后出现（用质量辅助里的粗时频谱，不用再读信号）")
            self.overviewChanged.emit()
            return
        o = self._ov
        shaft_of = {n: (parse_contact(n) or ("", 0))[0] for n in g.channel_names()}
        names = [n for n in g.channel_names() if not o["shaft"] or shaft_of[n] == o["shaft"]]
        a = g.assessment()
        shares = {r["name"]: r["share"] for r in a["timeline"]["contacts"]} if a is not None else {}
        marks = {p.rid: record_masks(g, p.rid) for p in parts} if o["overlay"] else {}
        removed = set()
        for rid in g.ids:
            removed |= set(g.removed_in(rid))
        if o["mode"] == "tf":
            rh = 15 if o["rows"] == "12" else ov.TF_ROWS + 1
        else:
            rh = {"6": 6, "12": 12}.get(o["rows"]) or max(2, min(12, int(o["h"]) // max(len(names), 1)))
        img, lay = ov.render(parts, names, shaft_of, mode=o["mode"], band=o["band"], width=int(o["w"]), row_h=rh, marks=marks, shares=shares,
                             suggested=list(dict.fromkeys(g.suggested("corr") + g.suggested("bad"))), ticked=g.proposed_removed(), removed=removed, overlay=o["overlay"])
        first: dict[str, int] = {}
        for r in lay["rows"]:
            first.setdefault(r["shaft"], r["y0"])
        lay["shafts"] = [dict(name=k, y0=v) for k, v in first.items()]
        for r in lay["records"]:
            st = g.sessions[r["id"]].record.start_local
            r["label"] = r["id"] + (" " + st[11:16] if len(st) >= 16 else "")
        self.images.put("overview", img)
        self._ov_layout = lay
        self.overviewChanged.emit()

    @pyqtProperty(str, notify=overviewChanged)
    def overviewSource(self):
        return f"image://seeg/overview?{self._nonce}"

    @pyqtProperty("QVariantMap", notify=overviewChanged)
    def overviewLayout(self):
        return self._ov_layout

    @pyqtProperty("QVariantMap", notify=overviewOptionsChanged)
    def overviewOptions(self):
        from ..seeg.overview import BANDS
        return dict(self._ov, bands=[dict(key=k, label=v[2]) for k, v in BANDS.items()])

    @pyqtSlot(str, str)
    def setOverviewOption(self, key, value):
        """``mode`` (band | tf), ``band`` (a key of ``overview.BANDS``), ``rows`` (fit | 6 | 12), ``overlay`` (on | off), ``shaft`` ("" = all)."""
        if key == "overlay":
            self._ov["overlay"] = value in ("on", "true", "1")
        elif key in ("mode", "band", "rows", "shaft"):
            self._ov[key] = value
        self.overviewOptionsChanged.emit()
        self.overview_dirty()

    @pyqtSlot(float, float)
    def setOverviewSize(self, w, h):
        w, h = max(200, int(w)), max(60, int(h))
        if (w, h) != (self._ov["w"], self._ov["h"]):
            self._ov["w"], self._ov["h"] = w, h
            self.overview_dirty()

    @pyqtSlot(float, float, result=str)
    def overviewInfo(self, x, y):
        """What the mouse is over: the contact, its share and state, the record and the time of day."""
        from ..seeg.overview import pick
        p = pick(self._ov_layout, x, y)
        if not p:
            return ""
        row = next((r for r in self._ov_layout["rows"] if r["name"] == p["contact"]), {})
        state = "已剔除" if row.get("removed") else "勾选剔除（待确认）" if row.get("ticked") else "建议剔除" if row.get("suggested") else ""
        text = f"{p['contact']} · 坏时间 {row.get('share', 0) * 100:.0f} %" + (f" · {state}" if state else "")
        if p.get("record"):
            g = self._group(self._rec) if self._rec is not None else None
            if g is not None and p["record"] in g.sessions:
                from datetime import datetime, timedelta
                try:
                    at = (datetime.fromisoformat(g.sessions[p["record"]].record.start_local) + timedelta(seconds=p["t"])).strftime("%H:%M:%S")
                except ValueError:
                    at = f"{p['t']:.0f} s"
                text += f" · {p['record']} {at}"
        self._ov_hover = text
        return text

    @pyqtSlot(float, float, result=str)
    def overviewClick(self, x, y):
        """A click on the overview: that contact in focus; in another record, that record is opened; the detail picture goes to that moment."""
        from ..seeg.overview import pick
        p = pick(self._ov_layout, x, y)
        if not p:
            return ""
        rid = p.get("record")
        if rid and (self._rec is None or self._rec.id != rid):
            self.openRequested.emit(rid)  # (the window opens it, so the recording it shows follows)
            if self._rec is None or self._rec.id != rid:
                self.open(rid)
        self.setFocus(p["contact"])
        if rid:
            self.setDetailCentre(float(p["frac"]))
        return p["contact"]

    # ------------------------------------------------------------------ the contact in focus and its time-frequency picture
    @pyqtProperty(str, notify=focusChanged)
    def focus(self):
        return self._focus

    @pyqtProperty("QVariantMap", notify=focusChanged)
    def focusInfo(self):
        """The contact in focus: its place in the table, its numbers and its state (for the panel's header)."""
        if not self._focus or self._rec is None:
            return {}
        rows = self._g("contacts", [])
        i = next((k for k, r in enumerate(rows) if r["name"] == self._focus), -1)
        if i < 0:
            return {}
        r = rows[i]
        sh = next((x for x in self._rec.shafts if x.name == r["shaft"]), None)
        return dict(r, position=i + 1, total=len(rows), shaftPosition=(sh.contacts.index(self._focus) + 1) if sh and self._focus in sh.contacts else 0, shaftSize=len(sh.contacts) if sh else 0)

    @pyqtSlot()
    def ensureFocus(self):
        """When the contact page is shown and no contact is in focus yet: the first one of the table."""
        rows = self._g("contacts", [])
        if not self._focus and rows:
            self.setFocus(rows[0]["name"])

    @pyqtSlot(str)
    def setFocus(self, name):
        if self._rec is None or name not in self._rec.contacts or name == self._focus:
            return
        self._focus = name
        self.focusChanged.emit()  # (not ``changed``: every record's state, the 198 rows of the table and the marks were read again for nothing at every step)
        self._request_tf()

    @pyqtSlot(int)
    def stepFocus(self, delta):
        """The next / previous contact in the table's order (by score or by file order)."""
        names = [r["name"] for r in self._g("contacts", [])]
        if not names:
            return
        i = names.index(self._focus) if self._focus in names else (-1 if delta > 0 else 0)
        self.setFocus(names[(i + delta) % len(names)])

    @pyqtSlot(int)
    def stepShaft(self, delta):
        """The neighbouring contact on the same shaft (A'4 -> A'5 for +1), not beyond the ends."""
        if self._rec is None or not self._focus:
            self.stepFocus(delta)
            return
        sh = next((x for x in self._rec.shafts if self._focus in x.contacts), None)
        if sh is None:
            return
        j = sh.contacts.index(self._focus) + delta
        if 0 <= j < len(sh.contacts):
            self.setFocus(sh.contacts[j])

    @pyqtSlot(str)
    def focusShaft(self, shaft):
        """The first contact of a shaft."""
        if self._rec is None:
            return
        sh = next((x for x in self._rec.shafts if x.name == shaft), None)
        if sh is not None and sh.contacts:
            self.setFocus(sh.contacts[0])

    @pyqtProperty("QVariantList", constant=True)
    def detailSpans(self):
        return list(DETAIL_SPANS)

    @pyqtProperty(str, notify=tfChanged)
    def tfColor(self):
        return self._tf_color

    @pyqtSlot(str)
    def setTfColor(self, mode):
        if mode in ("common", "own") and mode != self._tf_color:
            self._tf_color = mode
            self._request_tf()
            self.changed.emit()

    @pyqtSlot(float)
    def setDetailSpan(self, seconds):
        centre = self._detail[0] + self._detail[1] / 2
        self._detail[1] = float(seconds)
        self._detail[0] = centre - self._detail[1] / 2
        self._clamp_detail()
        self._request_tf()

    @pyqtSlot(float)
    def setDetailCentre(self, frac):
        """A click on the overview: the detail picture is centred on that moment (frac = 0..1 along the record)."""
        if self._rec is None:
            return
        self._detail[0] = frac * self._rec.duration - self._detail[1] / 2
        self._clamp_detail()
        self._request_tf()

    @pyqtSlot(int)
    def shiftDetail(self, direction):
        """Half a window earlier / later."""
        self._detail[0] += direction * self._detail[1] / 2
        self._clamp_detail()
        self._request_tf()

    def _clamp_detail(self) -> None:
        if self._rec is None:
            return
        dur = self._rec.duration
        self._detail[1] = min(self._detail[1], dur)
        self._detail[0] = min(max(self._detail[0], 0.0), max(dur - self._detail[1], 0.0))

    @pyqtProperty("QVariantMap", notify=tfChanged)
    def tfInfo(self):
        return self._tf_info

    @pyqtProperty(str, notify=tfChanged)
    def tfError(self):
        return self._tf_error

    @pyqtProperty(bool, notify=tfChanged)
    def tfBusy(self):
        return self._tf_busy

    @pyqtProperty(str, notify=tfChanged)
    def tfOverSource(self):
        return f"image://seeg/tf_over?{self._tf_info.get('nonce', 0)}"

    @pyqtProperty(str, notify=tfChanged)
    def tfDetailSource(self):
        return f"image://seeg/tf_detail?{self._tf_info.get('nonce', 0)}"

    def _request_tf(self) -> None:
        """Compute the two pictures of the contact in focus on a thread of their own (the newest request wins; the pictures of contacts seen before come from a cache)."""
        self._tf_req += 1
        if self._rec is None or not self._focus:
            self._tf_info, self._tf_busy, self._tf_error = {}, False, ""
            self.tfChanged.emit()
            return
        rec, contact, req = self._rec, self._focus, self._tf_req
        detail, mode, cache, ranges = tuple(self._detail), self._tf_color, self._tf_cache, self._tf_range
        ses = self._ses
        stored = None if ses is None or ses.record.id != rec.id else (ses.record_identity(), ses.cache_dir / "tf_range.json")
        self._tf_busy, self._tf_error = True, ""
        self.tfChanged.emit()
        latest = lambda: req == self._tf_req  # noqa: E731

        def work():
            if not latest():  # a newer request came meanwhile (a drag, a held arrow key): this one is not computed at all
                return dict(req=req, skipped=True)
            try:
                over = cache.get((rec.id, contact))
                if over is None:
                    over = tfm.spectrogram(rec, contact)
                    cache[(rec.id, contact)] = over
                    while len(cache) > 48:
                        cache.popitem(last=False)
                if mode == "common":
                    if rec.id not in ranges:
                        ranges[rec.id] = tfm.stored_common_range(rec, *stored) if stored is not None else tfm.common_range(rec)
                    lo, hi = ranges[rec.id]
                else:
                    lo, hi = tfm.colour_range(over.db)
                if not latest():
                    return dict(req=req, skipped=True)
                a, b = detail
                det = tfm.spectrogram(rec, contact, a, a + b, columns=1000)
                return dict(req=req, contact=contact, rec=rec.id, over=over, det=det, lo=lo, hi=hi, start_local=rec.start_local)
            except Exception as e:  # noqa: BLE001 - shown in the panel
                return dict(req=req, error=f"{type(e).__name__}: {e}")

        class _J(QRunnable):
            def run(_self):  # noqa: N805
                self._tf_sig.done.emit(req, work())

        self._tf_pool.start(_J())

    def _on_tf(self, req, res) -> None:
        if req != self._tf_req or res.get("skipped"):
            return  # an older request: a newer one is on its way
        self._tf_busy = False
        if "error" in res:
            self._tf_error, self._tf_info = res["error"], {}
            self.tfChanged.emit()
            return
        over, det, lo, hi = res["over"], res["det"], res["lo"], res["hi"]
        self.images.put("tf_over", np.ascontiguousarray(tfm.render(over, lo, hi, height=160)))
        self.images.put("tf_detail", np.ascontiguousarray(tfm.render(det, lo, hi, height=160)))
        self._tf_info = dict(nonce=req, contact=res["contact"], lo=round(lo, 1), hi=round(hi, 1), fticks=tfm.freq_ticks(over.edges),
                             over=dict(t0=over.t0, t1=over.t1, ticks=self._time_ticks(res["start_local"], over.t0, over.t1)),
                             detail=dict(t0=det.t0, t1=det.t1, ticks=self._time_ticks(res["start_local"], det.t0, det.t1)))
        self.tfChanged.emit()

    @staticmethod
    def _time_ticks(start_local: str, t0: float, t1: float) -> list[dict]:
        """Labelled times on a picture's horizontal axis: position 0..1, the label is the clock time (the record's start + t) when the record has one."""
        try:
            start = datetime.fromisoformat(start_local) if start_local else None
        except ValueError:
            start = None
        span = t1 - t0
        step = next((x for x in TIME_STEPS if span / x <= 8), TIME_STEPS[-1])
        out, t = [], np.ceil(t0 / step) * step
        while t <= t0 + span * 0.96:  # (a label too near the right edge would be cut off)
            if start is not None:
                label = (start + timedelta(seconds=float(t))).strftime("%H:%M:%S" if step < 60 else "%H:%M")
            else:
                label = f"{t:g} s"
            out.append(dict(pos=float((t - t0) / span), label=label))
            t += step
        return out

    @pyqtProperty(str, notify=wallChanged)
    def wallSource(self):
        return f"image://seeg/wall?{self._nonce}"

    @pyqtProperty(str, notify=changed)
    def wallShaft(self):
        return self._wall_shaft

    @pyqtSlot(str)
    def setWallShaft(self, shaft):
        self._wall_shaft = shaft
        self._put_wall()
        self.changed.emit()

    # ------------------------------------------------------------------ export
    @pyqtProperty(str, notify=changed)
    def exportFolder(self):
        return self._export_dir

    @pyqtSlot(str)
    def setExportFolder(self, text):
        self._export_dir = text.strip().strip('"')
        self.changed.emit()

    @pyqtSlot(str)
    def setExportUrl(self, url):
        from PyQt6.QtCore import QUrl
        self.setExportFolder(QUrl(url).toLocalFile() or url)

    @pyqtProperty(str, notify=changed)
    def exportFormat(self):
        return self._export_fmt

    @pyqtSlot(str)
    def setExportFormat(self, f):
        if f in ("edf", "npz"):
            self._export_fmt = f
            self.changed.emit()

    @pyqtProperty("QVariantMap", notify=changed)
    def exportOptions(self):
        return dict(self._export_opts)

    @pyqtSlot(str, bool)
    def setExportOption(self, key, on):
        if key in self._export_opts:
            self._export_opts[key] = bool(on)
            self.changed.emit()

    @pyqtSlot()
    def exportAll(self):
        """Export every record of the folder that has a result."""
        if not self._export_dir:
            self._set_message("先填导出文件夹")
            return
        o, fmt, out, op = dict(self._export_opts), self._export_fmt, Path(self._export_dir), self.operator
        sets = tuple(k for k in ("main", "hfo") if o[k])
        if not sets:
            self._set_message("至少选一个信号集（主频带或 HFO）")
            return
        entries = self.entries()
        self._start("export", "导出…", lambda: export_records(entries, out, fmt, signals=sets, doctor=o["doctor"], masks=o["masks"], stim=o["stim"], operator=op,
                                                               progress=lambda f, m: self._sig.progress.emit(float(f), m), cancelled=lambda: self._flag["cancel"]))
