"""The time-frequency picture of one contact (Qt-free): what the person looks at to judge a contact. Computed on demand from the record, for a window of it (a whole record as
an overview, or a few minutes in detail), so it needs neither the aids nor a stored result.

Method: Welch power spectral density of ``seg_s`` (default 2 s, Hann window, the mean taken out) per column; the columns are the mean POWER of the segments that fall into
them (an overview column of 14 s averages seven 2 s segments; a detail picture whose columns are closer than ``seg_s`` uses overlapping segments); the frequency axis is
``fbins`` logarithmic bins between ``fmin`` and ``fmax`` (the mean power of the FFT bins inside a bin, or the interpolated value where a bin is narrower than the FFT's
resolution); the unit is dB re 1 uV^2/Hz. The colour range is chosen by the caller (a common range makes contacts comparable: a flat or noisy contact stands out).
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy import signal

from .record import SeegRecord

FMIN = 0.5
BLOCK_S = 600.0  # a whole-record overview is computed block by block (bounded memory)


@dataclass
class TF:
    contact: str
    t0: float
    t1: float
    db: np.ndarray  # (fbins, columns) dB re 1 uV^2/Hz, lowest frequency in row 0
    edges: np.ndarray  # frequency edges of the rows (fbins + 1), Hz
    seg_s: float
    seconds_per_column: float


def freq_edges(fs: float, fbins: int, fmin: float = FMIN, fmax: float = 500.0) -> np.ndarray:
    return np.geomspace(fmin, min(fmax, fs / 2 * 0.99), fbins + 1)


def _bin_power(p: np.ndarray, f: np.ndarray, edges: np.ndarray) -> np.ndarray:
    """(freq, columns) power -> (bins, columns): mean power inside every bin; where a bin holds no FFT bin, the value is interpolated between the two around it."""
    nb = len(edges) - 1
    lo, hi = np.searchsorted(f, edges[:-1], "left"), np.searchsorted(f, edges[1:], "left")
    cs = np.concatenate([np.zeros((1, p.shape[1])), np.cumsum(p, axis=0)])
    out = np.empty((nb, p.shape[1]))
    has = hi > lo
    out[has] = (cs[hi[has]] - cs[lo[has]]) / (hi[has] - lo[has])[:, None]
    for k in np.flatnonzero(~has):
        c = np.sqrt(edges[k] * edges[k + 1])
        j = int(np.clip(np.searchsorted(f, c), 1, len(f) - 1))
        w = (c - f[j - 1]) / (f[j] - f[j - 1])
        out[k] = p[j - 1] * (1 - w) + p[j] * w
    return out


def spectrogram(record: SeegRecord, contact: str, t0: float = 0.0, t1: float | None = None, *, columns: int = 1200, seg_s: float = 2.0, fbins: int = 96,
                fmax: float = 500.0) -> TF:
    """The picture of ``contact`` between ``t0`` and ``t1`` seconds (default: the whole record)."""
    fs = record.fs
    t1 = record.duration if t1 is None else min(t1, record.duration)
    t0 = max(0.0, t0)
    if t1 - t0 < seg_s:
        raise ValueError(f"the window ({t1 - t0:.1f} s) is shorter than one segment ({seg_s:g} s)")
    gain = record.gain(contact)
    if gain is None:
        raise ValueError(f"no verified gain for {contact}")
    nper = int(round(seg_s * fs))
    edges = freq_edges(fs, fbins, fmax=fmax)
    f = np.fft.rfftfreq(nper, 1 / fs)
    span = t1 - t0
    step = span / columns
    a0 = int(round(t0 * fs))
    n_all = int(round(t1 * fs)) - a0
    if step >= seg_s:  # overview: consecutive non-overlapping segments, averaged into the columns
        nseg = n_all // nper
        group = max(int(round(step / seg_s)), 1)
        ncol = max(nseg // group, 1)
        acc = np.zeros((fbins, ncol))
        cnt = np.zeros(ncol)
        per_block = max(int(BLOCK_S // seg_s) // group, 1) * group  # whole columns per block
        s = 0
        while s < nseg:
            m = min(per_block, nseg - s)
            x = record.read_digital(a0 + s * nper, a0 + (s + m) * nper, [contact])[0].astype(np.float64) * gain
            x = x.reshape(m, nper)
            _, p = signal.welch(x, fs=fs, nperseg=nper, noverlap=0, detrend="constant", axis=1, window="hann")  # (m, freq) one Welch estimate per segment
            b = _bin_power(p.T, f, edges)  # (bins, m)
            col = (s + np.arange(m)) // group
            ok = col < ncol
            np.add.at(acc.T, col[ok], b[:, ok].T)
            np.add.at(cnt, col[ok], 1)
            s += m
        power = acc / np.maximum(cnt, 1)
        per_col = group * seg_s
    else:  # detail: overlapping segments, a column every ``step`` seconds
        hop = max(int(round(step * fs)), 1)
        x = record.read_digital(a0, a0 + n_all, [contact])[0].astype(np.float64) * gain
        _, _, sxx = signal.spectrogram(x, fs=fs, window="hann", nperseg=nper, noverlap=nper - min(hop, nper - 1), detrend="constant", scaling="density", mode="psd")
        power = _bin_power(sxx, f, edges)
        per_col = hop / fs
    with np.errstate(divide="ignore"):
        db = 10 * np.log10(np.maximum(power, 1e-8))
    return TF(contact, t0, t1, db.astype(np.float32), edges, seg_s, per_col)


def colour_range(db: np.ndarray, lo_pct: float = 1.0, hi_pct: float = 99.0) -> tuple[float, float]:
    v = db[np.isfinite(db)]
    if v.size == 0:
        return -10.0, 40.0
    lo, hi = np.percentile(v, [lo_pct, hi_pct])
    return float(lo), float(max(hi, lo + 1.0))


def render(tf: TF, vmin: float, vmax: float, *, height: int = 0) -> np.ndarray:
    """RGB uint8 (rows x columns x 3), low frequencies at the bottom; ``height``: repeat every row so the picture is at least that tall (so QML shows it crisp)."""
    from ..viewer_core.analysis import colormap
    img = colormap(np.clip((tf.db[::-1] - vmin) / max(vmax - vmin, 1e-6), 0, 1))
    if height and img.shape[0] < height:
        img = np.repeat(img, int(np.ceil(height / img.shape[0])), axis=0)
    return img


def freq_ticks(edges: np.ndarray) -> list[dict]:
    """Where the labelled frequencies lie on the picture's vertical axis: position 0 = top (highest frequency), 1 = bottom."""
    lo, hi = np.log(edges[0]), np.log(edges[-1])
    out = []
    for f in (1, 2, 5, 10, 20, 50, 100, 200, 500):
        if edges[0] <= f <= edges[-1]:
            out.append(dict(hz=f, pos=float(1 - (np.log(f) - lo) / (hi - lo)), label=f"{f} Hz" if f in (1, 10, 100, 500) else str(f)))
    return out


