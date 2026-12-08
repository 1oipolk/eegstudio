"""The sEEG branch's hold on the shared viewer, analysis, labelling and timeline backends (Qt side, no window).

The viewer, the analysis page, the labelling backend and the timeline are ONE set in the application (``PLAN_SEEG.md``: one window, EEG and sEEG side by side); a branch is what
they show. ``SeegBinding`` knows how to show the sEEG branch in them: the state of the open recording alone (raw signal, S1 marks), the state of all of a patient's recordings on one
timeline (one stage per step of the step page, ``seeg/working.py``: S0 raw ... S5 main band, S6 HFO), the label set of each recording, the person's decisions on the marks
(saved per recording), and what to do when a recording is opened, a result is about to be replaced (the viewer must let go of the mapped files first, on Windows), a result is
ready, or the step page asks to look at a step (preview, run up to it: the step against the one before). While the binding is not ``active`` (the window shows the other
branch) none of these touch the viewer.
"""
from __future__ import annotations

import gc
import json
import weakref
from pathlib import Path

import numpy as np
from PyQt6 import sip
from PyQt6.QtCore import QObject, QRunnable, QThread, QThreadPool, pyqtSignal

from ..labels.group import GroupLabels
from ..seeg.labels import make_store
from ..seeg.record import SeegRecord, list_records
from ..seeg.session import SeegSession
from ..seeg.viewer_state import build_record_state, build_timeline_state
from ..seeg.working import build_working_state
from ..viewer_core.timeline import Timeline

PLACEHOLDER = "__none__"


class _StageSignal(QObject):
    """The background envelopes' "done" (sent from their thread). A child of the viewer, with a method of its own as the slot: when the viewer is gone (a window
    closed, a test's application torn down) a signal still queued is dropped with it. (It was a lambda on the binding: delivered after the viewer was gone, it
    crashed the process — once in the test suite, 2026-12-08.)"""
    done = pyqtSignal(str)

    def __init__(self, binding, parent):
        super().__init__(parent)
        self._binding = weakref.ref(binding)
        self.done.connect(self._on_done)

    def _on_done(self, rid: str) -> None:
        b = self._binding()
        if b is not None and b.active and not sip.isdeleted(b.viewer):
            b.viewer.schedule()


class _PreviewStages(QRunnable):
    """The whole-record envelopes (final step, step ③) of every record of the timeline that lacks one (the open record first), on a low-priority thread: made
    (``seeg.stages.make_preview``), stored, and attached to the live source (mapped from its file), so long views of these stages are drawn at once and short ones
    are never blank while their samples are made. A newer timeline, leaving the branch or a run stops it (``gen``)."""

    def __init__(self, binding, gen: int, todo: list):
        super().__init__()
        self.binding, self.gen, self.todo = binding, gen, todo

    def run(self):
        from ..seeg.stages import load_preview, make_preview, preview_file
        QThread.currentThread().setPriority(QThread.Priority.LowPriority)
        sig = self.binding._stage_signal
        stop = lambda: self.binding._stage_gen != self.gen or sip.isdeleted(sig)  # noqa: E731  (a newer timeline, or the viewer is gone)
        for group, rid, sig_, key, part in self.todo:
            if stop():
                return
            try:
                make_preview(group, rid, sig_, cancelled=stop, key=key)
                got = load_preview(preview_file(group, rid, sig_, key))
                if got is None or stop():
                    continue
                part.attach_stage(got[0], got[1], sig_)
                sig.done.emit(rid)
            except Exception:  # noqa: BLE001 - (cancelled, or a record that cannot be made: its pieces are still made on demand)
                continue


