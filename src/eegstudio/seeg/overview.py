"""Step ①'s picture of the patient's whole timeline (Qt-free, 2026-12-08): for the contact (or the shaft) chosen in step ①'s list, the coarse time-frequency
picture over ALL records and ALL their time, the records side by side along x (a small gap between them, each with its own clock), drawn from the coarse
spectrogram the aids already hold (``spectro.npy``: per contact, per 10 s segment, 48 log-spaced bins 0.5-500 Hz): no pass over the signal, one selection in a
few milliseconds.

* **a contact**: its picture (the bins that hold something, low frequencies at the bottom) and, under it, two lanes of step ①'s evidence per 10 s segment:
  ``corr`` (the neighbour correlation: grey from dark = 0 to light = 1; red where step ① counts the segment as an outlier) and ``gain`` (the gain against the
  shaft's median: grey from dark = 0 to light = 1.5; purple below 0; bright purple where the segment is inverted). Light blue: segments step ① leaves out (the
  stimulation windows with their margins).
* **a shaft**: one strip per contact (the picture pressed into the strip's height), with a thin lane of its flagged segments (red: outlier, purple: inverted) at the
  bottom of each strip; contacts the person removed are greyed.

Colours: ``common`` = one range for every contact of the patient (2nd-98th percentile over all records, all contacts, sampled), so a contact of another spectral
shape stands out; ``own`` = this contact's (the shaft's) own range.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field
from datetime import datetime, timedelta

import numpy as np

from ..viewer_core.analysis import colormap
from .quality import Quality, bin_edges

GAP = 6  # pixels between two records
LANE = 11  # pixels of one evidence lane
LANE_GAP = 3
STRIP_LANE = 3  # pixels of a shaft strip's evidence lane
COLORS = dict(low=(208, 54, 74), neg=(150, 60, 190), neg_soft=(196, 160, 222), cut=(170, 200, 240), gap=(236, 239, 242), removed=200)
TICK_PX = 70  # the least room between two labelled times


@dataclass
class Part:
    """One record of the timeline: its coarse spectrogram (contacts of the record, segments, bins), the per-segment evidence of step ①, its clock."""
    rid: str
    start_local: str
    duration: float
    seg_s: float
    contacts: list[str]
    spec: np.ndarray  # (contacts, segments, bins), float16, memory-mapped
    edges: np.ndarray
    nbcorr: np.ndarray | None = None  # (contacts, segments)
    shgain: np.ndarray | None = None
    cut: np.ndarray | None = None  # (segments,) bool: left out by step ① (stimulation windows, events of the whole recording are not known here)
    have: np.ndarray | None = None  # (bins,) bool: bins that hold something (the lowest log bins are narrower than the spectrum's resolution: NaN)
    row_of: dict = field(default_factory=dict)


def parts_of(group) -> list[Part]:
    """The records of the patient that have their aids (in timeline order)."""
    from .assess import stim_cuts
    out = []
    for rid in group.ids:
        s = group.sessions[rid]
        if s.quality_state() == "none":
            continue
        q = Quality(s.quality_dir)
        info = q.info
        seg_s = float(info.get("seg_s", 10.0))
        spec = q.spectro
        f = q.features
        nseg = spec.shape[1]
        cut = np.zeros(nseg, bool)
        for a, b in stim_cuts(s.record, group.cfg):
            cut[max(int(a // seg_s), 0):min(int(b // seg_s) + 1, nseg)] = True
        have = np.isfinite(np.asarray(spec[:, ::max(1, nseg // 50)], np.float32)).any(axis=(0, 1))
        p = Part(rid, s.record.start_local, s.record.duration, seg_s, list(q.contacts), spec, bin_edges(s.record.fs, spec.shape[2]),
                 f.get("nbcorr"), f.get("shgain"), cut, have)
        p.row_of = {c: i for i, c in enumerate(p.contacts)}
        out.append(p)
    return out


def bins_used(parts: list[Part]) -> tuple[np.ndarray, np.ndarray]:
    """The bins drawn, from the lowest to the highest that holds something in some record, and their edges (for the frequency axis). Returned as the bin to READ for
    each drawn bin: below ~2.5 Hz the log bins are narrower than the spectrum's 0.5 Hz resolution (2 s Welch window, ``quality.py``), and a bin with no spectral point
    reads the nearest bin that has one (by centre frequency): each point fills the range it stands for, instead of a blank row (2026-12-10)."""
    have = np.zeros(parts[0].spec.shape[2], bool)
    for p in parts:
        have |= p.have
    k = np.flatnonzero(have)
    if not len(k):
        k = np.arange(parts[0].spec.shape[2])
        have = np.ones_like(have)
    k = np.arange(k[0], k[-1] + 1)
    e = parts[0].edges
    centre = np.sqrt(e[k] * e[k + 1])
    full = k[have[k]]
    src = full[np.argmin(np.abs(centre[:, None] - np.sqrt(e[full] * e[full + 1])[None, :]), axis=1)]
    return src, e[k[0]:k[-1] + 2]


def colour_range(parts: list[Part], contacts: list[str] | None = None, sample: int = 7) -> tuple[float, float]:
    """2nd-98th percentile (dB) over the records' segments (every ``sample``-th), of every contact or of ``contacts``."""
    k, _ = bins_used(parts)
    vals = []
    for p in parts:
        rows = [p.row_of[c] for c in contacts if c in p.row_of] if contacts is not None else slice(None)
        if isinstance(rows, list) and not rows:
            continue
        v = np.asarray(p.spec[rows, ::sample][..., k], np.float32)
        vals.append(v[np.isfinite(v)])
    v = np.concatenate(vals) if vals else np.zeros(0)
    if v.size == 0:
        return -10.0, 40.0
    lo, hi = np.percentile(v, [2, 98])
    return float(lo), float(max(hi, lo + 1.0))