RANGE_VERSION = 1  # (part of the stored range's key: a change of how the range is found makes the stored ones stale)


def stored_common_range(record: SeegRecord, identity: str, path, sample: int = 16) -> tuple[float, float]:
    """``common_range``, kept in ``path`` (a small JSON file in the record's viewer cache) under the data's identity: the first picture of a record read 16 whole contacts
    (0.9 GB for 4 h) at every opening. A file that cannot be read or written only costs the computation."""
    import json
    from pathlib import Path
    key = f"{identity}|{sample}|{RANGE_VERSION}"
    p = Path(path)
    try:
        got = json.loads(p.read_text(encoding="utf-8")).get(key)
        if got is not None:
            return float(got[0]), float(got[1])
    except (OSError, ValueError, AttributeError, TypeError, IndexError):
        pass
    lo, hi = common_range(record, sample)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(json.dumps({key: [lo, hi]}), encoding="utf-8")
        tmp.replace(p)
    except OSError:
        pass
    return lo, hi


def common_range(record: SeegRecord, sample: int = 16) -> tuple[float, float]:
    """A colour range for the whole record: the 2nd-98th percentile of the dB values of up to ``sample`` contacts spread over the implant (coarse overviews). A common range makes
    the contacts comparable: a contact with a different level or a flat one stands out instead of being stretched to the same colours."""
    names = [c for c in record.contacts if record.gain(c) is not None]
    if not names:
        return -10.0, 40.0
    pick = names[::max(len(names) // sample, 1)][:sample]
    vals = []
    for c in pick:
        try:
            vals.append(spectrogram(record, c, columns=200, fbins=48).db.ravel())
        except ValueError:
            continue
    return colour_range(np.concatenate(vals), 2.0, 98.0) if vals else (-10.0, 40.0)
