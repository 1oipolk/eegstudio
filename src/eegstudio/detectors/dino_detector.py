"""DINO-EEG as a detector adapter around ``dino_eeg`` (see its docstring for the differences from the official script).

Input branch: raw uV of the scalp channels (A1/A2 only when the record has them), masked stretches removed, 50 Hz notch + 0.1-70 Hz zero-phase band,
200 Hz, TCP bipolar pairs (a pair with a masked electrode is zeros there). Boxes are kept per bipolar channel down to a floor score of 0.2; an event at a
threshold is the official rule applied to the stored boxes (union of overlapping boxes of different channels, minimum score), so the threshold and
the minimum number of supporting channels can be changed afterwards without recomputing.
"""
from __future__ import annotations

import numpy as np

from .base import Detection, Detector, DetectorSpec, file_sha256_cached
from .dino_eeg import FREQUENCY, DinoConfig, DinoEEG, merge_across_channels, tcp_signals

CHANNELS = ("Fp1", "Fp2", "F3", "F4", "C3", "C4", "P3", "P4", "O1", "O2", "F7", "F8", "T3", "T4", "T5", "T6", "A1", "A2", "Fz", "Cz", "Pz")


class DinoDetector(Detector):
    spec = DetectorSpec("DINO-EEG", "official-2026", CHANNELS, float(FREQUENCY), 200.0, 100.0,
                        "raw uV, masked stretches zeroed per bipolar pair, 50 Hz notch + 0.1-70 Hz zero-phase, 200 Hz, TCP bipolar -> STFT", 0.2, optional=("A1", "A2"))

    def __init__(self, device: str = "cuda", window_s: float = 200.0, stride_s: float = 100.0, notch_hz: float | None = 50.0):
        self.cfg = DinoConfig(device=device, window_s=window_s, stride_s=stride_s, threshold=self.spec.floor, notch_hz=notch_hz)
        self.model = DinoEEG(self.cfg)
        self._loaded = False

    def params(self) -> dict:
        c = self.cfg
        return dict(window_s=c.window_s, stride_s=c.stride_s, notch_hz=c.notch_hz, band=list(c.band), floor=self.spec.floor, nms_iou=0.0)

    def weights_hash(self) -> str:
        return file_sha256_cached(self.cfg.weights)

    def load(self) -> "DinoDetector":
        if not self._loaded:
            self.model.load()
            self._loaded = True
        return self

    def run(self, read, a: float, b: float) -> list[Detection]:
        self.load()
        ctx = self.spec.context_s
        t0, t1 = max(0.0, a - ctx), min(read.duration, b + ctx)
        names = list(CHANNELS)
        x = read(t0, t1, names)
        have = [i for i, n in enumerate(names) if n in read.record.names]  # channels the record does not have are skipped (their TCP pairs too)
        masked = {names[i]: ~np.isfinite(x[i]) for i in have}
        clean = {names[i]: np.nan_to_num(x[i], nan=0.0) for i in have}
        pairs = tcp_signals(clean, read.fs, self.cfg.notch_hz, self.cfg.band)
        if not pairs:
            return []
        for name, sig in pairs.items():  # a pair containing a masked electrode is blanked where that electrode is masked
            e1, e2 = name.split("-")
            m = np.zeros(len(sig), bool)
            for e in (e1, e2):
                key = next((k for k in masked if k.upper() == e), None)
                if key is not None:
                    idx = np.minimum((np.arange(len(sig)) * read.fs / FREQUENCY).astype(int), len(masked[key]) - 1)
                    m |= masked[key][idx]
            sig[m] = 0.0
        _events, boxes = self.model.detect_pairs(pairs)
        out = []
        for bx in boxes:
            s, e = t0 + bx["start"], t0 + bx["end"]
            if a <= (s + e) / 2 < b:
                out.append(Detection(s, e, float(bx["score"]), (bx["channel"],), dict(category=int(bx["category"]))))
        return out

    def events(self, detections: list[Detection], threshold: float, min_channels: int = 0) -> list[Detection]:
        preds = [dict(channel=d.channels[0], start=d.start, end=d.end, score=d.score, category=d.extra.get("category", -1)) for d in detections if d.channels]
        merged = merge_across_channels(preds, threshold)
        return [Detection(e.start, e.end, e.score, e.channels, dict(category=e.category)) for e in merged if len(e.channels) >= min_channels]
