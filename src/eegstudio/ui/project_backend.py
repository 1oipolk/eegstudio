"""Qt side of the record table (page ①): the records of a project with type and state, a batch run on a worker thread, and "open this record" (which hands the record over to the
other pages through ``open_record``)."""
from __future__ import annotations

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtProperty, pyqtSignal, pyqtSlot

from ..project import Project, batch_process

STATE_TEXT = dict(none="未处理", fresh="已处理", stale="参数已改", error="出错")
LABEL_TEXT = dict(done="审阅完成", some="有人工段", draft="有未完成的人工段", none="—")  # (the person's segments are the final labels; doctor / model labels do not count)
TYPE_FILTERS = {"全部": None, "EEG": "eeg_only", "sEEG文件·头皮导联": "seeg_with_scalp", "仅sEEG（不可处理）": "seeg_only"}


class _Signals(QObject):
    progress = pyqtSignal(float, object)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)


class _Batch(QRunnable):
    def __init__(self, project, kwargs, signals, flag):
        super().__init__()
        self.project, self.kwargs, self.signals, self.flag = project, kwargs, signals, flag

    def run(self):
        try:
            rep = batch_process(self.project, progress=lambda f, r: self.signals.progress.emit(float(f), r), cancelled=lambda: self.flag["cancel"], **self.kwargs)
            self.signals.done.emit(rep)
        except Exception as e:
            self.signals.failed.emit(f"{type(e).__name__}: {e}")


