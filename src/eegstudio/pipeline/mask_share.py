"""How much of a stretch of a record the first quality round took away: the share of the channel time that is masked (what the repair step zeroes or interpolates),
the share of the time in which many channels are masked at once (a model, or a person, sees almost nothing then), and the share that is only flagged (the clip policy
"flag": the signal is kept). Shown next to every seizure on the judging page; the same numbers ``spikes/seizure_masks.py`` prints for a whole record.

The masks are the first round's (``fitted.json``), as annotations (each starts where its evidence starts, ``masks.annotated``). Warm-ups are not counted: they are the
start of the record, not a property of the signal."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .masks import annotated

SKIP = ("filter_warmup", "quality_warmup", "notch_warmup")
GRID = 0.25  # seconds: the resolution of "many channels at once"


@dataclass
class MaskIndex:
    """The masks of one record as arrays: ``names`` (the channels), and per kind the start, end and channel index of every interval."""
    names: list[str]
    masked: tuple[np.ndarray, np.ndarray, np.ndarray]
    flagged: tuple[np.ndarray, np.ndarray, np.ndarray]


def _arrays(items: list[dict], names: list[str]):
    rows = [(i["start"], i["end"], names.index(i["channel"])) for i in items if i.get("channel") in names and i["end"] > i["start"]]
    if not rows:
        return np.empty(0), np.empty(0), np.empty(0, int)
    a = np.array(rows, float)
    return a[:, 0], a[:, 1], a[:, 2].astype(int)


def index_of(fitted: dict) -> MaskIndex:
    """From a ``fitted.json`` (as a dict)."""
    names = list(fitted["names"])
    masks = [m for m in annotated(fitted.get("masks", [])) if m.get("status", "invalid") in ("invalid", "unknown") and not any(k in m.get("reason", "") for k in SKIP)]
    flags = [f for f in annotated(fitted.get("flags", [])) if "saturation" in f.get("reason", "") or "clip_episode" in f.get("reason", "")]
    return MaskIndex(names, _arrays(masks, names), _arrays(flags, names))


def load_index(path: str | Path) -> MaskIndex | None:
    """None when the file is not there or is being written (the caller shows nothing rather than failing)."""
    try:
        return index_of(json.loads(Path(path).read_text(encoding="utf-8")))
    except (OSError, ValueError, KeyError):
        return None


def _merged(starts, ends, chan, c, t0, t1):
    sel = chan == c
    a, b = np.maximum(starts[sel], t0), np.minimum(ends[sel], t1)
    keep = b > a
    a, b = a[keep], b[keep]
    order = np.argsort(a)
    out: list[list[float]] = []
    for x, y in zip(a[order], b[order]):
        if out and x <= out[-1][1]:
            out[-1][1] = max(out[-1][1], y)
        else:
            out.append([x, y])
    return out


def shares(kind, n_channels: int, t0: float, t1: float, wide: int) -> tuple[float, float]:
    """(share of the channel time covered, share of the time in which at least ``wide`` channels are covered at once) in [t0, t1)."""
    starts, ends, chan = kind
    if t1 <= t0 or not len(starts):
        return 0.0, 0.0
    cells = max(1, int(np.ceil((t1 - t0) / GRID)))
    count = np.zeros(cells, int)
    total = 0.0
    for c in np.unique(chan[(ends > t0) & (starts < t1)]):
        edge = np.zeros(cells + 1, int)  # (per channel, so that two stretches of one channel in the same cell count the channel once)
        for a, b in _merged(starts, ends, chan, c, t0, t1):
            total += b - a
            edge[min(cells - 1, int((a - t0) // GRID))] += 1
            edge[min(cells, int(np.ceil((b - t0) / GRID)))] -= 1
        count += np.cumsum(edge)[:cells] > 0
    return total / (n_channels * (t1 - t0)), float((count >= wide).mean())


def stretch(index: MaskIndex, t0: float, t1: float) -> dict:
    """The numbers of [t0, t1) seconds of the record: ``masked`` and ``blind`` (many channels masked at once) as fractions, and ``flagged``."""
    n = len(index.names)
    wide = min(10, max(2, (n + 1) // 2))
    masked, blind = shares(index.masked, n, t0, t1, wide)
    flagged, _ = shares(index.flagged, n, t0, t1, wide)
    return dict(masked=masked, blind=blind, flagged=flagged, wide=wide)


def text(s: dict) -> tuple[str, str]:
    """(the short text of a row, the longer one for its tip)."""
    short = f"掩码 {100 * s['masked']:.0f} %"
    tip = f"这一段里被第一轮质量检测掩码（置零/插值）的通道时间占 {100 * s['masked']:.1f} %；同时有 ≥{s['wide']} 个通道被掩码的时间占 {100 * s['blind']:.1f} %"
    if s["flagged"] > 0:
        short += f" · 限幅标记 {100 * s['flagged']:.0f} %"
        tip += f"；只标记、没有置零的限幅（全头限幅事件或“只标记”策略）占 {100 * s['flagged']:.1f} %"
    return short, tip
