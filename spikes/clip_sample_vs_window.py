"""Clip masks: per sample (+ a short hold) against the 2 s window + 3-step hold of the first quality round. Read only.

    .venv/Scripts/python.exe -X utf8 spikes/clip_sample_vs_window.py <records folder> <id> <start s> <seconds> [<hold s> ...]

For a slice of a real record: the level the signal clips at (estimated from the slice), the samples that sit at it, the channel time the CURRENT masks (window rule,
reason ``saturation``) cover and what the per-sample rule would cover for several holds (a clipped sample masks the ``hold`` seconds after it, so nearby samples run
into one interval); how many intervals each makes (every interval is a filter reset + a grey recovery stretch) and how much of the clipped samples the current masks miss.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.masks import annotated
from eegstudio.pipeline.runner import adc_limits, fit_qc

REC, RID, T0, DUR = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3]), float(sys.argv[4])
HOLDS = [float(h) for h in sys.argv[5:]] or [0.0, 0.05, 0.1, 0.25, 0.5, 1.0]
rec = ScalpRecord(REC / RID)
names = [n for n in CORE_19 if n in rec.names]
fs = int(rec.fs)
x = rec.read_uv(int(T0 * fs), int((T0 + DUR) * fs), names).astype(np.float64)
gains = [next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names]
cfg = make_config(names)
qc = fit_qc(lambda s, e: x[:, s:e], x.shape[1], fs, names, cfg, adc_limits(gains))
level = qc.clip["level_counts"] if qc.clip else None
print(f"{RID} [{T0:.0f} s +{DUR:.0f} s] clip: {qc.clip}")
if not level:
    sys.exit()
tol = 3
counts = np.rint(x / np.array(gains)[:, None])
clip = np.abs(counts) >= level - tol
print(f"samples at the clip level: {100 * clip.mean():.2f} % of the channel time ({clip.any(axis=0).mean() * 100:.2f} % of the time in some channel)")


def covered(items, n):
    m = np.zeros((len(names), n), bool)
    for it in items:
        if "saturation" in it["reason"]:
            m[names.index(it["channel"]), int(round(it["start"] * fs)):int(round(it["end"] * fs))] = True
    return m


for label, items in (("gate (causal start)", qc.masks), ("annotation (reaches back)", annotated(qc.masks))):
    m = covered(items, x.shape[1])
    n_iv = sum(1 for it in items if "saturation" in it["reason"])
    print(f"current {label:27s}: masks {100 * m.mean():6.2f} % of the channel time ({n_iv} one-second rows), clipped samples inside {100 * (m & clip).sum() / max(clip.sum(), 1):6.2f} %, "
          f"masked samples that are not clipped {100 * (m & ~clip).sum() / max(m.sum(), 1):5.1f} % of the mask")
for h in HOLDS:
    k = int(round(h * fs))
    m = np.zeros_like(clip)
    n_iv = 0
    for i in range(len(names)):
        idx = np.flatnonzero(clip[i])
        if not len(idx):
            continue
        # a clipped sample masks itself and the next k samples; the runs that touch become one interval
        starts = np.r_[idx[0], idx[1:][np.diff(idx) > k + 1]]
        ends = np.r_[idx[:-1][np.diff(idx) > k + 1], idx[-1]] + k + 1
        n_iv += len(starts)
        for a, b in zip(starts, ends):
            m[i, a:min(b, x.shape[1])] = True
    print(f"per sample, hold {h:4.2f} s: masks {100 * m.mean():6.2f} % of the channel time, {n_iv:6d} intervals, masked samples that are not clipped {100 * (m & ~clip).sum() / max(m.sum(), 1):5.1f} % of the mask")
