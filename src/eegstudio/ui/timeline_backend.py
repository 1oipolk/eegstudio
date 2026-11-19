"""Qt side of the timeline: loads all records of the current patient on a worker thread (progress, cancel), keeps the list of marks of every record
(clock time, record, category) with a text filter, and hands the finished state to the window. Building and applying the state are callbacks of the
application (they need the project and the other backends)."""
from __future__ import annotations

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtProperty, pyqtSignal, pyqtSlot

from ..viewer_core.timeline import Timeline


class _Signals(QObject):
    progress = pyqtSignal(float, str)
    done = pyqtSignal(object)
    failed = pyqtSignal(str)
    cancelled = pyqtSignal()


class _Build(QRunnable):
    def __init__(self, build, signals, flag):
        super().__init__()
        self.build, self.signals, self.flag = build, signals, flag

    def run(self):
        try:
            res = self.build(lambda f, label: self.signals.progress.emit(float(f), label), lambda: self.flag["cancel"])
            self.signals.done.emit(res)
        except InterruptedError:
            self.signals.cancelled.emit()
        except Exception as e:  # shown on the page
            self.signals.failed.emit(f"{type(e).__name__}: {e}")


def clock_label(tl: Timeline, t: float) -> str:
    """"MM-DD HH:MM:SS" of a timeline time (empty without a clock)."""
    d = tl.clock(t)
    return "" if d is None else d.strftime("%m-%d %H:%M:%S")


class TimelineBackend(QObject):
    changed = pyqtSignal()
    progressChanged = pyqtSignal()

    def __init__(self, viewer, build, apply, leave, current):
        """``build(progress, cancelled)`` -> state dict (worker thread); ``apply(state)`` shows it (main thread); ``leave(rid, record_t, mark)`` goes back to a record;
        ``current()`` -> id of the open record."""
        super().__init__()
        self.viewer, self._build, self._apply, self._leave, self._current = viewer, build, apply, leave, current
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(1)
        self._sig = _Signals()
        self._sig.progress.connect(self._on_progress)
        self._sig.done.connect(self._on_done)
        self._sig.failed.connect(self._on_failed)
        self._sig.cancelled.connect(self._on_cancelled)
        self._flag = {"cancel": False}
        self._busy = False
        self._progress, self._label, self._message = 0.0, "", ""
        self._marks: list[dict] = []
        self._records: list[dict] = []
        self._search, self._important = "", False
        self._again = False
        self._gen = 0  # bumped when the person goes elsewhere (opens a record): a build that was already running must not take the viewer back
        self._started_gen = 0
        self._timeline: Timeline | None = None

    # ------------------------------------------------------------------ properties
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

    @pyqtProperty("QVariantList", notify=changed)
    def records(self):
        return self._records

    @pyqtProperty(str, notify=changed)
    def search(self):
        return self._search

    @pyqtProperty(bool, notify=changed)
    def onlyImportant(self):
        return self._important

    @pyqtProperty(int, notify=changed)
    def markTotal(self):
        return len(self._marks)

    @pyqtProperty("QVariantList", notify=changed)
    def marks(self):
        """The marks of every record in time order (filtered). The list is long on a long recording: only the first rows that fit the filter are given."""
        needle = self._search.strip().lower()
        out = []
        for m in self._marks:
            if self._important and m["category"] not in ("onset", "end", "start", "clinical", "final"):
                continue
            if needle and needle not in m["text"].lower() and needle not in m["categoryName"].lower() and needle not in m["record"].lower() and needle not in m["clock"]:
                continue
            out.append(m)
            if len(out) >= 800:
                break
        return out

    # ------------------------------------------------------------------ slots
    @pyqtSlot()
    def enter(self):
        if self.viewer.scope == "timeline":
            return
        self.refresh()

    @pyqtSlot()
    def refresh(self):
        """(Re)build the timeline state now (a different stage of the work, or new results). While one is being built, one more is queued."""
        if self._busy:
            self._again = True
            return
        self._busy, self._progress, self._label, self._message = True, 0.0, "开始载入", ""
        self._again = False
        self._started_gen = self._gen
        self._flag["cancel"] = False
        self.changed.emit()
        self._pool.start(_Build(self._build, self._sig, self._flag))

    @pyqtSlot()
    def cancel(self):
        self._flag["cancel"] = True
        self._label = "正在取消…"
        self.progressChanged.emit()

    @pyqtSlot()
    def leaveToRecord(self):
        """Back to one record: the one under the middle of the window, at that moment."""
        if self.viewer.scope == "timeline":
            self._leave(None, None, "")

    @pyqtSlot(str)
    def openMark(self, mark_id):
        self.viewer.pickMark(mark_id)

    @pyqtSlot(str)
    def jumpMark(self, mark_id):
        m = next((m for m in self._marks if m["id"] == mark_id), None)
        if m is not None:
            self.viewer.jumpToTime(m["time"])

    @pyqtSlot(str)
    def setSearch(self, text):
        self._search = text
        self.changed.emit()

    @pyqtSlot(bool)
    def setOnlyImportant(self, on):
        self._important = bool(on)
        self.changed.emit()

    # ------------------------------------------------------------------ results
    def _on_progress(self, f, label):
        self._progress, self._label = f, label
        self.progressChanged.emit()

    def invalidate(self) -> None:
        """The person went somewhere else (another record is open): a timeline being built now is not wanted any more."""
        self._gen += 1

    def _on_done(self, res):
        self._busy = False
        if self._started_gen != self._gen:  # built for a state that is gone
            self.changed.emit()
            if self._again:
                self.refresh()
            return
        try:
            tl = res["timeline"]
            self._timeline = tl
            self._marks = [dict(m, clock=clock_label(tl, m["time"]), timeText=clock_label(tl, m["time"])[6:] or f"{m['local']:.0f} s") for m in res["marks"]]
            self._records = [dict(id=s.id, clock=(s.start or "无时钟").replace("T", " "), seconds=s.duration, minutes=round(s.duration / 60, 1), offset=s.offset) for s in tl.segments]
            self._apply(res)
            note = f"，{len(res['skipped'])} 个记录读不了（{'；'.join(i for i, _ in res['skipped'])}）" if res["skipped"] else ""
            over = f"。注意：{len(tl.overlaps)} 处记录在时间上重叠（照顺序排开）" if tl.overlaps else ""
            self._message = f"时间线：{len(tl.segments)} 个记录{note}，共 {tl.total / 3600:.2f} 小时（记录之间的间隔最多画 30 秒宽）{over}"
        except Exception as e:  # never raise inside a slot
            import traceback
            traceback.print_exc()
            self._message = f"时间线载入失败：{type(e).__name__}: {e}"
        self.changed.emit()
        if self._again:
            self.refresh()

    def _on_failed(self, msg):
        self._busy = False
        self._message = msg
        self.changed.emit()

    def _on_cancelled(self):
        self._busy = False
        self._message = "已取消"
        self.changed.emit()
        if self._again:
            self.refresh()

    def clear(self) -> None:
        """Another record or workspace is open: the timeline of the old one is gone."""
        self.invalidate()
        self._marks, self._records, self._timeline = [], [], None
        self._message = ""
        self.changed.emit()

    def wait_idle(self, timeout_ms: int = 600000) -> bool:
        return self._pool.waitForDone(timeout_ms)