def _columns(n_seg: int, width: int) -> tuple[np.ndarray, np.ndarray]:
    """Segment ranges [start, end) of each of ``width`` pixel columns (several segments per column are averaged; a segment wider than a column is repeated)."""
    a = np.floor(np.arange(width) * n_seg / width).astype(int)
    b = np.maximum(a + 1, np.floor((np.arange(width) + 1) * n_seg / width).astype(int))
    return np.clip(a, 0, n_seg - 1), np.clip(b, 1, n_seg)


def _resample(v: np.ndarray, width: int) -> np.ndarray:
    """(rows, segments[, k]) -> (rows, width[, k]): the mean of the finite segments of each column (NaN where none is)."""
    a, b = _columns(v.shape[1], width)
    fin = np.isfinite(v)
    c = np.concatenate([np.zeros_like(v[:, :1]), np.cumsum(np.where(fin, v, 0), axis=1)], axis=1)
    n = np.concatenate([np.zeros(fin[:, :1].shape), np.cumsum(fin, axis=1)], axis=1)
    s, m = np.take(c, b, axis=1) - np.take(c, a, axis=1), np.take(n, b, axis=1) - np.take(n, a, axis=1)
    with np.errstate(invalid="ignore", divide="ignore"):
        return np.where(m > 0, s / np.maximum(m, 1), np.nan)


def _any(mask: np.ndarray, width: int) -> np.ndarray:
    """(segments,) bool -> (width,) bool: a column is on when any of its segments is."""
    a, b = _columns(len(mask), width)
    c = np.concatenate([[0], np.cumsum(mask)])
    return (c[b] - c[a]) > 0


def layout_x(parts: list[Part], width: int) -> list[tuple[int, int]]:
    """Pixel span [x0, x1) of each record, proportional to its length (the last one ends at ``width``)."""
    w = max(width - GAP * (len(parts) - 1), len(parts) * 3)
    total = sum(p.duration for p in parts) or 1.0
    out, done, x = [], 0.0, 0
    for k, p in enumerate(parts):
        done += p.duration
        end = max(k * GAP + int(round(w * done / total)), x + 3)
        out.append((x, end))
        x = end + GAP
    return out


def time_ticks(start_local: str, duration: float, x0: int, x1: int) -> list[dict]:
    """The clock times labelled under a record's span: {x, label}, at least ``TICK_PX`` apart (none fit: the record's start only)."""
    try:
        start = datetime.fromisoformat(start_local) if start_local else None
    except ValueError:
        start = None
    w = max(x1 - x0, 1)
    px_per_s = w / max(duration, 1e-9)
    step = next((s for s in (60, 300, 600, 1800, 3600, 7200, 14400) if s * px_per_s >= TICK_PX), None)
    times = [0.0]  # (the record's start is always labelled)
    if step is not None:
        of_day = (start.hour * 3600 + start.minute * 60 + start.second + start.microsecond / 1e6) if start is not None else 0.0
        t = (-of_day) % step  # (the first round clock time: 10:30, 11:00, ...)
        while t < duration:
            if t * px_per_s >= 0.6 * TICK_PX and (duration - t) * px_per_s >= 0.3 * TICK_PX:
                times.append(t)
            t += step
    out = []
    for t in times:
        if start is not None:
            label = (start + timedelta(seconds=t)).strftime("%H:%M")
        else:
            label = f"{t / 60:.0f} min"
        out.append(dict(x=int(round(x0 + t / max(duration, 1e-9) * w)), label=label))
    return out


