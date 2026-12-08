"""The application's one window: which recording is open, which branch (EEG or sEEG) the pages show, and the table of recordings with both branches' states (Qt side, no window).

``attach_seeg(parts)`` adds the sEEG branch to the application built by ``app.build_app``: the sEEG backend (contacts page, processing, export), its hold on the shared viewer /
analysis / labelling / timeline (``SeegBinding``), and the ``Shell`` (context name ``shell``) that the pages talk to. Branches are side by side (``PLAN_SEEG.md``): import and the record
table are shared, preprocessing and the per-branch checks (bad channels or marks, reference) are separate, the viewer is one viewer showing one branch at a time, the label set belongs
to the recording and is the same in both. What needs both branches (an event "for both", the aligned view, the export with both sets) is offered only for a recording whose two
branches are in use and share a clock (``recordings.Recording.pairable``). The **aligned view** (page ③ only) shows the two branches of that recording together in the one viewer
(``aligned_binding.py``): built when the person asks for it, released when the person goes to a branch or leaves page ③.
"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, pyqtProperty, pyqtSignal, pyqtSlot

from ..recordings import BRANCHES, Recording, list_recordings
from .project_backend import STATE_TEXT, TYPE_FILTERS
from .seeg_backend import SeegBackend
from .aligned_binding import AlignedBinding
from .seeg_binding import SeegBinding

BRANCH_NAMES = {"eeg": "EEG", "seeg": "sEEG"}
TYPE_NAMES = {"eeg_only": "EEG", "seeg_with_scalp": "sEEG文件·头皮导联", "seeg_only": "仅sEEG"}


class Shell(QObject):
    changed = pyqtSignal()
    recordingsChanged = pyqtSignal()  # (the table's model is reset only when its content changed: a model that is reset under the mouse eats the click)
    chipsChanged = pyqtSignal()
    opened = pyqtSignal(str)  # a recording was opened from the table: the window goes to the preprocessing page
    viewRequested = pyqtSignal(str)  # a row was clicked: the window shows the recording in the viewer

    def __init__(self, parts: dict, seeg: SeegBackend, binding: SeegBinding, branch: str | None = None):
        super().__init__()
        self.parts, self.seeg, self.binding = parts, seeg, binding
        self.viewer, self.labels, self.timeline, self.projects = parts["backend"], parts["labels"], parts["timeline"], parts["projects"]
        self.analysis = parts["analysis"]
        self._aligned = False
        self._merged_pref = True  # the export page shows the merged export when there is something to merge (the person can go to a branch's own export)
        self._merged_ok = False
        self.aligned_binding = AlignedBinding(self, binding.work_dir)
        self.cur = parts["cur"]
        self._message = ""
        self._current = self.projects.current or (seeg.currentId if seeg.hasRecord else "")
        self._branch = "eeg"
        self._rows: list[dict] = []
        self._chips: list[dict] = []
        self.labels.pair_guard = self._pair_guard
        parts["hooks"]["eeg_active"] = lambda: self._branch == "eeg" and not self._aligned
        parts["hooks"]["record_requested"] = self._viewer_record_requested
        parts["hooks"]["workspace"].append(self._workspace_changed)
        binding.deactivate()  # (it starts inactive: the EEG branch is what the viewer shows at the start)
        binding.connect()
        self.projects.changed.connect(self.refresh)
        seeg.changed.connect(self.refresh)
        seeg.aboutToProcess.connect(self._before_seeg_run)
        parts["importer"].imported.connect(self._imported)
        self.refresh()
        start = branch or self._default_branch()
        if start != "eeg" and self._available(self._current).get(start, (False, ""))[0]:
            self._switch(start)

    # ------------------------------------------------------------------ the recordings
    @property
    def project(self):
        return self.parts["get_project"]()

    def _recs(self) -> list[Recording]:
        p = self.project
        return list_recordings(p.work_root, records_dir=p.records_dir, seeg_dir=p.work_root / "records_seeg")

    def _rec(self, rid: str) -> Recording | None:
        return next((r for r in self._recs() if r.id == rid), None)

    def _default_branch(self) -> str:
        r = self._rec(self._current)
        if r is not None and not r.on("eeg") and r.on("seeg"):
            return "seeg"
        return "eeg"

    def _available(self, rid: str) -> dict:
        """For each branch: (can the pages show it for this recording, why not)."""
        r = self._rec(rid) if rid else None
        if r is None:  # nothing open: the EEG pages are where an import starts; the sEEG ones need a record
            return dict(eeg=(True, ""), seeg=(False, "还没有 sEEG 记录：先在 ① 记录页导入并勾选“sEEG 支线”"))
        out = {}
        for b, other in (("eeg", "sEEG"), ("seeg", "EEG")):
            if r.on(b):
                out[b] = (True, "")
            elif not r.exists(b):
                out[b] = (False, r.missing_reason(b))  # (the file has no such leads, or the import did not give them to the branch)
            else:
                out[b] = (False, f"你没有让这个录制走 {BRANCH_NAMES[b]} 支线（① 记录页可以打开）")
        return out

    def _pair_guard(self, rid: str) -> tuple[bool, str]:
        r = self._rec(rid)
        return (True, "") if r is not None and r.pairable else (False, r.pair_reason() if r is not None else "")

    @pyqtSlot()
    def refresh(self) -> None:
        try:
            eeg = {r["id"]: r for r in self.projects.rows}
            seeg = {r["id"]: r for r in self.seeg.records}
            rows = []
            flt = TYPE_FILTERS.get(getattr(self.projects, "_filter", "全部"))
            for r in self._recs():
                if flt and r.record_type != flt:
                    continue
                meta = r.eeg_meta or r.seeg_meta or {}
                er, sr = eeg.get(r.id), seeg.get(r.id)
                al = r.alignment()
                notes = []
                if er and er.get("note"):
                    notes.append(er["note"])
                if r.has_scalp and r.has_contacts and not r.pairable:
                    notes.append("两边不能一起用：" + r.pair_reason())
                if r.off:
                    notes.append("两条支线都没开（不进任何页面）")
                if r.record_type == "seeg_with_scalp":  # a file with both kinds of leads of which one branch has not been imported (yet)
                    notes += [f"{'头皮导联' if b == 'eeg' else '触点'}还没交给 {BRANCH_NAMES[b]} 支线" for b in BRANCHES if not r.exists(b)]
                fs = float(meta.get("fs") or 0)
                rows.append(dict(id=r.id, start=(r.start_local or "")[:16].replace("T", " "), type=r.record_type, typeName=TYPE_NAMES.get(r.record_type, r.record_type), fsText=f"{fs:g} Hz",
                                 hours=round(float(meta.get("samples") or 0) / fs / 3600, 2) if fs else 0.0, patient=r.patient_key[:6],
                                 eegWhy="" if r.exists("eeg") else r.missing_reason("eeg"), seegWhy="" if r.exists("seeg") else r.missing_reason("seeg"),
                                 hasEeg=r.has_scalp, useEeg=r.use.get("eeg", True), eegState=(er or {}).get("state", "none"), eegStateText=(er or {}).get("stateText", "—"), eegPending=(er or {}).get("pending", 0),
                                 hasSeeg=r.has_contacts, useSeeg=r.use.get("seeg", True), seegQuality=(sr or {}).get("qualityName", "—"), seegResult=(sr or {}).get("result", "none"),
                                 seegResultText=(sr or {}).get("resultName", "—"), seegRemoved=(sr or {}).get("removed", 0), labelText=(er or {}).get("labelText", "—"),
                                 pairable=r.pairable, pairReason=r.pair_reason(), aligned=al["aligned"], note="；".join(notes), current=r.id == self._current,
                                 processable=r.on("eeg") or r.on("seeg")))
            if rows != self._rows:
                self._rows = rows
                self.recordingsChanged.emit()
        except Exception as e:  # pragma: no cover - defensive: a table must not take the window down
            self._message = f"读取记录失败：{type(e).__name__}: {e}"
        try:
            self._merged_ok = any(r.on("eeg") and r.on("seeg") for r in self._recs())
        except Exception:  # pragma: no cover - defensive
            self._merged_ok = False
        chips = self._compute_chips()
        if chips != self._chips:
            self._chips = chips
            self.chipsChanged.emit()
        self.changed.emit()

    # ------------------------------------------------------------------ properties for the pages
    @pyqtProperty("QVariantList", notify=recordingsChanged)
    def recordings(self):
        return self._rows

    @pyqtProperty(str, notify=changed)
    def branch(self):
        return self._branch

    @pyqtProperty(str, notify=changed)
    def current(self):
        return self._current

    @pyqtProperty(str, notify=changed)
    def message(self):
        return self._message

    @pyqtProperty("QVariantList", notify=chipsChanged)
    def chips(self):
        """The branch switch of pages ② ③ ④: [{key, label, ok, reason, active, state}]."""
        return self._chips

    def _compute_chips(self) -> list[dict]:
        av = self._available(self._current)
        row = next((r for r in self._rows if r["id"] == self._current), None)
        out = []
        for b in BRANCHES:
            ok, why = av[b]
            if b == "eeg":
                state = (row or {}).get("eegStateText", "") if ok else ""
            else:
                state = (row or {}).get("seegResultText", "") if ok else ""
            out.append(dict(key=b, label=BRANCH_NAMES[b], ok=ok, reason=why, active=b == self._branch and not self._aligned, state=state))
        return out

    @pyqtProperty(bool, notify=changed)
    def aligned(self):
        return self._aligned

    @pyqtProperty(bool, notify=changed)
    def mergedAvailable(self):
        """Some recording has both branches in use: the merged export has something to merge."""
        return self._merged_ok

    @pyqtProperty(bool, notify=changed)
    def exportMerged(self):
        """The export page shows the merged export (the default when it is available)."""
        return self._merged_ok and self._merged_pref

    @pyqtSlot(bool)
    def setExportMerged(self, on: bool) -> None:
        self._merged_pref = bool(on)
        self.changed.emit()

    @pyqtSlot(str)
    def openAligned(self, rid: str) -> None:
        """From the export page's alignment check: the recording in the aligned view (page ③)."""
        self._open(rid, True)
        if self._current == rid and self._pair_guard(rid)[0]:
            self.setAligned(True)

    @pyqtProperty(bool, notify=changed)
    def pairable(self):
        return self._pair_guard(self._current)[0]

    @pyqtProperty(str, notify=changed)
    def pairReason(self):
        return self._pair_guard(self._current)[1]

    # ------------------------------------------------------------------ choosing a branch / a recording
    # ------------------------------------------------------------------ the aligned view
    @pyqtSlot(bool)
    def setAligned(self, on: bool) -> None:
        """The two branches of the open recording in one viewer (page ③): built now, released when the person goes back to a branch or leaves the page."""
        if on == self._aligned:
            return
        if not on:
            self._leave_aligned()
            return
        ok, why = self._pair_guard(self._current)
        if not ok:
            self._message = "对齐视图不能用：" + why
            self.changed.emit()
            return
        self._message = ""
        if self._branch == "seeg":
            self.binding.deactivate()
        self._aligned = True
        self.aligned_binding.activate()
        self.refresh()

    def _leave_aligned(self, rebuild: bool = True) -> None:
        """Back to the branch the window is on (``rebuild`` False: the caller is about to change the branch's files and does not want its state built again now)."""
        if not self._aligned:
            return
        self._aligned = False
        self.aligned_binding.deactivate()
        if rebuild:
            self._reactivate()
        else:
            self.viewer.set_seeg_mode(self._branch == "seeg")
            self.labels.branch = self._branch
            if self._branch == "seeg":
                self.timeline.set_callbacks(self.binding.build_timeline, self.binding.apply_timeline, lambda: self.binding.current()[0].id)
            else:
                self.timeline.set_callbacks(self.parts["build_timeline"], self.parts["apply_timeline"], lambda: self.cur["id"])
        self.labels.changed.emit()
        self.refresh()

    def _reactivate(self) -> None:
        if self._branch == "seeg":
            self.binding.activate()
        else:
            self._activate_eeg()

    def _before_seeg_run(self) -> None:
        """A sEEG result is about to be replaced: the aligned view maps it (on Windows a mapped file cannot be replaced), so the aligned view goes first."""
        if self._aligned:
            self._leave_aligned(rebuild=False)
            if self._branch == "seeg":
                self.binding.active = True
                self.binding.release_result()

    def _switch(self, branch: str) -> None:
        """The viewer, analysis, labelling and timeline show ``branch`` from now on."""
        if self._aligned:  # the aligned view is left for a branch (the same one it came from, or the other)
            self._branch = branch
            self._leave_aligned()
            return
        if branch == self._branch:
            return
        if self._branch == "seeg":
            self.binding.deactivate()
        self._branch = branch
        if branch == "seeg":
            self.binding.activate()
            self.seeg.ensureFocus()  # (the contact page shows a picture at once)
        else:
            self._activate_eeg()
        self.labels.pair_guard = self._pair_guard
        self.labels.changed.emit()
        self.refresh()

    def _activate_eeg(self) -> None:
        """The EEG branch's state replaces the sEEG one in the shared backends: the open record at once, then the patient's timeline."""
        p = self.parts
        self.viewer.set_seeg_mode(False)
        self.labels.branch = "eeg"
        self.timeline.set_callbacks(p["build_timeline"], p["apply_timeline"], lambda: self.cur["id"])
        self.timeline.invalidate()
        p["bound"]["records"] = None
        rid = self.cur["id"]
        if p["has_timeline"]() and rid in {e.id for e in self.project.entries()}:
            p["show_single"]()
            p["after"]["jump"] = rid
            self.timeline.refresh()
        else:
            p["open_record"](rid, force=True)

    @pyqtSlot(str)
    def setBranch(self, branch: str) -> None:
        if branch not in BRANCHES or (branch == self._branch and not self._aligned):
            return
        ok, why = self._available(self._current)[branch]
        if not ok:
            self._message = why
            self.changed.emit()
            return
        self._message = ""
        self._switch(branch)

    @pyqtSlot(str)
    def openRecording(self, rid: str) -> None:
        self._open(rid, False)

    @pyqtSlot(str)
    def showRecording(self, rid: str) -> None:
        self._open(rid, True)

    def _open(self, rid: str, view: bool, announce: bool = True) -> None:
        r = self._rec(rid)
        if r is None or not r.branches:
            self._message = f"没有可打开的记录：{rid}" if r is None else "这个录制的两条支线都关了：先在记录表里打开一条"
            self.changed.emit()
            return
        self._leave_aligned()  # (another recording: the aligned view is of the one it was built for)
        target = self._branch if r.on(self._branch) else r.branches[0]
        switching = target != self._branch
        self._current = rid
        self._message = ""
        try:
            if r.on("eeg") and any(e.id == rid for e in self.project.entries()):
                if target == "eeg" and not switching:
                    self.parts["open_record"](rid)
                else:
                    self.parts["load"](rid)  # (only what the EEG pages hold: the viewer shows the other branch)
                self.projects.set_current(rid)
            if r.on("seeg"):
                self.seeg.open(rid)
            if switching:
                self._switch(target)
        except Exception as e:  # pragma: no cover - reported on the page
            self._message = f"打开失败：{type(e).__name__}: {e}"
        self.refresh()
        if announce:  # (the window goes to the preprocessing page)
            self.opened.emit(rid)
        if view:
            self.viewRequested.emit(rid)

    @pyqtSlot(str, str, bool)
    def setUse(self, rid: str, branch: str, on: bool) -> None:
        """Take a recording into a branch or leave it out (both may be off: the recording then stays in the table, greyed, and no branch's pages show it)."""
        r = self._rec(rid)
        if r is None:
            return
        try:
            r.set_use(branch, on)
        except ValueError as e:
            self._message = str(e)
            self.refresh()
            return
        self._message = ""
        self.parts["refresh_workspace"](False)  # (the EEG group and the table follow)
        self.seeg.rescan()
        if rid == self._current and not self._available(rid)[self._branch][0]:
            other = next((b for b in BRANCHES if self._available(rid)[b][0]), None)
            if other:
                self._switch(other)
            else:  # the open recording is in no branch now: another one that is in a branch is opened (the window stays on the page it is on)
                nxt = next((x for x in self._recs() if x.branches), None)
                if nxt is not None:
                    self._open(nxt.id, False, announce=False)
                    self._message = f"{rid} 两条支线都关了，现在打开的是 {nxt.id}"
                else:
                    self._message = f"{rid} 两条支线都关了；没有别的录制在用任何支线"
        self.refresh()

    def _viewer_record_requested(self, rid: str) -> None:
        """A record was chosen in the viewer's own record list: open it in the branch the viewer shows."""
        r = self._rec(rid)
        if self._aligned or r is None or not r.on(self._branch):
            return
        self._current = rid
        if self._branch == "seeg":
            self.seeg.open(rid)
        else:
            self.parts["open_record"](rid)
        self.refresh()

    def _imported(self) -> None:
        self.seeg.rescan()
        if not self._current:
            first = next((r.id for r in self._recs() if r.branches), "")
            if first:
                self._current = first
        self.refresh()

    def _workspace_changed(self, folder: str) -> None:
        p = self.project
        if self._branch == "seeg":
            self.binding.deactivate()
            self._branch = "eeg"
            self.viewer.set_seeg_mode(False)
            self.labels.branch = "eeg"
            self.timeline.set_callbacks(self.parts["build_timeline"], self.parts["apply_timeline"], lambda: self.cur["id"])
        self.binding.work_dir, self.binding.records_dir = p.work_root, p.work_root / "records_seeg"
        self.seeg.rebind(p.work_root / "records_seeg", p.work_root)
        if "seeg_follow" in self.parts:  # (another folder without an sEEG record opens none: the step page must leave the old one's patient too)
            self.parts["seeg_follow"]("")
        self._current = self.projects.current or (self.seeg.currentId if self.seeg.hasRecord else "")
        self.refresh()

    def set_operator(self, name: str) -> None:
        self.seeg.operatorName = name

    @pyqtSlot(str)
    def setOperator(self, name: str) -> None:
        self.set_operator(name)


