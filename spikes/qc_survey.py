"""All 23 records, read only: the clip level per record, how much of the time the candidate rules flag, and how the second round's composite_outlier masks relate to the common-mode episodes.

    .venv/Scripts/python.exe -X utf8 spikes/qc_survey.py          (all records of the test project, about 6 minutes)
Read only; prints counts per record (never a source folder name).
"""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
import numpy as np
from scipy import signal

from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord

REC = Path("D:/Projects/Motion/Epilepsy/d-example/eegstudio/w1/records")
WORK = Path("D:/Projects/Motion/Epilepsy/d-example/eegstudio/test")
hp = None
rows = []
tot = dict(win=0, common=0, s1=0, c1=0, comp_in=0.0, comp=0.0)
for d in sorted(p for p in REC.iterdir() if (p / "meta.json").exists()):
    rec = ScalpRecord(d)
    names = [n for n in CORE_19 if n in rec.names]
    fs = int(rec.fs)
    g = np.array([next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names])
    cnt = rec.read_digital(0, rec.samples, names).astype(np.int32)
    w = 2 * fs
    n = cnt.shape[1] // w
    C = cnt[:, : n * w].reshape(len(names), n, w)
    X = C * g[:, None, None]
    rng = X.max(axis=2) - X.min(axis=2)
    common = (rng >= 3276).sum(axis=0) >= 15
    big = np.abs(cnt[:, ::7])
    v, k = np.unique(big[big >= 30000], return_counts=True)
    level = int(v[np.argmax(k)]) if len(v) else 0
    clipped_share = float((np.abs(cnt) >= level - 3).mean()) if level else 0.0
    s1 = (np.abs(C) >= level - 3).mean(axis=2) >= 0.01 if level else np.zeros((len(names), n), bool)
    if hp is None:
        hp = signal.butter(2, 0.5, "highpass", fs=fs, output="sos")
    Y = signal.sosfilt(hp, cnt * g[:, None], axis=1)[:, : n * w].reshape(len(names), n, w)
    c1 = (np.abs(Y).max(axis=2) > 1000).mean(axis=0) >= 0.5
    # second-round composite_outlier masks against the common-mode windows
    comp = comp_in = 0.0
    cur = WORK / d.name / "current.json"
    if cur.exists():
        res = json.loads(cur.read_text(encoding="utf-8"))["result"]
        q = json.loads((WORK / d.name / "results" / res / "quality.json").read_text(encoding="utf-8"))
        for m in q["masks"]:
            if "composite_outlier" in m["reason"]:
                a, b = int(m["start"] // 2), int(np.ceil(m["end"] / 2))
                inside = common[a:b].mean() if b > a else 0.0
                comp += m["end"] - m["start"]
                comp_in += (m["end"] - m["start"]) * inside
    rows.append((d.name, level, clipped_share, float(s1.mean()), float(common.mean()), float(c1.mean()), comp, comp_in))
    print(f"{d.name}: clip level {level} counts | clipped samples {100 * clipped_share:5.2f} % | S1 flags {100 * s1.mean():5.2f} % of channel time | common-mode windows {100 * common.mean():5.2f} % | C1 flags {100 * c1.mean():5.2f} % | composite_outlier {comp:6.0f} ch-s, {100 * comp_in / max(comp, 1):3.0f} % inside common-mode windows", flush=True)
lv = sorted({r[1] for r in rows})
print("\nclip levels over the records:", lv)
print("clipped samples: median %.2f %%, range %.2f..%.2f %%" % (100 * np.median([r[2] for r in rows]), 100 * min(r[2] for r in rows), 100 * max(r[2] for r in rows)))
print("common-mode windows: median %.1f %% of the time, range %.1f..%.1f %%" % (100 * np.median([r[4] for r in rows]), 100 * min(r[4] for r in rows), 100 * max(r[4] for r in rows)))
print("composite_outlier seconds: %.0f ch-s in total, %.0f %% of them inside common-mode windows" % (sum(r[6] for r in rows), 100 * sum(r[7] for r in rows) / max(sum(r[6] for r in rows), 1)))
