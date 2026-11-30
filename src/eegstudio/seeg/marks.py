"""S1 of the sEEG branch: the stretches that are marked (never changed) so the person can look at them, and S2: which of them are treated, and how (Qt-free).

**S1 marks** (a mark is a mask item ``{channel, start, end, status, reason, source}`` in the record's seconds; they are what the viewer draws and lists):

* ``stim``: an electrical stimulation of the log (``stim.json``), from ``margin before`` to ``margin after`` its two marks, on its two stimulated contacts and on every
  contact that saturates or goes flat inside that window (their whole window, the amplifier recovers slowly: the margin after covers the slow tail of the 0.5 Hz
  high-pass);
* ``saturation``: the ADC at the rail (|count| >= RAIL_COUNT) in runs that are merged when closer than RAIL_GAP_S and kept when they hold >= RAIL_MIN_SAMPLES samples;
* ``flat``: runs of >= 1 s of identical samples;
* ``manual``: what the person marked in the viewer (``QcOverride`` "add"); what the person dismissed there is taken out of the marks (``apply_overrides``).

The numbers of ``saturation`` / ``flat`` are the rules of the quality aids (``seeg.quality``, one streaming pass), the thresholds are an engineering choice (there is no
sEEG literature for them): the person looks at every mark in the viewer and may dismiss it.

**S2 handling** (``handled_intervals``): per kind of mark the person chooses ``keep`` (nothing changes, the marks go to the export) or ``bridge`` (the raw samples of the
stretch are replaced by the straight line between the samples next to it, before any filter: no step enters the filters and no saturated sample drives them).
For a stimulation the person also chooses the *reach*: ``marked`` (the contacts with a mark), ``near2`` (+ the contacts of the same shaft within two positions of a
stimulated contact), ``all`` (every contact). Measured on the development records (``spikes/seeg_stim_reach.py``): the stimulated pair saturates in ~95 % of the
stimulations, contacts within two positions on the shaft have >3x the usual standard deviation in 15-50 % of them (without saturation), other shafts are mostly
untouched, with one record where the stimulation reached almost every contact.
"""
from __future__ import annotations

import hashlib
import json

import numpy as np

from .record import SeegRecord
from .shafts import parse_contact

RAIL_COUNT = 32600
RAIL_GAP_S = 0.25
RAIL_MIN_SAMPLES = 5
FLAT_MIN_S = 1.0
STIM_MARGIN = (1.0, 5.0)  # seconds before the start / after the end of a stimulation that belong to it
STIM_OPEN = 10.0  # a stimulation with only one of its two marks: this long from (to) the mark
KINDS = ("saturation", "flat")
STIM_HANDLING = ("keep", "bridge")
STIM_SCOPE = ("marked", "near2", "all")
BAD_HANDLING = ("keep", "bridge")


