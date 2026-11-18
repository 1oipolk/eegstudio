"""P0.5 small-scale study: does a causal PREP-style robust reference change anything on real labelled records?

Variants of the referential 19-channel signal (all causal):
  R0  as recorded (system reference, 'preserve')
  R1  plain common average over all 19 channels (what the SzCORE detectors assume)
  R2  causal robust average: per second, channels judged bad on a trailing window (re-judged after re-referencing, 3 iterations,
      PREP idea) are excluded from the mean
Metrics per 1 h excerpt around a reviewed seizure:
  * channel-seconds flagged bad (robust deviation z > 5 or flat) and seconds with >= 6/19 channels flagged at once
    (the signature of a bad common reference)
  * 1-20 Hz band power in the seizure vs the 10 min before, per variant (does the reference change what a reader/model sees?)
  * EventNet detections on R1 vs R2 (CAR over all vs over the good channels)
Run: envs/detect/.venv/Scripts/python.exe -I spikes/p05_reference_study.py
"""
import json
import sys
from math import gcd
from pathlib import Path

import numpy as np
from scipy.signal import butter, iirnotch, resample_poly, sosfilt, welch, lfilter

sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/eegstudio/src")
sys.path.insert(0, r"D:/Projects/Motion/Epilepsy/DetectionModels/RobustSeiz-main/Model/EventNet/eventnet/src")
from eegstudio.ingest.raw_npz import RawNpz  # noqa: E402

CH19 = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]
BASE = Path(r"D:/Projects/Motion/Epilepsy/d-example/NPZ")


def prefilter(x, fs):
    """Causal 0.5 Hz high-pass + 50 Hz notch (like the legacy detection copy)."""
    sos = butter(2, 0.5, btype="highpass", fs=fs, output="sos")
    b, a = iirnotch(50.0, Q=30, fs=fs)
    return lfilter(b, a, sosfilt(sos, x, axis=-1), axis=-1)


def second_std(x, fs):
    n = x.shape[1] // fs
    return x[:, :n * fs].reshape(x.shape[0], n, fs).std(axis=2)  # (ch, seconds)


def trailing_median(s, w=10):
    out = np.empty_like(s)
    for k in range(s.shape[1]):
        out[:, k] = np.median(s[:, max(0, k - w + 1):k + 1], axis=1)
    return out


def flag_bad(S, z_thr=5.0, flat_uv=0.05):
    """S: per-second per-channel trailing-median std (ch, sec). Bad = far above the cross-channel median, or flat."""
    med = np.median(S, axis=0, keepdims=True)
    mad = 1.4826 * np.median(np.abs(S - med), axis=0, keepdims=True)
    mad = np.maximum(mad, 0.1 * med)
    return ((S - med) / mad > z_thr) | (S < flat_uv)


def robust_reference(x, fs, iters=3):
    """x: (19, n) prefiltered referential signal. Returns ref (n,) and the good mask (19, seconds)."""
    ch, n = x.shape
    sec = n // fs
    S = second_std(x, fs)
    good = np.ones((ch, sec), bool)
    for _ in range(iters):
        ref = np.empty((sec, fs))
        blocks = x[:, :sec * fs].reshape(ch, sec, fs)
        for k in range(sec):
            g = good[:, k]
            ref[k] = blocks[g, k].mean(axis=0) if g.any() else blocks[:, k].mean(axis=0)
        resid = blocks - ref[None]
        Sr = trailing_median(resid.std(axis=2))
        good = ~flag_bad(Sr)
    ref_full = np.zeros(n)
    ref_full[:sec * fs] = ref.reshape(-1)
    return ref_full, good


def band_db(x, fs, a, b, lo=1.0, hi=20.0):
    seg = x[:, int(a * fs):int(b * fs)]
    f, p = welch(seg, fs=fs, nperseg=min(seg.shape[1], int(4 * fs)), axis=-1)
    m = (f >= lo) & (f <= hi)
    return 10 * np.log10(p[:, m].mean(axis=1) + 1e-12)


