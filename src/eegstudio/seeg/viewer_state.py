"""The viewer's state for the sEEG branch (Qt-free): one record, or every record of a patient on one timeline.

Stages (``S0`` raw, ``S1`` main band, ``S2`` HFO band) are signal sources of the generic viewer core: the raw one is the int16 record (``ReaderSource``), the processed
ones are the stored result arrays (``ArraySource``) with the rows of the chosen montage (bipolar pairs, or the contacts after an average reference). The display does
not re-reference: the reference is part of the processing (reference kind ``seeg``/``bipolar`` in ``viewer_core.reference``).

What is drawn besides the traces: contacts the person removed (struck out over the whole raw record), hard faults found by the quality aids (rail, flat; coarse, per
segment of the aids) and stimulation (a flag on the two stimulated contacts); the labels (doctor marks, the person's segments) are drawn by the labelling page.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from ..pipeline.masks import annotated
from ..viewer_core.reference import BIPOLAR, SEEG
from ..viewer_core.source import ArraySource, ReaderSource
from ..viewer_core.timeline import Timeline, TimelineSource, shift_masks
from ..viewer_core.viewmodel import ViewModel
from .record import SeegRecord
from .session import SeegSession

STAGES = ("S0", "S1", "S2")


def stage_labels(result: dict | None) -> dict[str, str]:
    out = {"S0": "原始（单极）"}
    if result:
        m = result["main"]
        out["S1"] = f"主频带 {m['band'][0] or 0:g}–{m['band'][1]:g} Hz · {result['montage']}"
        if result.get("hfo"):
            pb = result["hfo"]["passband"]
            out["S2"] = f"HFO {pb[0]:g}–{pb[1]:g} Hz · {result['montage']}"
    return out


def raw_source(record: SeegRecord, cache_dir: Path | None, key: str = "S0") -> ReaderSource:
    src = ReaderSource(record, record.names, key, stage_labels(None)["S0"], cache_dir, first_block=16)
    src.reference = SEEG
    return src


def result_sources(record: SeegRecord, session: SeegSession) -> dict[str, ArraySource]:
    """The stored stages of the session's result (empty when there is none). A stale result is shown too: it is what is on disk (the window says it is stale)."""
    info = session.result_info()
    if info is None:
        return {}
    d = session.result_dir
    labels = stage_labels(info)
    ref = BIPOLAR if info["params"]["montage"]["kind"] == "bipolar" else SEEG
    left = set(record.names) - set(info["rows"]) if ref != BIPOLAR else set()
    out = {"S1": ArraySource("S1", labels["S1"], info["rows"], info["main"]["fs"], np.load(d / "main.npy", mmap_mode="r"), first_block=16, cache=d / "pyramid_main.npz",
                             reference=ref, left_out=left)}
    if info.get("hfo") and (d / "hfo.npy").exists():
        out["S2"] = ArraySource("S2", labels["S2"], info["rows"], info["hfo"]["out_fs"], np.load(d / "hfo.npy", mmap_mode="r"), first_block=16, cache=d / "pyramid_hfo.npz",
                                reference=ref, left_out=left)
    return out


def _runs(mask: np.ndarray) -> list[tuple[int, int]]:
    edges = np.flatnonzero(np.diff(np.concatenate(([0], mask.astype(np.int8), [0]))))
    return list(zip(edges[::2], edges[1::2]))


def record_masks(record: SeegRecord, session: SeegSession | None) -> tuple[list[dict], list[dict]]:
    """(masks, flags) in the record's time. Masks: removed contacts over the whole record, rail / flat segments of the quality aids. Flags: stimulation on its two contacts."""
    masks, flags = [], []
    dur = record.duration
    if session is not None:
        for c in sorted(session.removed):
            masks.append(dict(channel=c, start=0.0, end=dur, status="invalid", reason="manual", source="removed"))
        q = session.quality() if session.quality_state() != "none" else None
        if q is not None:
            seg = q.info["seg_s"]
            f = q.features
            skip = q.skipped_segments  # (stimulation segments are not faults of the contact; the stimulation has its own flags)
            for i, c in enumerate(q.contacts):
                if c in session.removed:
                    continue
                for key, reason, limit in (("rail", "saturation", 0.001), ("flat", "flat", 0.05)):
                    for a, b in _runs((f[key][i] > limit) & ~skip):
                        masks.append(dict(channel=c, start=a * seg, end=b * seg, status="invalid", reason=reason, source="aids"))
    for s in record.stim_events:
        a, b = s.get("start"), s.get("end")
        if a is None and b is None:
            continue
        for c in s["contacts"]:
            if c in record.names:
                flags.append(dict(channel=c, start=float(a if a is not None else b), end=float(b if b is not None else a) + 0.05, status="suspect", reason="stim", source="log"))
    return masks, flags


def build_record_state(record: SeegRecord, session: SeegSession | None = None, cache_dir: str | Path | None = None, *, raw: dict | None = None, labels=None) -> tuple[ViewModel, list]:
    """A viewer state for one record: raw, and the stored stages when the session has a result. Returns (ViewModel, steps)."""
    cache = Path(cache_dir) if cache_dir is not None else (session.cache_dir if session is not None else None)
    if cache is not None:
        cache.mkdir(parents=True, exist_ok=True)
    sources = {"S0": (raw or {}).get("S0") or raw_source(record, cache)}
    if session is not None:
        sources.update(result_sources(record, session))
    masks, flags = record_masks(record, session)
    keys = list(sources)
    vm = ViewModel(sources, list(record.names), record.duration, masks_raw=annotated(masks), masks_final=annotated(masks), flags_final=flags, labels=labels or [],
                   panes=("S0", keys[-1]), timeline=Timeline.single(record.id, record.start_local, record.duration))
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
            parts = {"S0": (raw or {}).get(rec.id) or raw_source(rec, cache)}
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
    masks, flags = [], []
    for rec, ses, _ in built:
        m, f = record_masks(rec, ses)
        off = tl.segment(rec.id).offset
        masks += shift_masks(annotated(m), off)
        flags += shift_masks(f, off)
    vm = ViewModel(sources, names, tl.total, masks_raw=masks, masks_final=masks, flags_final=flags, labels=[], panes=("S0", keys[-1]), timeline=tl)
    if progress:
        progress(1.0, "完成")
    return dict(vm=vm, steps=[(k, s.label) for k, s in sources.items()], timeline=tl, records=[seg.id for seg in tl.segments], skipped=skipped,
                raw={rec.id: parts["S0"] for rec, _, parts in built})
