"""The viewer's state for the sEEG branch (Qt-free): one record, or every record of a patient on one timeline.

Stages are signal sources of the generic viewer core, named like the EEG branch's steps: ``S0`` raw, ``S1`` the same raw signal with the **marks** (what S1 finds, to look
at: electrical stimulation, saturation, flat stretches, the person's own), ``S2`` the processed main band (after the S2 handling of the marks, the filters and the
reference), ``S3`` the HFO band. The raw ones are the int16 record (``ReaderSource``), the processed ones the stored result arrays (``ArraySource``) with the rows of the
chosen montage (bipolar pairs, or the contacts after an average reference). The display does not re-reference: the reference is part of the processing (reference kind
``seeg``/``bipolar`` in ``viewer_core.reference``).

What is drawn besides the traces: contacts the person removed (struck out over the whole raw record) and the marks (``seeg.marks``, to the sample for saturation / flat,
the stimulation windows of the log); the person's decisions on the marks (dismiss, own marks) are the viewer's overrides, kept per record by the session. The labels
(doctor marks, the person's segments) are drawn by the labelling page.
"""
from __future__ import annotations

import dataclasses
import json
from pathlib import Path

import numpy as np

from ..pipeline.masks import annotated
from ..viewer_core import quality_view as qv
from ..viewer_core.reference import BIPOLAR, SEEG
from ..viewer_core.source import ArraySource, ReaderSource
from ..viewer_core.timeline import Timeline, TimelineSource, shift_masks
from ..viewer_core.viewmodel import ViewModel
from . import marks
from .record import SeegRecord
from .session import SeegSession

STAGES = ("S0", "S1", "S2", "S3")


def stage_labels(result: dict | None) -> dict[str, str]:
    out = {"S0": "原始（单极）", "S1": "标出（原始信号，标出的段另看）"}
    if result:
        m = result["main"]
        h = result.get("handling") or {}
        treated = (f" · 已桥接 {h['stretches']} 段" if h.get("stretches") else "")
        out["S2"] = f"处理后 主频带 {m['band'][0] or 0:g}–{m['band'][1]:g} Hz{' FIR' if m.get('filter_kind') == 'fir' else ' 零相位' if m.get('filter_kind') == 'iir_zp' else ''} · {result['montage']}{treated}"
        if result.get("hfo"):
            pb = result["hfo"]["passband"]
            out["S3"] = f"HFO {pb[0]:g}–{pb[1]:g} Hz · {result['montage']}"
    return out


def raw_source(record: SeegRecord, cache_dir: Path | None, key: str = "S0") -> ReaderSource:
    src = ReaderSource(record, record.names, key, stage_labels(None)["S0"], cache_dir, first_block=16)
    src.reference = SEEG
    return src


def marks_source(raw: ReaderSource) -> ReaderSource:
    """S1: the same signal as S0 (shares its pyramid and its memory map), with its own key and label."""
    import copy
    s1 = copy.copy(raw)
    s1.key, s1.label = "S1", stage_labels(None)["S1"]
    return s1


def result_sources(record: SeegRecord, session: SeegSession) -> dict[str, ArraySource]:
    """The stored stages of the session's result (empty when there is none). A stale result is shown too: it is what is on disk (the window says it is stale)."""
    info = session.result_info()
    if info is None:
        return {}
    d = session.result_dir
    labels = stage_labels(info)
    ref = BIPOLAR if info["params"]["montage"]["kind"] == "bipolar" else SEEG
    left = set(record.names) - set(info["rows"]) if ref != BIPOLAR else set()
    out = {"S2": ArraySource("S2", labels["S2"], info["rows"], info["main"]["fs"], np.load(d / "main.npy", mmap_mode="r"), first_block=16, cache=d / "pyramid_main.npz",
                             reference=ref, left_out=left)}
    if info.get("hfo") and (d / "hfo.npy").exists():
        out["S3"] = ArraySource("S3", labels["S3"], info["rows"], info["hfo"]["out_fs"], np.load(d / "hfo.npy", mmap_mode="r"), first_block=16, cache=d / "pyramid_hfo.npz",
                                reference=ref, left_out=left)
    return out


def shift_overrides(overrides: list, offset: float) -> list:
    return [dataclasses.replace(o, start=o.start + offset, end=o.end + offset) for o in overrides]


def split_overrides(overrides: list, timeline) -> dict[str, list]:
    """The person's decisions in timeline time -> {record id: decisions in that record's time}. A stretch over a record border is cut at it; what lies in a gap is dropped."""
    out: dict[str, list] = {s.id: [] for s in timeline.segments}
    for o in overrides:
        for seg in timeline.segments:
            a, b = max(o.start, seg.offset), min(o.end, seg.end)
            if b > a:
                out[seg.id].append(dataclasses.replace(o, start=a - seg.offset, end=b - seg.offset))
    return out


