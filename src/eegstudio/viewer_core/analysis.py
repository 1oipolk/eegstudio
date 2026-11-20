"""Selection analysis for the viewer (Qt-free): Welch PSD, spectrogram (STFT, log power), band powers, line-noise ratio, RMS, an A/B comparison
and a whole-record spectrum overview.

Numbers are plain scipy (``welch`` / ``spectrogram``) with the parameters spelled out, so the tests can compare them with an independent
reference. Units: signals in uV, PSD in uV^2/Hz, powers in uV^2, decibels are 10*log10 of power (re 1 uV^2).
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from pathlib import Path

import numpy as np
from scipy import signal as sps

BANDS: dict[str, tuple[float, float]] = {"δ 0.5–4": (0.5, 4.0), "θ 4–8": (4.0, 8.0), "α 8–13": (8.0, 13.0), "β 13–30": (13.0, 30.0), "γ 30–70": (30.0, 70.0)}
MIN_SECONDS = 2.0  # shorter selections cannot give a usable spectrum
MAX_SECONDS = 300.0
EPS = 1e-12


class AnalysisError(Exception):
    """The request cannot be analysed (selection too short/long, bad parameter); the message is shown to the person."""


@dataclass(frozen=True)
class SpectrumParams:
    window_s: float = 2.0  # Welch segment / STFT window
    overlap: float = 0.5  # fraction
    fmax: float = 70.0
    line_hz: float = 50.0
    line_halfwidth_hz: float = 1.0

    def check(self, fs: float, n: int) -> None:
        if not (0.25 <= self.window_s <= 30):
            raise AnalysisError("窗长应在 0.25–30 s 之间")
        if not (0.0 <= self.overlap < 0.95):
            raise AnalysisError("重叠应在 0–0.95 之间")
        if self.fmax <= 1.0 or self.fmax > fs / 2:
            raise AnalysisError(f"最高频率应在 1 Hz 到奈奎斯特频率（{fs / 2:g} Hz）之间")
        if n < max(int(round(self.window_s * fs)), int(MIN_SECONDS * fs)):
            raise AnalysisError(f"选区太短：至少需要 {max(self.window_s, MIN_SECONDS):g} s")

    def key(self) -> str:
        return json.dumps(asdict(self), sort_keys=True)


def _nperseg(fs: float, params: SpectrumParams) -> tuple[int, int]:
    n = max(int(round(params.window_s * fs)), 8)
    return n, int(n * params.overlap)


def welch_psd(x: np.ndarray, fs: float, params: SpectrumParams = SpectrumParams()) -> tuple[np.ndarray, np.ndarray]:
    """One-sided PSD (uV^2/Hz) of every row of ``x`` (Hann window, constant detrend per segment), frequencies up to ``params.fmax``."""
    x = np.atleast_2d(np.asarray(x, np.float64))
    params.check(fs, x.shape[1])
    nper, nover = _nperseg(fs, params)
    f, p = sps.welch(x, fs=fs, window="hann", nperseg=nper, noverlap=nover, detrend="constant", scaling="density", axis=-1)
    keep = f <= params.fmax
    return f[keep], p[:, keep]


def spectrogram(x: np.ndarray, fs: float, params: SpectrumParams = SpectrumParams()) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(freqs, times, power) of one signal; power (uV^2/Hz) has shape (freqs, times); times are the window centres in seconds from the start."""
    x = np.asarray(x, np.float64).ravel()
    params.check(fs, x.size)
    nper, nover = _nperseg(fs, params)
    f, t, s = sps.spectrogram(x, fs=fs, window="hann", nperseg=nper, noverlap=nover, detrend="constant", scaling="density", mode="psd")
    keep = f <= params.fmax
    return f[keep], t, s[keep]


def to_db(power: np.ndarray) -> np.ndarray:
    return 10.0 * np.log10(np.maximum(power, EPS))


def band_powers(freqs: np.ndarray, psd: np.ndarray, bands: dict[str, tuple[float, float]] = BANDS) -> dict[str, np.ndarray]:
    """Power (uV^2) per band for every row of ``psd``: PSD summed over the bins with lo <= f < hi, times the bin width."""
    df = float(freqs[1] - freqs[0]) if len(freqs) > 1 else 1.0
    psd = np.atleast_2d(psd)
    return {name: psd[:, (freqs >= lo) & (freqs < hi)].sum(axis=1) * df for name, (lo, hi) in bands.items()}


