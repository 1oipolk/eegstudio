"""The real samples behind a view, made in pieces and kept: what the viewer draws when it needs samples (a stage computed on demand, a display filter, a montage).

The view is cut on a fixed grid of the source's time into pieces of ``piece_len`` seconds (60 s; 20 s when zoomed in close to the samples). A piece is the processed
samples of its span (the display filter row by row with ``FILTER_MARGIN_S`` of real context on each side, the montage on all rows) kept as a min/max pyramid; a frame
only picks its columns from the pieces it overlaps. Panning makes only the piece that comes into view (and the ones just ahead of it, made before they are needed);
nothing is made twice while it is kept (``Store``, a memory budget, the least recently used piece goes first).

While a piece is being made the view does not go blank: the same span from a piece kept at another zoom, or the stage's stored whole-record envelope
(``SignalSource.stage_envelope``), is drawn in its place (coarser, never wrong). Only when nothing at all is there does the pane say it is computing.

What stays the same (tests/test_display_window.py):
* every row is processed as before, with ``FILTER_MARGIN_S`` (10 s) of real context for the zero-phase filter (the old ``min(10 s, view length)`` gave a 2 s view 2 s,
  and the 0.5 Hz high-pass was then off by up to ~9 uV; a test measures it);
* the columns are the view's own (one grid over all pieces): a column that two pieces share takes the min / max of both. Each column CONTAINS the exact min/max of its
  samples and reaches at most one block (at most half a column) beyond them, the guarantee of every envelope the viewer draws; zoomed in to the samples a piece keeps
  every sample and they are joined by lines;
* a piece belongs to its source object: another record or a new run never shares one (``spec`` holds the source; the piece keeps it alive).
"""
from __future__ import annotations

import hashlib
import math
import os
import threading
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass

import numpy as np

from .envelope import MinMaxPyramid