def make_placeholder(work_root: Path) -> SeegRecord:
    """A minute of zeros (two contacts) that stands in while no record exists, so every page has something to bind to."""
    d = Path(work_root) / ".placeholder_seeg"
    if not (d / "done.json").exists():
        d.mkdir(parents=True, exist_ok=True)
        np.save(d / "signal.npy", np.zeros((2, 250 * 60), np.int16))
        ch = [dict(uid=f"seeg:{i}", name=f"A'{i + 1}", original=f"A'{i + 1}", kind="seeg", source_index=i, uv_per_count=0.390625, shaft="A", contact=i + 1) for i in range(2)]
        meta = dict(schema=1, kind="eegstudio_seeg_v1", branch="seeg", id=PLACEHOLDER, fs=250, samples=250 * 60, start_local="2000-01-01T00:00:00", record_type="seeg_only", patient_key="",
                    channels=ch, shafts=[dict(name="A", contacts=["A'1", "A'2"], numbers=[1, 2], complete=True)], source=dict(name="", size=0), extraction=dict(signal_sha256=""))
        (d / "meta.json").write_text(json.dumps(meta), encoding="utf-8")
        (d / "doctor_events.json").write_text(json.dumps(dict(log=[], cmt=None)), encoding="utf-8")
        (d / "stim.json").write_text("[]", encoding="utf-8")
        (d / "done.json").write_text('{"done": true}', encoding="utf-8")
    return SeegRecord(d)


