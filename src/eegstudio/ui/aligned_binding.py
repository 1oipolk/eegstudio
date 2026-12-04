"""The aligned view: the EEG branch and the sEEG branch of ONE recording in one viewer, on the clock they share (Qt side; built on demand, released when left).

Only for a recording whose two branches are in use and were recorded with one clock (``recordings.Recording.pairable``). The viewer shows two linked panes: A an EEG stage (the final
result when there is one, else the raw signal), B a sEEG stage (the main band when there is one, else the raw signal); every stage of both branches can be chosen in either pane.
The rows carry a branch prefix (``EEG·F3``, ``sEEG·F'3``) so that the two sets never meet by name, and each row keeps the reference its own branch gave it. Marks and the person's
decisions on them are the branch's own (a decision on a ``sEEG·`` row is saved in the sEEG branch's session, on an ``EEG·`` row in the EEG branch's); the label set is the recording's,
and an event made here is for both. The state is built on a worker thread through the timeline backend (progress, cancel) and costs nothing while it is not shown.
"""
from __future__ import annotations

import dataclasses
from pathlib import Path

from ..ingest.scalp_record import ScalpRecord
from ..pipeline.masks import annotated
from ..seeg.labels import make_store
from ..seeg.record import SeegRecord
from ..seeg.viewer_state import build_record_state
from ..viewer_core.source import PrefixedSource
from ..viewer_core.viewmodel import ViewModel

EEG_P, SEEG_P = "EEG·", "sEEG·"


def _prefixed(masks: list[dict], prefix: str) -> list[dict]:
    return [dict(m, channel=prefix + m["channel"]) for m in masks]


