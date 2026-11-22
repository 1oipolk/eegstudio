"""EventNet (SzCORE reproduction of the released EventNet, MIT licence) as a detector adapter.

Official input: 19 unipolar channels in the ``epilepsy2bids`` order, **common average over those 19**, raw microvolts (no filtering), 256 Hz,
120 s windows with 128 samples of context on each side; the network returns a per-sample centre score and a relative duration, an event is a
smoothed-centre peak (>= threshold, at least one minute apart) with its duration.
Differences made here on purpose (also written to the provenance):
* the average reference uses only the channels that are not masked at that sample (a bad channel would otherwise leak into all 19), masked
  channels enter the network as zeros;
* windows are contiguous 120 s windows starting at the chunk start (the official loader starts 1 s into the record and drops the last window);
* the scores are kept down to a floor of 0.2 so the threshold can be moved afterwards.
"""
from __future__ import annotations

import sys
from math import gcd

import numpy as np
from scipy.ndimage import gaussian_filter1d
from scipy.signal import find_peaks, resample_poly

from .base import Detection, Detector, DetectorSpec, file_sha256_cached
from .paths import eventnet_src

ORDER19 = ("Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6")
SRC = eventnet_src()  # models/eventnet/src of the package, else the development copy (paths.py)
FS = 256
WINDOW_S = 120
PAD = 128  # samples of context on each side
MAX_DURATION = FS * 60 * 5
CURVE_HZ = 4  # the stored probability curve: the maximum of the smoothed centre score in every 0.25 s


def car_masked(x: np.ndarray) -> np.ndarray:
    """Common average over the finite channels of every sample; non-finite entries become 0 (and a sample with fewer than 3 finite channels becomes 0)."""
    ok = np.isfinite(x)
    n = ok.sum(axis=0)
    mean = np.where(n > 0, np.where(ok, x, 0.0).sum(axis=0) / np.maximum(n, 1), 0.0)
    out = np.where(ok, x - mean, 0.0)
    out[:, n < 3] = 0.0
    return out


def resample_to(x: np.ndarray, fs_in: float, fs_out: float = FS) -> np.ndarray:
    fi = int(round(fs_in))
    g = gcd(fi, int(fs_out))
    return resample_poly(x, int(fs_out) // g, fi // g, axis=1) if fi != int(fs_out) else x


class EventNetDetector(Detector):
    spec = DetectorSpec("EventNet", "szcore-released", ORDER19, FS, WINDOW_S, 1.0,
                        "raw uV, common average over the unmasked channels of the 19, polyphase to 256 Hz, no filtering; 120 s contiguous windows", 0.2)

    def __init__(self, device: str = "cuda", batch: int = 8):
        self.device, self.batch = device, batch
        self.model = None
        self._torch = None

    def params(self) -> dict:
        return dict(window_s=WINDOW_S, pad=PAD, smoothing_sigma=100, min_peak_distance_s=60, window_alignment="chunk start", device_independent=True, curve_hz=CURVE_HZ)

    def weights_hash(self) -> str:
        return file_sha256_cached(SRC / "eventnet" / "model.pth")

    def load(self) -> "EventNetDetector":
        if self.model is not None:
            return self
        import torch
        if str(SRC) not in sys.path:
            sys.path.insert(0, str(SRC))
        from eventnet.utils import load_model
        self._torch = torch
        dev = self.device if (self.device == "cpu" or torch.cuda.is_available()) else "cpu"
        self.device = dev
        self.model = load_model().to(dev).eval()
        return self

    def _infer(self, windows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        torch = self._torch
        cs, ds = [], []
        with torch.no_grad():
            for i in range(0, len(windows), self.batch):
                x = torch.from_numpy(windows[i:i + self.batch]).float().to(self.device)
                c, d = self.model(x)
                cs.append(c.reshape(len(x), -1).cpu().numpy())
                ds.append(d.reshape(len(x), -1).cpu().numpy())
        return np.concatenate(cs), np.concatenate(ds)

    def run(self, read, a: float, b: float) -> list[Detection]:
        return self.run_curve(read, a, b)[0]

    def run_curve(self, read, a: float, b: float) -> tuple[list[Detection], dict | None]:
        self.load()
        ctx = self.spec.context_s
        t0, t1 = max(0.0, a - ctx), min(read.duration, b + ctx)
        x = read(t0, t1, list(ORDER19))
        if np.isfinite(x).any(axis=0).sum() == 0:
            return [], None
        data = resample_to(car_masked(x), read.fs).astype(np.float32)
        n_win = int(np.ceil((b - a) / WINDOW_S))
        L = WINDOW_S * FS
        windows = np.zeros((n_win, len(ORDER19), L + 2 * PAD), np.float32)
        for k in range(n_win):
            lo = int(round((a + k * WINDOW_S - t0) * FS)) - PAD
            seg = data[:, max(lo, 0): lo + L + 2 * PAD]
            windows[k, :, max(-lo, 0): max(-lo, 0) + seg.shape[1]] = seg
        centres, durations = self._infer(windows)
        out, smooth = [], []
        for k in range(n_win):
            sm = gaussian_filter1d(centres[k], 100)
            smooth.append(sm)
            peaks, props = find_peaks(sm, height=self.spec.floor, distance=FS * 60)
            for p, h in zip(peaks, props["peak_heights"]):
                dur = float(durations[k][p]) * MAX_DURATION / FS  # seconds
                centre = a + k * WINDOW_S + p / FS
                if not (a <= centre < b):
                    continue
                out.append(Detection(max(0.0, centre - dur / 2), min(read.duration, centre + dur / 2), float(h), (), dict(centre=centre, duration=dur)))
        return out, self._curve(smooth, a, b)

    @staticmethod
    def _curve(smooth: list[np.ndarray], a: float, b: float) -> dict:
        """The smoothed centre score of the windows in a row, clipped to [a, b) and reduced to its maximum in every 1/CURVE_HZ s."""
        whole = np.concatenate(smooth)[: int(round((b - a) * FS))]
        step = FS // CURVE_HZ
        n = -(-len(whole) // step)
        padded = np.full(n * step, -np.inf, np.float32)
        padded[: len(whole)] = whole
        v = np.clip(padded.reshape(n, step).max(axis=1), 0.0, 1.0)
        return dict(t0=float(a), dt=1.0 / CURVE_HZ, v=[round(float(x), 3) for x in v])
