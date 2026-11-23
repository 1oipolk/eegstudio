"""How much of a seizure does the bad-channel handling take away? The doctor's paired start / end marks of real records, the quality masks and the final signal inside
that window (plus 30 s each side) against the rest of the same slice (+-10 minutes around it). Read only.

    .venv/Scripts/python.exe -X utf8 spikes/seizure_masks.py <records folder> <id> [<id> ...]

Each pair of marks (``labels.rules.doctor_candidates``) is a stretch of clinical interest, not an exact EEG onset / end: the windows are generous on purpose.
"""
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.labels import rules as rl
from eegstudio.pipeline.config import make_config
from eegstudio.pipeline.masks import annotated
from eegstudio.pipeline.runner import adc_limits, fit_qc, run_record

REC = Path(sys.argv[1])
MARGIN, SLICE = 30.0, 600.0
rules = rl.default_rules()


def share(items, names, t0, t1, statuses=("invalid", "unknown"), reasons=None, skip=("filter_warmup", "quality_warmup", "notch_warmup")):
    """Fraction of the channel time in [t0, t1) covered by the items (each channel's time counted once)."""
    tot = 0.0
    for ch in names:
        iv = sorted((max(i["start"], t0), min(i["end"], t1)) for i in items if i["channel"] == ch and i.get("status", "invalid") in statuses
                    and not any(k in i["reason"] for k in skip) and (reasons is None or any(k in i["reason"] for k in reasons)) and i["end"] > t0 and i["start"] < t1)
        last = t0
        for a, b in iv:
            a = max(a, last)
            if b > a:
                tot += b - a
                last = b
    return tot / (len(names) * (t1 - t0))


def blind(items, names, t0, t1, n=10):
    """Fraction of the window in which at least n channels are masked at the same moment (a model that reads these masks sees almost nothing)."""
    grid = np.arange(t0, t1, 0.5)
    count = np.zeros(len(grid), int)
    for ch in names:
        cov = np.zeros(len(grid), bool)
        for i in items:
            if i["channel"] == ch and i.get("status", "invalid") in ("invalid", "unknown") and not any(k in i["reason"] for k in ("filter_warmup", "quality_warmup", "notch_warmup")):
                cov |= (grid >= i["start"]) & (grid < i["end"])
        count += cov
    return float((count >= n).mean())


rows = []
for rid in sys.argv[2:]:
    rec = ScalpRecord(REC / rid)
    names = [n for n in CORE_19 if n in rec.names]
    fs = int(rec.fs)
    marks = rl.markers_from_log(rec.doctor_events["log"], rules)
    cands = rl.doctor_candidates(marks, rules, [(0.0, rec.samples / fs)])
    gains = [next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names]
    lim = adc_limits(gains)
    for c in [c for c in cands if c.kind == "span"]:
        a_s = max(0.0, c.start - MARGIN - SLICE)
        b_s = min(rec.samples / fs, c.end + MARGIN + SLICE)
        x = rec.read_uv(int(a_s * fs), int(b_s * fs), names).astype(np.float64)
        cfg = make_config(names)
        qc = fit_qc(lambda s, e: x[:, s:e], x.shape[1], fs, names, cfg, lim)
        res = run_record(lambda s, e: x[:, s:e], x.shape[1], fs, names, cfg, limits=lim, qc=qc)
        t0, t1 = c.start - MARGIN - a_s, c.end + MARGIN - a_s  # the window, in slice time
        dur = x.shape[1] / fs
        gate = qc.masks  # what gates the processing (and what the model reads when it reads the raw record)
        ann = annotated(qc.masks)
        out_fs = res.signal.shape[1] / dur
        z0, z1 = int(t0 * out_fs), int(t1 * out_fs)
        zero_in = float((res.signal[:, z0:z1] == 0.0).mean())
        rest = np.ones(res.signal.shape[1], bool)
        rest[z0:z1] = False
        zero_out = float((res.signal[:, rest] == 0.0).mean())
        cm_in = share(qc.flags, names, t0, t1, statuses=("suspect",))
        comp_in = share(res.quality_masks, names, t0, t1, reasons=("composite_outlier",))
        rows.append((rid, round(c.start), round(c.end - c.start), share(ann, names, t0, t1), share(ann, names, 0, t0) * 0 + share(ann, names, 0.0, max(t0 - 1, 1.0)), zero_in, zero_out, cm_in,
                     comp_in, blind(ann, names, t0, t1)))
        print(f"{rid} seizure {round(c.start)} s (+{round(c.end - c.start)} s): first-round masks {100 * rows[-1][3]:5.1f} % (before the window: {100 * rows[-1][4]:4.1f} %) | exactly zero in the final signal "
              f"{100 * zero_in:5.1f} % (elsewhere {100 * zero_out:4.1f} %) | common-mode flag {100 * cm_in:5.1f} % | composite_outlier (S7 audit) {100 * comp_in:4.1f} % | >= 10 channels masked at once {100 * rows[-1][9]:5.1f} % of the window", flush=True)
if rows:
    arr = np.array([r[3:] for r in rows], float)
    print("\nmedian over the windows: first-round masks %.1f %%, zero %.1f %% (elsewhere %.1f %%), common-mode %.1f %%, composite %.1f %%, blind %.1f %%" % tuple(100 * np.median(arr[:, [0, 2, 3, 4, 5, 6]], axis=0)))
