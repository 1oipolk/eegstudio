"""A quick ICA for looking at a selection (Qt-free): symmetric FastICA (tanh contrast) on PCA-whitened data, component hints, scalp maps.

This is an analysis aid for the person who labels: it is **retrospective** (uses the whole selection, future samples included), it is fitted on
the span the person chose, it is **never written to the data** and takes no part in the preprocessing pipeline. The fitted model lives in memory
(``ViewModel.ica``) and is shown as two extra "montages": the components themselves, and the signal with the chosen components removed.

Conventions: components are scaled to unit variance on the fitting data; ``unmix`` (K x C) maps channels to components, ``mixing`` (C x K) maps back
(uV per standard deviation). Channels that could not be used (flat, masked, non-finite) have zero weights and pass through unchanged when
components are removed. Hints (eye / muscle / mains / spiky) are rough rules on topography and spectrum, to be confirmed by looking.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
from scipy import signal
from scipy.stats import kurtosis

from ..pipeline.engine.repair import POSITIONS

FIT_BAND = (1.0, 40.0)  # the fit is done on band-passed data (slow drifts and mains would otherwise dominate); the matrices are applied to any data
FRONTAL = ("Fp1", "Fp2", "F7", "F8", "F3", "F4", "Fz")
TEMPORAL = ("T3", "T4", "T5", "T6", "F7", "F8")


def _in_region(row: str, region: tuple[str, ...]) -> bool:
    """Does this row belong to the region: an electrode in it, or (a row that is a bipolar pair "Fp1-F3") either of its two electrodes."""
    names = {r.upper() for r in region}
    return any(e.upper() in names for e in row.replace("–", "-").split("-"))
MIN_SECONDS = 20.0
COMPONENT_SCALE_UV = 10.0  # displayed components: 10 uV per standard deviation (arbitrary units; only shape and timing matter)


class IcaError(Exception):
    """The decomposition cannot be made; the message is shown to the person."""


@dataclass
class IcaModel:
    names: list[str]  # all channels the matrices are defined for
    used: list[str]  # channels that entered the fit
    fs: float
    span: tuple[float, float]
    unmix: np.ndarray  # (K, C) unit-variance components
    mixing: np.ndarray  # (C, K) uV per SD
    variance: np.ndarray  # (K,) share of the used channels' variance carried by each component (sums to <= 1)
    kurtosis: np.ndarray
    hints: list[str]
    metrics: list[dict] = field(default_factory=list)
    iterations: int = 0
    converged: bool = True

    @property
    def k(self) -> int:
        return self.unmix.shape[0]

    @property
    def component_names(self) -> list[str]:
        return [f"IC{i + 1}" for i in range(self.k)]

    def display_unmix(self) -> np.ndarray:
        """Components for display: 10 uV per SD."""
        return (self.unmix * COMPONENT_SCALE_UV).astype(np.float32)

    def clean_matrix(self, removed) -> np.ndarray:
        """(C, C) map from the recorded channels to the channels without the removed components: I - A_r U_r."""
        r = sorted(int(i) for i in removed)
        m = np.eye(len(self.names))
        if r:
            m = m - self.mixing[:, r] @ self.unmix[r]
        return m.astype(np.float32)


def _whiten(x: np.ndarray, rel_tol: float = 1e-6, keep_variance: float = 0.9999):
    """PCA whitening that drops directions without variance (rank deficiency from zeroed channels or an average reference)."""
    c = x @ x.T / x.shape[1]
    w, e = np.linalg.eigh(c)
    order = np.argsort(w)[::-1]
    w, e = w[order], e[:, order]
    keep = w > rel_tol * w[0]
    cum = np.cumsum(w) / w.sum()
    keep &= np.concatenate([[True], cum[:-1] < keep_variance])
    w, e = w[keep], e[:, keep]
    whitening = (e / np.sqrt(w)).T  # (K, C)
    dewhitening = e * np.sqrt(w)  # (C, K)
    return whitening, dewhitening


def fastica(z: np.ndarray, seed: int = 0, max_iter: int = 250, tol: float = 1e-5) -> tuple[np.ndarray, int, bool]:
    """Symmetric FastICA (tanh) on whitened data z (K, n); returns the rotation W (K, K) with components W @ z, iterations used, converged flag."""
    k, n = z.shape
    rng = np.random.default_rng(seed)
    w = np.linalg.qr(rng.normal(size=(k, k)))[0]
    for it in range(1, max_iter + 1):
        y = w @ z
        g = np.tanh(y)
        gp = 1.0 - g ** 2
        w_new = g @ z.T / n - gp.mean(axis=1)[:, None] * w
        u, _, vt = np.linalg.svd(w_new)  # symmetric decorrelation: (W W^T)^(-1/2) W
        w_new = u @ vt
        delta = np.max(np.abs(np.abs(np.sum(w_new * w, axis=1)) - 1.0))
        w = w_new
        if delta < tol:
            return w, it, True
    return w, max_iter, False


def fit_ica(x: np.ndarray, fs: float, names: list[str], *, n_components: int | None = None, seed: int = 0, span: tuple[float, float] = (0.0, 0.0),
            band: tuple[float, float] | None = FIT_BAND) -> IcaModel:
    """x (channels, samples) in uV, NaN where unusable. Raises ``IcaError`` for too little data or too few usable channels."""
    x = np.asarray(x, np.float64)
    if x.shape[1] < MIN_SECONDS * fs:
        raise IcaError(f"ICA 至少需要 {MIN_SECONDS:g} s 的数据（选区只有 {x.shape[1] / fs:.1f} s）")
    finite = np.isfinite(x).all(axis=1)
    sd = np.where(finite, np.nanstd(np.where(np.isfinite(x), x, 0.0), axis=1), 0.0)
    usable = finite & (sd > 1e-6)
    if usable.sum() < 4:
        raise IcaError("可用通道少于 4 个（其余通道被掩码、平坦或缺数据）")
    xs = x[usable]
    if band is not None and xs.shape[1] > 100:
        sos = signal.butter(4, [band[0], min(band[1], fs / 2 - 1.0)], "bandpass", fs=fs, output="sos")
        xs = signal.sosfiltfilt(sos, xs, axis=1)
    xs = xs - xs.mean(axis=1, keepdims=True)
    whitening, dewhitening = _whiten(xs)
    if n_components is not None:
        whitening, dewhitening = whitening[:n_components], dewhitening[:, :n_components]
    z = whitening @ xs
    w, iters, ok = fastica(z, seed=seed)
    unmix_used = w @ whitening  # (K, Cu), components of unit variance
    mixing_used = dewhitening @ w.T  # (Cu, K)
    # order by the variance each component carries on the scalp
    power = (mixing_used ** 2).sum(axis=0)
    order = np.argsort(power)[::-1]
    unmix_used, mixing_used, power = unmix_used[order], mixing_used[:, order], power[order]
    # sign convention: the largest weight is positive
    sign = np.sign(mixing_used[np.argmax(np.abs(mixing_used), axis=0), np.arange(mixing_used.shape[1])])
    sign[sign == 0] = 1
    unmix_used, mixing_used = unmix_used * sign[:, None], mixing_used * sign[None, :]
    c = len(names)
    unmix, mixing = np.zeros((unmix_used.shape[0], c)), np.zeros((c, unmix_used.shape[0]))
    unmix[:, usable], mixing[usable] = unmix_used, mixing_used
    activity = unmix_used @ xs
    kurt = kurtosis(activity, axis=1)
    total = float((xs ** 2).mean(axis=1).sum())
    variance = power / total if total > 0 else power
    model = IcaModel(list(names), [n for n, u in zip(names, usable) if u], fs, span, unmix, mixing, variance, kurt, [], iterations=iters, converged=ok)
    model.metrics, model.hints = _describe(model, activity)
    return model


def _describe(model: IcaModel, activity: np.ndarray) -> tuple[list[dict], list[str]]:
    fs = model.fs
    nper = int(min(activity.shape[1], max(4 * fs, 256)))
    f, p = signal.welch(activity, fs=fs, nperseg=nper, axis=1)
    hi = min(45.0, fs / 2)

    def share(lo_hz, hi_hz, base=(0.5, 45.0)):
        sel = (f >= lo_hz) & (f < hi_hz)
        tot = (f >= base[0]) & (f < min(base[1], fs / 2))
        return p[:, sel].sum(axis=1) / np.maximum(p[:, tot].sum(axis=1), 1e-30)

    low, high = share(0.5, 4.0), share(20.0, hi)
    line = share(48.0, 52.0, (1.0, min(70.0, fs / 2))) if fs / 2 > 52 else np.zeros(len(low))
    metrics, hints = [], []
    for k in range(model.k):
        w2 = model.mixing[:, k] ** 2
        tot = w2.sum() or 1.0
        frontal = float(sum(w2[i] for i, n in enumerate(model.names) if _in_region(n, FRONTAL)) / tot)
        temporal = float(sum(w2[i] for i, n in enumerate(model.names) if _in_region(n, TEMPORAL)) / tot)
        m = dict(low=float(low[k]), high=float(high[k]), line=float(line[k]), frontal=frontal, temporal=temporal, kurtosis=float(model.kurtosis[k]), variance=float(model.variance[k]))
        if line[k] > 0.15:
            h = "疑似工频"
        elif frontal > 0.55 and low[k] > 0.35:
            h = "疑似眼动"
        elif high[k] > 0.45 and (temporal > 0.4 or high[k] > 0.7):
            h = "疑似肌电"
        elif model.kurtosis[k] > 30:
            h = "疑似脉冲/心电"
        else:
            h = "脑电样"
        metrics.append(m)
        hints.append(h)
    return metrics, hints


# ------------------------------------------------------------------------------------------------ scalp maps
def topo_rgb(weights: np.ndarray, names: list[str], size: int = 44) -> np.ndarray:
    """Small head picture of one component's channel weights (inverse-distance interpolation on the standard 10-20 layout, diverging blue-white-red,
    symmetric about zero); channels without a known position are ignored. Returns (size, size, 3) uint8; outside the head it is light grey."""
    pts, vals = [], []
    for n, w in zip(names, weights):
        if n in POSITIONS or n.capitalize() in POSITIONS:
            pts.append(POSITIONS.get(n, POSITIONS.get(n.capitalize())))
            vals.append(w)
    img = np.full((size, size, 3), 235, np.uint8)
    if len(pts) < 3:
        return img
    pts, vals = np.array(pts, float), np.array(vals, float)
    lim = max(float(np.abs(vals).max()), 1e-12)
    yy, xx = np.mgrid[0:size, 0:size]
    gx, gy = (xx + 0.5) / size * 2.3 - 1.15, 1.15 - (yy + 0.5) / size * 2.3
    d2 = (gx[..., None] - pts[:, 0]) ** 2 + (gy[..., None] - pts[:, 1]) ** 2
    wgt = 1.0 / (d2 + 0.02) ** 1.5
    v = (wgt * vals).sum(axis=-1) / wgt.sum(axis=-1) / lim
    t = np.clip(v, -1, 1)
    r = np.where(t > 0, 255, 255 * (1 + t)).astype(np.uint8)
    b = np.where(t < 0, 255, 255 * (1 - t)).astype(np.uint8)
    g = (255 * (1 - np.abs(t))).astype(np.uint8)
    inside = gx ** 2 + gy ** 2 <= 1.08 ** 2
    img[inside] = np.stack([r, g, b], axis=-1)[inside]
    ring = (np.abs(np.sqrt(gx ** 2 + gy ** 2) - 1.08) < 0.04)
    img[ring] = (60, 70, 80)
    nose = (np.abs(gx) < 0.1 + (gy - 1.08) * -0.6) & (gy > 1.08) & (gy < 1.2)
    img[nose] = (60, 70, 80)
    return img
