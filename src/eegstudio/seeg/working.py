"""The viewer's state while the person works through the sEEG steps (Qt-free): the patient's records on one timeline, one stage per step.

    S0 原始 · S1 ① 相关性（原始） · S2 ② 坏段处理后 · S3 ③ 主频带（参考前） · S4 ③ HFO（参考前） · S5 ④ 主频带（参考后） · S6 ④ HFO（参考后）

The HFO stages (S4, S6) are always there: with the HFO switch of step ③ off they are made for the viewer only, from the card's HFO settings (labelled "view only":
a run neither makes nor stores them). S0 and S1 are the raw signal (S1 shares its pyramid; what differs is what is looked at: the contacts struck out or ticked, the stimulation windows, the assessed
stretches); S2 is the raw signal unless the handling of the stretches changes it (zero / neighbours: then computed on demand); S3 and S4 (S4 only with the HFO band
on) are computed on demand for a window, or drawn from the stored stages after "run up to this step" (``seeg/stages.py``; before that, with a whole-record
envelope made in the background); S5 and S6 are the stored result when it is
the current one, else computed on demand (each with its whole-record envelope made in the background). The chain keeps its own keys for these stages
(``chain.STAGE_KEYS``: S4 handled, S6 main band, S7 referenced, H6 HFO band, H7 referenced; ``CHAIN_KEY``). The masks are one list for every stage: contacts removed (confirmed: ``removed``; ticked but not confirmed yet: ``proposed``, as
suspect), the stimulation windows, every stretch the assessment found; the person's decisions on them (dismiss, own marks) apply on top.
"""
from __future__ import annotations

import copy
import dataclasses
from pathlib import Path

import numpy as np

from ..pipeline.masks import annotated
from ..viewer_core import quality_view as qv
from ..viewer_core.reference import BIPOLAR, SEEG
from ..viewer_core.source import ArraySource, ComputedSource, ComputedStagedSource
from ..viewer_core.timeline import Timeline, TimelineSource, shift_masks
from ..viewer_core.viewmodel import ViewModel
from . import assess as asx
from . import config as sc
from . import marks as mk
from .chain import changes_raw, stage_rows, window
from .stages import load_preview, preview_file, preview_sig, stage_file
from .viewer_state import raw_source, shift_overrides, split_overrides

STEP_STAGES = ("S0", "S1", "S2", "S3", "S4", "S5", "S6")
LABELS = {"S0": "原始（单极）", "S1": "① 相关性（原始，剔除的触点）", "S2": "② 坏段处理后", "S3": "③ 滤波：主频带（参考前）", "S4": "③ 滤波：HFO（参考前）",
          "S5": "④ 重参考后：主频带", "S6": "④ 重参考后：HFO"}
SHORT = {"S0": "原始", "S1": "①相关", "S2": "②坏段", "S3": "③主频带", "S4": "③HFO", "S5": "④参考", "S6": "④HFO"}
CHAIN_KEY = {"S2": "S4", "S3": "S6", "S4": "H6", "S5": "S7", "S6": "H7"}  # viewer stage -> the chain's own key (``chain.window`` / ``chain.blocks``)
MAIN_KEY, HFO_KEY = "S5", "S6"  # the stored result's two bands (the aligned view, the release of mapped files)
VIEW_ONLY = "（仅查看，不存盘）"  # (the HFO stages while the switch of step 3 is off: made for the viewer only)


def _copy(src, key: str):
    s = copy.copy(src)
    s.key, s.label = key, LABELS[key]
    return s


def record_masks(group, rid: str) -> list[dict]:
    """The masks of one record in its own time, without the person's decisions (see the module's description)."""
    s = group.sessions[rid]
    rec = s.record
    out: list[dict] = []
    confirmed = set(group.removed_in(rid))
    proposed = set(asx.removed_in(rid, group.proposed_removed(), group.cfg, rec.contacts)) - confirmed
    for c in sorted(confirmed):
        out.append(dict(channel=c, start=0.0, end=rec.duration, status="unknown", reason="removed", source="removed"))  # (drawn over the whole record; a decision of step ①, not a stretch to judge in the list)
    for c in sorted(proposed):
        out.append(dict(channel=c, start=0.0, end=rec.duration, status="suspect", reason="proposed", source="assess"))
    st = group.cfg["stim"]
    out += [m for m in mk.auto_marks(rec, s.quality(), (st["margin_before_s"], st["margin_after_s"]), st["open_s"]) if m["reason"] == "stim" and m["channel"] not in confirmed]
    a = group.assessment()
    it = next((x for x in a["items"] if x.id == rid), None) if a is not None else None
    if it is not None:
        out += asx.stretch_marks(it, sorted(confirmed))
    return out


