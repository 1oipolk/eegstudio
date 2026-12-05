"""The real samples behind a short view, made once and kept: the display window.

A view that needs real samples (a stage computed on demand, a display filter, a montage) used to rebuild them at every frame on the GUI thread: read the window with
its filter margin, filter it, apply the montage, build a min/max pyramid of it, then pick the columns. With 198 contacts at 2000 Hz that was 0.3-1.5 s per frame.
Now the processed samples of a wider window (the view and up to ``MARGIN_MAX_S`` on each side, so panning stays inside it) are made ONCE, on the viewer's worker when they
are many, and kept as a min/max pyramid; a frame only picks its columns.

What stays the same (tests/test_display_window.py):
* every row is processed as before (the filter row by row, the montage on all rows), with ``FILTER_MARGIN_S`` of real context for the zero-phase filter at least: the old
  ``min(10 s, view length)`` gave a 2 s view 2 s, and the 0.5 Hz high-pass was then off by up to ~9 uV near the view (the test measures it); the window always has 10 s;
* the columns come from a min/max pyramid, so each column CONTAINS the exact min/max of its samples and reaches at most one block (at most half a column) beyond them,
  the guarantee of every envelope the viewer draws. Zoomed in to the samples (few samples per column) the window keeps every sample and joins them by lines as before.
* the window is made from the source itself: a different source object (another record, a new run) never shares a window (``spec`` holds the source).
"""
from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from .envelope import MinMaxPyramid

