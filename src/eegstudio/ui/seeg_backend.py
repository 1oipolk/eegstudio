"""Qt side of the sEEG branch's own pages (records and contacts, processing, export): one workspace of sEEG records and the session of the open record.

The pages: ① records (the extracted sEEG records of the work folder; extraction itself is on the common import page, which has the branch switch), ② contacts and
processing (the aids for judging contacts, removing contacts for the whole record, the main band, the reference, the HFO band, run), ③ the viewer (the generic viewer, bound
by ``seeg_app``), ④ export. Every decision is the person's (a name is needed); nothing here judges a contact by itself.
"""
from __future__ import annotations

import gc
from pathlib import Path

import numpy as np
from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtProperty, pyqtSignal, pyqtSlot

from ..seeg import montage as mt
from ..seeg.export import export_records
from ..seeg.process import HFO_PRESETS, ProcessParams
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


STATE_NAMES = {"none": "没有", "fresh": "最新", "stale": "已过期"}
PRESET_NAMES = {"ripple": "涟波 80–240 Hz", "fast_ripple": "快涟波 250–490 Hz", "custom": "自定义"}


class SeegBackend(QObject):
    changed = pyqtSignal()
    operatorNeeded = pyqtSignal()
    aboutToProcess = pyqtSignal()  # the viewer must let go of the stored result first (Windows cannot replace files that are mapped)
    resultReady = pyqtSignal()
    recordOpened = pyqtSignal(str)
    wallChanged = pyqtSignal()

    def __init__(self, records_dir: str | Path, work_root: str | Path, operator: str = ""):
        super().__init__()
        self.records_dir, self.work_root = Path(records_dir), Path(work_root)
        self.operator = operator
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
        first = next(iter(list_records(self.records_dir)), None)
        if first is not None:
            self.open(first.name)
        else:
            self._refresh()

    # ------------------------------------------------------------------ records
    def _dirs(self) -> list[Path]:
        return list_records(self.records_dir)

    def entries(self) -> list[tuple[SeegRecord, SeegSession]]:
        return [(r, SeegSession(r, self.work_root / "seeg" / r.id, self.operator)) for r in (SeegRecord(d) for d in self._dirs())]

    @pyqtSlot(str)
    def open(self, rid: str) -> None:
        d = self.records_dir / rid
        if not (d / "done.json").exists():
            self._set_message(f"没有这个记录：{rid}")
            return
        if self._rec is not None:
            self._rec.close()
        self._rec = SeegRecord(d)
        self._ses = SeegSession(self._rec, self.work_root / "seeg" / rid, self.operator)
        self._selected = []
        self._wall_shaft = ""
        self._message = ""
        self._put_wall()
        self._refresh()
        self.recordOpened.emit(rid)
        self.changed.emit()

    @property
    def session(self) -> SeegSession | None:
        return self._ses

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
            for d in self._dirs():
                r = SeegRecord(d)
                s = SeegSession(r, self.work_root / "seeg" / r.id)
                recs.append(dict(id=r.id, start=r.start_local.replace("T", " ")[:16], hours=round(r.duration / 3600, 2), fs=f"{r.fs:g} Hz", contacts=len(r.contacts), shafts=len(r.shafts),
                                 stim=r.meta.get("stim", {}).get("total", 0), quality=s.quality_state(), qualityName=STATE_NAMES[s.quality_state()], result=s.result_state(),
                                 resultName=STATE_NAMES[s.result_state()], removed=len(s.removed), current=self._rec is not None and r.id == self._rec.id, patient=r.meta.get("patient_key", "")[:6]))
                r.close()
            rows, shafts = [], []
            if self._rec is not None and self._ses is not None:
                q = self._ses.quality() if self._ses.quality_state() != "none" else None
                table = {t["contact"]: t for t in q.table("name")} if q is not None else {}
                order = [t["contact"] for t in q.table("score")] if (q is not None and self._sort == "score") else self._rec.contacts
                shafts = [s.name for s in self._rec.shafts]
                for c in order:
                    t = table.get(c)
                    removed = self._ses.removal_info(c)
                    rows.append(dict(name=c, shaft=c.split("'")[0], selected=c in self._selected, removed=removed is not None, removedBy=removed["by"] if removed else "",
                                     score=t["score"] if t else 0, flagged=", ".join(t["persistent"] + t["hard"]) if t else "",
                                     std=round(t["m_std"], 1) if t else None, nbcorr=round(t["m_nbcorr"], 2) if t and t["m_nbcorr"] == t["m_nbcorr"] else None,
                                     line50=round(t["m_line50"], 1) if t and t["m_line50"] == t["m_line50"] else None, slope=round(t["m_slope"], 2) if t and t["m_slope"] == t["m_slope"] else None,
                                     rail=round(q.rows[c]["hard"]["rail"] * 100, 2) if q else None, flat=round(q.rows[c]["hard"]["flat"] * 100, 2) if q else None))
            self._snap = dict(records=recs, contacts=rows, shafts=shafts)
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
        return (f"{len(info['rows'])} 行 · {info['montage']} · 主频带 {info['main']['band'][0] or 0:g}–{info['main']['band'][1]:g} Hz，{info['main']['fs']:g} Hz"
                + (f" · HFO {h['passband'][0]:g}–{h['passband'][1]:g} Hz，{h['out_fs']:g} Hz（保留延迟 {h['delay_s'] * 1000:.0f} ms 已校正，回顾性）" if h else "") +
                (f" · 已去掉 {len(info['left_out'])} 个触点" if info["left_out"] else ""))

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
        self._changed()

    @pyqtSlot(str)
    def selectShaft(self, shaft):
        if self._rec is None:
            return
        mine = [c for c in self._rec.contacts if c.split("'")[0] == shaft]
        self._selected = [] if all(c in self._selected for c in mine) and mine else [c for c in self._rec.contacts if c in self._selected or c in mine]
        self._changed()

    @pyqtSlot()
    def clearSelection(self):
        self._selected = []
        self._changed()

    @pyqtProperty("QStringList", notify=changed)
    def selected(self):
        return list(self._selected)

    def _decide(self, fn, verb: str) -> None:
        if self._ses is None or not self._selected:
            self._changed("先在触点表里选触点")
            return
        self._ses.operator = self.operator
        try:
            done = fn(list(self._selected))
        except DecisionError as e:
            if "操作者" in str(e):
                self.operatorNeeded.emit()
            self._changed(f"不能{verb}：{e}")
            return
        self._selected = []
        self._changed(f"已{verb} {len(done)} 个触点（整段记录）：{', '.join(done[:8])}" + (" …" if len(done) > 8 else "") + "；处理结果因此已过期，重新处理后生效" if done else f"这些触点已经{verb}过了")

    @pyqtSlot()
    def removeSelected(self):
        """Take the selected contacts out of the record for good (a person's decision; the whole record)."""
        self._decide(lambda c: self._ses.remove(c, "from the contact table"), "去掉")

    @pyqtSlot()
    def restoreSelected(self):
        self._decide(lambda c: self._ses.restore(c), "恢复")

    # ------------------------------------------------------------------ parameters
    def _p(self) -> ProcessParams:
        return self._ses.params if self._ses else ProcessParams()

    @pyqtProperty("QVariantMap", notify=changed)
    def params(self):
        p = self._p()
        return dict(highpass=p.highpass_hz or 0.0, highpassOn=p.highpass_hz is not None, lowpass=p.lowpass_hz, outFs=p.out_fs, notchOn=p.notch_hz is not None, notchHz=p.notch_hz or 50.0,
                    notchHarmonics=p.notch_harmonics, montageKind=p.montage.kind, montageScope=p.montage.scope, montageManual=bool(p.montage.pairs is not None or p.montage.groups),
                    hfoOn=p.hfo_enabled, hfoPreset=p.hfo_preset, hfoLo=(p.hfo_band or (100.0, 200.0))[0], hfoHi=(p.hfo_band or (100.0, 200.0))[1], hfoOutFs=p.hfo_out_fs,
                    montageLabel=p.montage.label())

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
        self._ses.set_montage(mt.toggle_pair(self._ses.params.montage if self._ses.params.montage.kind == "bipolar" else mt.MontageSpec("bipolar"), a, b, self._rec.shafts, self._ses.removed))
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
        self._ses.set_montage(mt.set_group(spec, self._selected, f"g{self._group_no}", self._rec.contacts, self._rec.shafts))
        n = len(self._selected)
        self._selected = []
        self._changed(f"{n} 个触点已放进一个新的平均组；现在是手动分组")

    @pyqtSlot()
    def ungroupSelected(self):
        if self._ses is None or not self._selected:
            return
        spec = self._ses.params.montage if self._ses.params.montage.kind == "average" else mt.MontageSpec("average", "shaft")
        self._ses.set_montage(mt.set_group(spec, self._selected, None, self._rec.contacts, self._rec.shafts))
        self._selected = []
        self._changed("选中的触点已从平均里去掉（不参与任何平均组）")

    @pyqtSlot()
    def resetMontage(self):
        if self._ses is None:
            return
        m = self._ses.params.montage
        self._ses.set_montage(mt.MontageSpec(m.kind, m.scope))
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
            self._changed("判断触点用的辅助已算好：按分数排序，只是线索，是否去掉由你定")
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
        return self._pool.waitForDone(timeout_ms)

    # ------------------------------------------------------------------ the spectrogram wall
    def _put_wall(self) -> None:
        self._nonce += 1
        q = self._ses.quality() if self._ses is not None and self._ses.quality_state() != "none" else None
        if q is None:
            self.images.put("wall", np.full((1, 1, 3), 225, np.uint8))
        else:
            img, _ = q.wall(self._wall_shaft or None, cell=(150, 44))
            self.images.put("wall", img)
        self.wallChanged.emit()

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
