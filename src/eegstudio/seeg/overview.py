"""The overview of a patient's whole timeline for step ① (Qt-free): every contact one row (grouped by shaft), the time of all records side by side along x (a small
gap between records), drawn from the coarse spectrogram the aids already hold (``spectro.npy``: per contact, per 10 s segment, 48 log-spaced bins 0.5-500 Hz), so it
costs no pass over the signal (real dev set: ~0.02 s for 2.7 h of 198 contacts).

Two drawings (2026-12-04, the user asked for both, switchable):

* ``band``: one thin strip per contact, colour = the power of a band (dB, averaged over its bins); all contacts on one screen;
* ``tf``: a small time-frequency picture per contact (the 48 bins pressed into ``TF_ROWS`` rows, low frequencies at the bottom).

Colours are common to all contacts (the range of the band, or of each frequency row, over all contacts and times: 2nd-98th percentile), so a contact that is flat,
noisy or of another spectral shape stands out against the others. Over the strips: the bad stretches of step ① (red: dark for hard faults, light for statistical
ones) and the stimulation windows (blue), when ``overlay``. Contacts the person struck out (confirmed) are greyed. The left margin holds a bar per contact: its bad-time
share over the timeline (red when the assessment suggests removing it), with a dark frame when the person ticked it.
"""
from __future__ import annotations

import warnings
from dataclasses import dataclass, field

import numpy as np

from ..viewer_core.analysis import colormap
from .quality import Quality, bin_edges

BANDS = {"1-80": (1.0, 80.0, "1–80 Hz"), "1-8": (1.0, 8.0, "1–8 Hz（δθ）"), "8-30": (8.0, 30.0, "8–30 Hz（αβ）"), "30-80": (30.0, 80.0, "30–80 Hz（γ）"),
         "80-250": (80.0, 250.0, "80–250 Hz"), "250-500": (250.0, 500.0, "250–500 Hz")}
TF_ROWS = 8  # frequency rows of a contact's small picture
GAP = 4  # pixels between two records
LEFT = 44  # pixels of the share bars at the left
COLORS = dict(invalid=(208, 54, 74), soft=(245, 154, 165), stim=(61, 139, 255))


@dataclass
class Part:
    """One record of the timeline: its spectrogram (contacts of the record, segments, bins), the record's contacts, its length."""
    rid: str
    duration: float
    seg_s: float
    contacts: list[str]
    spec: np.ndarray
    edges: np.ndarray
    reduced: dict = field(default_factory=dict)  # (mode, band) -> (contacts of the record, segments[, rows]) float32


def parts_of(group) -> list[Part]:
    """The records of the patient that have their aids (in timeline order)."""
    out = []
    for rid in group.ids:
        s = group.sessions[rid]
        if s.quality_state() == "none":
            continue
        q = Quality(s.quality_dir)
        info = q.info
        out.append(Part(rid, s.record.duration, float(info.get("seg_s", 10.0)), list(q.contacts), q.spectro, bin_edges(s.record.fs, q.spectro.shape[2])))
    return out


def _reduce(part: Part, mode: str, band: str) -> np.ndarray:
    key = (mode, band if mode == "band" else "")
    if key not in part.reduced:
        centre = np.sqrt(part.edges[:-1] * part.edges[1:])
        arr = np.asarray(part.spec, np.float32)
        have = np.isfinite(arr).any(axis=(0, 1))  # (the lowest log bins are narrower than the spectrum's resolution: empty, NaN)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            if mode == "band":
                lo, hi, _ = BANDS[band]
                sel = np.flatnonzero((centre >= lo) & (centre < hi) & have)
                sel = sel if len(sel) else np.array([int(np.argmin(np.where(have, np.abs(centre - (lo + hi) / 2), np.inf)))])
                part.reduced[key] = np.nanmean(arr[:, :, sel], axis=2)
            else:
                groups = np.array_split(np.flatnonzero(have), TF_ROWS)  # (the bins that hold something, pressed into the rows)
                part.reduced[key] = np.stack([np.nanmean(arr[:, :, g], axis=2) if len(g) else np.full(arr.shape[:2], np.nan, np.float32) for g in groups], axis=2)
    return part.reduced[key]


