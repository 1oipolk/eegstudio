"""Min/max envelope pyramid and triangle-strip vertex builder for the waveform viewer. No Qt, no GPU.

Findings that shaped this (see docs/p0_findings.md):
* One Qt geometry node silently truncates above 65535 vertices -> vertices are produced per channel and
  `strip_vertices` refuses more than ``MAX_STRIP_VERTICES`` per channel.
* A node with 0 vertices is never drawn later -> callers must skip empty channels instead of passing empty arrays.
"""
from __future__ import annotations

import numpy as np

MAX_STRIP_VERTICES = 65535


class MinMaxPyramid:
    """Block-wise min/max of (channels, samples) data, each level ``factor`` times coarser than the previous one."""

    def __init__(self, data: np.ndarray, fs: float, factor: int = 4, min_len: int = 2048, *, first_block: int = 1, scale=None,
                 chunk: int = 1 << 22, levels: list | None = None):
        """``data`` may be a float array (copied to float32) or an integer array / memmap that is NOT copied (level 0 is read in place).

        ``scale`` (per channel) is applied to the min/max read from any level, e.g. the uV per ADC count of int16 data.
        ``first_block``: smallest block stored as a derived level (e.g. 16 for multi-hour records keeps memory small; level 0 is read directly
        when the view is zoomed in far enough). ``levels``: precomputed derived levels (from ``levels_state``) to skip the build.
        """
        if data.ndim != 2:
            raise ValueError("data must be (channels, samples)")
        if factor < 2 or first_block < 1:
            raise ValueError("factor must be >= 2 and first_block >= 1")
        self.fs = float(fs)
        self.samples = data.shape[1]
        self.factor = factor
        if not np.issubdtype(data.dtype, np.integer):
            data = np.asarray(data, np.float32)
        self.scale = None if scale is None else np.asarray(scale, np.float32).reshape(-1, 1)
        if self.scale is not None and self.scale.shape[0] != data.shape[0]:
            raise ValueError("scale needs one value per channel")
        self.levels: list[tuple[int, np.ndarray, np.ndarray]] = [(1, data, data)]
        if levels is not None:
            self.levels.extend((int(b), lo, hi) for b, lo, hi in levels)
            return
        block, lo, hi = 1, data, data
        if first_block > 1:  # first derived level built chunk-wise straight from the (possibly memory-mapped) source
            n, per = data.shape[1], max(first_block, (chunk // first_block) * first_block)
            m = -(-n // first_block)
            lo = np.empty((data.shape[0], m), data.dtype)
            hi = np.empty((data.shape[0], m), data.dtype)
            for a in range(0, n, per):
                part = np.asarray(data[:, a:a + per])
                pad = (-part.shape[1]) % first_block
                if pad:
                    part = np.pad(part, ((0, 0), (0, pad)), mode="edge")
                r = part.reshape(part.shape[0], -1, first_block)
                lo[:, a // first_block:a // first_block + r.shape[1]] = r.min(axis=2)
                hi[:, a // first_block:a // first_block + r.shape[1]] = r.max(axis=2)
            block = first_block
            self.levels.append((block, lo, hi))
        while lo.shape[1] > min_len:
            pad = (-lo.shape[1]) % factor  # keep the partial last block: repeating the last value cannot change min/max
            if pad:
                lo = np.pad(lo, ((0, 0), (0, pad)), mode="edge")
                hi = np.pad(hi, ((0, 0), (0, pad)), mode="edge")
            lo = lo.reshape(lo.shape[0], -1, factor).min(axis=2)
            hi = hi.reshape(hi.shape[0], -1, factor).max(axis=2)
            block *= factor
            self.levels.append((block, lo, hi))

    def levels_state(self) -> list[tuple[int, np.ndarray, np.ndarray]]:
        """The derived levels (everything except level 0), e.g. to cache on disk and pass back as ``levels=``."""
        return list(self.levels[1:])

    @property
    def channels(self) -> int:
        return self.levels[0][1].shape[0]

    def _pick_level(self, samples_per_px: float) -> tuple[int, np.ndarray, np.ndarray]:
        """Coarsest level whose blocks are at most half a pixel wide (>= 2 blocks per pixel column)."""
        chosen = self.levels[0]
        for level in self.levels:
            if level[0] <= max(samples_per_px / 2, 1):
                chosen = level
        return chosen

    def window(self, t0: float, t1: float, px: int, rows=None) -> tuple[np.ndarray, np.ndarray]:
        """Per pixel column min and max over [t0, t1) seconds. Shape (channels, px), float32.

        Columns that lie outside the recording are NaN. When there is at most one sample per column the result is
        exact (level 0). With a coarser level the envelope may include up to one block of samples just outside a
        column, so it always *contains* the exact min/max and never under-reports a peak.
        ``rows``: only these channels (indices), in this order: the same values as ``window(...)[rows]``, without reading the others (the viewer asks for the rows
        on screen only: 40 of 198 contacts).
        """
        if px < 1 or t1 <= t0:
            raise ValueError("need px >= 1 and t1 > t0")
        sel = slice(None) if rows is None else np.asarray(rows, np.int64)
        n_ch = self.channels if rows is None else len(sel)
        s0, s1 = t0 * self.fs, t1 * self.fs
        per_px = (s1 - s0) / px
        block, lo_all, hi_all = self._pick_level(per_px)
        out_lo = np.full((n_ch, px), np.nan, np.float32)
        out_hi = np.full((n_ch, px), np.nan, np.float32)
        edges = s0 + per_px * np.arange(px + 1)  # sample position of every column edge
        cols = np.flatnonzero((edges[1:] > 0) & (edges[:-1] < self.samples))  # columns that touch the recording
        if len(cols) == 0 or n_ch == 0:
            return out_lo, out_hi
        scale = None if self.scale is None else self.scale[sel]
        if block == 1 and per_px < SPARSE_SAMPLES_PER_PX:
            lo_cols, hi_cols = self._sparse(lo_all, edges, cols, sel, scale)
            out_lo[:, cols], out_hi[:, cols] = lo_cols, hi_cols
            return out_lo, out_hi
        m = lo_all.shape[1]
        a = np.clip(np.floor(edges[cols] / block).astype(np.int64), 0, m - 1)  # first block of each column
        b = np.clip(np.ceil(edges[cols + 1] / block).astype(np.int64), 1, m)  # one past the last block
        b = np.maximum(b, a + 1)
        base = int(a[0])
        seg_lo, seg_hi = lo_all[sel, base:int(b.max())], hi_all[sel, base:int(b.max())]
        rel = a - base
        # reduceat covers [a_i, a_{i+1}) (and [a_last, end)); the column's own end block b_i-1 can lie one block
        # beyond that, so fold it in explicitly. Equal consecutive starts give the single block, which is correct.
        last_block = b - base - 1
        lo_cols = np.minimum(np.minimum.reduceat(seg_lo, rel, axis=1), seg_lo[:, last_block]).astype(np.float32)
        hi_cols = np.maximum(np.maximum.reduceat(seg_hi, rel, axis=1), seg_hi[:, last_block]).astype(np.float32)
        if scale is not None:
            lo_cols, hi_cols = lo_cols * scale, hi_cols * scale
        out_lo[:, cols], out_hi[:, cols] = lo_cols, hi_cols
        return out_lo, out_hi

    def _sparse(self, data, edges: np.ndarray, cols: np.ndarray, sel=slice(None), scale=None) -> tuple[np.ndarray, np.ndarray]:
        """Columns when there are only a few samples per column (zoomed in to the samples): the signal between two samples is the straight line joining them, and
        a column spans the line from its left edge to its right edge (plus the samples inside). Neighbouring columns share their edge value, so the trace is
        continuous and every channel turns at the same place. (Min/max of the samples alone gave flat pieces of zero thickness, which are not drawn, and one
        sliver per change whose side depended on the direction of the change.)"""
        last = self.samples - 1
        e_l = np.clip(edges[cols], 0.0, last)
        e_r = np.clip(edges[cols + 1], 0.0, last)
        k0, k1 = int(np.floor(e_l[0])), min(last, int(np.ceil(e_r[-1])) + 1)
        x = np.asarray(data[sel, k0:k1 + 1], np.float32)
        if scale is not None:
            x = x * scale
        n = x.shape[1] - 1

        def at(e):
            i = np.clip(np.floor(e).astype(np.int64) - k0, 0, n)
            j = np.minimum(i + 1, n)
            f = (e - k0 - i).astype(np.float32)
            return x[:, i] + f * (x[:, j] - x[:, i])

        a, b = at(e_l), at(e_r)
        lo, hi = np.minimum(a, b), np.maximum(a, b)
        first = np.ceil(e_l).astype(np.int64)
        stop = np.floor(e_r).astype(np.int64)
        for j in range(int(np.ceil(SPARSE_SAMPLES_PER_PX)) + 1):
            k = first + j
            inside = k <= stop
            if not inside.any():
                break
            v = x[:, np.clip(k - k0, 0, n)]
            lo = np.where(inside, np.minimum(lo, v), lo)
            hi = np.where(inside, np.maximum(hi, v), hi)
        return lo.astype(np.float32), hi.astype(np.float32)


SPARSE_SAMPLES_PER_PX = 4.0  # below this many samples per pixel column the raw samples are joined by lines (see ``_sparse``)
MIN_LINE_PX = 1.0  # a trace is never thinner than this (a flat stretch, or the line between two samples, would otherwise not be drawn at all)


def strip_vertices(lo: np.ndarray, hi: np.ndarray, width_px: float, centre_px: np.ndarray, px_per_unit: float | np.ndarray) -> np.ndarray:
    """Triangle-strip vertices for one geometry node per channel.

    lo, hi: (channels, px) envelope (NaN allowed: such columns collapse onto the baseline and are not drawn thick).
    Returns float32 (channels, 2*px + 2, 2): x grows to the right, y grows downwards (screen coordinates), the first
    and last vertex are duplicated so the strip stays well formed.
    """
    ch, px = lo.shape
    n = 2 * px + 2
    if n > MAX_STRIP_VERTICES:
        raise ValueError(f"{n} vertices per channel exceeds the Qt limit of {MAX_STRIP_VERTICES}; use fewer columns")
    if hi.shape != lo.shape:
        raise ValueError("lo and hi must have the same shape")
    centre = np.asarray(centre_px, np.float32).reshape(-1, 1)
    scale = np.asarray(px_per_unit, np.float32).reshape(-1, 1) if np.ndim(px_per_unit) else np.float32(px_per_unit)
    xs = np.linspace(0, width_px, px, dtype=np.float32) if px > 1 else np.zeros(1, np.float32)
    out = np.empty((ch, n, 2), np.float32)
    out[:, 1:-1:2, 0] = xs
    out[:, 2:-1:2, 0] = xs
    ok = np.isfinite(hi) & np.isfinite(lo)
    y_hi = np.where(ok, centre - hi * scale, centre)
    y_lo = np.where(ok, centre - lo * scale, centre)
    thin = ok & ((y_lo - y_hi) < MIN_LINE_PX)
    if thin.any():  # (columns without data stay collapsed: nothing is drawn there)
        mid = (y_lo + y_hi) / 2
        y_hi = np.where(thin, mid - MIN_LINE_PX / 2, y_hi)
        y_lo = np.where(thin, mid + MIN_LINE_PX / 2, y_lo)
    out[:, 1:-1:2, 1] = y_hi
    out[:, 2:-1:2, 1] = y_lo
    out[:, 0] = out[:, 1]
    out[:, -1] = out[:, -2]
    return out


class StreamingEnvelope:
    """The min/max pyramid of a signal that is produced chunk by chunk (a processing step run over a whole record): the chunks are never kept, only the
    min/max of every ``block`` samples. ``levels()`` gives what ``MinMaxPyramid(..., levels=...)`` takes."""

    def __init__(self, channels: int, block: int = 128):
        self.channels, self.block = channels, block
        self.lo: list[np.ndarray] = []
        self.hi: list[np.ndarray] = []
        self.rest = np.empty((channels, 0), np.float32)
        self.samples = 0

    def feed(self, x: np.ndarray) -> None:
        if x.shape[1] == 0:
            return
        self.samples += x.shape[1]
        x = np.concatenate([self.rest, np.asarray(x, np.float32)], axis=1) if self.rest.shape[1] else np.asarray(x, np.float32)
        m = x.shape[1] // self.block
        if m:
            r = x[:, :m * self.block].reshape(self.channels, m, self.block)
            self.lo.append(r.min(axis=2))
            self.hi.append(r.max(axis=2))
        self.rest = x[:, m * self.block:].copy()

    def finish(self) -> None:
        if self.rest.shape[1]:
            self.lo.append(self.rest.min(axis=1, keepdims=True))
            self.hi.append(self.rest.max(axis=1, keepdims=True))
            self.rest = np.empty((self.channels, 0), np.float32)

    def levels(self, factor: int = 4, min_len: int = 2048) -> list[tuple[int, np.ndarray, np.ndarray]]:
        self.finish()
        if not self.lo:
            return []
        lo, hi = np.concatenate(self.lo, axis=1), np.concatenate(self.hi, axis=1)
        block, out = self.block, [(self.block, lo, hi)]
        while lo.shape[1] > min_len:
            pad = (-lo.shape[1]) % factor
            if pad:
                lo = np.pad(lo, ((0, 0), (0, pad)), mode="edge")
                hi = np.pad(hi, ((0, 0), (0, pad)), mode="edge")
            lo = lo.reshape(lo.shape[0], -1, factor).min(axis=2)
            hi = hi.reshape(hi.shape[0], -1, factor).max(axis=2)
            block *= factor
            out.append((block, lo, hi))
        return out
