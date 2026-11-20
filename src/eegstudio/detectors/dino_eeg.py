"""DINO-EEG adapter (Swin-L DETR-style event detector on per-channel STFT images).

Runs in the isolated detector environment (needs torch + timm + einops + addict). The official repo is read-only; this
module reproduces what `run_edf_to_tcp_predictions.py` does, with these deliberate differences:
  * the checkpoint is loaded with ``weights_only=True`` (only ``argparse.Namespace`` allowed) - never unpickled freely;
  * the CUDA deformable-attention op is replaced by the repo's own pure-PyTorch implementation through a shim module;
  * the ImageNet Swin-L weights that ``build_dino`` tries to read are replaced by an empty dict (the full checkpoint overrides them);
  * mains frequency is a parameter (50 Hz here, the model was trained on 60 Hz data) and bad-channel interpolation (pyprep) is not done;
  * long recordings are cut into overlapping windows (the official script feeds whole recordings).
Input contract: channels as 1-D arrays in uV, a common sampling rate. TCP bipolar pairs whose electrodes are missing are skipped.
"""
from __future__ import annotations

import argparse
import contextlib
import io
import sys
import types
from dataclasses import dataclass, field
from math import gcd

import numpy as np
from scipy.signal import butter, filtfilt, iirnotch, resample_poly, sosfiltfilt, stft

from .paths import dino_repo, dino_weights

FREQUENCY = 200  # Hz, what the model was trained at
N_FREQ = 64
MIN_FRAMES = 829  # the repo pads every sample to at least this width
STFT_HOP_S = 0.5  # nperseg=200, default 50 % overlap at 200 Hz

TCP_PAIRS = [
    ("FP1", "F7"), ("F7", "T3"), ("T3", "T5"), ("T5", "O1"), ("FP2", "F8"), ("F8", "T4"), ("T4", "T6"), ("T6", "O2"),
    ("A1", "T3"), ("T3", "C3"), ("C3", "CZ"), ("CZ", "C4"), ("C4", "T4"), ("T4", "A2"),
    ("FP1", "F3"), ("F3", "C3"), ("C3", "P3"), ("P3", "O1"), ("FP2", "F4"), ("F4", "C4"), ("C4", "P4"), ("P4", "O2"),
]


@dataclass(frozen=True)
class Event:
    start: float  # seconds from the start of the supplied signal
    end: float
    score: float
    channels: tuple[str, ...] = ()
    category: int = -1


@dataclass
class DinoConfig:
    repo: str = field(default_factory=lambda: str(dino_repo()))  # models/dino_eeg/code of the package, else the development copy
    weights: str = field(default_factory=lambda: str(dino_weights()))
    device: str = "cuda"
    window_s: float = 200.0  # about the training slice length; 600 s missed a reviewed seizure in the P1 probe
    stride_s: float = 100.0
    threshold: float = 0.37
    batch: int = 4
    notch_hz: float | None = 50.0
    band: tuple[float, float] = (0.1, 70.0)
    extra: dict = field(default_factory=dict)


def _install_msda_shim() -> None:
    shim = types.ModuleType("MultiScaleDeformableAttention")

    def ms_deform_attn_forward(value, shapes, level_start_index, sampling_locations, attention_weights, im2col_step):
        from models.dino.ops.functions.ms_deform_attn_func import ms_deform_attn_core_pytorch
        return ms_deform_attn_core_pytorch(value, shapes, sampling_locations, attention_weights)

    shim.ms_deform_attn_forward = ms_deform_attn_forward
    sys.modules["MultiScaleDeformableAttention"] = shim


def load_model(cfg: DinoConfig):
    """Build DINO-EEG from the checkpoint's own arguments. Returns (model, postprocess, torch_device)."""
    import torch

    if cfg.repo not in sys.path:
        sys.path.insert(0, cfg.repo)
    _install_msda_shim()
    torch.serialization.add_safe_globals([argparse.Namespace])
    ck = torch.load(cfg.weights, map_location="cpu", weights_only=True)
    args = argparse.Namespace(**vars(ck["args"]))
    device = torch.device(cfg.device if (cfg.device == "cpu" or torch.cuda.is_available()) else "cpu")
    args.device = str(device)
    original = torch.load

    def fake(path, *a, **k):
        if "swin_large_patch4_window12_384_22k" in str(path):
            return {"model": {}}
        return original(path, *a, **k)

    torch.load = fake
    try:
        from models.dino.dino import build_dino
        with contextlib.redirect_stdout(io.StringIO()):  # the repo prints one line per missing backbone key
            model, _criterion, post = build_dino(args)
    finally:
        torch.load = original
    state = {k.replace("module.", ""): v for k, v in ck["model"].items()}
    missing, unexpected = model.load_state_dict(state, strict=False)
    if missing or unexpected:
        raise RuntimeError(f"checkpoint mismatch: {len(missing)} missing, {len(unexpected)} unexpected keys")
    return model.eval().to(device), post["bbox"], device


# ---------------------------------------------------------------- preprocessing (signal side, numpy only)

def _canon(name: str) -> str:
    n = name.strip().upper()
    return {"FPZ": "FPZ"}.get(n, n)


