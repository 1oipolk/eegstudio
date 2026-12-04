"""The stored stages of the sEEG steps ③ and ④ ("run up to this step", Qt-free): the whole record streamed through ``chain.blocks`` into a min/max pyramid
(``viewer_core.envelope.StreamingEnvelope``), kept in ``<work>/seeg/<id>/work/stages/<key>.npz`` (``key``: the chain's own key, S5 / S6) with the signature it was
made for (``stages.json``): a change of anything the step depends on makes it stale. Steps ① ② need no stored stage (the raw signal with the marks; ② is computed on
demand when it changes the signal), ⑤ and ⑥ are the stored result itself.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..viewer_core.envelope import StreamingEnvelope
from ..viewer_core.source import save_stage
from . import config as sc
from .chain import blocks, stage_rows

STAGE_OF = {"s_hp": "S5", "s_lp": "S6"}


def _dir(group, rid: str) -> Path:
    return group.sessions[rid].dir / "work" / "stages"


def _sig(group, rid: str, card: str) -> str:
    return group.step_sig(card) + "|" + group.sessions[rid].record_identity()


def _table(group, rid: str) -> dict:
    try:
        return json.loads((_dir(group, rid) / "stages.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def stage_file(group, rid: str, card: str) -> Path | None:
    """The stored stage of this step for this record, when it is for the current parameters and decisions."""
    key = STAGE_OF.get(card)
    t = _table(group, rid).get(key or "")
    if not key or t is None or t.get("sig") != _sig(group, rid, card):
        return None
    p = _dir(group, rid) / f"{key}.npz"
    return p if p.exists() else None


def stage_state(group, rid: str, card: str) -> str:
    key = STAGE_OF.get(card)
    t = _table(group, rid).get(key or "")
    if t is None:
        return "none"
    return "ran" if stage_file(group, rid, card) is not None else "stale"


def run_stage(group, rid: str, card: str, progress=None, cancelled=lambda: False) -> Path:
    key = STAGE_OF[card]
    s = group.sessions[rid]
    rec = s.record
    p = sc.to_params(group.cfg)
    removed = group.removed_in(rid)
    rows = stage_rows(rec, p, removed, key)
    env = StreamingEnvelope(len(rows), block=128)
    n = rec.samples
    done = 0
    for blk in blocks(rec, p, removed, s.intervals(), key, 0, n, cancelled=cancelled):
        env.feed(blk)
        done += blk.shape[1]
        if progress:
            q = int(round(rec.fs / p.out_fs)) if key == "S6" else 1
            progress(min(done * q / n, 1.0))
    d = _dir(group, rid)
    d.mkdir(parents=True, exist_ok=True)
    path = d / f"{key}.npz"
    save_stage(path, env, env.samples)
    t = _table(group, rid)
    t[key] = dict(sig=_sig(group, rid, card), file=path.name, rows=rows)
    tmp = d / "stages.json.tmp"
    tmp.write_text(json.dumps(t, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, d / "stages.json")
    return path
