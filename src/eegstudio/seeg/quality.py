"""Aids for judging contacts, for the whole record (Qt-free): per-contact numbers, and the spectrogram wall. **They give evidence, never a verdict.**

The person judges a contact from its time-frequency picture and removes it for the whole record (the sEEG of these data is stable, a bad contact is usually bad all
along). One streaming pass over the record, in segments of ``seg_s`` seconds; for every contact and segment:

* ``std`` (uV), ``rail`` (fraction of samples at the ADC rail, |count| >= 32600), ``flat`` (fraction in runs of >= 1 s of identical samples);
* ``line50`` (50 Hz peak over its neighbouring frequencies), ``slope`` (log-log slope of the spectrum, 20-200 Hz), ``hf`` (250-500 Hz level, dB);
* ``nbcorr`` (correlation, 1-80 Hz, with the best-matching neighbour on its shaft: a contact that fits neither neighbour stands out);
* ``shgain``, ``shcorr`` (1-80 Hz): the least-squares gain and the correlation of the contact against the median of its shaft's contacts (the shaft's common signal; the
  median hardly moves for one contact, so the contact is not left out of it). A contact wired the wrong way round has a gain near -1 and a correlation near -1
  (the negative gain of step 1); shafts of fewer than three contacts have none;
* the spectrogram: PSD in ``fbins`` log-spaced bins 0.5-500 Hz (dB re 1 uV^2/Hz), float16, ``(contacts, segments, bins)``.

Segments that overlap an electrical stimulation (``stim.json`` of the record, with a margin) are **left out of every summary**: the stimulation saturates the amplifier of
the stimulated contacts and their neighbours for seconds (in a 5-6 file all 11 rail segments of one contact were stimulation segments); that is a known event, not a
fault of the contact. Their per-segment numbers and spectrograms are still stored.

A contact is **flagged** for a feature when it is an outlier among the contacts in the same segment (robust z, with a floor on the spread so a record where all contacts
look alike does not flag differences of nothing) for at least half of the segments (``persistent``); hard faults (rail, flat) are judged by absolute limits.
Amplitude is not a reason by itself: in the 5-6 data a contact in a seizure window had 8x the usual standard deviation and the best neighbour correlation of all
(0.98); judge amplitude together with ``nbcorr`` and the picture.
"""
from __future__ import annotations

import json
import os
import shutil
import time
import warnings
from pathlib import Path

import numpy as np
from scipy import signal

from . import marks as mk
from .record import SeegRecord
from .shafts import parse_contact

FEATURES = ("std", "rail", "flat", "line50", "slope", "hf", "nbcorr", "shgain", "shcorr")
Z_LIMIT = 6.0
PERSISTENT = 0.5  # fraction of segments
RAIL_COUNT = mk.RAIL_COUNT
HARD = dict(rail=0.001, flat=0.05)  # fraction of the record at the rail / in flat runs: a hard fault
FLOOR = dict(std=lambda m: 0.1 * abs(m), line50=lambda m: 0.1, slope=lambda m: 0.1, hf=lambda m: 1.0, nbcorr=lambda m: 0.01)
QUALITY_VERSION = 5  # 2: segments of a stimulation are left out of the summaries; 3: + marks.npz (saturation and flat runs to the sample, for S1); 4: + short windows;
#   5: + the gain / correlation against the shaft's median (negative gain), the saturation / flat limits from the parameter table
SHAFT_STEP = 8  # the band-passed segment (1-80 Hz) is taken every 8th sample for the shaft's median (250 Hz at 2000 Hz: far above 80 Hz, nothing folds)
FINE = ("fine_std", "fine_jump", "fine_nbcorr")  # per contact and short window (``fine_s``, 1 s by default): std (uV), largest step between samples (uV), best neighbour correlation
STIM_MARGIN = mk.STIM_MARGIN
STIM_OPEN = mk.STIM_OPEN


def _flat_fraction(counts: np.ndarray, fs: float, runs=None) -> np.ndarray:
    """Per row: the fraction of the segment inside runs (>= 1 s) of identical consecutive samples. ``runs``: the result of ``marks.flat_runs`` when already at hand."""
    r, a, b = runs if runs is not None else mk.flat_runs(counts, fs)
    return np.bincount(r, weights=(b - 1 - a).astype(np.float64), minlength=len(counts)) / max(counts.shape[1] - 1, 1)


