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

    def __init__(self, data: np.ndarray, fs: float, factor: int = 4, min_len: int = 2048):
        if data.ndim != 2:
            raise ValueError("data must be (channels, samples)")
        if factor < 2:
            raise ValueError("factor must be >= 2")
        self.fs = float(fs)
        self.samples = data.shape[1]
        self.factor = factor
        data = np.asarray(data, np.float32)
        self.levels: list[tuple[int, np.ndarray, np.ndarray]] = [(1, data, data)]
        block, lo, hi = 1, data, data
        while lo.shape[1] > min_len:
            pad = (-lo.shape[1]) % factor  # keep the partial last block: repeating the last value cannot change min/max
            if pad:
                lo = np.pad(lo, ((0, 0), (0, pad)), mode="edge")
                hi = np.pad(hi, ((0, 0), (0, pad)), mode="edge")
            lo = lo.reshape(lo.shape[0], -1, factor).min(axis=2)
            hi = hi.reshape(hi.shape[0], -1, factor).max(axis=2)
            block *= factor
            self.levels.append((block, lo, hi))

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

    def window(self, t0: float, t1: float, px: int) -> tuple[np.ndarray, np.ndarray]:
        """Per pixel column min and max over [t0, t1) seconds. Shape (channels, px), float32.

        Columns that lie outside the recording are NaN. When there is at most one sample per column the result is
        exact (level 0). With a coarser level the envelope may include up to one block of samples just outside a
        column, so it always *contains* the exact min/max and never under-reports a peak.
        """
        if px < 1 or t1 <= t0:
            raise ValueError("need px >= 1 and t1 > t0")
        s0, s1 = t0 * self.fs, t1 * self.fs
        per_px = (s1 - s0) / px
        block, lo_all, hi_all = self._pick_level(per_px)
        out_lo = np.full((self.channels, px), np.nan, np.float32)
        out_hi = np.full((self.channels, px), np.nan, np.float32)
        edges = s0 + per_px * np.arange(px + 1)  # sample position of every column edge
        cols = np.flatnonzero((edges[1:] > 0) & (edges[:-1] < self.samples))  # columns that touch the recording
        if len(cols) == 0:
            return out_lo, out_hi
        m = lo_all.shape[1]
        a = np.clip(np.floor(edges[cols] / block).astype(np.int64), 0, m - 1)  # first block of each column
        b = np.clip(np.ceil(edges[cols + 1] / block).astype(np.int64), 1, m)  # one past the last block
        b = np.maximum(b, a + 1)
        base = int(a[0])
        seg_lo, seg_hi = lo_all[:, base:int(b.max())], hi_all[:, base:int(b.max())]
        rel = a - base
        # reduceat covers [a_i, a_{i+1}) (and [a_last, end)); the column's own end block b_i-1 can lie one block
        # beyond that, so fold it in explicitly. Equal consecutive starts give the single block, which is correct.
        last_block = b - base - 1
        out_lo[:, cols] = np.minimum(np.minimum.reduceat(seg_lo, rel, axis=1), seg_lo[:, last_block])
        out_hi[:, cols] = np.maximum(np.maximum.reduceat(seg_hi, rel, axis=1), seg_hi[:, last_block])
        return out_lo, out_hi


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
    y_hi = np.where(np.isfinite(hi), centre - hi * scale, centre)
    y_lo = np.where(np.isfinite(lo), centre - lo * scale, centre)
    out[:, 1:-1:2, 1] = y_hi
    out[:, 2:-1:2, 1] = y_lo
    out[:, 0] = out[:, 1]
    out[:, -1] = out[:, -2]
    return out