def _columns(n_seg: int, width: int) -> tuple[np.ndarray, np.ndarray]:
    """Segment ranges [start, end) of each of ``width`` pixel columns (several segments per column are averaged; a segment wider than a column is repeated)."""
    a = np.floor(np.arange(width) * n_seg / width).astype(int)
    b = np.maximum(a + 1, np.floor((np.arange(width) + 1) * n_seg / width).astype(int))
    return np.clip(a, 0, n_seg - 1), np.clip(b, 1, n_seg)


def _resample(v: np.ndarray, width: int) -> np.ndarray:
    """(rows, segments[, k]) -> (rows, width[, k]): the mean of the segments of each column."""
    a, b = _columns(v.shape[1], width)
    c = np.concatenate([np.zeros_like(v[:, :1]), np.nancumsum(v, axis=1)], axis=1)
    return (np.take(c, b, axis=1) - np.take(c, a, axis=1)) / (b - a).reshape((1, -1) + (1,) * (v.ndim - 2))


def layout_x(parts: list[Part], width: int) -> list[tuple[int, int]]:
    """Pixel span [x0, x1) of each record in the drawing area (after the left margin), proportional to its length."""
    w = max(width - LEFT - GAP * (len(parts) - 1), len(parts) * 3)
    total = sum(p.duration for p in parts) or 1.0
    out, done, x = [], 0.0, LEFT
    for k, p in enumerate(parts):  # (cumulative rounding: the last record ends at ``width`` exactly)
        done += p.duration
        end = LEFT + k * GAP + int(round(w * done / total))
        end = max(end, x + 3)
        out.append((x, end))
        x = end + GAP
    return out


def _coverage(marks: list[dict], duration: float, width: int, cls: tuple) -> np.ndarray:
    """Fraction of each column covered by marks of the given drawing classes."""
    out = np.zeros(width, np.float32)
    for m in marks:
        if (m.get("draw") or m.get("status")) not in cls or m.get("reason") in ("removed", "proposed"):
            continue
        a, b = m["start"] / duration * width, m["end"] / duration * width
        i0, i1 = int(np.floor(a)), int(np.ceil(b))
        out[max(i0, 0):min(i1, width)] = np.maximum(out[max(i0, 0):min(i1, width)], 1.0)
    return out