class ProjectBackend(QObject):
    changed = pyqtSignal()
    opened = pyqtSignal(str)  # a record was opened: the window moves to the preprocessing page
    viewRequested = pyqtSignal(str)  # a row was clicked: show this record (on the timeline)

    def __init__(self, project: Project, open_record, current: str = "", jobs: int = 2, start_page: int = 0, switch_workspace=None):
        super().__init__()
        self.project, self._open_record, self._current = project, open_record, current
        self._switch, self._ws_text = switch_workspace, str(project.work_root)
        self._filter = "全部"
        self._busy, self._progress, self._label, self._message = False, 0.0, "", ""
        self._jobs = jobs
        self._start_page = start_page
        self._rows: list[dict] = []
        self._summary = ""
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals()
        self._sig.progress.connect(self._on_progress)
        self._sig.done.connect(self._on_done)
        self._sig.failed.connect(self._on_failed)
        self._flag = {"cancel": False}
        self.refresh()

    # ------------------------------------------------------------------ properties
    @pyqtProperty("QVariantList", notify=changed)
    def rows(self):
        return self._rows

    @pyqtProperty("QStringList", constant=True)
    def typeFilters(self):
        return list(TYPE_FILTERS)

    @pyqtProperty(bool, notify=changed)
    def busy(self):
        return self._busy

    @pyqtProperty(float, notify=changed)
    def progress(self):
        return self._progress

    @pyqtProperty(str, notify=changed)
    def progressLabel(self):
        return self._label

    @pyqtProperty(str, notify=changed)
    def message(self):
        return self._message

    @pyqtProperty(str, notify=changed)
    def current(self):
        return self._current

    @pyqtProperty(str, notify=changed)
    def workspace(self):
        return self._ws_text

    @pyqtSlot(str)
    def setWorkspaceText(self, text):
        self._ws_text = text.strip().strip('"')
        self.changed.emit()

    @pyqtSlot(str)
    def setWorkspaceUrl(self, url):
        from PyQt6.QtCore import QUrl
        self._ws_text = QUrl(url).toLocalFile() or url
        self.changed.emit()
        self.switchWorkspace()

    @pyqtSlot()
    def openSeegWindow(self):
        """The sEEG branch is its own window (own records, parameters, results): started as a separate process on the same work folder."""
        import subprocess
        import sys
        try:
            subprocess.Popen([sys.executable, "-m", "eegstudio.cli", "seeg-app", "--work", str(self.project.work_root)], cwd=str(self.project.work_root))
            self._message = "已打开 sEEG 窗口（另一个窗口，用同一个工作文件夹；sEEG 记录在 records_seeg 里）"
        except OSError as e:
            self._message = f"打不开 sEEG 窗口：{type(e).__name__}: {e}"
        self.changed.emit()

    @pyqtSlot()
    def switchWorkspace(self):
        """Open (or create) the work folder in the text field: its records, results and labels replace the current ones."""
        if self._busy:
            self._message = "批量处理还在进行，先等它结束或取消"
            self.changed.emit()
            return
        if not self._ws_text or self._switch is None:
            return
        try:
            self.project = self._switch(self._ws_text)
        except Exception as e:
            self._message = f"打开工作文件夹失败：{type(e).__name__}: {e}"
            self.changed.emit()
            return
        self._ws_text = str(self.project.work_root)  # (the open record is set by the application: the first record of the folder, or none)
        self._message = f"已打开工作文件夹，{len(self.project.entries(refresh=True))} 条记录"
        self.refresh()

    @pyqtProperty(bool, notify=changed)
    def hasRecord(self):
        return bool(self._current)

    @pyqtProperty(str, notify=changed)
    def summary(self):
        return self._summary

    @pyqtProperty(int, constant=True)
    def startPage(self):
        return self._start_page

    @pyqtProperty(int, notify=changed)
    def jobs(self):
        return self._jobs

    # ------------------------------------------------------------------ table
    @pyqtSlot()
    def refresh(self):
        try:
            rows = []
            for r in self.project.table(TYPE_FILTERS[self._filter]):
                lab = "done" if r["review"] else "some" if r["finals"] else "draft" if r.get("unfinished") else "none"
                notes = []
                if not r["processable"]:
                    notes.append("没有头皮导联，无法处理")
                elif not r["hasA1A2"]:
                    notes.append("无 A1/A2")
                if r.get("error"):
                    notes.append("上次失败：" + r["error"][:60])
                rows.append(dict(r, stateText=STATE_TEXT.get(r["state"], r["state"]), labelText=LABEL_TEXT[lab] + (f"（{r['finals']} 段）" if r["finals"] else ""), note="；".join(notes),
                                 current=r["id"] == self._current, fsText=f"{r['fs']:g} Hz"))
            self._rows = rows
            allrows = self.project.table() if self._filter != "全部" else rows
            by: dict[str, int] = {}
            for r in allrows:
                by[r["typeName"]] = by.get(r["typeName"], 0) + 1
            todo = sum(1 for r in allrows if r["processable"] and r["state"] != "fresh")
            hours = sum(r["hours"] for r in allrows if r["processable"])
            self._summary = "，".join(f"{k} {v}" for k, v in by.items()) + f" · 共 {hours:.1f} 小时 · 待处理 {todo}"
        except Exception as e:  # pragma: no cover - defensive
            self._message = f"读取记录失败：{type(e).__name__}: {e}"
        self.changed.emit()

    @pyqtSlot(str)
    def setTypeFilter(self, name):
        if name in TYPE_FILTERS:
            self._filter = name
            self.refresh()

    @pyqtSlot(int)
    def setJobs(self, n):
        self._jobs = max(1, min(int(n), 8))
        self.changed.emit()

    # ------------------------------------------------------------------ open
    def set_current(self, rid: str) -> None:
        """The open record changed without the page being asked (back from the timeline): mark it in the table, stay on the page."""
        self._current = rid
        self.refresh()

    @pyqtSlot(str)
    def showRecord(self, rid):
        self.viewRequested.emit(rid)

    @pyqtSlot(str)
    def openRecord(self, rid):
        try:
            self._open_record(rid)
        except Exception as e:
            self._message = f"打开失败：{type(e).__name__}: {e}"
            self.changed.emit()
            return
        self._current = rid
        self._message = f"已打开 {rid}"
        self.refresh()
        self.opened.emit(rid)

    # ------------------------------------------------------------------ batch
    def _start(self, **kw):
        if self._busy:
            return
        self._busy, self._progress, self._label, self._message = True, 0.0, "开始…", ""
        self._flag["cancel"] = False
        self.changed.emit()
        self._pool.start(_Batch(self.project, dict(jobs=self._jobs, **kw), self._sig, self._flag))

    @pyqtSlot()
    def batchTodo(self):
        """Every processable record of the shown type that has no fresh result."""
        self._start(record_type=TYPE_FILTERS[self._filter] if TYPE_FILTERS[self._filter] in ("eeg_only", "seeg_with_scalp") else None)

    @pyqtSlot(str)
    def batchOne(self, rid):
        self._start(ids=[rid], force=True)

    @pyqtSlot()
    def cancel(self):
        self._flag["cancel"] = True
        self._label = "正在取消…（正在处理的记录会放弃，已完成的保留）"
        self.changed.emit()

    def _on_progress(self, f, r):
        self._progress = f
        self._label = f"{r['id']}：" + (f"出错 {r['error'][:50]}" if r.get("error") else r.get("skipped") or f"{r.get('seconds', 0):.0f} s")
        self.refresh()

    def _on_done(self, rep):
        self._busy = False
        s = rep["summary"]
        self._message = f"批量完成：处理 {s['processed']}，跳过 {s['skipped']}，失败 {s['failed']}（报告 batch_report.json）。处理后的记录有检查项等待确认。"
        self.refresh()

    def _on_failed(self, msg):
        self._busy = False
        self._message = "批量失败：" + msg
        self.refresh()

    def wait_idle(self, timeout_ms: int = 3600000) -> bool:
        return self._pool.waitForDone(timeout_ms)
