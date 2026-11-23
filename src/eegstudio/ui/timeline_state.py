"""The timeline state (Qt-free): every processable record of one patient, in time order, as one ViewModel.

Per record the same pieces the single-record viewer uses (raw, the steps, the stored final result) are built and then strung together stage by stage
(``TimelineSource``); masks are moved into timeline time (the labels are put together by the labelling page, ``labels.group``). A record that has no result yet takes part with its raw signal only. Nothing in a
record's work folder is changed by this.
"""
from __future__ import annotations

import dataclasses

from ..ingest.scalp_record import ScalpRecord
from ..pipeline.masks import annotated
from ..viewer_core.timeline import Timeline, TimelineSource, shift_masks
from ..viewer_core.viewmodel import ViewModel
from .app import build_raw_state, build_state, build_working_state

STAGE_ORDER = ["S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7"]
PROCESSABLE = ("eeg_only", "seeg_with_scalp")


def patient_entries(project, rid: str) -> list:
    """The processable records of the patient that ``rid`` belongs to (in the project's order: by start time)."""
    me = next((e for e in project.entries() if e.id == rid), None)
    if me is None:
        return []
    return [e for e in project.entries() if e.patient_key == me.patient_key and e.record_type in PROCESSABLE]


def shift_overrides(overrides: list, offset: float) -> list:
    return [dataclasses.replace(o, start=o.start + offset, end=o.end + offset) for o in overrides]


def split_overrides(overrides: list, timeline) -> dict[str, list]:
    """The person's decisions in timeline time -> {record id: decisions in that record's time}. A stretch over a record boundary is cut at it; whatever lies in a gap is dropped."""
    out: dict[str, list] = {s.id: [] for s in timeline.segments}
    for o in overrides:
        for seg in timeline.segments:
            a, b = max(o.start, seg.offset), min(o.end, seg.end)
            if b > a:
                out[seg.id].append(dataclasses.replace(o, start=a - seg.offset, end=b - seg.offset))
    return out


class StateCache:
    """What is expensive to rebuild when only a parameter changed: the opened records and their raw sources (envelope pyramids)."""

    def __init__(self):
        self.records, self.raw = {}, {}

    def clear(self) -> None:
        self.records.clear()
        self.raw.clear()


def build_timeline_state(project, rid: str | None = None, progress=None, cancelled=None, *, entries=None, fitted=None, cache: StateCache | None = None) -> dict:
    """Every given record (default: the patient of ``rid``) on one timeline.
    ``fitted``: {record id: Fitted} = the step-by-step working preview (steps computed from the working parameters, no final stage); None = stored results (a record without
    one shows its raw signal only).
    The labels are not part of it: the labelling page draws the labels of every record (``labels.group``).
    Returns dict(vm, steps, timeline, skipped [(id, reason)], records [id], base_masks, overrides, save_overrides)."""
    entries = list(entries) if entries is not None else patient_entries(project, rid)
    if not entries:
        raise ValueError("找不到这个记录所属患者的其他记录")
    cache = cache or StateCache()
    built = []  # (entry, record, vm_r, work, session)
    skipped = []
    for k, e in enumerate(entries):
        if cancelled and cancelled():
            raise InterruptedError("cancelled")
        if progress:
            progress(k / len(entries), f"载入 {e.id}（{k + 1}/{len(entries)}）")
        try:
            rec = cache.records.get(e.id)
            if rec is None:
                rec = cache.records[e.id] = ScalpRecord(e.path)
            work = project.work_dir(e.id)
            cdir = work / "viewer_cache"
            session = project.open_session(e.id, rec)
            if fitted is not None:
                vm_r, _, cache.raw[e.id] = build_working_state(rec, fitted[e.id], cdir, labels=[], raw=cache.raw.get(e.id), stages=session.stage_files())
            else:
                if session.has_result():
                    vm_r, _ = build_state(rec, session.result_dir, cdir, labels=[], raw=cache.raw.get(e.id))
                else:
                    vm_r, _ = build_raw_state(rec, cdir, labels=[], raw=cache.raw.get(e.id))
                cache.raw[e.id] = {k: v for k, v in vm_r.sources.items() if k in ("S0", "S1")}
            built.append((e, rec, vm_r, work, session))
        except Exception as ex:  # one unreadable record must not hide the others
            skipped.append((e.id, f"{type(ex).__name__}: {ex}"))
    if not built:
        raise ValueError("没有可显示的记录：" + "；".join(f"{i} {r}" for i, r in skipped))
    names = [n for n in built[0][2].names if all(n in b[2].names for b in built)]
    if not names:
        raise ValueError("这些记录没有共同的通道")
    tl = Timeline.build([(e.id, e.start_local, rec.samples / rec.fs) for e, rec, _, _, _ in built])
    keys = [k for k in STAGE_ORDER if any(k in vm_r.sources for _, _, vm_r, _, _ in built)]
    by_id = {e.id: vm_r for e, _, vm_r, _, _ in built}
    sources = {}
    for k in keys:
        parts = [(seg, by_id[seg.id].sources.get(k)) for seg in tl.segments]
        label = next(src.label for _, src in parts if src is not None)
        sources[k] = TimelineSource(k, label, names, tl, parts)
    masks_raw, masks_final, flags, base, overrides = [], [], [], [], []
    sessions = {}
    for e, rec, vm_r, work, session in built:
        seg = tl.segment(e.id)
        sessions[e.id] = session
        plain = session.stored_qc()  # the quality masks without the person's decisions (the pipeline's own already contain them)
        base += shift_masks(annotated(plain.masks) if plain is not None else vm_r.masks_raw, seg.offset)
        overrides += shift_overrides(session.overrides(), seg.offset)
        masks_raw += shift_masks(vm_r.masks_raw, seg.offset)
        masks_final += shift_masks(vm_r.masks_final, seg.offset)
        flags += shift_masks(vm_r.flags_final, seg.offset)
    last = keys[-1]
    vm = ViewModel(sources, names, tl.total, masks_raw=masks_raw, masks_final=masks_final, flags_final=flags, labels=[], panes=(last, last), timeline=tl)
    vm.mode = "single"
    if progress:
        progress(1.0, "完成")

    def save_overrides(decisions: list) -> None:
        for rid, mine in split_overrides(decisions, tl).items():
            sessions[rid].save_overrides(mine)

    return dict(vm=vm, steps=[(k, s.label) for k, s in sources.items()], timeline=tl, skipped=skipped, records=[e.id for e, _, _, _, _ in built],
                base_masks=base, overrides=overrides, save_overrides=save_overrides)
