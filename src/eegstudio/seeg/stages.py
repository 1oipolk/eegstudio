"""The stored stages of the sEEG step ③ ("run up to this step", Qt-free): the whole record streamed through ``chain.blocks`` into a min/max pyramid
(``viewer_core.envelope.StreamingEnvelope``), kept in ``<work>/seeg/<id>/work/stages/<key>.npz`` (``key``: the chain's own key, S6: the main band before the
reference; H6: the HFO band before the reference, when the HFO band is on) with the signature it was made for (``stages.json``): a change of anything the step
depends on makes it stale. Steps ① ② need no stored stage (the raw signal with the marks; ② is computed on demand when it changes the signal), ④ is the stored
result itself. Before a run, the final step's two bands (S7 main, H7 HFO) and, before "run up to this step", step ③'s two bands (S6, H6) have a whole-record envelope
of their own (below), made in the background.
"""
from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

from ..viewer_core.envelope import StreamingEnvelope
from ..viewer_core.source import save_stage
from . import config as sc
from .chain import HFO_KEYS, blocks, stage_rows

STAGE_OF = {"s_filter": "S6"}  # the step's main stage
HFO_STAGE_OF = {"s_filter": "H6"}  # ... and its HFO stage (when the HFO band is on)


def keys_of(group, card: str) -> list[str]:
    """The chain's keys this step stores for the current table."""
    keys = [STAGE_OF[card]] if card in STAGE_OF else []
    if card in HFO_STAGE_OF and group.cfg["hfo"]["enabled"]:
        keys.append(HFO_STAGE_OF[card])
    return keys


def _dir(group, rid: str) -> Path:
    return group.sessions[rid].dir / "work" / "stages"


def _sig(group, rid: str, card: str) -> str:
    return group.step_sig(card) + "|" + group.sessions[rid].record_identity()


