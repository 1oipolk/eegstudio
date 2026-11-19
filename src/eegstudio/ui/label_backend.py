"""Qt side of labelling and adjudication: the queue, the inspector for one candidate, tracks drawn in the viewer, project switches (blind mode, review complete,
model auto decision), the audit view, and detector scans on a worker thread.

Property getters read snapshots and never raise (an exception inside a getter read from QML terminates the process); every slot that can be refused by the
rules catches ``LabelError`` and puts the reason into ``message``.
"""
from __future__ import annotations

import json
from pathlib import Path

from PyQt6.QtCore import QObject, QRunnable, QThreadPool, pyqtProperty, pyqtSignal, pyqtSlot

from .viewer_backend import record_only
from ..detectors import registry
from ..detectors.scan import load_cached
from ..labels.store import LabelError, LabelStore
from ..viewer_core.viewmodel import END_COLOR, LANES, START_COLOR, TRACK_COLORS, TRACK_NAMES, LabelItem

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
        raise LabelError(f"时间格式不对：{text}（用 时:分:秒.秒 或 秒）") from None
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


class LabelBackend(QObject):
    changed = pyqtSignal()

    def __init__(self, viewer, store: LabelStore, record_path: str = "", record_kind: str = "scalp", masks_path: str | None = None, cache_dir: str | Path = ".", operator: str = ""):
        super().__init__()
        self.viewer, self.store = viewer, store
        self.record_path, self.record_kind, self.masks_path = record_path, record_kind, masks_path
        self.cache_dir = Path(cache_dir)
        self.store.operator = operator
        self._selected: str = ""  # what the inspector shows (a candidate, a final event, or a plain doctor mark)
        self._line: str = ""  # the doctor mark that was clicked (highlighted in the list and on the waveform)
        self._only_view, self._search = False, ""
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
        self._all_filter = "全部"
        self._detector, self._threshold, self._min_channels = "EventNet", 0.44, 0
        self._scan = None  # (detector name, ScanResult)
        self._restore_scan()
        self._refresh()

    def rebind(self, store: LabelStore, record_path: str, masks_path: str | None, cache_dir) -> None:
        """Another record: its labels, its detector cache and masks."""
        operator = self.store.operator
        self.store, self.record_path, self.masks_path, self.cache_dir = store, record_path, masks_path, Path(cache_dir)
        self.store.operator = operator
        self._selected, self._line, self._message = "", "", ""
        self._scan = None
        self._restore_scan()
        self._refresh()
        self.changed.emit()

    # ------------------------------------------------------------------ snapshot
    def _refresh(self) -> None:
        try:
            st = self.store
            q = st.queue(TRACK_FILTERS[self._filter], self._sort, include_judged=False)
            items = st.track_items()
            cand = st.candidate_items() + st.final_items()
            sel = next((i for i in cand if i["id"] == self._selected), None) or next((i for i in items if i["id"] == self._selected), None)
            self._snap = dict(
                queue=[self._row(i) for i in q], selected=self._row(sel) if sel else {}, pending=len(st.pending()), status=SEIZURE_TEXT[st.seizure_status()],
                finals=[self._row(i) for i in items if i["track"] == "final"], audit=[dict(at=e["at"][11:19], who=e["operator"], text=e["summary"] or e["action"], blind=not e["model_visible"])
                                                                                      for e in reversed(st.audit()[-40:])],
                review=st.review_complete, blind=st.blind, auto=dict(st.model_auto), can_undo=st.can_undo, can_redo=st.can_redo,
                categories=st.categories(), lines_all=st.line_items(), auto_all=st.auto_items(), table_all=st.all_items())
            self._sync_viewer(items)
            self._lines()
        except Exception as e:  # pragma: no cover - defensive: never raise from a getter's data path
            self._message = f"刷新失败：{type(e).__name__}: {e}"

    def _lines(self) -> None:
        """The doctor list: visible categories, optionally only the marks inside the left pane's view, optionally filtered by text."""
        vp = self.viewer.vm.vp(0)
        needle = self._search.strip().lower()
        rows = []
        for i in self._snap.get("lines_all", []):
            if self._only_view and not (vp.t0 <= i["start"] <= vp.t1):
                continue
            if needle and needle not in i["text"].lower() and needle not in i["categoryName"].lower():
                continue
            rows.append(dict(self._row(i), selected=i["id"] == self._line))
        self._snap["lines"] = rows
        self._snap["line_index"] = next((k for k, r in enumerate(rows) if r["selected"]), -1)
        # the right column: the model's labels that are on the waveform (same filters)
        auto = []
        for i in self._snap.get("auto_all", []):
            t = i["start"] if i["start"] is not None else i["end"]
            if self._only_view and not (vp.t0 <= t <= vp.t1):
                continue
            if needle and needle not in i["text"].lower() and needle not in str(i.get("categoryName", "")).lower():
                continue
            auto.append(dict(self._row(i), selected=i["id"] in (self._line, self._selected)))
        self._snap["auto_col"] = auto
        # the table of all labels (doctor and automatic), filtered by source, text and the view
        table = []
        want = ALL_FILTERS[self._all_filter]
        for r in self._snap.get("table_all", []):
            if want and r["source"] != want:
                continue
            t = r["start"] if r["start"] is not None else r["end"]
            if self._only_view and not (vp.t0 <= t <= vp.t1):
                continue
            if needle and needle not in r["text"].lower() and needle not in r["categoryName"].lower():
                continue
            table.append(dict(r, time=t, timeText=fmt_time(t), sourceName="医生" if r["source"] == "doctor" else "自动", selected=r["id"] in (self._line, self._selected),
                              scoreText="" if r["score"] is None else f"{r['score']:.2f}"))
        self._snap["table"] = table

    def _view_moved(self) -> None:
        if self._only_view:
            self._lines()
            self.changed.emit()

    def _row(self, i: dict) -> dict:
        s, e = i["start"], i["end"]
        t = i["start"] if i["start"] is not None else i["end"]
        if i["kind"] == "line":
            label = f"{fmt_time(t)}  {i['text']}"
        else:
            label = (f"{fmt_time(s)} – {fmt_time(e)}" if i["kind"] == "span" else f"起 {fmt_time(s)}" if i["kind"] == "start" else f"止 {fmt_time(e)}")
        return dict(id=i["id"], track=i["track"], trackName=TRACK_NAMES.get(i["track"], i["track"]), color=i.get("color") or TRACK_COLORS.get(i["track"], "#667789"), kind=i["kind"],
                    startText=fmt_time(s), endText=fmt_time(e), time=t, timeText=fmt_time(t), label=label, status=i["status"], statusText=STATUS_TEXT.get(i["status"], i["status"]),
                    score=-1.0 if i.get("score") is None else float(i["score"]), text=i.get("text", ""), channels=len(i.get("channels", [])), uncertain=bool(i.get("uncertain")),
                    badge=i.get("badge", ""), editable=bool(i.get("editable")), judgeable=i["track"] != "final" and i["status"] != "info", category=i.get("category", ""),
                    categoryName=i.get("categoryName", ""), candidate=bool(i.get("candidate")))

    def _sync_viewer(self, items: list[dict]) -> None:
        if self.viewer.scope == "timeline":  # the timeline shows the marks of every record: this record's store does not overwrite them
            return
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
        self.viewer.refresh()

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

    @pyqtProperty("QVariantMap", notify=changed)
    def selected(self):
        return self._g("selected", {})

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
        return self._detector

    @pyqtProperty(str, notify=changed)
    def scanInfo(self):
        if self._scan is None:
            return "还没有模型扫描结果"
        name, res = self._scan
        return f"{name} · 范围 {fmt_time(res.meta['range'][0])}–{fmt_time(res.meta['range'][1])} · 原始检测 {len(res.detections)} · 当前事件 {len(self.store.model_candidates)}"

    @pyqtProperty(str, notify=changed)
    def operatorName(self):
        return self.store.operator

    @operatorName.setter
    def operatorName(self, v):
        self.store.operator = v
        self.changed.emit()

    def _focus(self, t: float) -> None:
        """Centre the view on t; when the view is wider than two minutes (the whole record, typically) zoom in to two minutes so that the mark can be seen."""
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
    @record_only("选标记")
    def select(self, cid):
        """Select by id (a click on a lane mark, a list row, a queue row): a mark that belongs to a candidate selects the candidate."""
        owner = self.store.candidate_for_line(cid)
        self._line = cid if any(i["id"] == cid for i in self._snap.get("lines_all", [])) else ""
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
    @record_only("放进/移出标签栏")
    def setMarkShown(self, mid, shown):
        """Put a label of the table into its column (it is drawn on the waveform) or take it out. Display only."""
        try:
            self.store.set_mark_view(mid, show=shown)
        except LabelError as e:
            self._message = str(e)
        self._changed()

    @pyqtSlot(str, str)
    @record_only("改标签颜色")
    def setMarkCategory(self, mid, category):
        """Give a label's line the colour of a category ("" = its own again). Display only."""
        try:
            self.store.set_mark_view(mid, category=category)
        except LabelError as e:
            self._message = str(e)
        self._changed()

    @pyqtSlot(str)
    @record_only("跳到标签")
    def jumpToMark(self, mid):
        """A click on a row of the table or of the automatic column: cursor on it, brought to the middle of the view, selected."""
        row = next((r for r in self._g("table", []) + self._g("auto_col", []) if r["id"] == mid), None)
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

    @pyqtSlot(str)
    def setDoctorSearch(self, text):
        self._search = text
        self._changed()

    @pyqtSlot(str)
    @record_only("跳到标记")
    def jumpToLine(self, cid):
        """A click on a list row: select, put the cursor on the mark and bring it to the middle of the view (the zoom stays)."""
        row = next((r for r in self._g("lines", []) if r["id"] == cid), None)
        if row is None:
            return
        self.viewer.vm.set_cursor(row["time"])
        self._focus(row["time"])
        self.select(cid)

    @pyqtSlot(int)
    @record_only("跳到标记")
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
    @record_only("选标记")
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
    @record_only("跳到候选")
    def jumpTo(self, cid):
        row = next((r for r in self._g("queue", []) + self._g("finals", []) + self._g("lines", []) if r["id"] == cid), None)
        if row:
            self._focus(row["time"])
            self.select(cid)

    # ------------------------------------------------------------------ judging
    @pyqtSlot(str, str, str)
    @record_only("判读")
    def accept(self, start_text, end_text, note):
        def go():
            sel = self._selected
            c = self.store.candidate(sel)
            s = parse_time(start_text) if start_text.strip() else c.start
            e = parse_time(end_text) if end_text.strip() else c.end
            self.store.accept(sel, s, e, note)

        self._guard(go, "已接受为最终事件")

    @pyqtSlot(str)
    @record_only("判读")
    def reject(self, note):
        self._guard(lambda: self.store.reject(self._selected, note), "已拒绝")

    @pyqtSlot(str)
    @record_only("判读")
    def markUncertain(self, note):
        self._guard(lambda: self.store.mark_uncertain(self._selected, note), "标为不确定")

    @pyqtSlot()
    @record_only("判读")
    def resetSelected(self):
        self._guard(lambda: self.store.reset(self._selected), "已恢复为待判读")

    @pyqtSlot(str)
    @record_only("撤销判读")
    def revoke(self, fid):
        self._guard(lambda: self.store.revoke(fid), "已撤销这条最终事件")

    @pyqtSlot(str, str)
    @record_only("改标签")
    def editSelected(self, start_text, end_text):
        """Set the boundaries of the selected editable item (a manual draft or a final event)."""
        def go():
            sel = self._selected
            s, e = parse_time(start_text), parse_time(end_text)
            if sel in self.store.state["finals"]:
                self.store.edit_final(sel, s, e)
            else:
                self.store.edit_draft(sel, s, e)

        self._guard(go, "已修改边界")

    @pyqtSlot(str)
    @record_only("改标签边界")
    def setBoundaryToCursor(self, which):
        vm = self.viewer.vm
        if vm.cursor is None:
            self._changed("先在波形上点一下放置游标")
            return
        row = self._g("selected", {})
        if not row or not row.get("editable"):
            self._changed("只有“人工”草稿和“最终”事件可以修改边界")
            return
        s = parse_time(row["startText"]) if row["startText"] else None
        e = parse_time(row["endText"]) if row["endText"] else None
        if which == "start":
            s = vm.cursor
        else:
            e = vm.cursor
        self.editSelected("" if s is None else str(s), "" if e is None else str(e))

    @pyqtSlot(str, float)
    @record_only("改标签边界")
    def nudge(self, which, delta):
        row = self._g("selected", {})
        if not row or not row.get("editable"):
            self._changed("只有“人工”草稿和“最终”事件可以修改边界")
            return
        s = parse_time(row["startText"]) if row["startText"] else None
        e = parse_time(row["endText"]) if row["endText"] else None
        if which == "start" and s is not None:
            s += delta
        elif which == "end" and e is not None:
            e += delta
        self.editSelected("" if s is None else str(s), "" if e is None else str(e))

    @pyqtSlot(str, float, float, int)
    @record_only("改标签边界")
    def dragBoundary(self, which, dx_px, width_px, pane):
        """A handle of the selected block was dragged by dx pixels in a pane of the given width."""
        row = self._g("selected", {})
        if not row or not row.get("editable") or width_px <= 0:
            return
        dt = dx_px / width_px * self.viewer.vm.vp(pane).span
        self.nudge(which, dt)

    # ------------------------------------------------------------------ the person's own annotations
    @pyqtSlot()
    @record_only("起草标签", then="draft")
    def draftFromSelection(self):
        sel = self.viewer.vm.selection
        if sel is None or sel[1] - sel[0] < 0.2:
            self._changed("在“标注”模式下拖出一段时间")
            return

        def go():
            cid = self.store.create_draft(sel[0], sel[1])
            self._selected = cid
            self.viewer.vm.set_selection(None)

        self._guard(go, "已创建人工草稿（在下方接受或继续修改）")

    @pyqtSlot(str)
    @record_only("标记起止点")
    def flagAtCursor(self, role):
        """S / E keys: a start flag at the cursor; an end key completes the latest start-only draft or makes an end-only flag."""
        vm = self.viewer.vm
        if vm.cursor is None:
            self._changed("先在波形上点一下放置游标")
            return

        def go():
            if role == "start":
                self._selected = self.store.create_draft(vm.cursor, None, "S")
            else:
                open_ = [c for c in self.store.draft_candidates() if c.end is None and c.start is not None and c.start < vm.cursor and self.store.status_of(c.id) == "pending"]
                if open_:
                    d = max(open_, key=lambda c: c.start)
                    self.store.edit_draft(d.id, d.start, vm.cursor)
                    self._selected = d.id
                else:
                    self._selected = self.store.create_draft(None, vm.cursor, "E")

        self._guard(go, "已放置标记")

    @pyqtSlot()
    @record_only("标开始/结束线", then="line")
    def markLine(self):
        """A click in the lines mode: the first puts the start line, the next (after it) the end line; an open start line before the cursor takes the click as its end."""
        vm = self.viewer.vm
        if vm.cursor is None:
            return
        open_ = [c for c in self.store.draft_candidates() if c.end is None and c.start is not None and c.start < vm.cursor and self.store.status_of(c.id) == "pending"]
        self.flagAtCursor("end" if open_ else "start")

    @pyqtSlot()
    @record_only("删草稿")
    def deleteDraft(self):
        self._guard(lambda: self.store.delete_draft(self._selected), "已删除草稿")

    @pyqtSlot()
    @record_only("配对")
    def pairWithNextEnd(self):
        """Pair the selected start candidate with the nearest following unpaired end candidate."""
        def go():
            a = self.store.candidate(self._selected)
            ends = [c for c in self.store.all_candidates() if c.start is None and c.end is not None and c.end > (a.start or 0) and self.store.status_of(c.id) == "pending"]
            if not ends:
                raise LabelError("后面没有可配对的终点标签")
            self.store.pair(a.id, min(ends, key=lambda c: c.end).id)

        self._guard(go, "已手动配对")

    @pyqtSlot(str)
    @record_only("解除配对")
    def unpair(self, fid):
        self._guard(lambda: self.store.unpair(fid), "已取消配对（拆成单起点和单终点）")

    # ------------------------------------------------------------------ project switches
    @pyqtSlot(bool)
    def setBlind(self, on):
        self._guard(lambda: self.store.set_blind(on), "盲评：模型轨道已隐藏" if on else "模型轨道已显示")

    @pyqtSlot(bool)
    def setReviewComplete(self, on):
        self._guard(self.store.mark_review_complete if on else self.store.clear_review, "已标记审阅完成" if on else "已取消审阅完成")

    @pyqtSlot(bool, float)
    def setModelAuto(self, enabled, threshold):
        def go():
            self.store.configure_model_auto(enabled, threshold, max(self._min_channels, 3), self._detector if enabled else "")
            if enabled:
                made = self.store.apply_model_auto()
                self._message = f"模型自动判别已开启：本次自动判别 {len(made)} 个事件（带“模型自动”徽标，可随时人工覆盖）"

        self._guard(go)

    @pyqtSlot()
    @record_only("撤销")
    def undo(self):
        try:
            what = self.store.undo()
            self._changed(f"已撤销：{what}")
        except LabelError as e:
            self._changed(str(e))

    @pyqtSlot()
    @record_only("重做")
    def redo(self):
        try:
            what = self.store.redo()
            self._changed(f"已重做：{what}")
        except LabelError as e:
            self._changed(str(e))

    # ------------------------------------------------------------------ detector scans
    @pyqtSlot(str)
    def setDetector(self, name):
        if name in registry.NAMES:
            self._detector = name
            self._threshold = 0.44 if name == "EventNet" else 0.37
            self._min_channels = 0 if name == "EventNet" else 1
            self._changed()

    @pyqtSlot(float)
    def setThreshold(self, v):
        self._threshold = max(0.2, min(float(v), 0.99))
        self._apply_scan()

    @pyqtSlot(int)
    def setMinChannels(self, n):
        self._min_channels = max(0, int(n))
        self._apply_scan()

    @pyqtSlot(str)
    @record_only("模型扫描")
    def startScan(self, scope):
        """scope: 'all' (the whole record) or 'selection' (the box selection in the viewer, with the detector's own context)."""
        if self._scanning:
            return
        a, b = 0.0, None
        if scope == "selection":
            sel = self.viewer.vm.selection
            if sel is None:
                self._changed("先在“分析/框选”模式下框选一段")
                return
            a, b = max(0.0, sel[0] - 30.0), min(self.viewer.vm.duration, sel[1] + 30.0)
        job = dict(detector=self._detector, params={}, record=self.record_path, kind=self.record_kind, masks=self.masks_path, a=a, b=b, cache=str(self.cache_dir),
                   chunk_s=1200.0 if scope == "all" else 3600.0)
        self._scanning, self._progress, self._scan_label = True, 0.0, "启动检测环境…"
        self._flag["cancel"] = False
        self._message = ""
        self.changed.emit()
        self._pool.start(_Scan(job, self._sig, self._flag))

    @pyqtSlot()
    def cancelScan(self):
        self._flag["cancel"] = True
        self._scan_label = "正在取消…（已完成的分块会保留，下次继续）"
        self.changed.emit()

    def _on_progress(self, f, label):
        self._progress, self._scan_label = f, label
        self.changed.emit()

    def _on_scan_done(self, res):
        self._scanning = False
        scan = load_cached(res["folder"])
        if scan is None:
            self._changed("扫描结果不完整")
            return
        self._scan = (scan.meta["detector"], scan)
        self._detector = scan.meta["detector"]
        (self.cache_dir / "last_scan.json").write_text(json.dumps(dict(folder=res["folder"], threshold=self._threshold, min_channels=self._min_channels)), encoding="utf-8")
        self._apply_scan(f"扫描完成：{len(scan.detections)} 个原始检测。拖动阈值可实时更新，不需要重算")

    def _on_scan_failed(self, msg):
        self._scanning = False
        self._changed("扫描失败：" + msg)

    def _on_scan_cancelled(self):
        self._scanning = False
        self._changed("扫描已取消")

    def _apply_scan(self, message: str = "") -> None:
        if self._scan is None:
            self._changed(message)
            return
        name, res = self._scan
        det = registry.make_detector(name)
        events = res.events(det, self._threshold, self._min_channels)
        cands = registry.to_candidates(det, events, self._threshold, res.meta.get("weights_hash", ""))
        self.store.set_model_candidates(cands, dict(res.meta))
        self._changed(message)

    def _restore_scan(self) -> None:
        p = self.cache_dir / "last_scan.json"
        try:
            if p.exists():
                d = json.loads(p.read_text(encoding="utf-8"))
                scan = load_cached(d["folder"])
                if scan:
                    self._scan, self._detector = (scan.meta["detector"], scan), scan.meta["detector"]
                    self._threshold, self._min_channels = d.get("threshold", self._threshold), d.get("min_channels", 0)
                    det = registry.make_detector(self._detector)
                    self.store.set_model_candidates(registry.to_candidates(det, scan.events(det, self._threshold, self._min_channels), self._threshold, scan.meta.get("weights_hash", "")), dict(scan.meta))
        except Exception:  # a damaged pointer must not stop the application
            self._scan = None

    def wait_idle(self, timeout_ms: int = 600000) -> bool:
        return self._pool.waitForDone(timeout_ms)
