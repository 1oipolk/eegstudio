"""The application's one window: which recording is open, which branch (EEG or sEEG) the pages show, and the table of recordings with both branches' states (Qt side, no window).

``attach_seeg(parts)`` adds the sEEG branch to the application built by ``app.build_app``: the sEEG backend (contacts page, processing, export), its hold on the shared viewer /
analysis / labelling / timeline (``SeegBinding``), and the ``Shell`` (context name ``shell``) that the pages talk to. Branches are side by side (``PLAN_SEEG.md``): import and the record
table are shared, preprocessing and the per-branch checks (bad channels or marks, reference) are separate, the viewer is one viewer showing one branch at a time, the label set belongs
to the recording and is the same in both. What needs both branches (an event "for both", the aligned view, the export with both sets) is offered only for a recording whose two
branches are in use and share a clock (``recordings.Recording.pairable``).
"""
from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import QObject, pyqtProperty, pyqtSignal, pyqtSlot

from ..recordings import BRANCHES, Recording, list_recordings
from .project_backend import STATE_TEXT, TYPE_FILTERS
from .seeg_backend import SeegBackend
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
        self.cur = parts["cur"]
        self._message = ""
        self._current = self.projects.current or (seeg.currentId if seeg.hasRecord else "")
        self._branch = "eeg"
        self._rows: list[dict] = []
        self._chips: list[dict] = []
        self.labels.pair_guard = self._pair_guard
        parts["hooks"]["eeg_active"] = lambda: self._branch == "eeg"
        parts["hooks"]["record_requested"] = self._viewer_record_requested
        parts["hooks"]["workspace"].append(self._workspace_changed)
        binding.deactivate()  # (it starts inactive: the EEG branch is what the viewer shows at the start)
        binding.connect()
        self.projects.changed.connect(self.refresh)
        seeg.changed.connect(self.refresh)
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
                out[b] = (False, ("这个录制没有头皮导联（只有 sEEG 触点）" if r.has_contacts else "导入时没有勾选 EEG 支线") if b == "eeg" else
                                 ("植入前的 EEG 记录，没有 sEEG 触点" if r.record_type == "eeg_only" else "这个录制没有 sEEG 触点的记录（导入时没有勾选 sEEG 支线）"))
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
                fs = float(meta.get("fs") or 0)
                rows.append(dict(id=r.id, start=(r.start_local or "")[:16].replace("T", " "), type=r.record_type, typeName=TYPE_NAMES.get(r.record_type, r.record_type), fsText=f"{fs:g} Hz",
                                 hours=round(float(meta.get("samples") or 0) / fs / 3600, 2) if fs else 0.0, patient=r.patient_key[:6],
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
            out.append(dict(key=b, label=BRANCH_NAMES[b], ok=ok, reason=why, active=b == self._branch, state=state))
        return out

    @pyqtProperty(bool, notify=changed)
    def pairable(self):
        return self._pair_guard(self._current)[0]

    @pyqtProperty(str, notify=changed)
    def pairReason(self):
        return self._pair_guard(self._current)[1]

    # ------------------------------------------------------------------ choosing a branch / a recording
    def _switch(self, branch: str) -> None:
        """The viewer, analysis, labelling and timeline show ``branch`` from now on."""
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
        if branch not in BRANCHES or branch == self._branch:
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

    def _open(self, rid: str, view: bool) -> None:
        r = self._rec(rid)
        if r is None or not r.branches:
            self._message = f"没有可打开的记录：{rid}" if r is None else "这个录制的两条支线都关了：先在记录表里打开一条"
            self.changed.emit()
            return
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
        self.opened.emit(rid)
        if view:
            self.viewRequested.emit(rid)

    @pyqtSlot(str, str, bool)
    def setUse(self, rid: str, branch: str, on: bool) -> None:
        """Take a recording into a branch or leave it out (at least one stays)."""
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
        self.refresh()

    def _viewer_record_requested(self, rid: str) -> None:
        """A record was chosen in the viewer's own record list: open it in the branch the viewer shows."""
        r = self._rec(rid)
        if r is None or not r.on(self._branch):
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
    binding = SeegBinding(seeg, parts["backend"], parts["analysis"], parts["labels"], parts["timeline"], work, work / "records_seeg")
    shell = Shell(parts, seeg, binding, branch)
    parts["prep"].operatorChanged.connect(lambda: shell.set_operator(parts["prep"].operatorName))
    parts["shell"], parts["seeg"], parts["binding"] = shell, seeg, binding
    return shell