class AlignedBinding:
    def __init__(self, shell, work_dir: str | Path):
        self.shell, self.work_dir = shell, Path(work_dir)
        self.active = False

    # ------------------------------------------------------------------ building (a worker thread)
    def build(self, progress, cancelled) -> dict:
        from .app import build_raw_state, build_state
        sh = self.shell
        rid = sh.current
        rec = sh._rec(rid)
        if rec is None or not rec.pairable:
            raise ValueError("这个录制两条支线不能一起看：" + (rec.pair_reason() if rec is not None else "没有这个录制"))
        project = sh.project
        progress(0.1, "载入 EEG 一侧")
        e = project.entry(rid)
        record = ScalpRecord(e.path)
        session = project.open_session(rid, record)
        cache = project.work_dir(rid) / "viewer_cache"
        evm, esteps = build_state(record, session.result_dir, cache) if session.has_result() else build_raw_state(record, cache)
        plain = session.stored_qc()
        progress(0.5, "载入 sEEG 一侧")
        g = getattr(sh.seeg.prep, "session", None) if getattr(sh.seeg, "prep", None) is not None else None
        if g is not None and rid in getattr(g, "sessions", {}):  # the sEEG side as the step page has it (one stage per step; main band S5, HFO S6)
            from ..seeg.working import build_working_state
            ses = g.sessions[rid]
            srec = ses.record
            res = build_working_state(g, only=[rid])
            svm, ssteps = res["vm"], res["steps"]
            svm.seeg_base_masks = res["base_masks"]
            svm.seeg_stepped = True
        else:
            from ..seeg.prep import wired_session
            srec = SeegRecord(rec.seeg_dir)
            ses = wired_session(self.work_dir, Path(rec.seeg_dir).parent, srec, sh.seeg.operator)
            svm, ssteps = build_record_state(srec, ses)
        progress(0.8, "对齐")
        if abs(evm.duration - svm.duration) > 1e-6:
            raise ValueError(f"两边的时长不一样（EEG {evm.duration:.3f} s，sEEG {svm.duration:.3f} s）：不是同一个时钟")
        e_names, s_names = [EEG_P + n for n in evm.names], [SEEG_P + n for n in svm.names]
        sources: dict = {}
        steps: list = []
        e_keys = [k for k in evm.sources if k in ("S0", list(evm.sources)[-1])]
        from ..seeg.working import HFO_KEY, MAIN_KEY
        stepped = getattr(svm, "seeg_stepped", False)  # (the step page's state: main band S5, HFO S6; a record's own: S2, S3)
        main_key, hfo_key = (MAIN_KEY, HFO_KEY) if stepped else ("S2", "S3")
        s_keys = [k for k in svm.sources if k in ("S0", main_key, hfo_key)] or list(svm.sources)[:1]
        for k in dict.fromkeys(e_keys):
            lab = dict(esteps).get(k, k)
            sources[EEG_P + k] = PrefixedSource(evm.sources[k], EEG_P, EEG_P + k, lab, other_names=s_names)
        for k in dict.fromkeys(s_keys):
            lab = dict(ssteps).get(k, k)
            sources[SEEG_P + k] = PrefixedSource(svm.sources[k], SEEG_P, SEEG_P + k, lab, other_names=e_names)
        steps = [(k, s.label) for k, s in sources.items()]
        pa = EEG_P + (e_keys[-1] if e_keys else "S0")
        pb = SEEG_P + (main_key if main_key in svm.sources else s_keys[-1])
        base_e = annotated(plain.masks) if plain is not None else list(evm.masks_raw)
        masks_base = _prefixed(base_e, EEG_P) + _prefixed(getattr(svm, "seeg_base_masks", svm.masks_raw), SEEG_P)
        eeg_ov, seeg_ov = session.overrides(), ses.overrides()
        overrides = [dataclasses.replace(o, channel=EEG_P + o.channel) for o in eeg_ov] + [dataclasses.replace(o, channel=SEEG_P + o.channel) for o in seeg_ov]
        vm = ViewModel(sources, e_names + s_names, svm.duration, masks_raw=list(masks_base), masks_final=list(masks_base), flags_final=[], labels=[], panes=(pa, pb), timeline=svm.timeline)
        vm.mode = "split"

        def save_overrides(decisions: list) -> None:
            """The person's decisions in the aligned view: the ``EEG·`` rows' go to the EEG branch's session, the ``sEEG·`` rows' to the sEEG branch's (each in its own names)."""
            session.save_overrides([dataclasses.replace(o, channel=o.channel[len(EEG_P):]) for o in decisions if o.channel.startswith(EEG_P)])
            ses.save_overrides([dataclasses.replace(o, channel=o.channel[len(SEEG_P):]) for o in decisions if o.channel.startswith(SEEG_P)])

        return dict(vm=vm, steps=steps, overrides=overrides, save_overrides=save_overrides, base_masks=masks_base, record=srec, session=ses, id=rid, timeline=svm.timeline, skipped=[])

    # ------------------------------------------------------------------ showing it (the main thread)
    def apply(self, res: dict) -> None:
        if not self.active:  # (built for a view the window has left)
            return
        sh = self.shell
        old = sh.viewer.vm
        vm = res["vm"]
        vm.inherit_view(old)
        vm.mode = "split"  # (two panes, one per branch; the position and zoom are the old view's)
        sh.viewer.rebind(vm, res["steps"], res["overrides"], res["save_overrides"], res["base_masks"])
        sh.viewer.set_scope("record")
        sh.analysis.cache_dir = self.work_dir / "seeg" / "_analysis_cache"
        sh.analysis.rebind()
        store = make_store(res["record"], res["session"].labels_dir)
        store.modality = "both"  # an event made while looking at both is about both
        sh.labels.rebind(store, str(res["record"].path), None, self.work_dir / "seeg" / "_no_detections", records=None, record_kind="seeg")

    def activate(self) -> None:
        sh = self.shell
        self.active = True
        sh.viewer.set_seeg_mode(False)
        sh.labels.branch = "aligned"
        sh.timeline.set_callbacks(self.build, self.apply, lambda: sh.current)
        sh.timeline.invalidate()
        sh.timeline.refresh()

    def deactivate(self) -> None:
        self.active = False
        self.shell.timeline.invalidate()
