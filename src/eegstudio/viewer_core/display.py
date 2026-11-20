"""Display-only transforms for a loaded window: zero-phase filtering, montage (reference) changes, channel order.

Nothing here is written back to the data: the viewer labels these views "display only". They need real samples, so they apply to
loaded windows (short spans), not to the min/max pyramids of a whole record.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import signal

# The 18 double-banana pairs (longitudinal bipolar), the same order as epilepsy2bids' BIPOLAR_DBANANA.
DOUBLE_BANANA = ["Fp1-F3", "F3-C3", "C3-P3", "P3-O1", "Fp1-F7", "F7-T3", "T3-T5", "T5-O1", "Fz-Cz", "Cz-Pz",
                 "Fp2-F4", "F4-C4", "C4-P4", "P4-O2", "Fp2-F8", "F8-T4", "T4-T6", "T6-O2"]
CLINICAL_ORDER = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]


@dataclass(frozen=True)
class DisplayFilter:
    highpass: float | None = None  # Hz
    lowpass: float | None = None
    notch: float | None = None  # mains frequency; harmonics below Nyquist are notched too when ``harmonics``
    harmonics: bool = False
    order: int = 4

    @property
    def active(self) -> bool:
        return any(v for v in (self.highpass, self.lowpass, self.notch))

    def validate(self, fs: float) -> None:
        nyq = fs / 2
        for name, v in (("highpass", self.highpass), ("lowpass", self.lowpass), ("notch", self.notch)):
            if v is not None and not (0 < v < nyq):
                raise ValueError(f"{name} {v} Hz must be between 0 and the Nyquist frequency {nyq} Hz")
        if self.highpass and self.lowpass and self.highpass >= self.lowpass:
            raise ValueError("highpass must be below lowpass")
        if self.order < 1:
            raise ValueError("order must be >= 1")

    def apply(self, x: np.ndarray, fs: float) -> np.ndarray:
        """Zero-phase filtered copy (channels, samples); NaN stays NaN. Callers should load a margin around the shown span."""
        if not self.active:
            return x
        self.validate(fs)
        nan = ~np.isfinite(x)
        y = np.where(nan, 0.0, x).astype(np.float64)
        if self.highpass and self.lowpass:
            sos = signal.butter(self.order, [self.highpass, self.lowpass], "bandpass", fs=fs, output="sos")
        elif self.highpass:
            sos = signal.butter(self.order, self.highpass, "highpass", fs=fs, output="sos")
        elif self.lowpass:
            sos = signal.butter(self.order, self.lowpass, "lowpass", fs=fs, output="sos")
        else:
            sos = None
        if sos is not None and y.shape[1] > 3 * (2 * len(sos) + 1):
            y = signal.sosfiltfilt(sos, y, axis=1)
        if self.notch:
            freqs = [self.notch * k for k in range(1, int((fs / 2 - 1e-9) // self.notch) + 1)] if self.harmonics else [self.notch]
            for f in freqs:
                b, a = signal.iirnotch(f, 30.0, fs=fs)
                if y.shape[1] > 3 * max(len(a), len(b)):
                    y = signal.filtfilt(b, a, y, axis=1)
        y = y.astype(np.float32)
        y[nan] = np.nan
        return y


def montage_matrix(kind: str, names: list[str], exclude: tuple[str, ...] = ()) -> tuple[list[str], np.ndarray]:
    """Linear map (out x in) from the recorded channels to the displayed ones.

    ``as_recorded``: identity. ``average``: each channel minus the mean of the participating channels (those in ``names`` that are
    not in ``exclude``; the viewer's channels are the scalp channels). ``bipolar``: double banana pairs whose two electrodes both exist (case-insensitive).
    """
    n = len(names)
    if kind == "as_recorded":
        return list(names), np.eye(n, dtype=np.float32)
    if kind == "average":
        part = np.array([nm not in set(exclude) for nm in names], bool)
        if part.sum() < 2:
            raise ValueError("the average reference needs at least two participating channels")
        m = np.eye(n, dtype=np.float32)
        m[:, part] -= 1.0 / part.sum()
        return list(names), m
    if kind == "bipolar":
        index = {nm.upper(): i for i, nm in enumerate(names)}
        out, rows = [], []
        for pair in DOUBLE_BANANA:
            a, b = pair.split("-")
            if a.upper() in index and b.upper() in index:
                row = np.zeros(n, np.float32)
                row[index[a.upper()]], row[index[b.upper()]] = 1.0, -1.0
                out.append(pair)
                rows.append(row)
        if not rows:
            raise ValueError("none of the double-banana pairs can be formed from these channels")
        return out, np.stack(rows)
    raise ValueError(f"unknown montage {kind!r}")


def apply_montage(x: np.ndarray, matrix: np.ndarray) -> np.ndarray:
    """(out x in) @ (in x samples); a NaN in an input channel makes every output that uses it NaN (never silently zero)."""
    nan_in = ~np.isfinite(x)
    y = matrix @ np.where(nan_in, 0.0, x).astype(np.float32)
    if nan_in.any():
        uses = (np.abs(matrix) > 0).astype(np.float32)
        y[(uses @ nan_in.astype(np.float32)) > 0] = np.nan
    return y


def order_channels(names: list[str], kind: str = "file") -> list[int]:
    """Row order for display as indices into ``names``: 'file' keeps the recorded order, 'clinical' groups the 10-20 channels the usual way
    (left parasagittal, left temporal, midline, right parasagittal, right temporal) followed by everything else in file order."""
    if kind == "file":
        return list(range(len(names)))
    if kind == "clinical":
        pos = {n.upper(): i for i, n in enumerate(names)}
        first = [pos[c.upper()] for c in CLINICAL_ORDER if c.upper() in pos]
        rest = [i for i in range(len(names)) if i not in set(first)]
        return first + rest
    raise ValueError(f"unknown order {kind!r}")