def attach_seeg(parts: dict, branch: str | None = None) -> Shell:
    """Add the sEEG branch to the application built by ``build_app``. Returns the ``Shell``; ``shell.seeg`` is the sEEG backend (context name ``seeg``)."""
    project = parts["get_project"]()
    work = project.work_root
    seeg = SeegBackend(work / "records_seeg", work, parts["operator"])
    # the sEEG branch's step page: the patient of the open sEEG record, one step per page (the same workbench as the EEG branch's)
    from ..seeg.prep import empty_group, group_for
    from .seeg_prep_backend import SeegPrepBackend

    def group_of(rec):
        if rec is None:
            return empty_group(seeg.work_root, seeg.records_dir, seeg.operator)
        return group_for(seeg.work_root, seeg.records_dir, rec, seeg.operator) or empty_group(seeg.work_root, seeg.records_dir, seeg.operator)

    sprep = SeegPrepBackend(group_of(seeg.record), parts["operator"])
    seeg.prep = sprep
    seeg.rewire()

    def follow(rid: str) -> None:
        """Another sEEG record is open: the step page follows its patient (the same patient: nothing changes); the record's session is the patient's."""
        rec = seeg.record
        g = sprep.session
        if rec is None or rec.id not in getattr(g, "sessions", {}):
            sprep.rebind(group_of(rec))
        seeg.rewire()

    seeg.recordOpened.connect(follow)  # (before the binding's own handler: the viewer is built from the patient's session)
    parts["seeg_prep"], parts["seeg_follow"] = sprep, follow
    binding = SeegBinding(seeg, parts["backend"], parts["analysis"], parts["labels"], parts["timeline"], work, work / "records_seeg")
    shell = Shell(parts, seeg, binding, branch)
    sprep.aboutToRun.connect(shell._before_seeg_run)

    def after_step(*_):  # (a step was run on the page: the aids, the timeline picture, the table, the marks of the open record follow)
        seeg.rewire()

    sprep.workingReady.connect(after_step)
    sprep.resultReady.connect(after_step)
    sprep.contactsChanged.connect(seeg.rewire)
    sprep.changed.connect(seeg.timeline_dirty)  # (the ticks, the thresholds, a new assessment: the timeline picture's evidence follows)
    seeg.openRequested.connect(lambda rid: shell._open(rid, False, announce=False))  # (a click on the timeline picture in another record)
    parts["prep"].operatorChanged.connect(lambda: setattr(sprep, "operatorName", parts["prep"].operatorName))
    from .merged_export_backend import MergedExportBackend
    merged = MergedExportBackend(shell)
    parts["merged"] = merged
    parts["hooks"]["workspace"].append(lambda folder: merged.rebind())
    parts["prep"].operatorChanged.connect(lambda: shell.set_operator(parts["prep"].operatorName))
    parts["shell"], parts["seeg"], parts["binding"] = shell, seeg, binding
    return shell