def _tf_rows(p: Part, i: int, k: np.ndarray, width: int, rows: int) -> np.ndarray:
    """The contact's (bins, width) picture values pressed into ``rows`` rows (high frequencies on top)."""
    v = np.asarray(p.spec[i][:, k], np.float32)  # (segments, bins)
    cols = _resample(v[None], width)[0]  # (width, bins)
    if rows != len(k):
        groups = np.array_split(np.arange(len(k)), rows)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            cols = np.stack([np.nanmean(cols[:, g], axis=1) for g in groups], axis=1)
    return cols.T[::-1]  # (rows, width)


def render_contact(parts: list[Part], contact: str, *, width: int, tf_h: int = 120, lo: float, hi: float, corr=None) -> tuple[np.ndarray, dict]:
    """The contact's picture over every record, with its two evidence lanes. ``corr``: step ①'s items ({record id: CorrAssessment}) for the flagged segments."""
    xs = layout_x(parts, width)
    k, edges = bins_used(parts)
    rows = min(len(k), tf_h)
    y_corr = tf_h + 3
    y_gain = y_corr + LANE + LANE_GAP
    H = y_gain + LANE
    img = np.empty((H, width, 3), np.uint8)
    img[:] = COLORS["gap"]
    for (x0, x1), p in zip(xs, parts):
        w = x1 - x0
        i = p.row_of.get(contact)
        if i is None or w <= 0:
            continue
        z = np.clip((_tf_rows(p, i, k, w, rows) - lo) / max(hi - lo, 1e-6), 0, 1)
        pic = colormap(z)
        pic = np.repeat(pic, int(np.ceil(tf_h / rows)), axis=0)[:tf_h] if rows < tf_h else pic
        img[:tf_h, x0:x1] = pic
        cut = _any(p.cut, w) if p.cut is not None else np.zeros(w, bool)
        it = (corr or {}).get(p.rid)
        nseg = p.spec.shape[1]
        if p.nbcorr is not None:
            v = _resample(np.asarray(p.nbcorr[i:i + 1], np.float32), w)[0]
            g = (np.clip(np.nan_to_num(v, nan=0.0), 0, 1) * 170 + 60).astype(np.uint8)
            lane = np.repeat(g[:, None], 3, axis=1)
            if it is not None:
                lane[_any(_flags(it.low.get(contact, []), nseg), w)] = COLORS["low"]
            lane[cut] = COLORS["cut"]
            img[y_corr:y_corr + LANE, x0:x1] = lane[None]
        if p.shgain is not None:
            v = _resample(np.asarray(p.shgain[i:i + 1], np.float32), w)[0]
            g = (np.clip(np.nan_to_num(v, nan=0.0) / 1.5, 0, 1) * 170 + 60).astype(np.uint8)
            lane = np.repeat(g[:, None], 3, axis=1)
            lane[np.nan_to_num(v, nan=0.0) < 0] = COLORS["neg_soft"]
            if it is not None:
                lane[_any(_flags(it.neg.get(contact, []), nseg), w)] = COLORS["neg"]
            lane[cut] = COLORS["cut"]
            img[y_gain:y_gain + LANE, x0:x1] = lane[None]
    lay = _layout(parts, xs, width, H)
    lay.update(kind="contact", name=contact, tf_h=tf_h, lanes=[dict(key="corr", y=y_corr, h=LANE, label="相关"), dict(key="gain", y=y_gain, h=LANE, label="增益")],
               fticks=_fticks(edges, tf_h), lo=round(lo, 1), hi=round(hi, 1))
    return img, lay