def _table(group, rid: str) -> dict:
    try:
        return json.loads((_dir(group, rid) / "stages.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def stage_file(group, rid: str, card: str, key: str | None = None) -> Path | None:
    """The stored stage of this step for this record (``key``: the chain's key, the step's main one by default), when it is for the current parameters and
    decisions."""
    key = key or STAGE_OF.get(card)
    t = _table(group, rid).get(key or "")
    if not key or t is None or t.get("sig") != _sig(group, rid, card):
        return None
    p = _dir(group, rid) / f"{key}.npz"
    return p if p.exists() else None


def stage_state(group, rid: str, card: str) -> str:
    """ran: every stage the step stores is there for the current table; none: none was ever made; stale: otherwise."""
    keys = keys_of(group, card)
    t = _table(group, rid)
    if not keys or all(t.get(k) is None for k in keys):
        return "none"
    return "ran" if all(stage_file(group, rid, card, k) is not None for k in keys) else "stale"


def run_stage(group, rid: str, card: str, progress=None, cancelled=lambda: False) -> Path:
    """Stream the record through the step's stages (main band, and HFO band when it is on) into their stored envelopes. Returns the main stage's file."""
    s = group.sessions[rid]
    rec = s.record
    p = sc.to_params(group.cfg)
    removed = group.removed_in(rid)
    keys = keys_of(group, card)
    n = rec.samples
    out = None
    for k_i, key in enumerate(keys):
        rows = stage_rows(rec, p, removed, key)
        env = StreamingEnvelope(len(rows), block=128)
        done = 0
        q = int(round(rec.fs / (p.hfo_out_fs if key.startswith("H") else p.out_fs)))
        for blk in blocks(rec, p, removed, s.intervals(), key, 0, n, cancelled=cancelled):
            env.feed(blk)
            done += blk.shape[1]
            if progress:
                progress(min((k_i + min(done * q / n, 1.0)) / len(keys), 1.0))
        d = _dir(group, rid)
        d.mkdir(parents=True, exist_ok=True)
        path = d / f"{key}.npz"
        save_stage(path, env, env.samples)
        t = _table(group, rid)
        t[key] = dict(sig=_sig(group, rid, card), file=path.name, rows=rows)
        tmp = d / "stages.json.tmp"
        tmp.write_text(json.dumps(t, ensure_ascii=False), encoding="utf-8")
        os.replace(tmp, d / "stages.json")
        out = out or path
    return out


# ---------------------------------------------------------------------------------------------- the previews: whole-record envelopes made in the background
PREVIEW_KEY = "S7"  # the chain's key of the referenced main band (viewer stage S5 while there is no current result); "H7": the HFO band (viewer stage S6);
#                    "S6" / "H6": step ③'s main / HFO band before the reference (viewer stages S3 / S4, while step ③ has no stored stage)
BEFORE_REFERENCE = ("S6", "H6")  # (their envelope does not depend on the reference: its settings are left out of their signature)
PREVIEW_BLOCK = 64  # samples per block of the stored envelope (at the main band's rate: 0.128 s at 500 Hz); a view up to 200 s is drawn from samples (pieces)
PREVIEW_VERSION = 1


def preview_sig(group, rid: str, p=None, removed=None, intervals=None, key: str = PREVIEW_KEY) -> str:
    """What a preview of a record is made of: the parameters of the chain (without the reference for the stages before it), the contacts removed in this record, the
    stretches handled, the data."""
    import hashlib
    from . import marks as mk
    ses = group.sessions[rid]
    p = sc.to_params(group.cfg) if p is None else p
    removed = group.removed_in(rid) if removed is None else removed
    iv = ses.intervals() if intervals is None else intervals
    pj = p.to_json()
    if key in BEFORE_REFERENCE:
        pj.pop("montage", None)
    if key in HFO_KEYS:  # (the HFO band looks the same whether the run stores it or it is only viewed: the switch is not part of what it is made of)
        pj["hfo_enabled"] = True
    else:  # (the main band does not depend on the HFO band's settings)
        for k in [k for k in pj if k.startswith("hfo_")]:
            pj.pop(k)
    blob = json.dumps([pj, sorted(removed), ses.record_identity(), mk.intervals_signature(iv), key, PREVIEW_BLOCK, PREVIEW_VERSION], sort_keys=True)
    return hashlib.sha1(blob.encode()).hexdigest()[:16]


def preview_file(group, rid: str, sig: str, key: str = PREVIEW_KEY) -> Path:
    """One file per signature (a new set of parameters makes a new file: a file a viewer still maps is never replaced, Windows could not)."""
    return _dir(group, rid) / f"{key}_{sig}.npz"


def load_preview(path: Path):
    """(levels, samples) of a stored preview envelope (mapped, not read), or None."""
    from ..viewer_core.source import npz_arrays
    try:
        z = npz_arrays(path)
        return [(int(b), z[f"lo{i}"], z[f"hi{i}"]) for i, b in enumerate(z["blocks"])], int(z["samples"])
    except (OSError, ValueError, KeyError, EOFError):
        return None


def make_preview(group, rid: str, sig: str, cancelled=lambda: False, key: str = PREVIEW_KEY):
    """Stream the record through the whole chain (as the run does) into the envelope; stored under its signature; the other signatures' files of this record are
    removed when nobody maps them. Returns (levels, samples)."""
    s = group.sessions[rid]
    rec = s.record
    p = sc.to_params(group.cfg)
    if key in HFO_KEYS and not p.hfo_enabled:  # (an HFO band that is only viewed: made all the same)
        p = dataclasses.replace(p, hfo_enabled=True)
    removed = group.removed_in(rid)
    rows = stage_rows(rec, p, removed, key)
    env = StreamingEnvelope(len(rows), block=PREVIEW_BLOCK)
    for blk in blocks(rec, p, removed, s.intervals(), key, 0, rec.samples, cancelled=cancelled):
        env.feed(blk)
    d = _dir(group, rid)
    d.mkdir(parents=True, exist_ok=True)
    path = preview_file(group, rid, sig, key)
    save_stage(path, env, env.samples)
    for old in d.glob(f"{key}_*.npz"):
        if old != path:
            try:
                old.unlink()
            except OSError:  # (mapped by a viewer: removed next time)
                pass
    return env.levels(), env.samples