def _neighbours(names: list[str]) -> list[list[int]]:
    """For each row, the indices of its neighbours on the same shaft (numbers n-1 and n+1)."""
    at = {}
    for i, n in enumerate(names):
        p = parse_contact(n)
        if p:
            at[p] = i
    out = []
    for n in names:
        p = parse_contact(n)
        out.append([at[(p[0], p[1] + d)] for d in (-1, 1) if p and (p[0], p[1] + d) in at])
    return out


def stim_segments(record: SeegRecord, nseg: int, seg_s: float) -> np.ndarray:
    """Boolean per segment: does it overlap a stimulation (with the margin)?"""
    skip = np.zeros(nseg, bool)
    for w in mk.stim_windows(record):
        skip[max(int(w["start"] // seg_s), 0):min(int(w["end"] // seg_s) + 1, nseg)] = True
    return skip


def bin_edges(fs: float, fbins: int, fmin: float = 0.5, fmax: float = 500.0) -> np.ndarray:
    return np.geomspace(fmin, min(fmax, fs / 2 * 0.99), fbins + 1)


def _fine_corr(z: np.ndarray, nbrs: list[list[int]], nf: int) -> np.ndarray:
    """Per row and short window: the best correlation with a neighbour (``z``: the band-passed segment, rows x samples; the segment is cut into ``nf`` windows)."""
    nc, n = z.shape
    w = n // nf
    v = z[:, :w * nf].reshape(nc, nf, w)
    v = v - v.mean(axis=2, keepdims=True)
    v = v / (np.sqrt((v * v).mean(axis=2, keepdims=True)) + 1e-12)
    out = np.full((nc, nf), np.nan, np.float32)
    for i, ns in enumerate(nbrs):
        if ns:
            out[i] = np.max([(v[i] * v[j]).mean(axis=1) for j in ns], axis=0)
    return out


def _shafts(names: list[str]) -> list[list[int]]:
    """Rows of each shaft with at least three contacts (a median of two is their mean: not a common signal)."""
    by: dict[str, list[int]] = {}
    for i, n in enumerate(names):
        p = parse_contact(n)
        if p:
            by.setdefault(p[0], []).append(i)
    return [v for v in by.values() if len(v) >= 3]


def _shaft_gain(y: np.ndarray, shafts: list[list[int]], step: int = SHAFT_STEP) -> tuple[np.ndarray, np.ndarray]:
    """(gain, correlation) of every row against its shaft's median (``y``: the band-passed segment); NaN for rows of no such shaft or without signal."""
    g = np.full(y.shape[0], np.nan, np.float32)
    r = np.full(y.shape[0], np.nan, np.float32)
    for rows in shafts:
        v = y[rows, ::step]
        v = v - v.mean(axis=1, keepdims=True)
        m = np.median(v, axis=0)
        m = m - m.mean()
        mm = float(m @ m)
        if mm <= 1e-12:
            continue
        cov = v @ m
        vv = (v * v).sum(axis=1)
        g[rows] = cov / mm
        with np.errstate(invalid="ignore", divide="ignore"):
            r[rows] = np.where(vv > 1e-12, cov / np.sqrt(vv * mm), np.nan)
    return g, r


def compute_quality(record: SeegRecord, out_dir: str | Path, *, seg_s: float = 10.0, fbins: int = 48, fine_s: float = 1.0, progress=None, cancelled=lambda: False,
                    key: str = "", rail_count: int = mk.RAIL_COUNT, rail_gap_s: float = mk.RAIL_GAP_S, rail_min_samples: int = mk.RAIL_MIN_SAMPLES,
                    flat_min_s: float = mk.FLAT_MIN_S) -> dict:
    """Writes ``features.npz``, ``marks.npz``, ``spectro.npy`` and ``quality.json`` (with ``key``: what the result depends on) into ``out_dir`` (replaced as a whole: the old folder
    is renamed aside first, so a reader that still has it open (Windows) makes this fail with a reason and leaves the old result whole); returns quality.json's content."""
    t0 = time.time()
    fs = record.fs
    contacts = record.contacts
    nc = len(contacts)
    seg = int(round(seg_s * fs))
    nseg = record.samples // seg
    if nseg < 1:
        raise ValueError(f"the record is shorter than one {seg_s:g} s segment")
    nbrs = _neighbours(contacts)
    shafts = _shafts(contacts)
    edges = bin_edges(fs, fbins)
    out_dir = Path(out_dir)
    part = out_dir.with_name(out_dir.name + ".partial")
    if part.exists():
        shutil.rmtree(part)
    part.mkdir(parents=True)
    feats = {k: np.full((nc, nseg), np.nan, np.float32) for k in FEATURES}
    nf = max(int(round(seg_s / fine_s)), 1)  # short windows per segment
    wf = seg // nf
    fine = {k: np.full((nc, nseg * nf), np.nan, np.float16) for k in FINE}
    spec = np.lib.format.open_memmap(part / "spectro.npy", mode="w+", dtype=np.float16, shape=(nc, nseg, fbins))
    nper = min(int(2 * fs), seg)
    f_axis = np.fft.rfftfreq(nper, 1 / fs)
    bidx = np.clip(np.digitize(f_axis, edges) - 1, -1, fbins)
    k50, side = (f_axis >= 49.5) & (f_axis <= 50.5), ((f_axis >= 44) & (f_axis < 48)) | ((f_axis >= 52) & (f_axis < 56))
    fit = ((f_axis >= 20) & (f_axis <= 45)) | ((f_axis >= 55) & (f_axis <= 200))
    lf = np.log10(f_axis[fit])
    lf_c = lf - lf.mean()
    hf = (f_axis >= 250) & (f_axis < min(500, fs / 2))
    sos = signal.butter(3, [1, 80], btype="band", fs=fs, output="sos")
    found: dict[str, list] = {k: [] for k in ("rail", "flat")}  # runs to the sample, in record samples: (row, start, stop)
    try:
        for k in range(nseg):
            if cancelled():
                raise RuntimeError("cancelled")
            a, b = k * seg, (k + 1) * seg
            counts = record.read_digital(a, b, contacts)
            x = counts.astype(np.float64) * np.array([record.gain(c) for c in contacts])[:, None]
            x -= x.mean(axis=1, keepdims=True)
            feats["std"][:, k] = x.std(axis=1)
            xs = x[:, :wf * nf].reshape(nc, nf, wf)
            fine["fine_std"][:, k * nf:(k + 1) * nf] = np.minimum(xs.std(axis=2), 6e4)
            fine["fine_jump"][:, k * nf:(k + 1) * nf] = np.minimum(np.abs(np.diff(xs, axis=2)).max(axis=2), 6e4)
            rr, ra, rb = mk.rail_runs(counts, int(rail_count))
            fr, fa, fb = mk.flat_runs(counts, fs, float(flat_min_s))
            found["rail"].append((rr, ra + a, rb + a))
            found["flat"].append((fr, fa + a, fb + a))
            feats["rail"][:, k] = (np.abs(counts.astype(np.int32)) >= int(rail_count)).mean(axis=1)
            feats["flat"][:, k] = _flat_fraction(counts, fs, (fr, fa, fb))
            f, p = signal.welch(x, fs=fs, nperseg=nper, axis=1)
            with np.errstate(invalid="ignore", divide="ignore"):  # (a flat contact has no power at all: its ratio is not a number)
                feats["line50"][:, k] = p[:, k50].max(axis=1) / p[:, side].mean(axis=1)
            lp = np.log10(p[:, fit] + 1e-30)
            feats["slope"][:, k] = (lp - lp.mean(axis=1, keepdims=True)) @ lf_c / (lf_c @ lf_c)
            feats["hf"][:, k] = 10 * np.log10(p[:, hf].mean(axis=1) + 1e-30)
            y = signal.sosfiltfilt(sos, x, axis=1)
            sd = y.std(axis=1) + 1e-12
            z = y / sd[:, None]
            for i, ns in enumerate(nbrs):
                if ns:
                    feats["nbcorr"][i, k] = max(float((z[i] * z[j]).mean()) for j in ns)
            fine["fine_nbcorr"][:, k * nf:(k + 1) * nf] = _fine_corr(y, nbrs, nf)
            feats["shgain"][:, k], feats["shcorr"][:, k] = _shaft_gain(y, shafts)
            db = np.empty((nc, fbins))
            for j in range(fbins):
                m = bidx == j
                db[:, j] = 10 * np.log10(p[:, m].mean(axis=1) + 1e-30) if m.any() else np.nan
            spec[:, k, :] = np.clip(db, -80, 80)
            if progress:
                progress((k + 1) / nseg)
        spec.flush()
    except BaseException:
        del spec
        shutil.rmtree(part, ignore_errors=True)
        raise
    del spec
    skip = stim_segments(record, nseg, seg_s)
    np.savez(part / "features.npz", skip=skip, fine_s=np.float64(seg_s / nf), seg_s=np.float64(seg_s), **feats, **fine)
    _save_marks(part / "marks.npz", found, fs, float(rail_gap_s), int(rail_min_samples))
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", RuntimeWarning)  # (all-NaN slices: contacts without any usable segment)
        res = _summarise(record, contacts, {k: np.where(skip[None, :], np.nan, v) for k, v in feats.items()}, nseg, seg_s, edges, fbins)
    res["stim_segments"] = int(skip.sum())
    res["seconds"] = round(time.time() - t0, 2)
    res["key"] = key
    (part / "quality.json").write_text(json.dumps(res, ensure_ascii=False, indent=1), encoding="utf-8")
    (part / "done.json").write_text(json.dumps(dict(done=True)), encoding="utf-8")
    aside = out_dir.with_name(out_dir.name + ".old")
    if aside.exists():
        shutil.rmtree(aside, ignore_errors=True)
    if out_dir.exists():
        try:
            os.replace(out_dir, aside)
        except PermissionError as e:
            shutil.rmtree(part, ignore_errors=True)
            raise RuntimeError("旧的触点辅助还被打开着（谱图墙在用），先放开它再重新计算；旧结果没有动") from e
    os.replace(part, out_dir)
    shutil.rmtree(aside, ignore_errors=True)
    return res


def _save_marks(path: Path, found: dict, fs: float, rail_gap_s: float = mk.RAIL_GAP_S, rail_min_samples: int = mk.RAIL_MIN_SAMPLES) -> None:
    """Saturation and flat runs of the whole record (merged across segment borders; saturation runs closer than ``rail_gap_s`` are one, and need ``rail_min_samples``)."""
    cols = {"row": [], "start": [], "end": [], "kind": []}
    for kind, (name, gap, need) in enumerate((("rail", int(rail_gap_s * fs), rail_min_samples), ("flat", 0, 1))):
        parts = found[name]
        row, a, b = (np.concatenate([p[i] for p in parts]) if parts else np.zeros(0, np.int64) for i in range(3))
        row, a, b, inside = mk.merge_runs(row, a, b, gap)
        keep = inside >= need
        cols["row"].append(row[keep])
        cols["start"].append(a[keep] / fs)
        cols["end"].append(b[keep] / fs)
        cols["kind"].append(np.full(int(keep.sum()), kind, np.int8))
    cat = {k: np.concatenate(v) for k, v in cols.items()}
    o = np.lexsort((cat["start"], cat["row"]))
    np.savez(path, **{k: v[o] for k, v in cat.items()})


def _rz(feature: str, v: np.ndarray) -> np.ndarray:
    """Robust z of each contact among the contacts, per segment (column)."""
    med = np.nanmedian(v, axis=0)
    mad = 1.4826 * np.nanmedian(np.abs(v - med), axis=0)
    spread = np.maximum(mad, np.array([FLOOR[feature](m) for m in med]))
    return (v - med) / spread


def _summarise(record: SeegRecord, contacts: list[str], feats: dict, nseg: int, seg_s: float, edges: np.ndarray, fbins: int) -> dict:
    nc = len(contacts)
    outlier = {}
    for f in ("std", "line50", "slope", "hf", "nbcorr"):
        z = _rz(f, feats[f])
        bad = {"nbcorr": -z, "slope": np.abs(z)}.get(f, z) > Z_LIMIT
        valid = np.isfinite(feats[f]) & np.isfinite(z)
        bad &= valid
        outlier[f] = bad.sum(axis=1) / np.maximum(valid.sum(axis=1), 1)
    hard = dict(rail=np.nanmean(feats["rail"], axis=1), flat=np.nanmean(feats["flat"], axis=1))
    rows = []
    for i, c in enumerate(contacts):
        persistent = [f for f in outlier if outlier[f][i] >= PERSISTENT]
        faults = [f for f, lim in HARD.items() if hard[f][i] > lim]
        rows.append(dict(contact=c, shaft=(parse_contact(c) or ("", 0))[0],
                         median={f: float(np.nanmedian(feats[f][i])) for f in FEATURES},
                         outlier_fraction={f: round(float(outlier[f][i]), 3) for f in outlier},
                         hard={f: float(hard[f][i]) for f in hard}, persistent=persistent, hard_faults=faults, score=len(persistent) + 2 * len(faults)))
    return dict(version=QUALITY_VERSION, record=record.id, segments=nseg, seg_s=seg_s, contacts=contacts, features=list(FEATURES), spectro_bins=fbins,
                spectro_edges=[float(e) for e in edges], rows=rows, limits=dict(z=Z_LIMIT, persistent=PERSISTENT, hard=HARD),
                signal_sha256=record.meta.get("extraction", {}).get("signal_sha256", ""))


class Quality:
    """A stored result of ``compute_quality``."""

    def __init__(self, folder: str | Path):
        self.dir = Path(folder)
        if not (self.dir / "done.json").exists():
            raise ValueError(f"{self.dir} holds no finished quality result")
        self.info = json.loads((self.dir / "quality.json").read_text(encoding="utf-8"))
        self.contacts = self.info["contacts"]
        self.rows = {r["contact"]: r for r in self.info["rows"]}
        self._spec = None
        self._feats = None

    def marks(self) -> dict | None:
        """The saturation (kind 0) and flat (kind 1) runs to the sample: {row (index in ``contacts``), start, end (seconds), kind}; None for aids computed before they existed."""
        p = self.dir / "marks.npz"
        if not p.exists():
            return None
        with np.load(p) as z:
            return {k: z[k] for k in z.files}

    @property
    def skipped_segments(self) -> np.ndarray:
        """Boolean per segment: left out of the summaries because of a stimulation."""
        with np.load(self.dir / "features.npz") as z:
            return z["skip"]

    @property
    def fine(self) -> dict | None:
        """The short-window features {fine_std, fine_jump, fine_nbcorr, fine_s} (None for aids computed before they existed)."""
        with np.load(self.dir / "features.npz") as z:
            if "fine_jump" not in z.files:
                return None
            return {k: z[k] for k in (*FINE, "fine_s")}

    @property
    def spectro(self) -> np.ndarray:
        if self._spec is None:
            self._spec = np.load(self.dir / "spectro.npy", mmap_mode="r")
        return self._spec

    @property
    def features(self) -> dict:
        if self._feats is None:
            with np.load(self.dir / "features.npz") as z:
                self._feats = {k: z[k] for k in FEATURES if k in z.files}
        return self._feats

    def table(self, sort: str = "score") -> list[dict]:
        """One line per contact for the window's table. ``sort``: score (most flagged first) | name."""
        rows = [dict(contact=r["contact"], shaft=r["shaft"], score=r["score"], persistent=r["persistent"], hard=r["hard_faults"], **{f"m_{k}": v for k, v in r["median"].items()},
                     **{f"o_{k}": v for k, v in r["outlier_fraction"].items()}) for r in self.info["rows"]]
        return sorted(rows, key=lambda r: (-r["score"], self.contacts.index(r["contact"]))) if sort == "score" else rows

    def image(self, contact: str, vmin: float | None = None, vmax: float | None = None) -> np.ndarray:
        """RGB (bins x segments x 3, uint8) of one contact's long-term spectrogram, low frequencies at the bottom."""
        from ..viewer_core.analysis import colormap, robust_range
        db = np.asarray(self.spectro[self.contacts.index(contact)], np.float32).T[::-1]
        lo, hi = (vmin, vmax) if vmin is not None and vmax is not None else robust_range(db)
        return colormap(np.clip((db - lo) / max(hi - lo, 1e-6), 0, 1))

    def wall(self, shaft: str | None = None, cell: tuple[int, int] = (160, 48), vmin: float | None = None, vmax: float | None = None) -> tuple[np.ndarray, list[str]]:
        """A mosaic of the contacts' spectrograms (one cell each, ``cell`` = (width, height) in pixels), shaft by shaft, one row of cells per shaft.
        Returns (RGB uint8 image, contact names in cell order). The colour range is common to all cells (robust over the whole record)."""
        from ..viewer_core.analysis import colormap, robust_range
        names = [c for c in self.contacts if shaft is None or self.rows[c]["shaft"] == shaft]
        if not names:
            return np.zeros((1, 1, 3), np.uint8), []
        lo, hi = (vmin, vmax) if vmin is not None and vmax is not None else robust_range(np.asarray(self.spectro[:, ::max(1, self.spectro.shape[1] // 200), :], np.float32))
        by_shaft: dict[str, list[str]] = {}
        for n in names:
            by_shaft.setdefault(self.rows[n]["shaft"], []).append(n)
        width = max(len(v) for v in by_shaft.values())
        cw, ch = cell
        img = np.zeros((ch * len(by_shaft), cw * width, 3), np.uint8)
        order: list[str] = []
        for r, (sh, members) in enumerate(by_shaft.items()):
            for c, n in enumerate(members):
                db = np.asarray(self.spectro[self.contacts.index(n)], np.float32).T[::-1]  # (bins, segments)
                ys = np.linspace(0, db.shape[0] - 1, ch).astype(int)
                xs = np.linspace(0, db.shape[1] - 1, cw).astype(int)
                img[r * ch:(r + 1) * ch, c * cw:(c + 1) * cw] = colormap(np.clip((db[np.ix_(ys, xs)] - lo) / max(hi - lo, 1e-6), 0, 1))
                order.append(n)
        return img, order