def render_shaft(parts: list[Part], contacts: list[str], *, width: int, strip_h: int = 24, lo: float, hi: float, corr=None, removed=()) -> tuple[np.ndarray, dict]:
    """One strip per contact of the shaft (top to bottom in the shaft's order), each with its flagged segments in a thin lane at its bottom."""
    xs = layout_x(parts, width)
    k, edges = bins_used(parts)
    strip_h = max(int(strip_h), STRIP_LANE + 4)
    tf_h = strip_h - STRIP_LANE - 1
    rows = min(len(k), tf_h)
    H = max(strip_h * len(contacts), 1)
    img = np.empty((H, width, 3), np.uint8)
    img[:] = COLORS["gap"]
    removed = set(removed)
    for r, c in enumerate(contacts):
        y0 = r * strip_h
        for (x0, x1), p in zip(xs, parts):
            w = x1 - x0
            i = p.row_of.get(c)
            if i is None or w <= 0:
                continue
            z = np.clip((_tf_rows(p, i, k, w, rows) - lo) / max(hi - lo, 1e-6), 0, 1)
            pic = colormap(z)
            pic = np.repeat(pic, int(np.ceil(tf_h / rows)), axis=0)[:tf_h] if rows < tf_h else pic
            if c in removed:
                pic = (0.25 * pic + 0.75 * COLORS["removed"]).astype(np.uint8)
            img[y0:y0 + tf_h, x0:x1] = pic
            lane = np.full((w, 3), 225, np.uint8)
            it = (corr or {}).get(p.rid)
            nseg = p.spec.shape[1]
            if p.cut is not None:
                lane[_any(p.cut, w)] = COLORS["cut"]
            if it is not None:
                lane[_any(_flags(it.low.get(c, []), nseg), w)] = COLORS["low"]
                lane[_any(_flags(it.neg.get(c, []), nseg), w)] = COLORS["neg"]
            img[y0 + tf_h:y0 + tf_h + STRIP_LANE, x0:x1] = lane[None]
    lay = _layout(parts, xs, width, H)
    lay.update(kind="shaft", strip_h=strip_h, tf_h=tf_h, rows=[dict(name=c, y0=r * strip_h, h=strip_h, removed=c in removed) for r, c in enumerate(contacts)],
               lo=round(lo, 1), hi=round(hi, 1))
    return img, lay


def _flags(segs: list[int], nseg: int) -> np.ndarray:
    m = np.zeros(nseg, bool)
    s = np.asarray([x for x in segs if 0 <= x < nseg], int)
    m[s] = True
    return m


def _fticks(edges: np.ndarray, tf_h: int) -> list[dict]:
    from .tf import freq_ticks
    return [dict(t, y=round(t["pos"] * tf_h, 1)) for t in freq_ticks(edges)]


def _layout(parts: list[Part], xs: list[tuple[int, int]], width: int, height: int) -> dict:
    recs = []
    last = -10 ** 6
    for (x0, x1), p in zip(xs, parts):
        st = p.start_local
        ticks = [t for t in time_ticks(st, p.duration, x0, x1)]
        ticks = [t for k, t in enumerate(ticks) if k > 0 or t["x"] - last >= 0.6 * TICK_PX]  # (a narrow record's start would run into the last label before it)
        last = ticks[-1]["x"] if ticks else last
        recs.append(dict(id=p.rid, x0=x0, x1=x1, duration=p.duration, label=p.rid + (" " + st[11:16] if len(st) >= 16 else ""), ticks=ticks))
    return dict(records=recs, width=width, height=height)


def pick(layout: dict, x: float, y: float) -> dict:
    """What is at (x, y) of the picture: the record and the moment in it (``t`` seconds, ``frac`` of the record), the contact ({} outside every record)."""
    rec = next((q for q in layout.get("records", []) if q["x0"] <= x < q["x1"]), None)
    if rec is None or y < 0 or y >= layout.get("height", 0):
        return {}
    frac = (x - rec["x0"]) / max(rec["x1"] - rec["x0"], 1)
    out = dict(record=rec["id"], t=frac * rec["duration"], frac=frac)
    if layout.get("kind") == "shaft":
        r = int(y // max(layout.get("strip_h", 1), 1))
        rows = layout.get("rows", [])
        if 0 <= r < len(rows):
            out["contact"] = rows[r]["name"]
    else:
        out["contact"] = layout.get("name", "")
        lane = next((ln for ln in layout.get("lanes", []) if ln["y"] <= y < ln["y"] + ln["h"]), None)
        if lane is not None:
            out["lane"] = lane["key"]
    return out