MARGIN_MAX_S = 60.0  # pieces are made ahead of the view up to this far (at most one view length) on each side: panning finds them made
SYNC_SAMPLES = 6_000_000  # rows x samples up to which the missing pieces of a view of stored data are made at once in the frame (19 EEG channels: as before); more: the worker
ROW_CHUNK = 16  # rows filtered at a time (the filter works in float64: a chunk keeps the memory small; rows are independent, so the result is the same)
THREADS = max(1, min(4, (os.cpu_count() or 2) // 2))  # row chunks filtered at once
FILTER_MARGIN_S = 10.0  # real signal loaded before and after a piece for the zero-phase display filter
BUDGET_BYTES = 768 << 20  # the pieces kept (all panes and stages together)


def spec_of(src, filt, matrix, names) -> tuple:
    """What a piece depends on: the source (the object itself), the display filter, the montage, the rows."""
    mkey = None if matrix is None else (matrix.shape, hashlib.sha1(np.ascontiguousarray(matrix, np.float32).tobytes()).hexdigest())
    return (id(src), src.key, filt, mkey, tuple(names))


def first_block(per_px: float) -> int:
    """The finest level kept: fine enough to zoom in four times without making the pieces again; 1 (every sample) when the view is close to the samples."""
    fb = 1
    while fb * 4 <= per_px / 8:
        fb *= 4
    return fb


def piece_len(block: int) -> float:
    """Seconds per piece: 60 s; 20 s when every sample is kept (a piece of 198 contacts at 2000 Hz is then 32 MB)."""
    return 60.0 if block >= 16 else 20.0


@dataclass
class Piece:
    src: object  # (kept: the id in ``spec`` cannot be reused while the piece lives)
    spec: tuple
    block: int
    k: int
    a: float  # the piece's span on the grid
    b: float
    t0: float  # time of its first sample
    pyr: MinMaxPyramid
    nbytes: int

    def envelope(self, t0: float, t1: float, px: int, rows=None):
        return self.pyr.window(t0 - self.t0, t1 - self.t0, px, rows)


class Store:
    """The pieces kept, least recently used first out when over ``budget`` bytes. Any thread (one lock)."""

    def __init__(self, budget: int = BUDGET_BYTES):
        self.budget, self.used = budget, 0
        self._d: OrderedDict = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key):
        with self._lock:
            p = self._d.get(key)
            if p is not None:
                self._d.move_to_end(key)
            return p

    def put(self, p: Piece) -> None:
        key = (p.spec, p.block, p.k)
        with self._lock:
            old = self._d.pop(key, None)
            if old is not None:
                self.used -= old.nbytes
            self._d[key] = p
            self.used += p.nbytes
            while self.used > self.budget and len(self._d) > 1:
                _, gone = self._d.popitem(last=False)
                self.used -= gone.nbytes

    def of_spec(self, spec) -> dict:
        """{block: {k: piece}} of one spec (a snapshot)."""
        out: dict = {}
        with self._lock:
            for (sp, blk, k), p in self._d.items():
                if sp == spec:
                    out.setdefault(blk, {})[k] = p
        return out

    def __len__(self):
        return len(self._d)


def span_of(k: int, length: float, duration: float) -> tuple[float, float]:
    return k * length, min((k + 1) * length, duration)


def samples_of(src, idx, filt, matrix, a: float, b: float, fm: float, rows=None, extra: int = 0) -> np.ndarray:
    """Rows ``rows`` of ``idx`` (or all) of [a - fm, b + fm) made afresh (``SignalSource.exact``), filtered, re-montaged, cropped to [a, b) and ``extra`` samples
    after it."""
    sel = list(idx) if rows is None else [idx[i] for i in rows]
    tail = fm + extra / src.fs
    x = src.exact(a - fm, b + tail, sel) if matrix is None else src.exact(a - fm, b + tail)[list(idx)]
    if filt.active:
        x = filt.apply(x, src.fs)
    if matrix is not None:
        from .display import apply_montage
        x = apply_montage(x, matrix)
    i0 = int(round(fm * src.fs))
    return x[:, i0:i0 + int(round((b - a) * src.fs)) + extra]


def build(src, idx, filt, matrix, k: int, block: int, spec: tuple) -> Piece:
    """Make one piece (any thread: it touches nothing but the source's ``exact``)."""
    length = piece_len(block)
    a, b = span_of(k, length, float(src.duration))
    fm = FILTER_MARGIN_S if filt.active else 0.0
    start = (a - fm) + int(round(fm * src.fs)) / src.fs  # the time of the first sample kept (``exact`` starts at its first argument)
    extra = 1 if b < float(src.duration) - 1e-9 else 0  # one sample of the next piece: the line from a piece's last sample to the next one's first is the piece's own
    if block == 1 or matrix is not None or len(idx) == 0:
        x = samples_of(src, idx, filt, matrix, a, b, fm, extra=extra)
        if block == 1 or x.shape[0] == 0:
            pyr = MinMaxPyramid(np.ascontiguousarray(x), src.fs)
            nbytes = int(x.nbytes * 5 // 3)
        else:
            pyr = _coarse([MinMaxPyramid(x, src.fs, first_block=block).levels_state()], x.shape, src.fs, block)
            nbytes = _levels_bytes(pyr)
    else:  # rows a chunk at a time (the processed samples of all rows are never held at once), a few chunks at once: the filter lets go of the interpreter
        def chunk(r0):
            x = samples_of(src, idx, filt, None, a, b, fm, list(range(r0, min(len(idx), r0 + ROW_CHUNK))), extra=extra)
            return x.shape[1], MinMaxPyramid(x, src.fs, first_block=block).levels_state()

        starts = list(range(0, len(idx), ROW_CHUNK))
        if filt.active and len(starts) > 1 and getattr(src, "cheap", True):
            with ThreadPoolExecutor(max_workers=THREADS) as ex:  # (rows are independent: the same numbers as one after the other)
                got = list(ex.map(chunk, starts))
        else:  # (a stage computed on demand computes all its rows at once anyway: one call)
            x = samples_of(src, idx, filt, None, a, b, fm, extra=extra)
            got = [(x.shape[1], MinMaxPyramid(x, src.fs, first_block=block).levels_state())]
        pyr = _coarse([g[1] for g in got], (len(idx), got[0][0]), src.fs, block)
        nbytes = _levels_bytes(pyr)
    return Piece(src, spec, block, k, a, b, start, pyr, nbytes)


def _levels_bytes(pyr: MinMaxPyramid) -> int:
    return int(sum(lo.nbytes + hi.nbytes for _, lo, hi in pyr.levels[1:]))


def _coarse(parts: list, shape: tuple, fs: float, block: int) -> MinMaxPyramid:
    """A pyramid from the derived levels of row chunks (the samples themselves are not kept: the first kept level stands in for level 0, as for a stored stage)."""
    levels = [(b, np.concatenate([p[k][1] for p in parts], axis=0), np.concatenate([p[k][2] for p in parts], axis=0)) for k, (b, _, _) in enumerate(parts[0])]
    pyr = MinMaxPyramid(np.broadcast_to(np.zeros(1, np.float32), shape), fs, first_block=block, levels=levels)
    if len(pyr.levels) > 1:
        pyr.levels[0] = pyr.levels[1]
    return pyr


def compose(t0: float, t1: float, px: int, n_rows: int, pieces) -> tuple[np.ndarray, np.ndarray]:
    """The view's columns from pieces ``(a, b, envelope)`` that cover [a, b) each: every piece fills the view's own columns that meet its span (asked on the view's grid, so
    a column two pieces share takes both pieces' samples: min of the mins, max of the maxes)."""
    lo = np.full((n_rows, px), np.nan, np.float32)
    hi = np.full((n_rows, px), np.nan, np.float32)
    w = (t1 - t0) / px
    for a, b, env in pieces:
        j0 = max(0, int(math.floor((a - t0) / w + 1e-9)))
        j1 = min(px, int(math.ceil((b - t0) / w - 1e-9)))
        if j1 <= j0:
            continue
        got = env(t0 + j0 * w, t0 + j1 * w, j1 - j0)
        if got is None:
            continue
        lo[:, j0:j1] = np.fmin(lo[:, j0:j1], got[0])
        hi[:, j0:j1] = np.fmax(hi[:, j0:j1], got[1])
    return lo, hi


def plan(src, t0: float, t1: float, px: int) -> tuple[int, float, list[int], list[int]]:
    """(block, piece length, the pieces of the view, the pieces just around it nearest first) for [t0, t1) in ``px`` columns."""
    span = t1 - t0
    block = first_block(span * src.fs / max(px, 1))
    length = piece_len(block)
    dur = float(src.duration)
    last = max(0, int(math.ceil(dur / length)) - 1)
    v0, v1 = max(t0, 0.0), min(t1, dur)
    if v1 <= v0:
        return block, length, [], []
    k0, k1 = int(math.floor(v0 / length)), min(last, int(math.floor((v1 - 1e-9) / length)))
    view = list(range(k0, k1 + 1))
    centre = (v0 + v1) / 2
    view.sort(key=lambda k: abs((k + 0.5) * length - centre))
    m = min(span, MARGIN_MAX_S)
    a0, a1 = max(0, int(math.floor((v0 - m) / length))), min(last, int(math.floor((v1 + m - 1e-9) / length)))
    around = sorted((k for k in range(a0, a1 + 1) if k < k0 or k > k1), key=lambda k: abs((k + 0.5) * length - centre))
    return block, length, view, around
