"""Why does interpolation cover so little? For every second of a stored quality check (qc.json) count how many channels are masked ("bad") and how many more are only
under calibration distrust ("caution"), then apply the conditions of ``spatial_weights``. Read only.

    .venv/Scripts/python.exe -X utf8 spikes/interp_feasibility.py <qc.json> [<qc.json> ...]

Per file: the share of the channel time that is masked, and of that masked time how much could be interpolated (<= interpolation_max_bad channels masked at once and >= interpolation_min_good
donors left), and what stops the rest (too many masked at once / too few donors because the others are caution / both).
"""
import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eegstudio.ingest.channels import CORE_19
from eegstudio.pipeline.engine.repair import POSITIONS

MAX_BAD, MIN_GOOD = 2, 4


def grid(items, names, n):
    m = np.zeros((len(names), n), bool)
    for it in items:
        ch = it.get("channel")
        if ch in names:
            a, b = int(it["start"]), int(np.ceil(it["end"]))
            m[names.index(ch), max(a, 0):min(b, n)] = True
    return m


for path in sys.argv[1:]:
    d = json.load(open(path, encoding="utf-8"))
    names = [n for n in CORE_19]
    n = int(max(i["end"] for i in d["masks"] + d["calibration"])) + 1
    bad = grid(d["masks"], names, n)
    cau = grid(d["calibration"], names, n)
    nb = bad.sum(0)
    ncau = (cau & ~bad).sum(0)
    donors = np.array([sum(1 for k, c in enumerate(names) if not (bad[k, t] or cau[k, t]) and c in POSITIONS) for t in range(n)])
    masked_s = bad.sum()
    total = bad.size
    ok = (nb >= 1) & (nb <= MAX_BAD) & (donors >= MIN_GOOD)
    too_many = (nb > MAX_BAD)
    few = (nb >= 1) & (nb <= MAX_BAD) & (donors < MIN_GOOD)
    w = lambda m: bad[:, m].sum() / max(masked_s, 1)
    print(f"{Path(path).parent.parent.name}: {n/3600:.1f} h; masked {100*masked_s/total:.1f} % of the channel time; seconds with >=1 masked channel {100*(nb>=1).mean():.1f} %")
    print(f"   of the masked channel time: interpolable {100*w(ok):.1f} % | too many masked at once (> {MAX_BAD}) {100*w(too_many):.1f} % | <= {MAX_BAD} masked but donors < {MIN_GOOD} (caution) {100*w(few):.1f} %")
    big = nb > MAX_BAD
    print(f"   masked at once, distribution over the seconds with any mask: median {np.median(nb[nb>=1]) if (nb>=1).any() else 0:.0f}, 90th pct {np.percentile(nb[nb>=1], 90) if (nb>=1).any() else 0:.0f}; "
          f"seconds with >=10 masked: {100*(nb>=10).mean():.1f} %; caution-only channels (median in seconds with masks): {np.median(ncau[nb>=1]) if (nb>=1).any() else 0:.0f}")
    # what if the caution channels were allowed as donors?
    donors2 = np.array([sum(1 for k, c in enumerate(names) if not bad[k, t] and c in POSITIONS) for t in range(n)])
    ok2 = (nb >= 1) & (nb <= MAX_BAD) & (donors2 >= MIN_GOOD)
    print(f"   if caution channels could be donors: interpolable {100*w(ok2):.1f} %")
    # by reason of the masks that are too many at once
    reasons = {}
    for it in d["masks"]:
        r = it["reason"].split(";")[0]
        reasons[r] = reasons.get(r, 0) + (it["end"] - it["start"])
    top = sorted(reasons.items(), key=lambda kv: -kv[1])[:6]
    print("   mask seconds by first reason:", ", ".join(f"{k} {v/3600:.1f} h" for k, v in top))
