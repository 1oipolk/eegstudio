"""The automatic detection's probability on the timeline (Qt-free): pieces of a curve (one per record, in timeline seconds) and, for a view, the polylines to draw.

A piece is ``(t0, dt, values)``: ``values`` are 0..1 (NaN where nothing was scanned) at ``t0 + i * dt``. For a view the curve is reduced to at most
about one point per pixel column by the MAXIMUM of the values in the column (so a narrow peak never disappears when zoomed out and a threshold line
compares fairly), and it is cut wherever there is no value (the gaps between records, stretches not scanned).
"""
from __future__ import annotations

import numpy as np


class ProbCurve:
    def __init__(self, label: str = "", kind: str = "model"):
        self.label = label  # e.g. "EventNet"
        self.kind = kind  # "model": the model's own continuous score | "boxes": derived from its boxes (best covering score)
        self.parts: list[tuple[float, float, np.ndarray]] = []

    def add(self, t0: float, dt: float, values) -> None:
        self.parts.append((float(t0), float(dt), np.asarray(values, np.float32)))
        self.parts.sort(key=lambda p: p[0])

    def __bool__(self) -> bool:
        return bool(self.parts)

    def window(self, t0: float, t1: float, px: int) -> list[list[tuple[float, float]]]:
        """Polylines ``[(fraction of the view 0..1, value 0..1), ...]`` for the view [t0, t1), at most about ``px`` points in all."""
        span = t1 - t0
        if span <= 0 or px <= 0:
            return []
        out: list[list[tuple[float, float]]] = []
        for p0, dt, v in self.parts:
            end = p0 + len(v) * dt
            if end <= t0 or p0 >= t1:
                continue
            i0, i1 = max(0, int((t0 - p0) // dt)), min(len(v), int(np.ceil((t1 - p0) / dt)))
            seg = v[i0:i1]
            if len(seg) == 0:
                continue
            n = len(seg)
            bins = min(n, px)
            edges = np.linspace(0, n, bins + 1).astype(int)
            lo = edges[:-1]
            with np.errstate(all="ignore"):
                red = np.fmax.reduceat(seg, lo) if bins < n else seg  # (fmax: a NaN does not hide the other values of the column)
            centres = p0 + (i0 + (edges[:-1] + edges[1:]) / 2.0) * dt
            line: list[tuple[float, float]] = []
            for t, val in zip(centres, red):
                if np.isnan(val):
                    if line:
                        out.append(line)
                        line = []
                    continue
                line.append((float((t - t0) / span), float(val)))
            if line:
                out.append(line)
        return out
