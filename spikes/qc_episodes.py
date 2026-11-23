"""Episodes of the common-mode swings, clipping at the top, what the average reference leaves, and the lag of the masks. Real record, read only.

    .venv/Scripts/python.exe -X utf8 spikes/qc_episodes.py DA0422J7
Read only; prints counts per record (never a source folder name).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np

from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord

rid = sys.argv[1]
rec = ScalpRecord(Path("D:/Projects/Motion/Epilepsy/d-example/eegstudio/w1/records") / rid)
WORK = Path("D:/Projects/Motion/Epilepsy/d-example/eegstudio/test") / rid
names = [n for n in CORE_19 if n in rec.names]
fs = int(rec.fs)
g = np.array([next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names])
cnt = rec.read_digital(0, rec.samples, names).astype(np.int32)
x = cnt * g[:, None]
w = 2 * fs
n = x.shape[1] // w
B = x[:, : n * w].reshape(len(names), n, w)
rng = B.max(axis=2) - B.min(axis=2)
common = (rng >= 3276).sum(axis=0) >= 15  # >= 15 of 19 channels with p-p >= 3.3 mV
# episodes: runs of such windows (gaps up to 3 windows merged)
idx = np.flatnonzero(common)
eps = []
for i in idx:
    if eps and i - eps[-1][1] <= 3:
        eps[-1][1] = i
    else:
        eps.append([i, i])
dur = [(b - a + 1) * 2 for a, b in eps]
print(f"{int(common.sum())} common-mode windows ({100 * common.mean():.1f} % of the record) in {len(eps)} episodes; durations (s): median {np.median(dur):.0f}, max {max(dur)}, "
      f"episodes >= 60 s: {sum(d >= 60 for d in dur)}; first starts (s): {[a * 2 for a, _ in eps[:6]]}")
# clipping at the top: the maximum of the big windows and the dwell near it
mx = B.max(axis=2)
top = mx[:, common]
print("max of a big window (uV): median %.0f, 95th %.0f, absolute %.0f (digital rail %.0f)" % (np.median(top), np.percentile(top, 95), top.max(), 32767 * g[0]))
vals, counts = np.unique(np.round(top.ravel()), return_counts=True)
j = np.argsort(counts)[::-1][:3]
print("   the most frequent window maxima (uV, windows):", [(int(vals[k]), int(counts[k])) for k in j])
near = (np.abs(B[:, common]) >= np.abs(B[:, common]).max(axis=2, keepdims=True) * 0.995).mean(axis=2)
print("   share of samples within 0.5 % of the window's own peak (a flat top would be large):", f"median {np.median(near):.4f}")
# what the average reference leaves
car = x - x.mean(axis=0, keepdims=True)
Bc = car[:, : n * w].reshape(len(names), n, w)
rc = Bc.max(axis=2) - Bc.min(axis=2)
print(f"in those windows: p-p of the channels median {np.median(rng[:, common]):.0f} uV; after the average reference {np.median(rc[:, common]):.0f} uV (ratio {np.median(rc[:, common]) / np.median(rng[:, common]):.3f}); outside them {np.median(rc[:, ~common]):.0f}")
# the lag of the masks: flat runs of the raw signal (the first-round rule: |diff| <= 0.05 uV for >= 2 s) against the start of the mask
fit = json.loads((WORK / "results" / json.loads((WORK / "current.json").read_text(encoding="utf-8"))["result"] / "fitted.json").read_text(encoding="utf-8"))
masks = [m for m in fit["masks"] if "flat" in m["reason"] or "recovery_hold" in m["reason"]]
lags, tails = [], []
idxn = {nm: i for i, nm in enumerate(names)}
for ci, nm in enumerate(names):
    d = np.abs(np.diff(cnt[ci] * g[ci], prepend=cnt[ci][0] * g[ci])) <= 0.05
    d[0] = False
    br = np.flatnonzero(~d)
    ends = np.r_[br, len(d)]
    starts = np.r_[0, br + 1] if len(br) else np.array([0])
    runs = [(s, e) for s, e in zip(np.r_[-1, br] + 1, np.r_[br, len(d)]) if (e - s) / fs >= 3.0]
    mine = sorted((m for m in masks if m["channel"] == nm), key=lambda m: m["start"])
    for s, e in runs[:40]:
        first = next((m for m in mine if m["end"] > s / fs), None)
        if first is not None and first["start"] <= e / fs:
            lags.append(first["start"] - s / fs)
            last = max((m for m in mine if m["start"] <= e / fs), key=lambda m: m["end"], default=None)
            tails.append(last["end"] - e / fs if last else np.nan)
print(f"flat runs >= 3 s of the raw signal that got a mask: {len(lags)}; the mask starts {np.median(lags):.1f} s after the run began (10th-90th percentile {np.percentile(lags, 10):.1f}..{np.percentile(lags, 90):.1f}); "
      f"and ends {np.nanmedian(tails):.1f} s after the run ended ({np.nanpercentile(tails, 10):.1f}..{np.nanpercentile(tails, 90):.1f})")
