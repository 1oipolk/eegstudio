"""Qt side of the export page (④): the records with their state, the stage (the final result, or the raw signal as imported), the format (EDF+ / NPZ) and what goes
with the signal, the export on a worker thread."""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, QUrl, pyqtProperty, pyqtSignal, pyqtSlot

from ..export import ExportCancelled, export_records

PROCESSABLE = ("eeg_only", "seeg_with_scalp")
STATUS_TEXT = dict(seizure="有发作", none="无发作（已审阅）", unknown="未知（未审阅完）")
STATE_TEXT = dict(fresh="已处理", stale="结果已过期", none="未处理", error="出错")


class _Signals(QObject):
    progress = pyqtSignal(float, str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()


class _Job(QRunnable):
    def __init__(self, fn, signals, flag):
        super().__init__()
        self.fn, self.signals, self.flag = fn, signals, flag

    def run(self):
        try:
            self.signals.done.emit(self.fn(lambda f, m: self.signals.progress.emit(float(f), m), lambda: self.flag["cancel"]))
        except ExportCancelled:
            self.signals.cancelled.emit()
        except Exception as e:
            self.signals.failed.emit(f"{type(e).__name__}: {e}")


class ExportBackend(QObject):
    changed = pyqtSignal()
    progressChanged = pyqtSignal()

    def __init__(self, project, make_store, operator: str = ""):
        super().__init__()
        self.project, self.make_store = project, make_store
        self.operator = operator
        self._folder = str(Path(project.work_root) / "export")
        self._format, self._doctor, self._model, self._masks = "edf", True, True, True
        self._stage = "final"  # final: the processed result; raw: the signal as the import extracted it (no result needed)
        self._channels: list[str] = []  # the rows to write (empty: all of them)
        self._row_names: dict[str, list[str]] = {}  # record id -> the rows of its stored result (read when the page is refreshed, never in a getter)
        self._raw_names: dict[str, list[str]] = {}  # record id -> the rows of the record itself (those with a gain: what a raw export writes)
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

    def rebind(self, project) -> None:
        self.project = project
        self._folder = str(Path(project.work_root) / "export")
        self._picked.clear()
        self.refresh()

    # ------------------------------------------------------------------ the records and their state
    @pyqtSlot()
    def refresh(self):
        rows = []
        try:
            from ..ingest.scalp_record import ScalpRecord
            for e in self.project.entries():
                if e.record_type not in PROCESSABLE:
                    continue
                rec = ScalpRecord(e.path)
                session = self.project.open_session(e.id, rec)
                state = session.state()
                self._row_names[e.id] = self._result_rows(session) if session.has_result() else []
                self._raw_names[e.id] = [c["name"] for c in rec.channels if c.get("uv_per_count")]
                store = self.make_store(rec, self.project.work_dir(e.id) / "labels")
                finals = store.finals()
                rows.append(dict(id=e.id, clock=e.start_local[5:16].replace("T", " "), hours=round(e.hours, 1), state=state, stateText=STATE_TEXT.get(state, state),
                                 hasResult=session.has_result(), finals=len(finals), status=store.seizure_status(), statusText=STATUS_TEXT.get(store.seizure_status(), ""),
                                 unfinished=len(store.unfinished())))
        except Exception as ex:  # never raise from a slot
            self._message = f"读取记录失败：{type(ex).__name__}: {ex}"
        self._rows = rows
        if not self._picked:
            self._picked = {r["id"] for r in rows if self._can(r)}
        self.changed.emit()

    def _can(self, row: dict) -> bool:
        """A record can be exported at this stage: the final stage needs a result, the raw stage only the record."""
        return self._stage == "raw" or row["hasResult"]

    @pyqtProperty("QVariantList", notify=changed)
    def rows(self):
        return [dict(r, canExport=self._can(r), picked=r["id"] in self._picked and self._can(r)) for r in self._rows]

    @pyqtSlot(str, bool)
    def setPicked(self, rid, on):
        (self._picked.add if on else self._picked.discard)(rid)
        self.changed.emit()

    @pyqtSlot(bool)
    def pickAll(self, on):
        self._picked = {r["id"] for r in self._rows if self._can(r)} if on else set()
        self.changed.emit()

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

    @pyqtProperty(str, notify=changed)
    def stage(self):
        return self._stage

    @pyqtSlot(str)
    def setStage(self, stage):
        """final | raw. The rows differ between the two (the result's rows, or the record's own), so the channel choice starts again from "all"."""
        if stage in ("final", "raw") and stage != self._stage:
            self._stage = stage
            self._channels = []
            self._picked = {r["id"] for r in self._rows if self._can(r)}  # (as on opening the page: every record that can go at this stage)
            self.changed.emit()

    @pyqtProperty(str, notify=changed)
    def format(self):
        return self._format

    @pyqtSlot(str)
    def setFormat(self, fmt):
        if fmt in ("edf", "npz"):
            self._format = fmt
            self.changed.emit()

    @staticmethod
    def _result_rows(session) -> list[str]:
        try:
            import json
            from ..pipeline.montage import output_names
            f = json.loads((session.result_dir / "fitted.json").read_text(encoding="utf-8"))
            return list(f.get("output_names") or output_names(f["config"], f["names"]))
        except (OSError, ValueError, KeyError):
            return []

    def _options(self) -> list[str]:
        """The rows the picked records have (the first one's order, then the others')."""
        out: list[str] = []
        names = self._raw_names if self._stage == "raw" else self._row_names
        for r in self._rows:
            if r["id"] in self._picked and self._can(r):
                out += [n for n in names.get(r["id"], []) if n not in out]
        return out

    @pyqtProperty("QVariantList", notify=changed)
    def channelState(self):
        """One button per row: ``on`` = it is written (all of them are when nothing was chosen)."""
        chosen = {c.upper() for c in self._channels}
        return [dict(name=n, on=not chosen or n.upper() in chosen) for n in self._options()]

    @pyqtSlot(str)
    def toggleChannel(self, name):
        """A click on a button: leave this row out of the export, or put it back (all of them on again means "all": the list is empty)."""
        options = self._options()
        on = [n for n in options if not self._channels or n.upper() in {c.upper() for c in self._channels}]
        on = [n for n in on if n != name] if name in on else on + [name]
        on = [n for n in options if n in on]
        self._channels = [] if len(on) == len(options) else on
        self.changed.emit()

    @pyqtSlot()
    def allChannels(self):
        self._channels = []
        self.changed.emit()

    @pyqtProperty(str, notify=changed)
    def channels(self):
        """The rows to write, as text (empty: all of them)."""
        return ", ".join(self._channels)

    @pyqtSlot(str)
    def setChannels(self, text):
        from ..pipeline.cards import parse_channels
        try:
            self._channels = parse_channels(text)
            self._message = ""
        except ValueError as e:
            self._message = str(e)
        self.changed.emit()

    @pyqtProperty("QVariantMap", notify=changed)
    def options(self):
        return dict(doctor=self._doctor, model=self._model, masks=self._masks)

    @pyqtSlot(str, bool)
    def setOption(self, name, on):
        if name in ("doctor", "model", "masks"):
            setattr(self, "_" + name, bool(on))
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
        ids = [r["id"] for r in self._rows if r["id"] in self._picked and self._can(r)]
        if not ids:
            self._message = "没有选中可导出的记录" + ("" if self._stage == "raw" else "（最终结果只有处理过的记录才有；原始信号可以选“格式转换后”）")
            self.changed.emit()
            return
        if not self._folder:
            self._message = "请先选导出文件夹"
            self.changed.emit()
            return
        project, folder, fmt, opts, op, ms = self.project, self._folder, self._format, (self._doctor, self._model, self._masks), self.operator, self.make_store
        chans, stage = list(self._channels), self._stage
        self._busy, self._progress, self._label, self._message = True, 0.0, "开始导出", ""
        self._flag["cancel"] = False
        self.changed.emit()
        self._pool.start(_Job(lambda progress, cancelled: export_records(project, ids, folder, fmt, doctor=opts[0], model=opts[1], masks=opts[2], operator=op,
                                                                         progress=progress, cancelled=cancelled, make_store=ms, channels=chans, stage=stage),
                             self._sig, self._flag))

    @pyqtSlot()
    def cancel(self):
        self._flag["cancel"] = True

    def _on_progress(self, f, label):
        self._progress, self._label = f, label
        self.progressChanged.emit()

    def _on_done(self, summary):
        self._busy = False
        n = len(summary["records"])
        mb = sum(r["bytes"] for r in summary["records"]) / 2 ** 20
        stale = [r["id"] for r in summary["records"] if r.get("result_state", "fresh") != "fresh"]
        raw = summary.get("stage") == "raw"
        unknown = sum(1 for r in summary["records"] if r["seizure_status"] == "unknown")
        self._message = (f"已导出 {n} 个记录（{'格式转换后的原始信号，' if raw else ''}{'EDF+' if summary['file_format'] == 'edf' else 'NPZ'}，{mb:.0f} MB）到 {self._folder}，另有 labels.csv 和 export.json"
                         + (f"；只写了 {len(self._channels)} 个选定的通道" if self._channels else "")
                         + (f"；{len(summary['skipped'])} 个记录没导出：{summary['skipped'][0]['reason']}" if summary["skipped"] else "")
                         + (f"；{len(stale)} 个记录的结果已过期（按旧参数）" if stale else "") + (f"；{unknown} 个记录还没审阅完（状态“未知”）" if unknown else ""))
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
