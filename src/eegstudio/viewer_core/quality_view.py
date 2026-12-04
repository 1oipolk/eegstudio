"""Quality masks for the viewer: geometry of the visible masks, a whole-record density strip, the bad-channel list, and the person's
overrides (dismiss a false alarm / add a bad stretch) that feed back into the pipeline as a modified first-round fit.

Mask item: ``{channel, start, end, reason, status}`` (seconds from the record start; status invalid | unknown | suspect | reconstructed).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

STATUS_COLORS = {"invalid": "#d0364a", "unknown": "#6b7a89", "suspect": "#e0a020", "reconstructed": "#00a6c8", "stim": "#3d8bff", "soft": "#f59aa5"}
MASK_TINT = {"invalid": 0.20, "unknown": 0.14, "suspect": 0.22, "reconstructed": 0.20, "stim": 0.24, "soft": 0.24}  # opacity of a mask's box under the traces (viewer_backend.py)
STATUS_NAMES = {"invalid": "无效", "unknown": "未知", "suspect": "疑似", "reconstructed": "重构", "stim": "电刺激", "soft": "软异常"}
HARD = ("invalid", "unknown")
# How a mask is drawn: its ``draw`` class when it has one (the sEEG branch: ``stim`` blue for the electrical stimulation, ``soft`` light red for a stretch with statistical
# reasons only), else its status. The status itself (what the processing and the export read) does not change.
DRAW_CLASSES = ("invalid", "unknown", "suspect", "reconstructed", "stim", "soft")
DRAWN_HARD = ("invalid", "unknown", "stim", "soft")  # drawn as masked (hidden / zeroed when the person chooses that display)


def draw_of(m: dict) -> str:
    return m.get("draw") or m.get("status", "invalid")


def mask_id(m: dict) -> str:
    key = f"{m['channel']}|{round(m['start'], 3)}|{round(m['end'], 3)}|{m.get('reason', '')}|{m.get('status', 'invalid')}"
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def load_quality(folder: str | Path) -> dict:
    return json.loads((Path(folder) / "quality.json").read_text(encoding="utf-8"))


def visible_masks(masks: list[dict], names: list[str], t0: float, t1: float, statuses=None) -> list[dict]:
    """Masks overlapping [t0, t1) on channels in ``names`` as rectangles in view fractions: ``row`` (index in ``names``), ``x0``, ``x1``."""
    index = {n: i for i, n in enumerate(names)}
    span = t1 - t0
    out = []
    for m in masks:
        if m["channel"] not in index or m["end"] <= t0 or m["start"] >= t1:
            continue
        if statuses is not None and m.get("status", "invalid") not in statuses:
            continue
        out.append(dict(row=index[m["channel"]], x0=(max(m["start"], t0) - t0) / span, x1=(min(m["end"], t1) - t0) / span,
                        status=m.get("status", "invalid"), reason=m.get("reason", ""), id=mask_id(m), draw=draw_of(m)))
    return out


STATUS_CODES = ("invalid", "unknown", "suspect", "reconstructed")


class MaskTable:
    """The masks of a record as arrays, built once: what is in view is then picked by comparing numbers (a timeline of many hours holds ten thousand masks and
    a frame cannot afford to look at each one in Python)."""

    def __init__(self, masks: list[dict]):
        self.channels = {c: i for i, c in enumerate(sorted({m["channel"] for m in masks}))}
        n = self.n = len(masks)
        self.ch = np.fromiter((self.channels[m["channel"]] for m in masks), np.int64, n)
        self.start = np.fromiter((m["start"] for m in masks), np.float64, n)
        self.end = np.fromiter((m["end"] for m in masks), np.float64, n)
        self.status = np.fromiter((DRAW_CLASSES.index(draw_of(m)) if draw_of(m) in DRAW_CLASSES else 0 for m in masks), np.int64, n)  # (the drawing class)

    def rects(self, names: list[str], t0: float, t1: float, px: float) -> list[dict]:
        """Masks overlapping [t0, t1) on the channels in ``names`` (their row = index in ``names``) as rectangles in view fractions, touching ones of one row and
        status merged at the resolution of ``px`` pixels."""
        row_of = np.full(len(self.channels), -1, np.int64)
        for i, name in enumerate(names):
            if name in self.channels:
                row_of[self.channels[name]] = i
        row = row_of[self.ch]
        sel = (self.end > t0) & (self.start < t1) & (row >= 0)
        if not sel.any():
            return []
        span = t1 - t0
        x0 = (np.maximum(self.start[sel], t0) - t0) / span * px
        x1 = (np.minimum(self.end[sel], t1) - t0) / span * px
        r, a, e, st = merge_pixel_rects(row[sel], x0, x1, self.status[sel])
        return [dict(row=int(i), x0=float(u) / px, x1=float(v) / px, status=DRAW_CLASSES[int(k)], reason="", id="") for i, u, v, k in zip(r, a, e, st)]


def overview_strip(masks: list[dict], duration: float, bins: int, n_channels: int, statuses=HARD) -> np.ndarray:
    """Fraction of channels masked in each of ``bins`` equal time bins (0..1), for the overview bar."""
    sel = [m for m in masks if m.get("status", "invalid") in statuses]
    if not sel:
        return np.zeros(bins)
    edge = duration / bins
    a = np.clip(np.array([m["start"] for m in sel]), 0.0, duration)
    b = np.clip(np.array([m["end"] for m in sel]), 0.0, duration)
    ok = b > a
    a, b = a[ok], b[ok]
    # overlap of every mask with every bin it touches, by cumulative sums: no Python loop over bins
    edges = np.arange(bins + 1) * edge
    i0 = np.minimum((a // edge).astype(int), bins - 1)
    i1 = np.minimum(np.ceil(b / edge).astype(int), bins)
    acc = np.zeros(bins + 1)
    cover = lambda x: np.clip(x[:, None] - edges[None, :-1], 0.0, edge)  # noqa: E731 (a few thousand masks x bins: small)
    if len(a) * bins <= 4_000_000:
        acc[:bins] = (cover(b) - cover(a)).sum(axis=0)
    else:  # very many masks: bin by bin from sorted starts
        for lo, hi in zip(a, b):
            for i in range(int(lo // edge), min(int(np.ceil(hi / edge)), bins)):
                acc[i] += max(0.0, min(hi, (i + 1) * edge) - max(lo, i * edge))
    return np.clip(acc[:bins] / edge / max(n_channels, 1), 0.0, 1.0)


def merge_pixel_rects(row: np.ndarray, x0: np.ndarray, x1: np.ndarray, status: np.ndarray, tol: float = 0.5, min_width: float = 1.0):
    """Rectangles of one row and status that touch (within ``tol`` px) become one, and none is thinner than ``min_width`` px: thousands of one-second masks on
    a view of many hours collapse into the few runs the eye can tell apart. Vectorised: returns (row, x0, x1, status) arrays."""
    if len(x0) == 0:
        return row, x0, x1, status
    gid = row.astype(np.int64) * 16 + status.astype(np.int64)
    order = np.lexsort((x0, gid))
    gid, x0, x1, row, status = gid[order], x0[order], x1[order], row[order], status[order]
    big = float(max(x1.max(), 1.0) * 4 + 10)  # keeps the groups apart on one number line
    off = np.unique(gid, return_inverse=True)[1] * big
    a, e = x0 + off, x1 + off
    run_end = np.maximum.accumulate(e)
    start = np.ones(len(a), bool)
    start[1:] = a[1:] > run_end[:-1] + tol
    idx = np.flatnonzero(start)
    ends = np.maximum.reduceat(e, idx)
    nx0, nx1 = a[idx] - off[idx], ends - off[idx]
    return row[idx], nx0, np.maximum(nx1, nx0 + min_width), status[idx]


def bad_list(masks: list[dict], statuses=HARD, min_seconds: float = 0.0) -> list[dict]:
    """The list shown next to the viewer: one row per masked stretch, sorted by time; ``id`` is stable for overrides."""
    rows = [dict(id=mask_id(m), channel=m["channel"], start=m["start"], end=m["end"], duration=m["end"] - m["start"], reason=m.get("reason", ""),
                 status=m.get("status", "invalid")) for m in masks if m.get("status", "invalid") in statuses and m["end"] - m["start"] >= min_seconds]
    return sorted(rows, key=lambda r: (r["start"], r["channel"]))


def bad_groups(masks: list[dict], statuses=("invalid",), gap: float = 1.0) -> list[dict]:
    """The bad stretches of ALL channels as one list of time spans: masks of any channel that overlap or lie at most ``gap`` seconds apart are one row
    (several channels usually go bad together). Each row: ``start``, ``end``, ``duration``, ``channels`` (sorted), ``reasons``, ``members`` (the masks, for
    taking the whole row back), ``id`` (stable: its first member's id and its length)."""
    rows = sorted((m for m in masks if m.get("status", "invalid") in statuses and m["end"] > m["start"]), key=lambda m: m["start"])
    out: list[dict] = []
    cur = None
    for m in rows:
        if cur is not None and m["start"] <= cur["end"] + gap:
            cur["end"] = max(cur["end"], m["end"])
            cur["members"].append(m)
            continue
        cur = dict(start=m["start"], end=m["end"], members=[m])
        out.append(cur)
    for g in out:
        g["channels"] = sorted({m["channel"] for m in g["members"]})
        g["reasons"] = sorted({r for m in g["members"] for r in m.get("reason", "").split(";") if r})
        g["duration"] = g["end"] - g["start"]
        g["id"] = f"{mask_id(g['members'][0])}+{len(g['members'])}"
    return out


WHOLE_RECORD = ("removed", "proposed")  # reasons of a contact struck out for the whole record: not a stretch (they would fill a lane)


def lane_spans(masks: list[dict]) -> list[tuple[float, float, str]]:
    """The sEEG lanes: (start, end, class) where at least one contact has a stretch, per drawing class: ``stim`` (the stimulation lane), ``invalid`` and ``soft``
    (the bad-stretch lane); a contact struck out for the whole record is not a stretch."""
    out = []
    for cls in ("stim", "invalid", "soft"):
        sel = [m for m in masks if draw_of(m) == cls and m.get("reason") not in WHOLE_RECORD]
        for g in bad_groups(sel, ("invalid", "unknown", "suspect"), gap=0.0):
            out.append((g["start"], g["end"], cls))
    return sorted(out)


def union_spans(masks: list[dict], statuses=HARD) -> list[tuple[float, float, str]]:
    """Time spans where at least one channel is masked (any channel), per status: (start, end, status) sorted by start. For the "bad" label lane."""
    out = []
    for st in statuses:
        for g in bad_groups(masks, (st,), gap=0.0):
            out.append((g["start"], g["end"], st))
    return sorted(out)


def seconds_per_channel(masks: list[dict], statuses=HARD) -> dict[str, float]:
    out: dict[str, float] = {}
    for m in masks:
        if m.get("status", "invalid") in statuses:
            out[m["channel"]] = out.get(m["channel"], 0.0) + (m["end"] - m["start"])
    return out


# ------------------------------------------------------------------------------------------------ overrides
@dataclass
class QcOverride:
    action: str  # "dismiss": this is not a bad stretch | "add": mark this stretch bad
    channel: str
    start: float
    end: float
    by: str
    note: str = ""
    at: str = ""
    target: str = ""  # id of the mask that was dismissed (informational)
    status: str = ""  # dismiss only masks of this status ("" = every hard mask); the viewer sets it so an 'invalid' dismissal never deletes 'unknown' processing states

    def __post_init__(self):
        if self.action not in ("dismiss", "add"):
            raise ValueError("action must be 'dismiss' or 'add'")
        if not (np.isfinite(self.start) and np.isfinite(self.end)) or self.end <= self.start:
            raise ValueError("an override needs a finite start < end")
        if not self.by.strip():
            raise ValueError("an override needs the name of the person who made it")
        if not self.at:
            self.at = datetime.now(timezone.utc).isoformat(timespec="seconds")


def _subtract(rows: list[tuple[float, float, dict]], a: float, b: float) -> list[tuple[float, float, dict]]:
    """Take [a, b] out of the masks. A person looks at the ANNOTATION of a mask (it starts ``lead`` seconds before the ``start`` that gates the processing, see
    masks.py), so [a, b] is taken out of that: the pieces left keep the gate only where the annotation still reaches it, and what is left of the lead is shortened."""
    out = []
    for s, e, meta in rows:
        lead = float(meta.get("lead", 0.0) or 0.0)
        ann = s - lead  # where the annotation starts
        if e <= a or ann >= b:
            out.append((s, e, meta))
            continue
        if ann < a and s < a:  # a left piece: it keeps its gate start and its lead
            out.append((s, min(e, a), meta))
        if e > b:  # a right piece starts at b at the earliest, with whatever is left of the lead
            ns = max(s, b)
            out.append((ns, e, dict(meta, lead=max(0.0, ns - max(ann, b)))))
    return out


def apply_overrides(masks: list[dict], overrides: list[QcOverride]) -> list[dict]:
    """Masks after the person's decisions, applied in order. A dismissal removes exactly its time range from that channel's hard masks
    (a mask partly covered is split); an addition becomes an 'invalid' mask with reason 'manual'. Touching masks of one channel and
    status are merged."""
    per: dict[str, list[tuple[float, float, dict]]] = {}
    for m in masks:
        per.setdefault(m["channel"], []).append((m["start"], m["end"], m))
    for o in overrides:
        rows = per.setdefault(o.channel, [])
        if o.action == "dismiss":
            def dismissible(r):  # only hard masks can be dismissed, and only of the requested status when one is given
                st = r[2].get("status", "invalid")
                return st in HARD and (not o.status or st == o.status)

            keep = [r for r in rows if not dismissible(r)]
            hard = [r for r in rows if dismissible(r)]
            per[o.channel] = keep + _subtract(hard, o.start, o.end)
        else:
            rows.append((o.start, o.end, dict(channel=o.channel, reason="manual", status="invalid")))
    out = []
    for ch, rows in per.items():
        by_status: dict[tuple, list[tuple[float, float, dict]]] = {}
        for s, e, meta in rows:  # (merged per status and drawing class: the sEEG stimulation never melts into a bad stretch of the same contact; EEG masks have no class)
            by_status.setdefault((meta.get("status", "invalid"), meta.get("draw") or ""), []).append((s, e, meta))
        for (status, _cls), items in by_status.items():
            merged: list[list] = []
            for s, e, meta in sorted(items, key=lambda r: r[0]):
                if merged and s <= merged[-1][1]:
                    merged[-1][1] = max(merged[-1][1], e)
                    reasons = set(filter(None, (merged[-1][2].get("reason", "") + ";" + meta.get("reason", "")).split(";")))
                    first = merged[-1]
                    ann = min(first[0] - float(first[2].get("lead", 0.0) or 0.0), s - float(meta.get("lead", 0.0) or 0.0))  # the earliest evidence of the two
                    merged[-1][2] = dict(first[2], reason=";".join(sorted(reasons)), lead=max(0.0, first[0] - ann))
                else:
                    merged.append([s, e, dict(meta)])
            out.extend(dict(m, channel=ch, start=s, end=e, status=status) for s, e, m in merged)
    return sorted(out, key=lambda m: (m["start"], m["channel"]))


def save_overrides(path: str | Path, overrides: list[QcOverride]) -> None:
    Path(path).write_text(json.dumps([asdict(o) for o in overrides], ensure_ascii=False, indent=1), encoding="utf-8")


def load_overrides(path: str | Path) -> list[QcOverride]:
    p = Path(path)
    return [QcOverride(**d) for d in json.loads(p.read_text(encoding="utf-8"))] if p.exists() else []
