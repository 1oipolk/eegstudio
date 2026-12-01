"""Qt side of the merged export page (④, the default when a recording has both branches): the recordings with what each branch has and whether the two share a clock, the form of the
export and what goes with the signals, the export on a worker thread (``export_merged.py`` does the work)."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, QThreadPool, QUrl, pyqtProperty, pyqtSignal, pyqtSlot

from ..export_merged import FILE_FORMATS, FORM_TEXT, FORMS, check, export_merged
from .export_backend import _Job, _Signals

FORM_HELP = dict(
    files="每个录制：<id>_eeg.edf、<id>_seeg.edf（HFO、掩码、刺激各一个文件跟在后面）；全部事件在一个 labels.csv；对齐清单在 export.json。",
    folders="eeg/ 和 seeg/ 两个子文件夹各放原来各支线的导出；上面一层是合并的 labels.csv 和 export.json。",
    npz_single="每个录制一个 NPZ：eeg_* 和 seeg_* 的数组并排（信号、通道、采样率、掩码、标签），共用的只写一次；一个 labels.csv。",
    edf_single="每个录制一个多采样率 EDF+（行名 EEG …、sEEG …、HFO …；EDF 每个信号有自己的采样率），事件在注释里；<id>_masks.tsv 有 branch 列。")


class MergedExportBackend(QObject):
    changed = pyqtSignal()
    progressChanged = pyqtSignal()

    def __init__(self, shell):
        super().__init__()
        self.shell = shell
        self._folder = str(Path(shell.project.work_root) / "export_merged")
        self._form, self._fmt = "files", "edf"
        self._opts = dict(doctor=True, model=True, masks=True, stim=True, main=True, hfo=True)
        self._rows: list[dict] = []
        self._picked: set[str] = set()
        self._busy, self._progress, self._label, self._message = False, 0.0, "", ""
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals()
        self._sig.progress.connect(self._on_progress)
        self._sig.done.connect(self._on_done)
        self._sig.failed.connect(self._on_failed)
        self._sig.cancelled.connect(self._on_cancelled)
        self._flag = {"cancel": False}

    def rebind(self) -> None:
        self._folder = str(Path(self.shell.project.work_root) / "export_merged")
        self._picked.clear()
        self.refresh()

    # ------------------------------------------------------------------ the table
    @pyqtSlot()
    def refresh(self):
        try:
            sh = self.shell
            eeg_ok = {r["id"] for r in sh.projects.rows if r.get("state") not in (None, "none") and r.get("processable", True)}
            seeg_ok = {r["id"] for r in sh.seeg.records if r.get("result") not in (None, "none")}
            recs = sh._recs()
            rows = check(recs, eeg_ok, seeg_ok)
            state = {r["id"]: r for r in sh.projects.rows}
            sres = {r["id"]: r for r in sh.seeg.records}
            old = {r["id"] for r in self._rows}
            for r in rows:
                r["clock"] = (r["start"] or "")[5:16].replace("T", " ")
                r["eegStateText"] = state.get(r["id"], {}).get("stateText", "—") if r["eegOn"] else "没开"
                r["seegResultText"] = sres.get(r["id"], {}).get("resultName", "—") if r["seegOn"] else "没开"
            ids = {r["id"] for r in rows if r["canExport"]}
            self._picked = (self._picked & ids) | (ids - old) if old else ids  # (what was picked stays; a recording that appeared is picked)
            self._rows = rows
        except Exception as ex:  # never raise from a slot
            self._message = f"读取记录失败：{type(ex).__name__}: {ex}"
        self.changed.emit()

    @pyqtProperty("QVariantList", notify=changed)
    def rows(self):
        return [dict(r, picked=r["id"] in self._picked) for r in self._rows]

    @pyqtSlot(str, bool)
    def setPicked(self, rid, on):
        (self._picked.add if on else self._picked.discard)(rid)
        self.changed.emit()

    @pyqtSlot(bool)
    def pickAll(self, on):
        self._picked = {r["id"] for r in self._rows if r["canExport"]} if on else set()
        self.changed.emit()

    @pyqtSlot(str)
    def openAligned(self, rid):
        """Look at the alignment with your own eyes: the recording in the aligned view (page ③)."""
        self.shell.openAligned(rid)

    # ------------------------------------------------------------------ options
    @pyqtProperty(str, notify=changed)
    def folder(self):
        return self._folder

    @pyqtSlot(str)
    def setFolder(self, text):
        self._folder = text.strip().strip('"')
        self.changed.emit()

    @pyqtSlot(str)
    def setFolderUrl(self, url):
        self.setFolder(QUrl(url).toLocalFile() or url)

    @pyqtProperty("QVariantList", constant=True)
    def forms(self):
        return [dict(key=k, text=FORM_TEXT[k]) for k in FORMS]

    @pyqtProperty(str, notify=changed)
    def form(self):
        return self._form

    @pyqtProperty(str, notify=changed)
    def formHelp(self):
        return FORM_HELP[self._form]

    @pyqtSlot(str)
    def setForm(self, form):
        if form in FORMS:
            self._form = form
            self.changed.emit()

    @pyqtProperty(str, notify=changed)
    def fileFormat(self):
        return self._fmt

    @pyqtProperty(bool, notify=changed)
    def fileFormatApplies(self):
        return self._form in ("files", "folders")

    @pyqtSlot(str)
    def setFileFormat(self, fmt):
        if fmt in FILE_FORMATS:
            self._fmt = fmt
            self.changed.emit()

    @pyqtProperty("QVariantMap", notify=changed)
    def options(self):
        return dict(self._opts)

    @pyqtSlot(str, bool)
    def setOption(self, name, on):
        if name in self._opts:
            self._opts[name] = bool(on)
            self.changed.emit()

    # ------------------------------------------------------------------ the export
    @pyqtProperty(bool, notify=changed)
    def busy(self):
        return self._busy

    @pyqtProperty(float, notify=progressChanged)
    def progress(self):
        return self._progress

    @pyqtProperty(str, notify=progressChanged)
    def progressLabel(self):
        return self._label

    @pyqtProperty(str, notify=changed)
    def message(self):
        return self._message

    @pyqtSlot()
    def run(self):
        if self._busy:
            return
        ids = [r["id"] for r in self._rows if r["id"] in self._picked and r["canExport"]]
        if not ids:
            self._message = "没有选中可导出的录制（只有处理过的录制能导出）"
            self.changed.emit()
            return
        if not self._folder:
            self._message = "请先选导出文件夹"
            self.changed.emit()
            return
        o = dict(self._opts)
        signals = tuple(k for k in ("main", "hfo") if o[k])
        if not signals:
            self._message = "sEEG 至少选一个信号集（主频带或 HFO）"
            self.changed.emit()
            return
        sh = self.shell
        recordings = {r.id: r for r in sh._recs()}
        seeg_entries = {rec.id: (rec, ses) for rec, ses in sh.seeg.entries()}
        project, make_store, folder, form, fmt, op = sh.project, sh.parts["make_store"], self._folder, self._form, self._fmt, sh.seeg.operator
        self._busy, self._progress, self._label, self._message = True, 0.0, "开始导出", ""
        self._flag["cancel"] = False
        self.changed.emit()
        self._pool.start(_Job(lambda progress, cancelled: export_merged(folder, ids, project=project, make_store=make_store, recordings=recordings, seeg_entries=seeg_entries,
                                                                        form=form, file_format=fmt, doctor=o["doctor"], model=o["model"], masks=o["masks"], stim=o["stim"],
                                                                        signals=signals, operator=op, progress=progress, cancelled=cancelled), self._sig, self._flag))

    @pyqtSlot()
    def cancel(self):
        self._flag["cancel"] = True

    def _on_progress(self, f, label):
        self._progress, self._label = f, label
        self.progressChanged.emit()

    def _on_done(self, summary):
        self._busy = False
        recs = summary["records"]
        both = sum(1 for r in recs if r["shared_clock"])
        one = len(recs) - both
        self._message = (f"已导出 {len(recs)} 个录制（{FORM_TEXT[summary['form']]}）到 {self._folder}：{both} 个两条支线同一时钟"
                         + (f"，{one} 个只有一条支线或时钟不能保证一致" if one else "") + "；另有 labels.csv 和 export.json（里面有每个录制的对齐清单）"
                         + (f"；{len(summary['skipped'])} 项没导出：{summary['skipped'][0]['reason']}" if summary["skipped"] else ""))
        self.changed.emit()

    def _on_failed(self, msg):
        self._busy = False
        self._message = "导出失败：" + msg
        self.changed.emit()

    def _on_cancelled(self):
        self._busy = False
        self._message = "已取消（已经写好的文件留在文件夹里）"
        self.changed.emit()

    def wait_idle(self, timeout_ms: int = 600000) -> bool:
        return self._pool.waitForDone(timeout_ms)