def tcp_signals(channels: dict[str, np.ndarray], fs: float, notch_hz: float | None = 50.0, band=(0.1, 70.0)) -> dict[str, np.ndarray]:
    """Resample to 200 Hz, optional notch, band-pass (zero phase), then the TCP bipolar pairs that can be built."""
    chans = {_canon(k): np.asarray(v, np.float64) for k, v in channels.items()}
    g = gcd(int(round(fs)), FREQUENCY)
    up, down = FREQUENCY // g, int(round(fs)) // g
    out = {}
    sos = butter(4, [band[0], band[1]], btype="band", fs=FREQUENCY, output="sos")
    nb = iirnotch(notch_hz, Q=30, fs=FREQUENCY) if notch_hz else None
    for k, v in chans.items():
        x = resample_poly(v, up, down) if (up, down) != (1, 1) else v
        if nb is not None:
            x = filtfilt(*nb, x)
        out[k] = sosfiltfilt(sos, x)
    pairs = {}
    for a, b in TCP_PAIRS:
        if a in out and b in out:
            pairs[f"{a}-{b}"] = (out[a] - out[b]).astype(np.float32)
    return pairs


def stft_image(sig: np.ndarray) -> np.ndarray:
    """(samples,) at 200 Hz -> (64, T) float32, columns normalised to sum 1 (as in the official preprocessing)."""
    _, _, z = stft(sig[None], fs=FREQUENCY, nperseg=FREQUENCY, axis=-1, scaling="spectrum")
    z = np.abs(z)[:, :N_FREQ, :].transpose(0, 2, 1)  # (1, T, 64)
    z = z / (z.sum(axis=-1, keepdims=True) + 1e-8)
    z[z == 0.0] = 1e-8
    return z.transpose(0, 2, 1)[0].astype(np.float32)


# ---------------------------------------------------------------- aggregation (official rules)

def _iou(a, b) -> float:
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    union = (a[1] - a[0]) + (b[1] - b[0]) - inter
    return 0.0 if union <= 0 else inter / union


def channelwise_nms(preds: list[dict], iou_threshold: float = 0.0) -> list[dict]:
    """Within one channel keep the best-scoring boxes; a box overlapping a kept one by IoU > threshold is dropped."""
    kept_all, by_ch = [], {}
    for p in preds:
        by_ch.setdefault(p["channel"], []).append(p)
    for items in by_ch.values():
        kept = []
        for p in sorted(items, key=lambda q: q["score"], reverse=True):
            if any(_iou((p["start"], p["end"]), (k["start"], k["end"])) > iou_threshold for k in kept):
                continue
            kept.append(p)
        kept_all.extend(kept)
    return kept_all


def merge_across_channels(preds: list[dict], score_threshold: float) -> list[Event]:
    """Overlapping boxes of different channels become one event: earliest start, latest end, minimum score (official rule)."""
    events, group = [], []

    def flush():
        if group:
            events.append(Event(min(g["start"] for g in group), max(g["end"] for g in group), min(g["score"] for g in group),
                                tuple(sorted({g["channel"] for g in group})), int(group[0]["category"])))

    for p in sorted((q for q in preds if q["score"] >= score_threshold), key=lambda q: q["start"]):
        if group and p["start"] >= max(g["end"] for g in group):
            flush()
            group = []
        group.append(p)
    flush()
    return events


# ---------------------------------------------------------------- inference

class DinoEEG:
    def __init__(self, cfg: DinoConfig | None = None):
        self.cfg = cfg or DinoConfig()
        self.model = self.post = self.device = None

    def load(self) -> "DinoEEG":
        self.model, self.post, self.device = load_model(self.cfg)
        return self

    def _run_images(self, images: list[np.ndarray], durations: list[float]):
        """images: list of (64, T) arrays; returns per-image list of (start_s, end_s, score, category) above the threshold."""
        import torch
        from util.misc import nested_tensor_from_tensor_list

        outs = []
        with torch.no_grad():
            for i in range(0, len(images), self.cfg.batch):
                batch = [torch.from_numpy(x)[None] for x in images[i:i + self.cfg.batch]]
                samples = nested_tensor_from_tensor_list(batch).to(self.device)
                res = self.post(self.model(samples), torch.tensor(durations[i:i + self.cfg.batch], device=self.device))
                for r in res:
                    keep = r["scores"] >= self.cfg.threshold
                    outs.append([(float(b[0]), float(b[1]), float(s), int(l)) for b, s, l in
                                 zip(r["boxes"][keep], r["scores"][keep], r["labels"][keep])])
        return outs

    def detect_pairs(self, pairs: dict[str, np.ndarray]) -> tuple[list[Event], list[dict]]:
        """pairs: TCP bipolar signals at 200 Hz. Returns merged events and the per-channel boxes after NMS."""
        n = min(len(v) for v in pairs.values())
        win, stride = int(self.cfg.window_s * FREQUENCY), int(self.cfg.stride_s * FREQUENCY)
        starts = list(range(0, max(1, n - win + stride), stride)) if n > win else [0]
        raw = []
        for s in starts:
            a, b = s, min(n, s + win)
            names = list(pairs)
            images = [stft_image(pairs[k][a:b]) for k in names]
            found = self._run_images(images, [(b - a) / FREQUENCY] * len(names))
            for name, boxes in zip(names, found):
                for t0, t1, score, cat in boxes:
                    raw.append(dict(channel=name, start=a / FREQUENCY + t0, end=a / FREQUENCY + t1, score=score, category=cat))
        nms = channelwise_nms(raw, 0.0)
        return merge_across_channels(nms, self.cfg.threshold), nms

    def detect(self, channels: dict[str, np.ndarray], fs: float) -> tuple[list[Event], list[dict]]:
        pairs = tcp_signals(channels, fs, self.cfg.notch_hz, self.cfg.band)
        if not pairs:
            raise ValueError("none of the TCP bipolar pairs can be built from the supplied channels")
        return self.detect_pairs(pairs)