# ------------------------------------------------------------------------------------------------ runs (numbers)
def runs(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Runs of True in every row of a boolean matrix: (row, start, stop), stop exclusive, sorted by row then start."""
    pad = np.zeros((mask.shape[0], mask.shape[1] + 2), np.int8)
    pad[:, 1:-1] = mask
    d = np.diff(pad, axis=1)
    r1, c1 = np.nonzero(d == 1)
    r2, c2 = np.nonzero(d == -1)
    return r1, c1, c2  # (np.nonzero lists in row-major order: the k-th start and the k-th stop belong together)


def rail_runs(counts: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return runs(np.abs(counts.astype(np.int32)) >= RAIL_COUNT)


def flat_runs(counts: np.ndarray, fs: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Runs of >= FLAT_MIN_S of identical consecutive samples (the run covers the first sample of the identical stretch up to the last)."""
    same = counts[:, 1:] == counts[:, :-1]
    r, a, b = runs(same)
    keep = (b - a) >= int(FLAT_MIN_S * fs)
    return r[keep], a[keep], b[keep] + 1


def merge_runs(row: np.ndarray, a: np.ndarray, b: np.ndarray, gap: int) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Merge runs of one row that are <= ``gap`` samples apart. Returns (row, start, stop, samples inside the runs)."""
    if len(a) == 0:
        z = np.zeros(0, np.int64)
        return z, z, z, z
    o = np.lexsort((a, row))
    row, a, b = row[o], a[o], b[o]
    new = np.ones(len(a), bool)
    new[1:] = (row[1:] != row[:-1]) | (a[1:] > b[:-1] + gap)
    idx = np.flatnonzero(new)
    return row[idx], a[idx], np.maximum.reduceat(b, idx), np.add.reduceat(b - a, idx)


# ------------------------------------------------------------------------------------------------ intervals (seconds)
def union(items: list[tuple[float, float]]) -> list[tuple[float, float]]:
    out: list[list[float]] = []
    for a, b in sorted(items):
        if out and a <= out[-1][1]:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def subtract(a: float, b: float, cuts: list[tuple[float, float]]) -> list[tuple[float, float]]:
    """[a, b) without the (sorted, disjoint) cuts."""
    out, at = [], a
    for c0, c1 in cuts:
        if c1 <= at or c0 >= b:
            continue
        if c0 > at:
            out.append((at, c0))
        at = max(at, c1)
    if at < b:
        out.append((at, b))
    return out


def stim_windows(record: SeegRecord) -> list[dict]:
    """The stimulations of the log as windows: [{start, end, contacts}] in seconds (margins included), unfinished ones with STIM_OPEN seconds."""
    out = []
    for s in record.stim_events:
        a, b = s.get("start"), s.get("end")
        if a is None and b is None:
            continue
        lo = (a if a is not None else b - STIM_OPEN) - STIM_MARGIN[0]
        hi = (b if b is not None else a + STIM_OPEN) + STIM_MARGIN[1]
        out.append(dict(start=max(lo, 0.0), end=min(hi, record.duration), contacts=[c for c in s.get("contacts", []) if c in record.contacts], ma=s.get("ma")))
    return [w for w in out if w["end"] > w["start"]]


# ------------------------------------------------------------------------------------------------ S1: the marks
def auto_marks(record: SeegRecord, quality=None) -> list[dict]:
    """The marks of the record without the person's decisions: stimulation windows, and (when the aids were computed) saturation and flat stretches."""
    wins = stim_windows(record)
    cuts = union([(w["start"], w["end"]) for w in wins])
    found = quality.marks() if quality is not None else None
    out: list[dict] = []
    touched: dict[int, list[int]] = {}  # window index -> contacts whose runs overlap it
    if found is not None:
        names = quality.contacts
        for r, a, b, k in zip(found["row"], found["start"], found["end"], found["kind"]):
            for pa, pb in subtract(float(a), float(b), cuts):
                out.append(dict(channel=names[r], start=pa, end=pb, status="invalid", reason=KINDS[int(k)], source="aids"))
            for wi, w in enumerate(wins):
                if a < w["end"] and b > w["start"]:
                    touched.setdefault(wi, []).append(int(r))
        for wi, rows in touched.items():
            for r in set(rows):
                if names[r] not in wins[wi]["contacts"]:
                    wins[wi].setdefault("hit", []).append(names[r])
    for w in wins:
        for c in dict.fromkeys(w["contacts"] + w.get("hit", [])):
            out.append(dict(channel=c, start=w["start"], end=w["end"], status="invalid", reason="stim", source="log"))
    return out


def effective_marks(auto: list[dict], overrides: list, removed=()) -> list[dict]:
    """The marks after the person's decisions (dismissed stretches out, own marks in); contacts the person removed have no marks (they are out of the record)."""
    from ..viewer_core import quality_view as qv
    gone = set(removed)
    return qv.apply_overrides([m for m in auto if m["channel"] not in gone], [o for o in overrides if o.channel not in gone])


def counts(marks: list[dict]) -> dict:
    """What the S1 card shows: per reason the number of marks, the contacts they are on and the seconds."""
    out: dict[str, dict] = {}
    for m in marks:
        for r in str(m.get("reason", "")).split(";") or [""]:
            d = out.setdefault(r, dict(marks=0, seconds=0.0, contacts=set()))
            d["marks"] += 1
            d["seconds"] += m["end"] - m["start"]
            d["contacts"].add(m["channel"])
    return {r: dict(marks=d["marks"], seconds=round(d["seconds"], 1), contacts=len(d["contacts"])) for r, d in out.items()}


# ------------------------------------------------------------------------------------------------ S2: what is treated
def handled_intervals(record: SeegRecord, marks: list[dict], *, stim: str = "keep", scope: str = "marked", bad: str = "keep") -> dict[str, list[tuple[int, int]]]:
    """{contact: [(start sample, stop sample), ...]} to be treated under the chosen handling (disjoint, sorted). Empty when everything is ``keep``."""
    if stim not in STIM_HANDLING or scope not in STIM_SCOPE or bad not in BAD_HANDLING:
        raise ValueError(f"unknown handling {stim!r}/{scope!r}/{bad!r}")
    per: dict[str, list[tuple[float, float]]] = {}
    for m in marks:
        reasons = {r for r in str(m.get("reason", "")).split(";") if r}
        take = ("stim" in reasons and stim == "bridge") or (bool(reasons - {"stim"}) and bad == "bridge")
        if take:
            per.setdefault(m["channel"], []).append((m["start"], m["end"]))
    if stim == "bridge" and scope != "marked":
        for w in stim_windows(record):  # (contacts the person removed are not in the chain: their intervals are never used)
            pos = [parse_contact(c) for c in w["contacts"] if parse_contact(c)]
            for c in record.contacts:
                p = parse_contact(c)
                near = p is not None and any(p[0] == q[0] and abs(p[1] - q[1]) <= 2 for q in pos)
                if scope == "all" or near:
                    per.setdefault(c, []).append((w["start"], w["end"]))
    fs, n = record.fs, record.samples
    out = {}
    for c, items in per.items():
        segs = []
        for a, b in union(items):
            sa, sb = max(int(np.floor(a * fs)), 0), min(int(np.ceil(b * fs)), n)
            if sb > sa:
                segs.append((sa, sb))
        merged: list[list[int]] = []
        for sa, sb in segs:
            if merged and sa <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], sb)
            else:
                merged.append([sa, sb])
        if merged:
            out[c] = [(a, b) for a, b in merged]
    return out


