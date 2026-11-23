"""Large swings in the raw signal against the masks: windows whose peak-to-peak range uses a large part of the ADC range, and whether any mask covers them.

    .venv/Scripts/python.exe -X utf8 spikes/qc_rail_scan.py <records folder> [<work folder>] [first N records]

Read only. Prints counts and a few examples (record id, channel, time), never a folder name of the source.
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord

REC = Path(sys.argv[1])
WORK = Path(sys.argv[2]) if len(sys.argv) > 2 else None
N = int(sys.argv[3]) if len(sys.argv) > 3 else 99
WIN = 2.0
FRACS = (0.25, 0.5, 0.8)

tot = {f: 0 for f in FRACS}
for d in sorted(p for p in REC.iterdir() if (p / "meta.json").exists())[:N]:
    rec = ScalpRecord(d)
    names = [n for n in CORE_19 if n in rec.names]
    fs = int(rec.fs)
    gains = np.array([next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names])
    sig = rec.read_digital(0, rec.samples, names).astype(np.int32)  # counts
    w = int(WIN * fs)
    n = sig.shape[1] // w
    blocks = sig[:, : n * w].reshape(len(names), n, w)
    rng = (blocks.max(axis=2) - blocks.min(axis=2)).astype(float)  # counts, peak to peak per 2 s window
    full = 65535.0
    rails = ((blocks <= -32768 + 1) | (blocks >= 32767 - 1)).mean(axis=2)
    masks = []
    if WORK is not None and (WORK / d.name / "current.json").exists():
        cur = json.loads((WORK / d.name / "current.json").read_text(encoding="utf-8"))["result"]
        q = WORK / d.name / "results" / cur
        fitted = json.loads((q / "fitted.json").read_text(encoding="utf-8"))
        masks = [m for m in fitted["masks"] + json.loads((q / "quality.json").read_text(encoding="utf-8"))["masks"] if m.get("status") in ("invalid", "unknown")]
    cover = np.zeros((len(names), n), bool)
    idx = {nm: i for i, nm in enumerate(names)}
    for m in masks:
        if m["channel"] in idx and m.get("reason") not in ("filter_warmup", "quality_warmup", "notch_warmup"):
            a, b = int(m["start"] // WIN), int(np.ceil(m["end"] / WIN))
            cover[idx[m["channel"]], a:b] = True
    line = f"{d.name}: gain {gains[0] * 1000:.1f} nV/count => ADC range +-{32768 * gains[0]:.0f} uV (limit raw_abs_max_uv=5000 is {'above' if 5000 > 32768 * gains[0] else 'inside'} it) | rail samples {int((rails > 0).sum())} windows"
    for f in FRACS:
        big = rng >= f * full
        tot[f] += int(big.sum())
        line += f" | range>={int(f * 100)}%: {int(big.sum())} win ({int((big & ~cover).sum())} not covered)" if masks else f" | range>={int(f * 100)}%: {int(big.sum())} win"
    print(line, flush=True)
    big = rng >= 0.5 * full
    if masks and (big & ~cover).any():
        ci, wi = np.argwhere(big & ~cover)[0]
        print(f"     example not covered: {names[ci]} at {wi * WIN:.0f} s, range {rng[ci, wi] * gains[ci]:.0f} uV, rail share {rails[ci, wi]:.3f}")
print("windows of 2 s with range >= 25/50/80 % of the ADC range, all records:", tot)
