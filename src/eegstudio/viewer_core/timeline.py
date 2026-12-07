"""The time axis of the viewer (Qt-free): clock-aware ruler ticks, and a timeline that puts all records of one patient in time order.

A ``Timeline`` is a list of segments (records) in the order they were recorded. Timeline seconds count from the first sample of the first record; the
gap between two records is drawn at most ``GAP_CAP`` seconds wide however long it really was (days between two files would make everything else vanish),
and is marked on the axis with its real length. Every segment keeps its own clock (the local start time of its first sample), so ticks and
cursor read real times of day. A single record is simply a timeline with one segment.

``TimelineSource`` strings the per-record sources of one stage (raw, a step, the final result) together into one source for the ViewModel:
the same envelope/window interface, NaN where there is no data.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime, timedelta

import numpy as np

from .source import NotAvailable, SignalSource

GAP_CAP = 30.0  # timeline seconds that stand for the gap between two records, at most
EPOCH = datetime(1970, 1, 1)
STEPS = [0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 14400, 21600, 43200, 86400]


def _dt(text: str) -> datetime | None:
    try:
        return datetime.fromisoformat(text) if text else None
    except ValueError:
        return None


def _epoch(d: datetime) -> float:
    return (d - EPOCH).total_seconds()


def human_span(seconds: float) -> str:
    s = abs(seconds)
    if s >= 86400:
        return f"{s / 86400:.1f} 天"
    if s >= 3600:
        return f"{s / 3600:.1f} 小时"
    if s >= 60:
        return f"{s / 60:.0f} 分钟"
    return f"{s:.0f} 秒"


@dataclass(frozen=True)
class Segment:
    id: str
    start: str  # ISO local time of the first sample ("" when unknown)
    duration: float
    offset: float  # timeline seconds of the first sample

    @property
    def end(self) -> float:
        return self.offset + self.duration


@dataclass(frozen=True)
class Gap:
    t0: float
    t1: float
    real: float | None  # seconds between the two records in reality (None: unknown; negative: they overlap in time)


class Timeline:
    def __init__(self, segments: list[Segment], gaps: list[Gap], overlaps: list[tuple[str, str, float]] | None = None):
        self.segments, self.gaps = list(segments), list(gaps)
        self.overlaps = list(overlaps or [])  # (earlier record, later record, seconds): records that overlap in time (shown one after the other, but said so)
        self.total = self.segments[-1].end if self.segments else 0.0

    @classmethod
    def build(cls, items: list[tuple[str, str, float]], gap_cap: float = GAP_CAP) -> "Timeline":
        """``items``: (record id, local start time, duration in s). Ordered by start time (records without one keep their given order, at the end)."""
        order = sorted(range(len(items)), key=lambda i: (items[i][1] == "", items[i][1], i))
        segs, gaps, overlaps = [], [], []
        for i in order:
            rid, start, dur = items[i]
            offset = 0.0
            if segs:
                prev = segs[-1]
                a, b = _dt(prev.start), _dt(start)
                real = None if a is None or b is None else (b - a).total_seconds() - prev.duration
                vis = gap_cap if real is None else min(max(real, 0.0), gap_cap)
                if real is not None and real < 0:
                    overlaps.append((prev.id, rid, -real))
                if vis > 0:
                    gaps.append(Gap(prev.end, prev.end + vis, real))
                offset = prev.end + vis
            segs.append(Segment(rid, start, float(dur), offset))
        return cls(segs, gaps, overlaps)

    @classmethod
    def single(cls, rid: str, start: str, duration: float) -> "Timeline":
        return cls.build([(rid, start, duration)])

    # ------------------------------------------------------------------ mapping
    def segment(self, rid: str) -> Segment | None:
        return next((s for s in self.segments if s.id == rid), None)

    def locate(self, t: float) -> tuple[Segment | None, float]:
        """(segment holding ``t``, time inside it); (None, nan) inside a gap."""
        for s in self.segments:
            if s.offset <= t < s.end or (s is self.segments[-1] and t == s.end):
                return s, t - s.offset
        return None, math.nan

    def nearest(self, t: float) -> Segment | None:
        if not self.segments:
            return None
        return min(self.segments, key=lambda s: 0.0 if s.offset <= t <= s.end else min(abs(t - s.offset), abs(t - s.end)))

    def to_time(self, rid: str, record_t: float) -> float:
        s = self.segment(rid)
        if s is None:
            raise KeyError(rid)
        return s.offset + record_t

    def clock(self, t: float) -> datetime | None:
        s, rt = self.locate(t)
        d = _dt(s.start) if s else None
        return None if d is None else d + timedelta(seconds=rt)

    def clock_text(self, t: float) -> str:
        """The time of day of ``t`` with its date; "记录间隔" inside a gap; seconds from the record start when the record has no clock."""
        s, rt = self.locate(t)
        if s is None:
            return "（记录之间的间隔）"
        d = _dt(s.start)
        if d is None:
            return f"+{_hms(rt)}"
        tenths = int(round(rt * 10))
        return (d + timedelta(seconds=tenths // 10)).strftime("%Y-%m-%d %H:%M:%S") + f".{tenths % 10}"

    def record_text(self, t: float) -> str:
        s, rt = self.locate(t)
        return "" if s is None else f"{s.id} +{_hms(rt)}"

    # ------------------------------------------------------------------ what the axis shows
    def bands(self, t0: float, t1: float) -> list[dict]:
        """Records and gaps overlapping the view, clipped to it: the strip under the ruler."""
        out = []
        for s in self.segments:
            if s.end > t0 and s.offset < t1:
                out.append(dict(t0=max(s.offset, t0), t1=min(s.end, t1), kind="record", label=s.id, whole=(s.offset >= t0 and s.end <= t1)))
        for g in self.gaps:
            if g.t1 > t0 and g.t0 < t1:
                lab = "间隔" if g.real is None else ("重叠" if g.real < 0 else f"间隔 {human_span(g.real)}")
                out.append(dict(t0=max(g.t0, t0), t1=min(g.t1, t1), kind="gap", label=lab, whole=(g.t0 >= t0 and g.t1 <= t1)))
        return sorted(out, key=lambda b: b["t0"])

    def ticks(self, t0: float, t1: float, target: int = 9, px: float | None = None) -> list[dict]:
        """Ruler ticks at round times of day inside each visible record (``t``: timeline seconds; ``label``; ``major``), about ``target`` over the view.
        The start of every record that begins inside the view is labelled too (a short record may contain no round time at all).
        ``px`` (width of the axis): labels that would run into an earlier one are left out (record starts first, then the round times)."""
        want = (t1 - t0) / max(target, 1)
        step = next((s for s in STEPS if s >= want * 0.6), STEPS[-1])
        out = []
        for s in self.segments:
            a, b = max(t0, s.offset), min(t1, s.end)
            if b <= a:
                continue
            d = _dt(s.start)
            base = _epoch(d) if d is not None else 0.0
            base_ms = int(round(base * 1000))
            k = math.ceil((base + a - s.offset) / step - 1e-9)
            first, last_day = True, None
            mine = len(out)
            while True:
                ms = int(round(k * step * 1000))  # integer milliseconds: no floating point drift in the labels
                t = s.offset + (ms - base_ms) / 1000.0
                if t > b + 1e-9:
                    break
                out.append(dict(t=t, major=(k % 5 == 0), label=_tick_label(ms, step, d is not None, first, last_day)))
                last_day = ms // 1000 // 86400 if d is not None else None
                first = False
                k += 1
            if s.offset >= t0:  # the record begins in view: its start gets a label of its own, and a round time just after it gives way
                out[mine:] = [x for x in out[mine:] if x["t"] - s.offset >= 0.35 * step]
                out.insert(mine, dict(t=s.offset, major=True, start=True, label=_start_label(d)))
        return out if px is None else _declutter(out, t0, t1, px)

    def starts(self) -> list[tuple[str, float]]:
        return [(s.id, s.offset) for s in self.segments]

    def step_record(self, t: float, direction: int) -> Segment | None:
        """The record after (+1) / before (-1) the one that holds (or is nearest to) ``t``; None at the ends."""
        cur = self.nearest(t)
        if cur is None:
            return None
        i = self.segments.index(cur) + (1 if direction > 0 else -1)
        return self.segments[i] if 0 <= i < len(self.segments) else None

    def find_clock(self, text: str) -> float | None:
        """Timeline seconds of a time typed by the person: "HH:MM[:SS]" (the first record that has that time of day, searching from the start) or
        "YYYY-MM-DD HH:MM[:SS]" / "MM-DD HH:MM[:SS]". None when no record covers it (the nearest start is then not guessed)."""
        text = text.strip()
        if not text:
            return None
        parts = text.split()
        tod = _parse_tod(parts[-1])
        if tod is None:
            return None
        day = None
        if len(parts) == 2:
            for fmt in ("%Y-%m-%d", "%m-%d"):
                try:
                    dd = datetime.strptime(parts[0], fmt)
                    day = (dd.year if fmt == "%Y-%m-%d" else None, dd.month, dd.day)
                    break
                except ValueError:
                    continue
            if day is None:
                return None
        for s in self.segments:
            d = _dt(s.start)
            if d is None:
                continue
            for extra in (0, 1):  # a record that passes midnight covers two dates
                day0 = (d + timedelta(days=extra)).date()
                if day is not None and (day[0] not in (None, day0.year) or (day[1], day[2]) != (day0.month, day0.day)):
                    continue
                target = datetime(day0.year, day0.month, day0.day) + timedelta(seconds=tod)
                rt = (target - d).total_seconds()
                if 0 <= rt <= s.duration:
                    return s.offset + rt
        return None


def _hms(t: float) -> str:
    t = max(0.0, t)
    h, r = divmod(int(t), 3600)
    m, s = divmod(r, 60)
    return f"{h:d}:{m:02d}:{s:02d}"


def _parse_tod(text: str) -> float | None:
    try:
        bits = [float(x) for x in text.split(":")]
    except ValueError:
        return None
    if not 2 <= len(bits) <= 3 or bits[0] >= 24 or any(b < 0 for b in bits) or bits[1] >= 60 or (len(bits) == 3 and bits[2] >= 60):
        return None
    return bits[0] * 3600 + bits[1] * 60 + (bits[2] if len(bits) == 3 else 0.0)


def _tick_label(ms: int, step: float, clock: bool, first: bool, last_day: int | None) -> str:
    sec, frac = divmod(ms, 1000)
    fraction = "" if step >= 1 else f".{frac // 100}" if step >= 0.1 else f".{frac // 10:02d}"
    if not clock:
        return _hms(sec) + fraction
    d = EPOCH + timedelta(seconds=sec)
    day = sec // 86400
    date = d.strftime("%m-%d ") if (first or (last_day is not None and day != last_day)) and step < 86400 else ""
    return date + (d.strftime("%H:%M") if step >= 60 else d.strftime("%H:%M:%S") + fraction)


def _declutter(ticks: list[dict], t0: float, t1: float, px: float) -> list[dict]:
    """Keep the ticks whose labels do not overlap (about 6.3 px per character at the ruler's font): starts of records have priority."""
    def x(k):
        return (k["t"] - t0) / (t1 - t0) * px

    taken: list[tuple[float, float]] = []
    keep = []
    for k in sorted(ticks, key=lambda k: (not k.get("start"), not k["major"], k["t"])):
        a, b = x(k), x(k) + 6.3 * len(k["label"]) + 10
        if all(b <= c or a >= d for c, d in taken):
            taken.append((a, b))
            keep.append(k)
    return sorted(keep, key=lambda k: k["t"])


def _start_label(d: datetime | None) -> str:
    return "0:00:00" if d is None else d.strftime("%m-%d %H:%M:%S")


# ---------------------------------------------------------------------------------------------------- shifting what belongs to one record
def shift_masks(masks: list[dict], offset: float, rid: str = "") -> list[dict]:
    return [dict(m, start=m["start"] + offset, end=m["end"] + offset, **({"gate_start": m["gate_start"] + offset} if "gate_start" in m else {})) for m in masks]


# ---------------------------------------------------------------------------------------------------- one source from many
class TimelineSource(SignalSource):
    """The per-record sources of one stage as one source on the timeline. ``parts``: (segment, source or None); a record that lacks this stage
    (not processed yet, or the step is off in its parameters) is empty there. Mixed sampling rates (raw 500 / 2000 Hz) are brought to the highest by
    repetition for ``window``; ``envelope`` needs no common rate."""

    def __init__(self, key: str, label: str, names: list[str], timeline: Timeline, parts: list[tuple[Segment, SignalSource | None]], union: bool = False):
        """``union``: the rows ANY record has at this stage (a record that lacks one is empty there; e.g. a contact one record keeps and the others remove), instead of
        the rows every record has."""
        have = [s for _, s in parts if s is not None]
        if not have:
            raise ValueError("no record has this stage")
        # one source has one kind of rows: a record whose result of this stage is in another reference (an old result next to a new run) counts as not there
        self.reference = have[0].reference
        parts = [(seg, s if s is not None and s.reference == self.reference else None) for seg, s in parts]
        have = [s for _, s in parts if s is not None]
        wanted = list(names)
        if union:
            pool = [n for s in have for n in s.names]
            order = list(wanted) + [n for n in dict.fromkeys(pool) if n not in wanted] if self.reference != "bipolar" else list(dict.fromkeys(pool))
            names = [n for n in order if n in set(pool)]
        elif self.reference == "bipolar":  # the rows are pairs: the pairs every record has (the electrodes of the viewer do not apply)
            names = [n for n in have[0].names if all(n in s.names for s in have)]
        else:  # the electrodes every record has at this stage (a stage lacks what the person left out)
            names = [n for n in wanted if all(n in s.names for s in have)]
        self.key, self.label, self.names = key, label, list(names)
        self.left_out = frozenset(wanted) - frozenset(names) if self.reference != "bipolar" else frozenset()
        self.timeline, self.parts = timeline, parts
        self.fs = float(max(s.fs for s in have))
        self.duration = timeline.total
        self.uses_pyramid = all(s.uses_pyramid for s in have)
        caps = [s.max_window_s for s in have if s.max_window_s is not None]
        self.max_window_s = min(caps) if caps else None
        self._rows = {id(s): [s.names.index(n) if n in s.names else -1 for n in self.names] for s in have}

    def _overlap(self, t0: float, t1: float):
        for seg, src in self.parts:
            if src is not None and seg.end > t0 and seg.offset < t1:
                yield seg, src, max(t0, seg.offset) - seg.offset, min(t1, seg.end) - seg.offset

    def has_data(self, t0, t1):
        return any(True for _ in self._overlap(t0, t1))

    def pyramid_for(self, t0, t1):
        return all(src.pyramid_for(a, a + (t1 - t0)) for _, src, a, b in self._overlap(t0, t1))  # (the length of the whole view decides, not the sliver of it inside one record)

    def ready(self, t0, t1, need_samples=False):
        return all(src.ready(a, b, need_samples) for _, src, a, b in self._overlap(t0, t1))

    def prepare(self, t0, t1):
        for _, src, a, b in self._overlap(t0, t1):
            src.prepare(a, b)

    def _part_rows(self, src, rows) -> tuple[list[int], list[int]]:
        """For the rows asked (indices into ``names``; None: all): (where each lands in the output, the row of ``src`` it comes from), only the rows ``src`` has."""
        mine = self._rows[id(src)]
        asked = range(len(self.names)) if rows is None else [int(r) for r in rows]
        got = [(k, mine[r]) for k, r in enumerate(asked) if mine[r] >= 0]
        return [k for k, _ in got], [r for _, r in got]

    def envelope(self, t0, t1, px, rows=None):
        lo = np.full((len(self.names) if rows is None else len(rows), px), np.nan, np.float32)
        hi = np.full_like(lo, np.nan)
        span = t1 - t0
        for seg, src, a, b in self._overlap(t0, t1):
            j0 = max(0, int(math.floor((seg.offset + a - t0) / span * px)))
            j1 = min(px, max(j0 + 1, int(math.ceil((seg.offset + b - t0) / span * px))))
            if j1 <= j0:
                continue
            out_k, src_rows = self._part_rows(src, rows)
            if not src_rows:
                continue
            l, h = src.envelope(a, b, j1 - j0, src_rows)  # (only the rows asked for, and only those this record has: the rest stays NaN, as ``_take`` made it)
            lo[out_k, j0:j1] = np.fmin(lo[out_k, j0:j1], l[:, : j1 - j0])
            hi[out_k, j0:j1] = np.fmax(hi[out_k, j0:j1], h[:, : j1 - j0])
        return lo, hi

    @property
    def cheap(self) -> bool:
        """Every part reads stored data (nothing to compute): its pieces may be made in the frame when they are small."""
        return all(getattr(s, "cheap", True) for _, s in self.parts if s is not None)

    def exact(self, t0, t1, rows=None):
        return self.window(t0, t1, rows, exact=True)

    def stage_covers(self, t0, t1):
        parts = list(self._overlap(t0, t1))
        return bool(parts) and all(src.stage_covers(a, b) for _, src, a, b in parts)

    def stage_envelope(self, t0, t1, px, rows=None):
        """The parts' stored envelopes (``SignalSource.stage_envelope``) on the timeline; None when no part in view has one."""
        lo = np.full((len(self.names) if rows is None else len(rows), px), np.nan, np.float32)
        hi = np.full_like(lo, np.nan)
        span, got = t1 - t0, False
        for seg, src, a, b in self._overlap(t0, t1):
            if not src.stage_covers(a, b):
                continue
            j0 = max(0, int(math.floor((seg.offset + a - t0) / span * px)))
            j1 = min(px, max(j0 + 1, int(math.ceil((seg.offset + b - t0) / span * px))))
            out_k, src_rows = self._part_rows(src, rows)
            if j1 <= j0 or not src_rows:
                continue
            # (the columns of the whole view, not of the sliver: [t0 + j0 w, t0 + j1 w) in the part's own time)
            w = span / px
            env = src.stage_envelope(t0 + j0 * w - seg.offset, t0 + j1 * w - seg.offset, j1 - j0, src_rows)
            if env is None:
                continue
            got = True
            lo[out_k, j0:j1] = np.fmin(lo[out_k, j0:j1], env[0])
            hi[out_k, j0:j1] = np.fmax(hi[out_k, j0:j1], env[1])
        return (lo, hi) if got else None

    def window(self, t0, t1, rows=None, exact=False):
        n = int(round((t1 - t0) * self.fs))
        if rows is not None:
            out = np.full((len(rows), n), np.nan, np.float32)
            for seg, src, a, b in self._overlap(t0, t1):
                out_k, src_rows = self._part_rows(src, rows)
                if not src_rows:
                    continue
                w = src.exact(a, b, src_rows) if exact else src.window(a, b, src_rows)
                if src.fs != self.fs:
                    w = _resample(w, src.fs, self.fs)
                i = int(round((seg.offset + a - t0) * self.fs))
                m = min(w.shape[1], n - i)
                if m > 0:
                    out[out_k, i:i + m] = w[:, :m]
            return out
        out = np.full((len(self.names), n), np.nan, np.float32)
        for seg, src, a, b in self._overlap(t0, t1):
            w = _take(src.exact(a, b) if exact else src.window(a, b), self._rows[id(src)])
            if src.fs != self.fs:
                w = _resample(w, src.fs, self.fs)
            i = int(round((seg.offset + a - t0) * self.fs))  # >= 0: the part starts inside the asked span
            m = min(w.shape[1], n - i)
            if m > 0:
                out[:, i:i + m] = w[:, :m]
        return out

    def robust_amplitude(self):
        if getattr(self, "_amp_cache", None) is None:  # the sources' statistics never change: the view asks at every frame
            self._amp_cache = self._robust_amplitude()
        return self._amp_cache

    def _robust_amplitude(self):
        amps = []
        for _, src in self.parts:
            if src is None:
                continue
            try:
                amps.append(_take(src.robust_amplitude()[:, None], self._rows[id(src)])[:, 0])
            except NotAvailable:
                continue
        if not amps:
            raise NotAvailable("no amplitude reference")
        with np.errstate(all="ignore"):
            out = np.nanmedian(np.stack(amps), axis=0)
        return np.where(np.isfinite(out), out, 1.0).astype(np.float32)

    def baseline(self):
        if getattr(self, "_base_cache", None) is None:
            self._base_cache = self._baseline()
        return self._base_cache

    def _baseline(self):
        bases = [_take(src.baseline()[:, None], self._rows[id(src)])[:, 0] for _, src in self.parts if src is not None]
        with np.errstate(all="ignore"):
            out = np.nanmedian(np.stack(bases), axis=0)
        return np.where(np.isfinite(out), out, 0.0).astype(np.float32)


def _take(arr: np.ndarray, rows: list[int]) -> np.ndarray:
    """``arr[rows]`` where a row of -1 (this source lacks it) is NaN."""
    if all(r >= 0 for r in rows):
        return arr[rows]
    out = np.full((len(rows),) + arr.shape[1:], np.nan, np.float32)
    ok = [i for i, r in enumerate(rows) if r >= 0]
    if ok:
        out[ok] = arr[[rows[i] for i in ok]]
    return out


def _resample(w: np.ndarray, fs_from: float, fs_to: float) -> np.ndarray:
    ratio = fs_to / fs_from
    if abs(ratio - round(ratio)) < 1e-9 and ratio >= 1:
        return np.repeat(w, int(round(ratio)), axis=1)
    x = np.arange(int(round(w.shape[1] * ratio))) / ratio
    return np.stack([np.interp(x, np.arange(w.shape[1]), row) for row in w]).astype(np.float32)
