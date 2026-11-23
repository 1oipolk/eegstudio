"""P21: the first quality round before and after, on real records. BEFORE = the stored results of the test project (made by the old rules), AFTER = a new run of the
same records in a sandbox copy of their work folders. Read only on the originals.

    .venv/Scripts/python.exe -X utf8 spikes/qc_before_after.py <records folder> <original work folder> <sandbox work folder> <id> [<id> ...]
"""
import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eegstudio.ingest.channels import CORE_19
from eegstudio.ingest.scalp_record import ScalpRecord
from eegstudio.pipeline.masks import annotated
from eegstudio.project import Project

REC, ORIG, SAND = (Path(a) for a in sys.argv[1:4])
SKIP = ("filter_warmup", "quality_warmup", "notch_warmup", "filter_recovery")


def result(work: Path):
    cur = json.loads((work / "current.json").read_text(encoding="utf-8"))["result"]
    d = work / "results" / cur
    return json.loads((d / "fitted.json").read_text(encoding="utf-8")), json.loads((d / "quality.json").read_text(encoding="utf-8")), json.loads((d / "report.json").read_text(encoding="utf-8"))


def seconds(masks, statuses=("invalid", "unknown")):
    """Channel-seconds per reason, each channel's time counted once (the annotated masks overlap one another: a mask of one second reaches back to where its evidence began)."""
    groups = {}
    for m in masks:
        if m.get("status", "invalid") in statuses:
            for r in m["reason"].split(";"):
                if r not in SKIP:
                    groups.setdefault((m["channel"], r), []).append((m["start"], m["end"]))
    out = {}
    for (ch, r), iv in groups.items():
        last = -1e9
        for a, b in sorted(iv):
            a = max(a, last)
            if b > a:
                out[r] = out.get(r, 0.0) + b - a
                last = b
    return out


def union_seconds(items):
    last, total = 0.0, 0.0
    for a, b in sorted((i["start"], i["end"]) for i in items):
        a = max(a, last)
        if b > a:
            total, last = total + b - a, b
    return total


project = Project(REC, SAND)
for rid in sys.argv[4:]:
    rec = ScalpRecord(REC / rid)
    names = [n for n in CORE_19 if n in rec.names]
    fs = int(rec.fs)
    g = np.array([next(c["uv_per_count"] for c in rec.channels if c["name"] == n) for n in names])
    x = rec.read_digital(0, rec.samples, names).astype(np.float64) * g[:, None]
    w = 2 * fs
    n = x.shape[1] // w
    ptp = (x[:, : n * w].reshape(len(names), n, w).max(axis=2) - x[:, : n * w].reshape(len(names), n, w).min(axis=2))
    common = (ptp >= 3276).sum(axis=0) >= 15
    hours = rec.samples / fs / 3600

    f0, q0, r0 = result(ORIG / rid)
    s = project.open_session(rid)
    s.set_value("processing.reference", "preserve")
    t = time.time()
    s.run()
    took = time.time() - t
    f1, q1, r1 = result(SAND / rid)

    def covered(masks):
        cov = np.zeros(n, bool)
        for m in masks:
            if m.get("status", "invalid") in ("invalid", "unknown") and not any(k in m["reason"] for k in SKIP):
                cov[int(m["start"] // 2): int(np.ceil(m["end"] / 2))] = True
        return float((cov & common).sum() / max(common.sum(), 1))

    chan_s = hours * 3600 * len(names)
    print(f"=== {rid} ({hours:.1f} h; common-mode windows {100 * common.mean():.1f} % of the time); the new run took {took:.0f} s; clip: {r1.get('quality_clip')}")
    for label, fm, qm in (("before", f0["masks"], q0["masks"]), ("after (seen)", annotated(f1["masks"]), q1["masks"]), ("after (gate)", f1["masks"], q1["masks"])):
        a, b = seconds(fm), seconds(qm)
        print(f"  {label} first round: " + ", ".join(f"{k} {v:.0f} s ({100 * v / chan_s:.2f} %)" for k, v in sorted(a.items(), key=lambda kv: -kv[1])) + f" | all masks {100 * sum(b.values()) / chan_s:.2f} % of channel time | cover the common-mode windows (any channel) {100 * covered(qm):.0f} %")
    cm = [f for f in q1["flags"] if "common_mode" in f["reason"]]
    merged = []  # the flag over time (any channel): merged intervals
    for a, b in sorted((f["start"], f["end"]) for f in cm):
        if merged and a <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    centres = (np.flatnonzero(common) * 2 + 1.0)
    inside = np.zeros(len(centres), bool)
    for a, b in merged:
        inside |= (centres >= a) & (centres <= b)
    print(f"  after: common-mode flag {union_seconds(cm):.0f} s ({100 * union_seconds(cm) / (hours * 3600):.1f} % of the time), on {len({f['channel'] for f in cm})} channels; "
          f"the clear common-mode windows inside the flag: {100 * inside.mean():.1f} % of {len(centres)}")
    # zeroed output: the share of the final signal that the masks replaced
    for label, rep in (("before", r0), ("after ", r1)):
        sec = rep["seconds"]
        print(f"  {label} repair: zeroed {sec.get('masked_placeholder', 0):.0f} ch-s ({100 * sec.get('masked_placeholder', 0) / chan_s:.2f} %), interpolated {sec.get('interpolated', 0):.0f} ch-s")
    for label, work in (("before", ORIG / rid), ("after ", SAND / rid)):
        cur = json.loads((work / "current.json").read_text(encoding="utf-8"))["result"]
        sig = np.load(work / "results" / cur / "processed.npy", mmap_mode="r")
        zero = np.asarray(sig[:, ::5] == 0.0)
        print(f"  {label} final signal: exactly zero {100 * zero.mean():.2f} % of the samples (a channel at most {100 * zero.mean(axis=1).max():.2f} %)")
    # the lag of flat masks (the first one of each run >= 3 s)
    def lag(masks):
        out = []
        cnt = np.rint(x / g[:, None]) * g[:, None]
        for ci, nm in enumerate(names[:4]):
            d = np.abs(np.diff(cnt[ci], prepend=cnt[ci][0])) <= 0.05
            d[0] = False
            br = np.flatnonzero(~d)
            for s0, e0 in zip(np.r_[-1, br] + 1, np.r_[br, len(d)]):
                if (e0 - s0) / fs >= 3.0:
                    mine = [m for m in masks if m["channel"] == nm and "flat" in m["reason"] and m["end"] > s0 / fs and m["start"] <= e0 / fs + 1]
                    if mine:
                        out.append(min(m["start"] for m in mine) - s0 / fs)
                if len(out) > 60:
                    break
        return np.array(out)
    for label, ms in (("before", f0["masks"]), ("after (annotation)", annotated(f1["masks"]))):
        l = lag(ms)
        if len(l):
            print(f"  {label}: a flat run is masked from {np.median(l):+.2f} s after it began (10-90 %: {np.percentile(l, 10):+.2f}..{np.percentile(l, 90):+.2f}), {len(l)} runs")