def eventnet_events(data, fs, device):
    import torch
    from eventnet.utils import get_dataloader, load_model, predict
    g = gcd(int(fs), 256)
    d = resample_poly(data, 256 // g, int(fs) // g, axis=1).astype(np.float32)
    model = load_model().to(device)
    dur = d.shape[1] / 256
    mask = predict(model=model, dataloader=get_dataloader(data=d, window_size_sec=120, fs=256), device=device, window_size_sec=120,
                   recording_duration=dur, fs=256, thresh=0.44)
    e = np.diff(np.concatenate([[0], (mask > 0).astype(np.int8), [0]]))
    return [(round(a / 256, 1), round(b / 256, 1)) for a, b in zip(np.flatnonzero(e == 1), np.flatnonzero(e == -1))]


def main():
    import torch
    device = "cuda" if torch.cuda.is_available() else "cpu"
    studies = []
    for patient, which in [("P1", 0), ("P1", 3), ("P3", 0), ("P3", 1)]:
        pkg = json.load(open(BASE / patient / "raw_package.json", encoding="utf-8"))
        ev = [e for e in json.load(open(BASE / patient / "labels.json", encoding="utf-8"))["review"]["events"]
              if e.get("status") == "accept" and e.get("offset") is not None]
        e = ev[which]
        recs = pkg["source"]["records"]
        idx = next(i for i, r in enumerate(recs) if r["start"] <= e["onset"] < r["start"] + r["duration"])
        studies.append((patient, idx, e["onset"] - recs[idx]["start"], e["offset"] - recs[idx]["start"], pkg["records"][idx]["npz"]))
    print(f"{'excerpt':<26}{'variant':<8}{'bad ch-sec %':>13}{'>=6 ch bad sec %':>18}{'seizure dB(1-20Hz) mean | spread':>36}")
    summary = []
    for patient, idx, on, off, npz in studies:
        with RawNpz(BASE / patient / npz) as r:
            fs = int(r.fs)
            a, b = max(0.0, on - 1800), min(r.duration, on + 1800)
            x = np.stack([r.read_uv(int(a * fs), int(b * fs), [n])[0] for n in CH19]).astype(np.float64)
        xp = prefilter(x, fs)
        on_r, off_r = on - a, off - a
        ref2, good = robust_reference(xp, fs)
        variants = {"R0": xp, "R1": xp - xp.mean(axis=0, keepdims=True), "R2": xp - ref2[None]}
        tag = f"{patient} rec{idx} @{on:.0f}s"
        for name, v in variants.items():
            S = trailing_median(second_std(v, fs))
            bad = flag_bad(S)
            base_db = band_db(v, fs, max(0, on_r - 720), on_r - 120)
            sz_db = band_db(v, fs, on_r, off_r)
            delta = sz_db - base_db
            summary.append((tag, name, delta))
            print(f"{tag:<26}{name:<8}{100*bad.mean():>13.2f}{100*(bad.sum(axis=0) >= 6).mean():>18.2f}{delta.mean():>22.1f} dB | {delta.std():5.1f}")
        # detector on the two common-average variants (EventNet needs raw uV, so use the unfiltered signal minus its reference)
        car_all = x - x.mean(axis=0, keepdims=True)
        sec = x.shape[1] // fs
        refg = np.zeros(x.shape[1])
        blocks = x[:, :sec * fs].reshape(19, sec, fs)
        refg[:sec * fs] = np.stack([blocks[good[:, k], k].mean(axis=0) if good[:, k].any() else blocks[:, k].mean(axis=0) for k in range(sec)]).reshape(-1)
        car_rob = x - refg[None]
        for name, d in (("CAR all", car_all), ("robust CAR", car_rob)):
            evs = eventnet_events(d, fs, device)
            hit = [e for e in evs if e[0] <= off_r + 30 and e[1] >= on_r - 30]
            print(f"{'':<26}EventNet {name:<11} events={len(evs)}  hit label ({on_r:.0f}-{off_r:.0f} s): {bool(hit)}  {evs[:5]}")
        print(f"{'':<26}channels excluded by the robust reference: {100*(~good).mean():.2f}% of channel-seconds; "
              f"mean |R2-R1| reference difference = {np.abs(ref2 - xp.mean(axis=0)).mean():.2f} uV")
    # similarity of the seizure-vs-baseline spatial pattern across variants
    print("\nspatial pattern of the seizure band-power change (correlation across the 19 channels):")
    for tag in dict.fromkeys(t for t, _, _ in summary):
        d = {n: v for t, n, v in summary if t == tag}
        print(f"  {tag:<26} R0~R1 {np.corrcoef(d['R0'], d['R1'])[0,1]:.3f}   R1~R2 {np.corrcoef(d['R1'], d['R2'])[0,1]:.3f}   R0~R2 {np.corrcoef(d['R0'], d['R2'])[0,1]:.3f}")


if __name__ == "__main__":
    main()