def line_ratio(freqs: np.ndarray, psd: np.ndarray, params: SpectrumParams = SpectrumParams(), fs: float | None = None) -> np.ndarray | None:
    """Fraction of the 1 Hz..fmax power that lies within +-halfwidth of the mains frequency and its harmonics; None when the line is out of range."""
    top = float(freqs[-1])
    lines = [params.line_hz * k for k in range(1, int(top // params.line_hz) + 1)]
    if not lines:
        return None
    psd = np.atleast_2d(psd)
    df = float(freqs[1] - freqs[0])
    line_mask = np.zeros(len(freqs), bool)
    for l in lines:
        line_mask |= np.abs(freqs - l) <= params.line_halfwidth_hz
    total = psd[:, freqs >= 1.0].sum(axis=1) * df
    return psd[:, line_mask].sum(axis=1) * df / np.maximum(total, EPS)


def rms(x: np.ndarray) -> np.ndarray:
    x = np.atleast_2d(x)
    return np.sqrt(np.mean((x - x.mean(axis=1, keepdims=True)) ** 2, axis=1))


# ------------------------------------------------------------------------------------------------ one selection, one or two sources
@dataclass
class SideResult:
    key: str
    label: str
    fs: float
    rows: list[str]  # channels used (bad ones left out of the averages)
    excluded: list[str]
    freqs: np.ndarray
    psd: np.ndarray  # (rows, freqs) of every channel in ``rows``
    mean_psd: np.ndarray  # the curve shown: the chosen channel, or the average over ``rows``
    spec_freqs: np.ndarray
    spec_times: np.ndarray
    spec_power: np.ndarray  # (freqs, times) of the chosen channel or the average over rows
    bands: dict[str, float]
    line_ratio: float | None
    rms_uv: float


@dataclass
class AnalysisResult:
    t0: float
    t1: float
    channel: str  # "" = average over the usable channels
    params: SpectrumParams
    sides: list[SideResult] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def table(self) -> list[dict]:
        """Rows for the band table: per band, A and B in dB and B-A (when there are two sides)."""
        names = list(self.sides[0].bands) + ["RMS (µV)", "工频占比 (%)"]
        out = []
        for name in names:
            vals = []
            for s in self.sides:
                if name == "RMS (µV)":
                    vals.append(s.rms_uv)
                elif name == "工频占比 (%)":
                    vals.append(None if s.line_ratio is None else 100 * s.line_ratio)
                else:
                    vals.append(float(to_db(np.array(s.bands[name]))))
            row = dict(name=name, a=vals[0], b=vals[1] if len(vals) > 1 else None)
            if len(vals) > 1 and vals[0] is not None and vals[1] is not None:
                row["delta"] = vals[1] - vals[0]  # B - A (dB for the bands, absolute for RMS and the line share)
            out.append(row)
        return out


def analyse_side(key: str, label: str, x: np.ndarray, fs: float, names: list[str], bad_fraction: dict[str, float], channel: str,
                 params: SpectrumParams, max_bad_fraction: float = 0.2) -> SideResult:
    """``x`` (channels, n) in uV. Channels masked for more than ``max_bad_fraction`` of the selection are left out of the average."""
    params.check(fs, x.shape[1])
    finite = np.isfinite(x).all(axis=1)
    usable = [i for i, n in enumerate(names) if finite[i] and bad_fraction.get(n, 0.0) <= max_bad_fraction]
    excluded = [n for i, n in enumerate(names) if i not in usable]
    if channel:
        if channel not in names:
            raise AnalysisError(f"没有通道 {channel}")
        pick = [names.index(channel)]
        if not finite[pick[0]]:
            raise AnalysisError(f"通道 {channel} 在选区内没有有效数据")
    else:
        pick = usable
    if not pick:
        raise AnalysisError("选区内没有可用通道（全部被掩码或缺数据）")
    both = sorted(set(usable) | set(pick))
    f, psd_both = welch_psd(x[both], fs, params)
    psd = psd_both[[both.index(i) for i in usable]] if usable else psd_both[:0]
    rows = [names[i] for i in usable]
    sel_psd = psd_both[[both.index(i) for i in pick]]
    mean_psd = sel_psd.mean(axis=0)
    sf, st, power = None, None, None
    acc = None
    for i in pick:
        sf, st, sp = spectrogram(x[i], fs, params)
        acc = sp if acc is None else acc + sp
    power = acc / len(pick)
    bp = {k: float(v[0]) for k, v in band_powers(f, mean_psd[None]).items()}
    lr = line_ratio(f, mean_psd[None], params, fs)
    return SideResult(key, label, fs, rows, excluded, f, psd, mean_psd, sf, st, power, bp, None if lr is None else float(lr[0]),
                      float(np.sqrt(np.mean([rms(x[[i]])[0] ** 2 for i in pick]))))


# ------------------------------------------------------------------------------------------------ whole-record overview
def spectrum_overview(window, fs: float, duration: float, n_channels: int, bins: int = 400, excerpt_s: float = 8.0,
                      params: SpectrumParams = SpectrumParams(window_s=2.0), bands: dict[str, tuple[float, float]] = BANDS,
                      progress=None, cancelled=None) -> np.ndarray:
    """Band power in dB for ``bins`` equal parts of the record, each from one excerpt of ``excerpt_s`` seconds from the middle of the bin
    (an overview, not a continuous measurement). ``window(t0, t1)`` returns (channels, n) in uV. Excerpts with non-finite data are
    NaN; bad stretches are not detected here (the mask density strip shows them). Returns (len(bands), bins)."""
    out = np.full((len(bands), bins), np.nan)
    edge = duration / bins
    ex = min(excerpt_s, edge)
    if ex < MIN_SECONDS:
        ex = min(MIN_SECONDS, edge)
    for i in range(bins):
        if cancelled and cancelled():
            raise AnalysisError("已取消")
        t0 = i * edge + (edge - ex) / 2
        x = np.asarray(window(t0, t0 + ex), np.float64)
        ok = np.isfinite(x).all(axis=1) & (x.std(axis=1) > 1e-6)
        if ok.sum() == 0 or x.shape[1] < MIN_SECONDS * fs:
            continue
        f, p = welch_psd(x[ok], fs, params)
        bp = band_powers(f, p.mean(axis=0, keepdims=True), bands)
        out[:, i] = [float(to_db(v[0])) for v in bp.values()]
        if progress and i % 20 == 0:
            progress((i + 1) / bins)
    return out


def overview_cache_path(folder: str | Path, source_key: str, duration: float, fs: float, bins: int, excerpt_s: float, params: SpectrumParams, fingerprint: str = "") -> Path:
    h = hashlib.sha1(f"{source_key}|{duration:.3f}|{fs}|{bins}|{excerpt_s}|{params.key()}|{fingerprint}".encode()).hexdigest()[:16]
    return Path(folder) / f"spectrum_overview_{source_key}_{h}.npy"


# ------------------------------------------------------------------------------------------------ images (numpy RGB; Qt-free)
_STOPS = np.array([[0.0, 68, 1, 84], [0.25, 59, 82, 139], [0.5, 33, 144, 140], [0.75, 93, 201, 99], [1.0, 253, 231, 37]])  # viridis anchors


def colormap(v: np.ndarray) -> np.ndarray:
    """Map values in 0..1 (NaN = light grey) to uint8 RGB with a viridis-like ramp."""
    v = np.asarray(v, float)
    out = np.empty(v.shape + (3,), np.uint8)
    t = np.clip(np.nan_to_num(v, nan=0.0), 0, 1)
    for c in range(3):
        out[..., c] = np.interp(t, _STOPS[:, 0], _STOPS[:, c + 1]).astype(np.uint8)
    out[np.isnan(v)] = (225, 230, 235)
    return out


def robust_range(db: np.ndarray, lo_q: float = 3.0, hi_q: float = 99.5) -> tuple[float, float]:
    d = db[np.isfinite(db)]
    if d.size == 0:
        return 0.0, 1.0
    lo, hi = np.percentile(d, [lo_q, hi_q])
    return float(lo), float(max(hi, lo + 1.0))


def spectrogram_image(power: np.ndarray, vmin: float | None = None, vmax: float | None = None) -> tuple[np.ndarray, tuple[float, float]]:
    """RGB image (rows = frequency, highest at the top; columns = time) of log power, plus the dB range used."""
    db = to_db(power)
    if vmin is None or vmax is None:
        vmin, vmax = robust_range(db)
    img = colormap((db - vmin) / (vmax - vmin))
    return np.ascontiguousarray(img[::-1]), (vmin, vmax)


def overview_image(db: np.ndarray) -> np.ndarray:
    """RGB image of the overview matrix (one row per band, normalised per band so each band shows its own changes; lowest band at the bottom)."""
    norm = np.full_like(db, np.nan)
    for r in range(db.shape[0]):
        lo, hi = robust_range(db[r], 5.0, 98.0)
        norm[r] = (db[r] - lo) / (hi - lo)
    return np.ascontiguousarray(colormap(norm)[::-1])
