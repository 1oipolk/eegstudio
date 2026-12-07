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

**S2 handling** (``handled_intervals``): per kind of mark (stimulation, short bad stretches) the person chooses one of three (2026-12-07); **every one keeps the mask**
(the export's mask table, ``result.json``, the viewer) and **every one leaves the contact out of an average reference at those moments**:

* ``exclude``     "mask" (the default): the signal is kept as recorded; only the mask and the reference know about the stretch;
* ``zero``        the output of the stretch is exactly 0 (a bipolar pair / a Laplacian row that needs it is 0). Before the filters the raw stretch is held at its last good value,
                  so no step and no saturated sample drives them;
* ``neighbours``  "interpolation": the raw stretch is replaced by the mean of the neighbouring contacts of the shaft (numbers n-1, n+1), at the same moments, each shifted so
                  that it continues the contact's own level just before the stretch (the contacts have different offsets). A neighbour that is removed, or treated itself at
                  that moment (by any method), is not used; where neither is usable the stretch is ``zero`` there (``handled_intervals`` splits it).

Older tables had ``keep`` (nothing changes), ``hold`` (the last good value) and ``linear`` (a straight line between the samples next to the stretch); they are still
understood for results made with them, but the table migrates them (``config.HANDLING_MIGRATION``).

**Causality** (``CAUSALITY``): ``keep`` is causal. ``zero``, ``hold`` and ``neighbours`` take their values from the past (or from the same moment of other contacts) only, but WHICH
stretches are treated was decided with hindsight (a flat stretch is known to be flat only after a second, a saturation run is merged over 0.25 s, a stimulation window starts 1 s
before its log mark): ``range`` = the values are causal, the range is not. ``linear`` uses the sample after the stretch: not causal.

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
HANDLING = ("keep", "exclude", "zero", "hold", "neighbours", "linear")  # (the table offers exclude / zero / neighbours; the others: older results)
STIM_HANDLING = BAD_HANDLING = HANDLING
LEGACY_HANDLING = {"bridge": "linear"}  # (the first version called the straight line a bridge)
STIM_SCOPE = ("marked", "near2", "all")
CAUSALITY = {"keep": "causal", "exclude": "range", "zero": "range", "hold": "range", "neighbours": "range", "linear": "noncausal"}
HANDLING_TEXT = {"keep": "只标出（旧）", "exclude": "掩码", "zero": "置零", "hold": "保持上一个值（旧）", "neighbours": "插值", "linear": "线性插值（旧）"}  # (2026-12-07: the three)
OUT_OF_REFERENCE = ("zero", "exclude", "neighbours")  # stretches that leave the reference at those moments (zero also zeroes the output; 2026-12-07: + interpolation)
HOLD_S = 0.05  # the level before a stretch (neighbours method): the median of this many seconds


# ------------------------------------------------------------------------------------------------ runs (numbers)
def runs(mask: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Runs of True in every row of a boolean matrix: (row, start, stop), stop exclusive, sorted by row then start."""
    pad = np.zeros((mask.shape[0], mask.shape[1] + 2), np.int8)
    pad[:, 1:-1] = mask
    d = np.diff(pad, axis=1)
    r1, c1 = np.nonzero(d == 1)
    r2, c2 = np.nonzero(d == -1)
    return r1, c1, c2  # (np.nonzero lists in row-major order: the k-th start and the k-th stop belong together)


def rail_runs(counts: np.ndarray, rail_count: int = RAIL_COUNT) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    return runs(np.abs(counts.astype(np.int32)) >= rail_count)


def flat_runs(counts: np.ndarray, fs: float, min_s: float = FLAT_MIN_S) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Runs of >= ``min_s`` of identical consecutive samples (the run covers the first sample of the identical stretch up to the last)."""
    same = counts[:, 1:] == counts[:, :-1]
    r, a, b = runs(same)
    keep = (b - a) >= int(min_s * fs)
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


def stim_windows(record: SeegRecord, margins: tuple[float, float] = STIM_MARGIN, open_s: float = STIM_OPEN) -> list[dict]:
    """The stimulations of the log as windows: [{start, end, contacts}] in seconds (``margins`` before / after included), unfinished ones ``open_s`` seconds long."""
    out = []
    for s in record.stim_events:
        a, b = s.get("start"), s.get("end")
        if a is None and b is None:
            continue
        lo = (a if a is not None else b - open_s) - margins[0]
        hi = (b if b is not None else a + open_s) + margins[1]
        out.append(dict(start=max(lo, 0.0), end=min(hi, record.duration), contacts=[c for c in s.get("contacts", []) if c in record.contacts], ma=s.get("ma")))
    return [w for w in out if w["end"] > w["start"]]


# ------------------------------------------------------------------------------------------------ S1: the marks
def auto_marks(record: SeegRecord, quality=None, margins: tuple[float, float] = STIM_MARGIN, open_s: float = STIM_OPEN) -> list[dict]:
    """The marks of the record without the person's decisions: stimulation windows, and (when the aids were computed) saturation and flat stretches."""
    wins = stim_windows(record, margins, open_s)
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
            out.append(dict(channel=c, start=w["start"], end=w["end"], status="invalid", reason="stim", source="log", draw="stim"))  # (drawn blue: not a fault)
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
Intervals = dict  # contact -> [(start sample, stop sample, method)], disjoint and sorted


def _samples(items: list[tuple[float, float]], fs: float, n: int) -> list[tuple[int, int]]:
    out: list[list[int]] = []
    for a, b in union(items):
        sa, sb = max(int(np.floor(a * fs)), 0), min(int(np.ceil(b * fs)), n)
        if sb > sa:
            if out and sa <= out[-1][1]:
                out[-1][1] = max(out[-1][1], sb)
            else:
                out.append([sa, sb])
    return [(a, b) for a, b in out]


def _widen(spans: list[tuple[float, float]], pad: float, gap: float) -> list[tuple[float, float]]:
    """Each span ``pad`` seconds wider on both sides, then spans less than ``gap`` apart joined."""
    out: list[list[float]] = []
    for a, b in sorted((a - pad, b + pad) for a, b in spans):
        if out and a - out[-1][1] < gap:
            out[-1][1] = max(out[-1][1], b)
        else:
            out.append([a, b])
    return [(a, b) for a, b in out]


def handled_intervals(record: SeegRecord, marks: list[dict], *, stim: str = "keep", scope: str = "marked", bad: str = "keep", pad_s: float = 0.0,
                      merge_gap_s: float = 0.0, margins: tuple[float, float] = STIM_MARGIN, open_s: float = STIM_OPEN, removed=()) -> Intervals:
    """{contact: [(start sample, stop sample, method), ...]} to be treated under the chosen handling. Empty when everything is ``keep``. Where a stimulation stretch and another
    mark overlap, the stimulation's method is the one used. A stretch handled by ``exclude`` (the signal kept, out of the reference) is ``pad_s`` wider on both sides (the
    filters carry a stretch's disturbance a little into its sides; widening it changes only the reference, never the signal). The short bad stretches of one contact less
    than ``merge_gap_s`` apart are one stretch. ``margins`` / ``open_s``: the stimulation windows of the table (the reach ``near2`` / ``all`` uses them); ``removed``: the
    contacts the person removed (none of their stretches; never a neighbour to interpolate from). An interpolated stretch is ``zero`` where no neighbour is usable."""
    stim, bad = LEGACY_HANDLING.get(stim, stim), LEGACY_HANDLING.get(bad, bad)
    if stim not in HANDLING or scope not in STIM_SCOPE or bad not in HANDLING:
        raise ValueError(f"unknown handling {stim!r}/{scope!r}/{bad!r}")
    per_stim: dict[str, list[tuple[float, float]]] = {}
    per_bad: dict[str, list[tuple[float, float]]] = {}
    for m in marks:
        reasons = {r for r in str(m.get("reason", "")).split(";") if r}
        if "stim" in reasons and stim != "keep":
            per_stim.setdefault(m["channel"], []).append((m["start"], m["end"]))
        elif reasons - {"stim"} and bad != "keep":
            per_bad.setdefault(m["channel"], []).append((m["start"], m["end"]))
    if stim != "keep" and scope != "marked":
        for w in stim_windows(record, margins, open_s):
            pos = [parse_contact(c) for c in w["contacts"] if parse_contact(c)]
            for c in record.contacts:
                if c in removed:
                    continue
                p = parse_contact(c)
                near = p is not None and any(p[0] == q[0] and abs(p[1] - q[1]) <= 2 for q in pos)
                if scope == "all" or near:
                    per_stim.setdefault(c, []).append((w["start"], w["end"]))
    fs, n = record.fs, record.samples
    if stim == "exclude" and pad_s:
        per_stim = {c: _widen(v, pad_s, 0.0) for c, v in per_stim.items()}
    if bad != "keep" and (merge_gap_s or (bad == "exclude" and pad_s)):
        per_bad = {c: _widen(v, pad_s if bad == "exclude" else 0.0, merge_gap_s) for c, v in per_bad.items()}
    out: Intervals = {}
    for c in set(per_stim) | set(per_bad):
        st = _samples(per_stim.get(c, []), fs, n)
        cuts = [(float(a), float(b)) for a, b in st]
        rows = [(a, b, stim) for a, b in st]
        for a, b in _samples(per_bad.get(c, []), fs, n):
            rows += [(int(x), int(y), bad) for x, y in subtract(a, b, cuts)]
        rows.sort()
        if rows and c not in removed:
            out[c] = rows
    if "neighbours" in (stim, bad):
        out = _interpolation_fallback(record, out, set(removed))
    return out


def _interpolation_fallback(record: SeegRecord, iv: Intervals, removed: set[str]) -> Intervals:
    """Each interpolated stretch is ``zero`` where neither neighbour (n-1, n+1 on the shaft) is usable: removed, absent, or treated itself at that moment (as
    ``treat_chunk`` decides it, so the output there is 0 and the mask says ``zero``)."""
    from .montage import neighbours_of
    have = set(record.contacts) - removed
    out: Intervals = {}
    for c, rows in iv.items():
        near = [m for m in neighbours_of(record.shafts, c) if m in have]
        new = []
        for s, e, m in rows:
            if m != "neighbours":
                new.append((s, e, m))
                continue
            usable: list[tuple[float, float]] = []
            for nb in near:
                usable += subtract(float(s), float(e), [(float(a), float(b)) for a, b, _ in iv.get(nb, ())])
            usable = union(usable)
            pieces = [(int(a), int(b), "neighbours") for a, b in usable] + [(int(a), int(b), "zero") for a, b in subtract(float(s), float(e), usable)]
            new += [x for x in pieces if x[1] > x[0]]
        out[c] = sorted(new)
    return out


def intervals_signature(intervals: Intervals) -> str:
    if not intervals:
        return ""
    return hashlib.sha1(json.dumps(sorted((c, v) for c, v in intervals.items())).encode()).hexdigest()[:12]


def zero_intervals(intervals: Intervals) -> dict[str, list[tuple[int, int]]]:
    """The stretches whose OUTPUT is set to 0 (method ``zero``)."""
    return {c: [(s, e) for s, e, m in v if m == "zero"] for c, v in intervals.items() if any(m == "zero" for _, _, m in v)}


def out_of_reference(intervals: Intervals) -> dict[str, list[tuple[int, int]]]:
    """The stretches during which a contact is out of the reference: ``zero``, ``exclude`` and ``neighbours``."""
    return {c: [(s, e) for s, e, m in v if m in OUT_OF_REFERENCE] for c, v in intervals.items() if any(m in OUT_OF_REFERENCE for _, _, m in v)}


def excluded_intervals(intervals: Intervals) -> dict[str, list[tuple[int, int]]]:
    """The stretches out of the reference whose output is NOT zeroed (``exclude``, ``neighbours``): passed to the reference as the excluded moments."""
    keep = ("exclude", "neighbours")
    return {c: [(s, e) for s, e, m in v if m in keep] for c, v in intervals.items() if any(m in keep for _, _, m in v)}


def treat_chunk(record: SeegRecord, x: np.ndarray, a: int, names: list[str], intervals: Intervals, shafts=None) -> int:
    """Change, in ``x`` (rows = ``names``, uV, samples ``a`` ...), the treated stretches before any filter, by their method (see the module's description). The samples next to a
    stretch are read from the record (they may lie outside the chunk). Returns the number of stretches treated."""
    from .montage import neighbours_of
    n, b = record.samples, a + x.shape[1]
    src = x.copy()  # (the neighbours' values as they were, not as they are after their own treatment)
    row_of = {c: i for i, c in enumerate(names)}
    marked = np.zeros(x.shape, bool)  # every treated moment of every contact: a neighbour that is treated then is not used
    for c, items in intervals.items():
        i = row_of.get(c)
        for s, e, _ in items:
            if i is not None and e > a and s < b:
                marked[i, max(s, a) - a:min(e, b) - a] = True
    hold_n = max(int(round(HOLD_S * record.fs)), 1)
    done = 0
    for row, c in enumerate(names):
        for s, e, method in intervals.get(c, ()):
            if e <= a or s >= b or method in ("keep", "exclude"):  # (exclude: the signal is kept; only the reference leaves it out)
                continue
            lo, hi = max(s, a), min(e, b)
            left = float(record.read_uv(s - 1, s, [c])[0, 0]) if s > 0 else None
            if method == "linear":
                right = float(record.read_uv(e, e + 1, [c])[0, 0]) if e < n else None
                left = left if left is not None else (right if right is not None else 0.0)
                right = right if right is not None else left
                i = np.arange(s, e)
                line = left + (right - left) * (i - (s - 1)) / (e - (s - 1))
                x[row, lo - a:hi - a] = line[lo - s:hi - s]
            else:
                if left is None:  # (the stretch begins with the record: there is no past; its first neighbour, or 0)
                    left = float(record.read_uv(e, e + 1, [c])[0, 0]) if e < n else 0.0
                x[row, lo - a:hi - a] = left  # hold (also the base of ``zero``: the output is zeroed afterwards)
                if method == "neighbours":
                    near = [m for m in neighbours_of(shafts or record.shafts, c) if m in row_of]
                    if near:
                        nb = [row_of[m] for m in near]
                        pre0 = max(s - hold_n, 0)
                        if s > pre0:  # the levels just before the stretch (raw, from the record): the contact's own, and every neighbour's
                            own = float(np.median(record.read_uv(pre0, s, [c])[0]))
                            lev = np.median(record.read_uv(pre0, s, near), axis=1)
                        else:  # (the stretch begins with the record: the levels of the first samples of the chunk)
                            own, lev = float(left), np.median(src[nb, :hold_n], axis=1)
                        vals = src[nb, lo - a:hi - a] - lev[:, None]
                        ok = ~marked[nb, lo - a:hi - a]
                        cnt = ok.sum(axis=0)
                        x[row, lo - a:hi - a] = np.where(cnt > 0, (vals * ok).sum(axis=0) / np.maximum(cnt, 1) + own, left)
            done += 1
    return done
