"""The timeline state (Qt-free): every processable record of one patient, in time order, as one ViewModel.

Per record the same pieces the single-record viewer uses (raw, the steps, the stored final result) are built and then strung together stage by stage
(``TimelineSource``); masks and marks are moved into timeline time. A record that has no result yet takes part with its raw signal only. Nothing in a
record's work folder is changed by this.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..ingest.scalp_record import ScalpRecord
from ..labels.doctor import categories_of, cmt_marks, doctor_lines
from ..viewer_core.timeline import Timeline, TimelineSource, shift_masks
from ..viewer_core.viewmodel import LabelItem, ViewModel
from .app import build_raw_state, build_state

STAGE_ORDER = ["S0", "S1", "S2", "S3", "S4", "S5", "S6", "S7"]
PROCESSABLE = ("eeg_only", "seeg_with_scalp")


def patient_entries(project, rid: str) -> list:
    """The processable records of the patient that ``rid`` belongs to (in the project's order: by start time)."""
    me = next((e for e in project.entries() if e.id == rid), None)
    if me is None:
        return []
    return [e for e in project.entries() if e.patient_key == me.patient_key and e.record_type in PROCESSABLE]


def record_marks(record, work_dir: Path, rid: str, offset: float, only_important: bool = False):
    """(LabelItems for the viewer, rows for the list) of one record: the doctor's marks (visible categories) and the final events decided so far."""
    state = {}
    p = Path(work_dir) / "labels" / "labels.json"
    if p.exists():
        try:
            state = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
    rules = state.get("rules")
    cats = {c["id"]: c for c in categories_of(rules)}
    hidden = (state.get("view") or {}).get("hidden_categories")
    ev = record.doctor_events if hasattr(record, "doctor_events") else {}
    start = ""
    try:
        start = record.start_local
    except KeyError:
        pass
    items, rows = [], []
    for d in doctor_lines(ev.get("log", []), rules, cmt_marks(ev.get("cmt"), start)):
        c = cats[d.category]
        shown = (d.category not in hidden) if hidden is not None else not c.get("hidden", False)
        if not shown or (only_important and d.category not in ("onset", "end", "start", "clinical")):
            continue
        mid = f"{rid}|{d.id}"
        items.append(LabelItem("doctor", d.time + offset, None, d.text, "info", mid, "line", color=c["color"], category=d.category))
        rows.append(dict(id=mid, record=rid, time=d.time + offset, local=d.time, track="doctor", text=d.text, category=d.category, categoryName=c["name"], color=c["color"],
                         uncertain=d.uncertain))
    for f in (state.get("finals") or {}).values():
        mid = f"{rid}|{f['id']}"
        text = f.get("note") or (f.get("provenance") or {}).get("text", "") or "最终事件"
        items.append(LabelItem("final", f["start"] + offset if f["start"] is not None else f["end"] + offset, None if f["end"] is None or f["start"] is None else f["end"] + offset,
                               text, "accepted", mid, f.get("kind", ""), badge="model_auto" if f.get("decision_source") == "model_auto" else ""))
        rows.append(dict(id=mid, record=rid, time=(f["start"] if f["start"] is not None else f["end"]) + offset, local=f["start"] if f["start"] is not None else f["end"], track="final",
                         text=text, category="final", categoryName="最终事件", color="#2e9b5b", uncertain=False))
    return items, rows


def build_timeline_state(project, rid: str, progress=None, cancelled=None) -> dict:
    """Returns dict(vm, steps, timeline, marks (rows), skipped [(id, reason)], records [id])."""
    entries = patient_entries(project, rid)
    if not entries:
        raise ValueError("找不到这个记录所属患者的其他记录")
    built = []  # (entry, record, vm_r, work)
    skipped = []
    for k, e in enumerate(entries):
        if cancelled and cancelled():
            raise InterruptedError("cancelled")
        if progress:
            progress(k / len(entries), f"载入 {e.id}（{k + 1}/{len(entries)}）")
        try:
            rec = ScalpRecord(e.path)
            session = project.open_session(e.id, rec)
            work = project.work_dir(e.id)
            cache = work / "viewer_cache"
            if session.has_result():
                vm_r, _ = build_state(rec, session.result_dir, cache, labels=[])
            else:
                vm_r, _ = build_raw_state(rec, cache, labels=[])
            built.append((e, rec, vm_r, work))
        except Exception as ex:  # one unreadable record must not hide the others
            skipped.append((e.id, f"{type(ex).__name__}: {ex}"))
    if not built:
        raise ValueError("没有可显示的记录：" + "；".join(f"{i} {r}" for i, r in skipped))
    names = [n for n in built[0][2].names if all(n in b[2].names for b in built)]
    if not names:
        raise ValueError("这些记录没有共同的通道")
    tl = Timeline.build([(e.id, e.start_local, rec.samples / rec.fs) for e, rec, _, _ in built])
    keys = [k for k in STAGE_ORDER if any(k in vm_r.sources for _, _, vm_r, _ in built)]
    by_id = {e.id: vm_r for e, _, vm_r, _ in built}
    sources = {}
    for k in keys:
        parts = [(seg, by_id[seg.id].sources.get(k)) for seg in tl.segments]
        label = next(src.label for _, src in parts if src is not None)
        sources[k] = TimelineSource(k, label, names, tl, parts)
    masks_raw, masks_final, flags = [], [], []
    labels, rows = [], []
    for e, rec, vm_r, work in built:
        seg = tl.segment(e.id)
        masks_raw += shift_masks(vm_r.masks_raw, seg.offset)
        masks_final += shift_masks(vm_r.masks_final, seg.offset)
        flags += shift_masks(vm_r.flags_final, seg.offset)
        items, r = record_marks(rec, work, e.id, seg.offset)
        labels += items
        rows += r
    last = keys[-1]
    vm = ViewModel(sources, names, tl.total, masks_raw=masks_raw, masks_final=masks_final, flags_final=flags, labels=labels, panes=(last, last), timeline=tl)
    vm.mode = "single"
    rows.sort(key=lambda r: r["time"])
    if progress:
        progress(1.0, "完成")
    return dict(vm=vm, steps=[(k, s.label) for k, s in sources.items()], timeline=tl, marks=rows, skipped=skipped, records=[e.id for e, _, _, _ in built])