def render(parts: list[Part], names: list[str], shafts: dict[str, str], *, mode: str = "band", band: str = "1-80", width: int = 1000, row_h: int = 3,
           marks: dict[str, list[dict]] | None = None, shares: dict[str, float] | None = None, suggested=(), ticked=(), removed=(), overlay: bool = True) -> tuple[np.ndarray, dict]:
    """The overview image (RGB uint8) and its layout: ``rows`` (name, shaft, y0, h, share, suggested, ticked, removed), ``records`` (id, x0, x1), ``width``,
    ``height``, ``row_h`` (the height of a contact's row, its gap included), ``left``, ``mode``, ``band``."""
    shares, marks = shares or {}, marks or {}
    suggested, ticked, removed = set(suggested), set(ticked), set(removed)
    rh = max(int(row_h), TF_ROWS + 1 if mode == "tf" else 1)
    gap = 1 if (mode == "tf" or rh >= 4) else 0
    xs = layout_x(parts, width) if parts else []
    W = max(width, xs[-1][1] if xs else LEFT + 1)
    H = max(rh * len(names), 1)
    img = np.full((H, W, 3), 236, np.uint8)
    # the common colour range: over every contact and time (per frequency row in the small pictures)
    vals = [_reduce(p, mode, band) for p in parts]
    if vals:
        flat = np.concatenate([v.reshape(-1, v.shape[2]) if v.ndim == 3 else v.reshape(-1, 1) for v in vals], axis=0)
        with warnings.catch_warnings():  # (a frequency row above the record's Nyquist holds nothing)
            warnings.simplefilter("ignore", RuntimeWarning)
            lo = np.nan_to_num(np.nanpercentile(flat, 2, axis=0), nan=0.0)
            hi = np.nan_to_num(np.nanpercentile(flat, 98, axis=0), nan=1.0)
    h = rh - gap
    for (x0, x1), p, v in zip(xs, parts, vals):  # (all the contacts of a record at once: the same numbers per pixel as one row after the other, 198 rows without a Python loop each)
        w = x1 - x0
        cols = _resample(v, w)
        z = np.clip((cols - lo) / np.maximum(hi - lo, 1e-6), 0, 1)
        idx = {c: i for i, c in enumerate(p.contacts)}
        present = [r for r, n in enumerate(names) if n in idx]  # (a contact this record lacks: left empty)
        if not present or h <= 0:
            continue
        src = [idx[names[r]] for r in present]
        if mode == "tf":
            pic = colormap(np.transpose(z[src], (0, 2, 1))[:, ::-1])  # (contacts, rows, columns, 3): high frequencies on top
            pic = np.repeat(pic, max(1, h // TF_ROWS), axis=1)[:, :h]
            if pic.shape[1] < h:
                pic = np.concatenate([pic, np.repeat(pic[:, -1:], h - pic.shape[1], axis=1)], axis=1)
        else:
            pic = np.repeat(colormap(z[src])[:, None], h, axis=1)
        pic = pic.astype(np.float32)
        gone = np.array([names[r] in removed for r in present])
        if gone.any():
            g = pic[gone].mean(axis=3, keepdims=True)
            pic[gone] = 0.25 * pic[gone] + 0.75 * (0.55 * g + 0.45 * 200)
        if overlay:
            by_ch: dict[str, list[dict]] = {}
            for m in marks.get(p.rid, []):
                by_ch.setdefault(m["channel"], []).append(m)
            band_h = h if mode == "band" else max(2, h // 4)  # (the small pictures keep their frequencies visible: a bar along the top)
            top = pic[:, :band_h]
            for cls, (col, a) in ((("stim",), (COLORS["stim"], 0.6)), (("soft",), (COLORS["soft"], 0.65)), (("invalid",), (COLORS["invalid"], 0.75))):
                on = np.stack([_coverage(by_ch.get(names[r], []), p.duration, w, cls) for r in present]) > 0
                if on.any():
                    sel = np.broadcast_to(on[:, None, :], top.shape[:3])
                    top[sel] = (1 - a) * top[sel] + a * np.array(col, np.float32)
        out = np.clip(pic, 0, 255).astype(np.uint8)
        for k, r in enumerate(present):
            img[r * rh:r * rh + h, x0:x1] = out[k]
    # the share bars at the left: red when suggested, grey otherwise; a dark frame when ticked
    for r, n in enumerate(names):
        y0, h = r * rh, rh - gap
        s = float(np.clip(shares.get(n, 0.0), 0, 1))
        img[y0:y0 + h, 2:LEFT - 4] = (250, 250, 250)
        img[y0:y0 + h, 2:2 + max(1, int(round(s * (LEFT - 6))))] = (208, 54, 74) if n in suggested else (150, 160, 170)
        if n in ticked or n in removed:
            img[y0:y0 + h, LEFT - 4:LEFT - 1] = (36, 55, 70)
    rows = [dict(name=n, shaft=shafts.get(n, ""), y0=r * rh, h=rh - gap, share=round(float(shares.get(n, 0.0)), 4), suggested=n in suggested, ticked=n in ticked,
                 removed=n in removed) for r, n in enumerate(names)]
    recs = [dict(id=p.rid, x0=x0, x1=x1, duration=p.duration) for (x0, x1), p in zip(xs, parts)]
    return img, dict(rows=rows, records=recs, width=W, height=H, row_h=rh, left=LEFT, mode=mode, band=band)


def pick(layout: dict, x: float, y: float) -> dict:
    """What is at (x, y) of the image: the contact, the record and the moment in it (``t`` seconds, ``frac`` of the record); {} outside."""
    rows, recs = layout.get("rows", []), layout.get("records", [])
    r = int(y // max(layout.get("row_h", 1), 1))
    if not rows or r < 0 or r >= len(rows):
        return {}
    rec = next((q for q in recs if q["x0"] <= x < q["x1"]), None)
    if rec is None:
        return dict(contact=rows[r]["name"])
    frac = (x - rec["x0"]) / max(rec["x1"] - rec["x0"], 1)
    return dict(contact=rows[r]["name"], record=rec["id"], t=frac * rec["duration"], frac=frac)
