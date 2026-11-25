"""The clip rules side by side on a slice of a real record: the old window rule, clipping per sample (zero), (flag only), whole-head episodes (the default). Read only.

    .venv/Scripts/python.exe -X utf8 spikes/clip_policy_compare.py <records folder> <id> <start s> <seconds>

For each: the time the first-round masks cover, how many of the clipped samples are inside the GATE (the causal masks that decide what is zeroed), the share of the
final signal that is exactly zero, the grey recovery time (filter resets) and the run time.
"""
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.runner import adc_limits, fit_qc, run_record

REC, RID, T0, DUR = Path(sys.argv[1]), sys.argv[2], float(sys.argv[3]), float(sys.argv[4])
rec = ScalpRecord(REC / RID)
names = [n for n in CORE_19 if n in rec.names]
fs = int(rec.fs)
x = rec.read_uv(int(T0 * fs), int((T0 + DUR) * fs), names).astype(np.float64)
gains = np.array([next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names])
lim = adc_limits(gains)


def cover(items, n, reasons=None, statuses=("invalid", "unknown")):
    m = np.zeros((len(names), n), bool)
    for it in items:
        if it.get("status", "invalid") in statuses and (reasons is None or any(r in it["reason"] for r in reasons)):
            m[names.index(it["channel"]), int(round(it["start"] * fs)):int(round(it["end"] * fs))] = True
    return m


clip = None
for label, q in (("window rule (before)", dict(clip_per_sample=False)), ("per sample, zero", dict(common_mode_enabled=False)),
                 ("per sample, zero, hold 0.5 s", dict(common_mode_enabled=False, clip_hold_seconds=0.5)), ("per sample, flag only", dict(common_mode_enabled=False, clip_policy="flag")), ("whole-head episodes", dict())):
    cfg = make_config(names, quality=q)
    t = time.time()
    qc = fit_qc(lambda s, e: x[:, s:e], x.shape[1], fs, names, cfg, lim)
    if clip is None:
        level = qc.clip["level_counts"]
        clip = np.abs(np.rint(x / gains[:, None])) >= level - 3
    res = run_record(lambda s, e: x[:, s:e], x.shape[1], fs, names, cfg, limits=lim, qc=qc)
    dt = time.time() - t
    gate = cover(qc.masks, x.shape[1], ("saturation",))
    allm = cover(qc.masks, x.shape[1])
    flagged = cover(qc.flags, x.shape[1], ("saturation",), ("suspect",))
    zero = float((res.signal == 0.0).mean())
    grey = [m for m in res.quality_masks if "filter_recovery" in m["reason"]]
    grey_t = sum(m["end"] - m["start"] for m in grey) / (len(names) * x.shape[1] / fs)
    print(f"{label:24s}: masks {100 * allm.mean():5.2f} % | saturation masks {100 * gate.mean():5.2f} %, clipped samples inside the gate {100 * (gate & clip).sum() / clip.sum():5.1f} % "
          f"| flagged {100 * flagged.mean():5.2f} % | exactly zero in the output {100 * zero:5.2f} % | grey recovery {100 * grey_t:5.2f} % | {dt:4.0f} s", flush=True)