def record_sources(group, rid: str, cache: Path | None, raw=None) -> dict:
    s = group.sessions[rid]
    rec = s.record
    p = sc.to_params(group.cfg)
    # the HFO band is always there to be LOOKED at (2026-12-10): with the switch of step 3 off it is made from the card's HFO settings on demand, only for the viewer
    # (not stored by a run, not exported: "view only"); the switch decides whether the run makes and stores it
    pv = p if p.hfo_enabled else dataclasses.replace(p, hfo_enabled=True)
    view_only = "" if p.hfo_enabled else VIEW_ONLY
    removed = group.removed_in(rid)
    kept = [c for c in rec.contacts if c not in set(removed)]
    iv = s.intervals()
    s0 = raw if raw is not None else raw_source(rec, cache)
    out = {"S0": s0, "S1": _copy(s0, "S1")}
    out["S2"] = (ComputedSource("S2", LABELS["S2"], kept, rec.fs, rec.duration, lambda a, b: window(rec, p, removed, iv, "S4", a, b, warmup=0.0), reference=SEEG,
                                left_out=removed, baseline=s0.baseline()[[rec.names.index(c) for c in kept]])
                 if changes_raw(p.stim_handling) or changes_raw(p.bad_handling) else _copy(s0, "S2"))
    for key, fs in (("S3", p.out_fs), ("S4", pv.hfo_out_fs)):  # step ③: the main band and the HFO band, before the reference
        ck = CHAIN_KEY[key]
        q = pv if ck == "H6" else p
        f = stage_file(group, rid, "s_filter", ck)
        label = LABELS[key] + (view_only if ck == "H6" else "")
        args = (key, label, kept, fs, rec.duration, (lambda a, b, ck=ck, q=q: window(rec, q, removed, iv, ck, a, b)))
        if f is not None:
            out[key] = ComputedStagedSource(*args, reference=SEEG, left_out=removed, stage_file=f)
            continue
        out[key] = ComputedSource(*args, reference=SEEG, left_out=removed)
        _attach_preview(out[key], group, rid, q, removed, iv, ck)  # (no stored stage: the whole-record envelope made in the background stands in)
    ref = BIPOLAR if p.montage.kind == "bipolar" else SEEG
    if s.result_state() == "fresh":
        info = s.result_info()
        d = s.result_dir
        left = set(rec.names) - set(info["rows"]) if ref != BIPOLAR else set()
        out["S5"] = ArraySource("S5", LABELS["S5"], info["rows"], info["main"]["fs"], np.load(d / "main.npy", mmap_mode="r"), first_block=16, cache=d / "pyramid_main.npz",
                                reference=ref, left_out=left)
        if info.get("hfo") and (d / "hfo.npy").exists():
            out["S6"] = ArraySource("S6", LABELS["S6"], info["rows"], info["hfo"]["out_fs"], np.load(d / "hfo.npy", mmap_mode="r"), first_block=16,
                                    cache=d / "pyramid_hfo.npz", reference=ref, left_out=left)
        else:  # (a result without the HFO band: the band computed on demand for the viewer, from the same chain and reference)
            out["S6"] = ComputedSource("S6", LABELS["S6"] + VIEW_ONLY, info["rows"], pv.hfo_out_fs, rec.duration, (lambda a, b: window(rec, pv, removed, iv, "H7", a, b)),
                                       reference=ref, left_out=left)
            _attach_preview(out["S6"], group, rid, pv, removed, iv, "H7")
    else:
        rows = stage_rows(rec, p, removed, "S7")
        for key, fs in (("S5", p.out_fs), ("S6", pv.hfo_out_fs)):
            ck = CHAIN_KEY[key]
            q = pv if ck == "H7" else p
            out[key] = ComputedSource(key, LABELS[key] + "（预览）" + (view_only if ck == "H7" else ""), rows, fs, rec.duration,
                                      (lambda a, b, ck=ck, q=q: window(rec, q, removed, iv, ck, a, b)), reference=ref,
                                      left_out=set(rec.names) - set(rows) if ref != BIPOLAR else set())
            _attach_preview(out[key], group, rid, q, removed, iv, ck)
    return out