MARGIN_MAX_S = 60.0  # the window reaches this far beyond the view on each side (at most one view length): panning inside it costs nothing
SYNC_SAMPLES = 6_000_000  # rows x samples up to which a window is made at once in the frame (19 EEG channels; the old way, but kept); more goes to the worker
ROW_CHUNK = 16  # rows filtered at a time (the filter works in float64: a chunk keeps the memory small; rows are independent, so the result is the same)
THREADS = max(1, min(4, (os.cpu_count() or 2) // 2))  # chunks filtered at once
FILTER_MARGIN_S = 10.0  # real signal loaded before and after for the zero-phase filter (as ``ViewModel._margin_span``)


def spec_of(src, filt, matrix, names) -> tuple:
    """What a window depends on: the source (the object itself), the display filter, the montage, the rows."""
    mkey = None if matrix is None else (matrix.shape, hashlib.sha1(np.ascontiguousarray(matrix, np.float32).tobytes()).hexdigest())
    return (id(src), src.key, filt, mkey, tuple(names))


def first_block(per_px: float) -> int:
    """The finest level kept: fine enough to zoom in four times without making the window again; 1 (every sample) when the view is close to the samples."""
    fb = 1
    while fb * 4 <= per_px / 8:
        fb *= 4
    return fb


@dataclass
class DisplayWindow:
    src: object  # (kept: the id in ``spec`` cannot be reused while the window lives)
    spec: tuple
    t0: float  # time of the window's first sample (source time)
    t1: float
    lo_lim: float  # the window's bounds were clamped here (the source's start / end): no need to reach beyond
    hi_lim: float
    block: int  # the finest level kept
    pyr: MinMaxPyramid
    tag: tuple = ()  # the plan it was made from (``plan_tag``)

    def covers(self, t0: float, t1: float, per_px: float) -> bool:
        a, b = max(t0, self.lo_lim), min(t1, self.hi_lim)
        tol = 1.0 / self.pyr.fs + 1e-9  # (the window starts and ends on samples: within one sample of what was asked)
        return self.t0 <= a + tol and self.t1 >= b - tol and (self.block == 1 or self.block <= per_px / 2)

    def near_edge(self, t0: float, t1: float) -> bool:
        """The view came within a third of the margin of an edge that is not the source's own: time to make the next window (while this one is still drawn)."""
        span = t1 - t0
        room = min(span, MARGIN_MAX_S) / 3
        return (t0 - self.t0 < room and self.t0 > self.lo_lim + 1e-9) or (self.t1 - t1 < room and self.t1 < self.hi_lim - 1e-9)

    def envelope(self, t0: float, t1: float, px: int, rows=None):
        return self.pyr.window(t0 - self.t0, t1 - self.t0, px, rows)


def plan(src, t0: float, t1: float, px: int, filter_active: bool) -> tuple[float, float, float, int]:
    """(window start, window end, filter margin, finest block) for a view [t0, t1) drawn in ``px`` columns."""
    span = t1 - t0
    fm = FILTER_MARGIN_S if filter_active else 0.0  # (always the full margin: the old ``min(10 s, view)`` left a 2 s view 2 s of context, too little for a 0.5 Hz high-pass)
    margin = min(span, MARGIN_MAX_S)
    cap = getattr(src, "max_window_s", None)
    if cap is not None:  # a stage computed on demand refuses longer windows: the margin gives way, never the view
        margin = max(0.0, min(margin, (cap - span - 2 * fm) / 2))
    lo, hi = 0.0, float(src.duration)
    a, b = max(lo, min(t0, hi) - margin), min(hi, max(t1, lo) + margin)
    if b <= a:
        a, b = max(lo, t0), min(hi, t1)
    return a, b, fm, first_block(span * src.fs / max(px, 1))


def samples_of(src, idx, filt, matrix, a: float, b: float, fm: float, rows=None) -> np.ndarray:
    """Rows ``rows`` of ``idx`` (or all) of [a - fm, b + fm), filtered, re-montaged, cropped to [a, b): exactly what the view model's samples were, for a longer span."""
    sel = list(idx) if rows is None else [idx[i] for i in rows]
    x = src.window(a - fm, b + fm, sel) if matrix is None else src.window(a - fm, b + fm)[list(idx)]
    if filt.active:
        x = filt.apply(x, src.fs)
    if matrix is not None:
        from .display import apply_montage
        x = apply_montage(x, matrix)
    i0 = int(round(fm * src.fs))
    return x[:, i0:i0 + int(round((b - a) * src.fs))]


def build(src, idx, filt, matrix, a: float, b: float, fm: float, block: int, spec: tuple) -> DisplayWindow:
    """Make the window (any thread: it touches nothing but the source)."""
    start = (a - fm) + int(round(fm * src.fs)) / src.fs  # the time of the first sample kept (``window`` starts at its first argument)
    if block == 1 or matrix is not None or len(idx) == 0:
        x = samples_of(src, idx, filt, matrix, a, b, fm)
        if block == 1 or x.shape[0] == 0:
            pyr = MinMaxPyramid(x, src.fs)
        else:
            pyr = _coarse([MinMaxPyramid(x, src.fs, first_block=block).levels_state()], x.shape, src.fs, block)
    else:  # rows a chunk at a time (the processed samples of all rows are never held at once), a few chunks at once: the filter lets go of the interpreter
        def chunk(r0):
            x = samples_of(src, idx, filt, None, a, b, fm, list(range(r0, min(len(idx), r0 + ROW_CHUNK))))
            return x.shape[1], MinMaxPyramid(x, src.fs, first_block=block).levels_state()

        starts = list(range(0, len(idx), ROW_CHUNK))
        if filt.active and len(starts) > 1 and getattr(src, "uses_pyramid", True) and src.ready(a - fm, b + fm, True):
            with ThreadPoolExecutor(max_workers=THREADS) as ex:  # (rows are independent: the same numbers as one after the other)
                got = list(ex.map(chunk, starts))
        else:  # (a stage computed on demand computes all its rows at the first call anyway)
            got = [chunk(r0) for r0 in starts]
        pyr = _coarse([g[1] for g in got], (len(idx), got[0][0]), src.fs, block)
    return DisplayWindow(src, spec, start, start + pyr.samples / src.fs, 0.0, float(src.duration), block, pyr, plan_tag(spec, a, b, block))


def _coarse(parts: list, shape: tuple, fs: float, block: int) -> MinMaxPyramid:
    """A pyramid from the derived levels of row chunks (the samples themselves are not kept: the first kept level stands in for level 0, as for a stored stage)."""
    levels = [(b, np.concatenate([p[k][1] for p in parts], axis=0), np.concatenate([p[k][2] for p in parts], axis=0)) for k, (b, _, _) in enumerate(parts[0])]
    pyr = MinMaxPyramid(np.broadcast_to(np.zeros(1, np.float32), shape), fs, first_block=block, levels=levels)
    if len(pyr.levels) > 1:
        pyr.levels[0] = pyr.levels[1]
    return pyr


def plan_tag(spec: tuple, a: float, b: float, block: int) -> tuple:
    return (spec, round(a, 3), round(b, 3), block)


def size(idx, a: float, b: float, fm: float, fs: float) -> float:
    return len(idx) * (b - a + 2 * fm) * fs