class SeegBinding:
    def __init__(self, seeg, viewer, analysis, labels, timeline, work_dir: str | Path, records_dir: str | Path):
        self.seeg, self.viewer, self.analysis, self.labels, self.timeline = seeg, viewer, analysis, labels, timeline
        self.work_dir, self.records_dir = Path(work_dir), Path(records_dir)
        self.placeholder = make_placeholder(self.work_dir)
        self.active = True
        self.jump: str | None = None
        self.compare: str | None = None  # the step to compare with the one before when the next timeline is shown
        self.bound: tuple | None = None
        self._connected = False
        self._stage_gen = 0  # (a new timeline, leaving the branch, a run: the background envelopes of the old one stop)
        self._stage_pool = QThreadPool()
        self._stage_pool.setMaxThreadCount(1)
        self._stage_signal = _StageSignal(self, viewer)

    # ------------------------------------------------------------------ what is open
    def current(self):
        if self.seeg.record is not None:
            return self.seeg.record, self.seeg.session
        return self.placeholder, None

    @property
    def analysis_cache(self) -> Path:
        return self.work_dir / "seeg" / "_analysis_cache"

    @property
    def group(self):
        """The patient's session of the step page, when the open record is in it."""
        prep = getattr(self.seeg, "prep", None)
        g = getattr(prep, "session", None) if prep is not None else None
        rec, _ = self.current()
        return g if g is not None and rec.id in getattr(g, "sessions", {}) else None

    def single_state(self, results: bool = True):
        rec, ses = self.current()
        g = self.group
        if g is not None:
            res = build_working_state(g, only=[rec.id], results=results)
            vm = res["vm"]
            vm.seeg_base_masks = res["base_masks"]
            return vm, res["steps"]
        return build_record_state(rec, ses, results=results)

    def show_single(self) -> None:
        """The open recording alone (raw signal + marks + the stored result): shown at once, while the timeline of the patient is being built."""
        vm, steps = self.single_state()
        rec, ses = self.current()
        vm.inherit_view(self.viewer.vm) if getattr(self.viewer, "vm", None) is not None and self.viewer.vm.duration > 0 else None
        self.viewer.rebind(vm, steps, ses.overrides() if ses else [], ses.save_overrides if ses else (lambda o: None), getattr(vm, "seeg_base_masks", None))
        self.viewer.set_scope("record")
        self.analysis.cache_dir = self.analysis_cache
        self.analysis.rebind()
        self.bound = None
        self.labels.rebind(make_store(rec, ses.labels_dir if ses else self.work_dir / ".placeholder_work" / "labels"), str(rec.path), None, self.work_dir / "seeg" / "_no_detections", records=None,
                           record_kind="seeg")

    # ------------------------------------------------------------------ the timeline of the patient
    def patient_entries(self):
        rec, _ = self.current()
        if rec.id == PLACEHOLDER:
            return []
        g = self.group
        if g is not None and rec.id in g.sessions:  # (the step page's patient: its sessions, wired to the timeline)
            return [(s.record, s) for s in g.sessions.values()]
        mine = rec.meta.get("patient_key", "")
        out = []
        from ..recordings import branch_used
        for d in list_records(self.records_dir):
            if not branch_used(self.work_dir, d.name, "seeg"):  # (a recording the person left out of the sEEG branch is not on its timeline)
                continue
            r = SeegRecord(d)
            if r.meta.get("patient_key", "") == mine:
                out.append((r, SeegSession(r, self.work_dir / "seeg" / r.id, self.seeg.operator)))
            else:
                r.close()
        return out

    def build_timeline(self, progress, cancelled):
        g = self.group
        if g is not None:
            return build_working_state(g, cache_dir=None, progress=progress)  # (each record's own viewer_cache, the one the single record uses: one pyramid per record, not two)
        entries = self.patient_entries()
        if not entries:
            raise ValueError("没有 sEEG 记录可显示")
        return build_timeline_state(entries, cache_dir=None, progress=progress)

    def bind_labels(self, tl: Timeline, entries_by_id: dict) -> None:
        parts = []
        for seg in tl.segments:
            rec, ses = entries_by_id[seg.id]
            parts.append((seg, make_store(rec, ses.labels_dir)))
        key = tuple((s.id, s.offset, s.duration) for s, _ in parts)
        if self.bound != key:
            self.bound = key
            self.labels.rebind(GroupLabels(parts), records=[], record_kind="seeg")
        else:
            self.labels._changed()

    def jump_to_record(self, rid: str) -> None:
        seg = self.viewer.vm.timeline.segment(rid)
        if seg is not None:
            span = min(max(self.viewer.vm.vp(0).span, 30.0), 600.0, seg.duration)
            self.viewer.vm.jump_to(seg.offset + span / 2, span=span)
            self.viewer.vm.cursor = None
            self.viewer.stateChanged.emit()
            self.viewer.refresh()

    def apply_timeline(self, res: dict) -> None:
        if not self.active:  # (built for the branch the window has left)
            return
        old = self.viewer.vm
        vm2 = res["vm"]
        vm2.inherit_view(old)
        self.viewer.rebind(vm2, res["steps"], res["overrides"], res["save_overrides"], res["base_masks"])
        self.viewer.set_scope("timeline")
        self.analysis.cache_dir = self.analysis_cache
        self.analysis.rebind()
        g = self.group
        entries = ({rid: (s.record, s) for rid, s in g.sessions.items()} if g is not None
                   else {r.id: (r, SeegSession(r, self.work_dir / "seeg" / r.id, self.seeg.operator)) for r, _ in self.patient_entries()})
        self.bind_labels(res["timeline"], entries)
        rid, self.jump = self.jump, None
        if rid:
            self.jump_to_record(rid)
        key, self.compare = self.compare, None
        if key and key in self.viewer.vm.sources:  # the step page asked to look at this step: against the one before it
            self.viewer.compareWithPrevious(key)
        self.apply_locks()
        self.start_preview_stages()

    def start_preview_stages(self) -> None:
        """Make, in the background, the whole-record envelopes of the records of the timeline that lack one: the final step's bands (S5, S6 before a run) and step ③'s
        (S3, S4 before "run up to this step"); the stages on screen first, then main bands before HFO; within a band the open record first."""
        self._stage_gen += 1
        g = self.group
        if g is None:
            return
        parts = []
        shown = set(getattr(self.viewer.vm, "pane_keys", []) or [])
        bands = sorted(("S5", "S3", "S6", "S4"), key=lambda k: k not in shown)  # (the stages on screen first; then main bands before HFO, final step before ③)
        for band, vkey in enumerate(bands):
            src = self.viewer.vm.sources.get(vkey)
            parts += [(seg.id, band, part) for seg, part in getattr(src, "parts", []) if part is not None and getattr(part, "preview", None)
                      and getattr(part, "pyr", None) is None] if src is not None else []
        if not parts:
            return
        cur = self.current()[0].id
        order = [seg.id for seg in self.viewer.vm.timeline.segments]
        at = order.index(cur) if cur in order else 0
        parts.sort(key=lambda x: (x[1], x[0] != cur, abs(order.index(x[0]) - at) if x[0] in order else 99))
        todo = [(g, rid, part.preview["sig"], part.preview.get("key", "S7"), part) for rid, _, part in parts if rid in g.sessions]
        self._stage_pool.start(_PreviewStages(self, self._stage_gen, todo))

    def stop_preview_stages(self) -> None:
        self._stage_gen += 1

    # ------------------------------------------------------------------ events of the sEEG backend
    def on_opened(self, rid: str) -> None:
        if not self.active:
            return
        if self.viewer.scope == "timeline" and self.viewer.vm.timeline.segment(rid) is not None:
            self.jump_to_record(rid)
            return
        self.jump = rid
        self.bound = None
        self.timeline.invalidate()
        self.timeline.refresh()

    def release_result(self) -> None:
        """Before a run: the viewer lets go of the stored result (files that are mapped cannot be replaced on Windows) and shows the raw signal meanwhile."""
        if not self.active:
            return
        self.stop_preview_stages()  # (the run needs the processor more)
        self.timeline.invalidate()
        rec, _ = self.current()
        ses = self.seeg.session
        vm2, steps2 = self.single_state(results=False)
        vm2.inherit_view(self.viewer.vm)
        self.viewer.rebind(vm2, steps2, ses.overrides() if ses else [], ses.save_overrides if ses else (lambda o: None), getattr(vm2, "seeg_base_masks", None))
        self.viewer.set_scope("record")
        self.analysis.rebind()  # (the analysis page also holds the state: it must follow)
        gc.collect()

    def after_result(self) -> None:
        if not self.active:
            return
        self.bound = None
        self.timeline.invalidate()
        self.timeline.refresh()

    def connect(self) -> None:
        if self._connected:
            return
        self._connected = True
        self.seeg.recordOpened.connect(self.on_opened)
        self.seeg.aboutToProcess.connect(self.release_result)
        self.seeg.resultReady.connect(self.after_result)
        prep = getattr(self.seeg, "prep", None)
        if prep is not None:  # the step page: a preview / a run up to a step, a run, the locks of the steps not reached yet
            prep.workingReady.connect(self.on_working)
            prep.aboutToRun.connect(self.release_result)
            prep.resultReady.connect(self.after_result)
            prep.changed.connect(self.apply_locks)
        self.viewer.overridesChanged.connect(lambda: self.seeg.marksEdited() if self.active else None)  # a mark dismissed / added in the viewer: a result that treats it is stale

    def on_working(self, key: str, enter: bool) -> None:
        """The step page: show the timeline with the current parameters; ``enter``: the step ``key`` against the one before it."""
        if not self.active:
            return
        self.compare = key if enter else None
        self.bound = None
        self.timeline.invalidate()
        self.timeline.refresh()

    def apply_locks(self) -> None:
        if not self.active:
            return
        prep = getattr(self.seeg, "prep", None)
        self.viewer.set_locked(list(prep.lockedStages) if prep is not None and prep.workActive else [])

    # ------------------------------------------------------------------ the branch comes and goes
    def activate(self) -> None:
        """The window shows the sEEG branch now: the shared backends take their state from here."""
        self.active = True
        self.viewer.set_seeg_mode(True)
        self.viewer.set_locked([])  # (the EEG page's step locks are not this branch's)
        self.labels.branch = "seeg"
        self.timeline.set_callbacks(self.build_timeline, self.apply_timeline, lambda: self.current()[0].id)
        self.timeline.invalidate()
        self.show_single()
        self.bound = None
        self.timeline.refresh()

    def deactivate(self) -> None:
        self.active = False
        self.stop_preview_stages()
        self.timeline.invalidate()