def _attach_preview(src, group, rid, p, removed, iv, ck) -> None:
    """The whole-record envelope of this band: stored under what it is made of (attached now), or made in the background (``ui/seeg_binding.py``, ``src.preview``)."""
    sig = preview_sig(group, rid, p, removed, iv, ck)
    got = load_preview(preview_file(group, rid, sig, ck))
    if got is not None:
        src.attach_stage(got[0], got[1], sig)
    src.preview = dict(rid=rid, sig=sig, key=ck)


def build_working_state(group, cache_dir: str | Path | None = None, *, raw: dict | None = None, results: bool = True, progress=None, only: list[str] | None = None) -> dict:
    """The patient's records (those of the group) on one timeline, one stage per step. Returns dict(vm, steps, timeline, records, skipped, raw, base_masks, overrides,
    save_overrides) like ``viewer_state.build_timeline_state``. ``results=False``: the stored results are not mapped (while a new one is being written); ``only``: these
    records of the group (the open one alone, shown at once while the timeline is built)."""
    built, skipped = [], []
    ids = [r for r in group.ids if only is None or r in only]
    for k, rid in enumerate(ids):
        if progress:
            progress(k / max(len(ids), 1), f"载入 {rid}（{k + 1}/{len(ids)}）")
        try:
            s = group.sessions[rid]
            cache = Path(cache_dir) / rid if cache_dir is not None else s.cache_dir
            cache.mkdir(parents=True, exist_ok=True)
            srcs = record_sources(group, rid, cache, (raw or {}).get(rid))
            if not results:
                srcs = {k2: v for k2, v in srcs.items() if not isinstance(v, ArraySource)}
            built.append((rid, srcs))
        except Exception as e:  # one unreadable record must not hide the others
            skipped.append((rid, f"{type(e).__name__}: {e}"))
    if not built:
        raise ValueError("没有可显示的记录：" + "；".join(f"{i} {r}" for i, r in skipped))
    recs = {rid: group.sessions[rid].record for rid, _ in built}
    names = list(dict.fromkeys(c for rid, _ in built for c in recs[rid].contacts))
    tl = Timeline.build([(rid, recs[rid].start_local, recs[rid].duration) for rid, _ in built])
    by_id = dict(built)
    sources = {}
    for key in STEP_STAGES:
        pieces = [(seg, by_id[seg.id].get(key)) for seg in tl.segments]
        if any(src is not None for _, src in pieces):
            label = next(src.label for _, src in pieces if src is not None)
            sources[key] = TimelineSource(key, label, names, tl, pieces, union=True)
    base, overrides, sessions = [], [], {}
    for rid, _ in built:
        off = tl.segment(rid).offset
        base += shift_masks(annotated(record_masks(group, rid)), off)
        sessions[rid] = group.sessions[rid]
        overrides += shift_overrides(group.sessions[rid].overrides(), off)
    masks = qv.apply_overrides(base, overrides)
    last = MAIN_KEY if MAIN_KEY in sources else list(sources)[-1]
    vm = ViewModel(sources, names, tl.total, masks_raw=masks, masks_final=[], flags_final=[], labels=[], panes=("S0", last), timeline=tl)
    if progress:
        progress(1.0, "完成")

    def save_overrides(decisions: list) -> None:
        for rid, mine in split_overrides(decisions, tl).items():
            if rid in sessions:
                sessions[rid].save_overrides(mine)

    return dict(vm=vm, steps=[(k, s.label) for k, s in sources.items()], timeline=tl, records=[seg.id for seg in tl.segments], skipped=skipped,
                raw={rid: srcs["S0"] for rid, srcs in built}, base_masks=base, overrides=overrides, save_overrides=save_overrides)