def intervals_signature(intervals: dict[str, list[tuple[int, int]]]) -> str:
    if not intervals:
        return ""
    return hashlib.sha1(json.dumps(sorted((c, v) for c, v in intervals.items())).encode()).hexdigest()[:12]


def bridge_chunk(record: SeegRecord, x: np.ndarray, a: int, names: list[str], intervals: dict[str, list[tuple[int, int]]]) -> int:
    """Replace, in ``x`` (rows = ``names``, uV, samples ``a`` ...), the treated stretches by the straight line between the samples next to them (read from the record: the
    neighbours may lie outside the chunk). The stretch at the start (end) of the record is held at the value of its only neighbour. Returns the number of stretches."""
    n, b = record.samples, a + x.shape[1]
    done = 0
    for row, c in enumerate(names):
        for s, e in intervals.get(c, ()):
            if e <= a or s >= b:
                continue
            left = float(record.read_uv(s - 1, s, [c])[0, 0]) if s > 0 else None
            right = float(record.read_uv(e, e + 1, [c])[0, 0]) if e < n else None
            if left is None:
                left = right if right is not None else 0.0
            if right is None:
                right = left
            i = np.arange(s, e)
            line = left + (right - left) * (i - (s - 1)) / (e - (s - 1))
            lo, hi = max(s, a), min(e, b)
            x[row, lo - a:hi - a] = line[lo - s:hi - s]
            done += 1
    return done