def record_masks(record: SeegRecord, session: SeegSession | None) -> list[dict]:
    """The masks drawn in the record's time WITHOUT the person's decisions on them: contacts the person removed (whole record, reason ``removed``) and the marks of S1 (the
    stimulation windows of the log; with the aids also saturation and flat runs). The decisions (``session.overrides()``) are applied by the viewer on top."""
    masks: list[dict] = []
    if session is not None:
        for c in sorted(session.removed):
            masks.append(dict(channel=c, start=0.0, end=record.duration, status="invalid", reason="removed", source="removed"))
        masks += [m for m in session.auto_marks() if m["channel"] not in session.removed]
    else:
        masks += marks.auto_marks(record, None)
    return masks


def build_record_state(record: SeegRecord, session: SeegSession | None = None, cache_dir: str | Path | None = None, *, raw: dict | None = None, labels=None,
                       results: bool = True) -> tuple[ViewModel, list]:
    """A viewer state for one record: raw + marks, and the stored stages when the session has a result (``results=False``: without them, e.g. while a new result is
    written: the old files must not be mapped). Returns (ViewModel, steps)."""
    cache = Path(cache_dir) if cache_dir is not None else (session.cache_dir if session is not None else None)
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
    s0 = (raw or {}).get("S0") or raw_source(record, cache)
    sources = {"S0": s0, "S1": (raw or {}).get("S1") or marks_source(s0)}
    if session is not None and results:
        sources.update(result_sources(record, session))
    base = record_masks(record, session)
    ov = session.overrides() if session is not None else []
    masks = qv.apply_overrides(annotated(base), ov)
    keys = list(sources)
    vm = ViewModel(sources, list(record.names), record.duration, masks_raw=masks, masks_final=masks, flags_final=[], labels=labels or [],
                   panes=("S0", keys[-1]), timeline=Timeline.single(record.id, record.start_local, record.duration))
    vm.seeg_base_masks = annotated(base)  # (for ``viewer.rebind(..., base_masks=)``: the masks without the person's decisions)
    return vm, [(k, s.label) for k, s in sources.items()]


def build_timeline_state(entries: list[tuple[SeegRecord, SeegSession | None]], cache_dir: str | Path | None = None, *, raw: dict | None = None, progress=None) -> dict:
    """Records of one patient on one timeline (in time order). ``entries``: (record, session or None). Rows are the contacts every record has; a record without a
    result takes part with its raw signal only. Returns dict(vm, steps, timeline, records, skipped)."""
    built, skipped = [], []
    for k, (rec, ses) in enumerate(entries):
        if progress:
            progress(k / len(entries), f"载入 {rec.id}（{k + 1}/{len(entries)}）")
        try:
            cache = Path(cache_dir) / rec.id if cache_dir is not None else (ses.cache_dir if ses is not None else None)
            if cache is not None:
                cache.mkdir(parents=True, exist_ok=True)
            s0 = (raw or {}).get(rec.id) or raw_source(rec, cache)
            parts = {"S0": s0, "S1": marks_source(s0)}
            if ses is not None:
                parts.update(result_sources(rec, ses))
            built.append((rec, ses, parts))
        except Exception as e:  # one unreadable record must not hide the others
            skipped.append((rec.id, f"{type(e).__name__}: {e}"))
    if not built:
        raise ValueError("没有可显示的记录：" + "；".join(f"{i} {r}" for i, r in skipped))
    names = [n for n in built[0][0].contacts if all(n in b[0].contacts for b in built)]
    if not names:
        raise ValueError("这些记录没有共同的触点")
    tl = Timeline.build([(rec.id, rec.start_local, rec.duration) for rec, _, _ in built])
    keys = [k for k in STAGES if any(k in parts for _, _, parts in built)]
    by_id = {rec.id: parts for rec, _, parts in built}
    sources = {}
    for k in keys:
        pieces = [(seg, by_id[seg.id].get(k)) for seg in tl.segments]
        label = next(s.label for _, s in pieces if s is not None)
        sources[k] = TimelineSource(k, label, names, tl, pieces)
    base, overrides = [], []
    sessions = {}
    for rec, ses, _ in built:
        off = tl.segment(rec.id).offset
        base += shift_masks(annotated(record_masks(rec, ses)), off)
        if ses is not None:
            sessions[rec.id] = ses
            overrides += shift_overrides(ses.overrides(), off)
    masks = qv.apply_overrides(base, overrides)
    vm = ViewModel(sources, names, tl.total, masks_raw=masks, masks_final=masks, flags_final=[], labels=[], panes=("S0", keys[-1]), timeline=tl)
    if progress:
        progress(1.0, "完成")

    def save_overrides(decisions: list) -> None:
        """The person's decisions in timeline time -> each record's own file, in the record's time (a stretch over a record border is cut at it)."""
        for rid, mine in split_overrides(decisions, tl).items():
            if rid in sessions:
                sessions[rid].save_overrides(mine)

    return dict(vm=vm, steps=[(k, s.label) for k, s in sources.items()], timeline=tl, records=[seg.id for seg in tl.segments], skipped=skipped,
                raw={rec.id: parts["S0"] for rec, _, parts in built}, base_masks=base, overrides=overrides, save_overrides=save_overrides)
