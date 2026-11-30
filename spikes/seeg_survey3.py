"""sEEG survey, part 3 (read only): (a) channel-name collisions inside one file and against the contact-coordinate table's naming,
(b) per-contact summary numbers that could help a person judge a contact for the whole record, and whether the same contacts stand out in
several windows of the same implant.

    python -I -X utf8 spikes/seeg_survey3.py names
    python -I -X utf8 spikes/seeg_survey3.py metrics <file.EEG | record id> --start-s S --dur-s D

No source folder is printed (patient names): files are named by their stem.
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ingest.channels import classify_channels  # noqa: E402
from eegstudio.ingest.nk import NkRecording  # noqa: E402

OUT = ROOT / "out" / "seeg_survey"
COORD = ROOT.parent / "Imaging" / "Coordinates" / "regsoft-MNI152NLin2009cAsym-contacts.csv"


def squash(name: str) -> str:
    """The way the coordinate table writes a contact: no apostrophe, '.0' suffix dropped, upper case."""
    s = name.replace("'", "").replace("’", "")
    s = re.sub(r"\.0$", "", s)
    return s.upper()


def cmd_names(_):
    plan = json.loads((ROOT / "out/ingest/plan_5-6.json").read_text(encoding="utf-8"))
    seen = {}
    for r in plan["records"]:
        if r["record_type"].startswith("seeg") and r["layout"] not in seen:
            seen[r["layout"]] = r
    res = {}
    for lay, r in seen.items():
        infos = classify_channels([c["original"] for c in r["channels"]])
        by = collections.defaultdict(list)
        for c in infos:
            by[squash(c.original)].append((c.index, c.original, c.kind))
        coll = {k: v for k, v in by.items() if len({x[2] for x in v}) > 1 or len(v) > 1}
        res[lay[:8]] = dict(
            record_type=r["record_type"],
            collisions_after_squash=[dict(squashed=k, channels=[f"{o}[{kind}]" for _, o, kind in v]) for k, v in sorted(coll.items()) if k],
            empty_names=sum(1 for c in infos if not c.original.strip()),
        )
    # the coordinate table's labels against each layout's squashed names
    if COORD.exists():
        rows = list(csv.DictReader(open(COORD, encoding="utf-8-sig")))
        labels = {squash(x["label"]) for x in rows}
        shafts = {x["shaft"] for x in rows}
        res["coordinate_table"] = dict(rows=len(rows), cases=sorted({x["case_code"] for x in rows}), shafts=sorted(shafts), labels_n=len(labels))
        for lay, r in seen.items():
            infos = classify_channels([c["original"] for c in r["channels"]])
            names = {squash(c.original): c.kind for c in infos if c.original.strip()}
            common = sorted(labels & set(names))
            res[lay[:8]]["coordinate_labels_found_in_layout"] = dict(
                n=len(common), by_kind=dict(collections.Counter(names[k] for k in common)),
                names=[k for k in common if names[k] != "seeg"][:30])
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / "names.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(res, indent=1, ensure_ascii=False))


def runs_flat(x: np.ndarray, fs: int) -> float:
    d = np.diff(x.astype(np.int32)) == 0
    if not d.any():
        return 0.0
    edges = np.flatnonzero(np.diff(np.r_[0, d.astype(np.int8), 0]))
    lens = edges[1::2] - edges[::2]
    return float(lens[lens >= fs].sum() / len(d))


def cmd_metrics(a):
    path = Path(a.file)
    if not path.exists():
        plan = json.loads((ROOT / "out/ingest/plan_5-6.json").read_text(encoding="utf-8"))
        path = Path(next(r["path"] for r in plan["records"] if r["id"] == a.file))
    with NkRecording(path) as rec:
        fs = rec.fs
        s0 = int(a.start_s * fs)
        s1 = min(rec.samples, s0 + int(a.dur_s * fs))
        names = list(rec.header.channel_names)
        infos = classify_channels(names)
        idx = [c.index for c in infos if c.kind == "seeg"]
        x = rec.read_adc(s0, s1, idx)
        g = np.array([rec.header.uv_per_count(i) for i in idx], dtype=float)  # header rule
    nm = [infos[i].name for i in idx]
    from scipy.signal import butter, sosfiltfilt, welch
    uv = (x.astype(np.float64) - x.mean(axis=1, keepdims=True)) * g[:, None]
    f, p = welch(uv, fs=fs, nperseg=4 * fs, axis=-1)
    m = {}
    m["std_uV"] = uv.std(axis=1)
    m["rail_frac"] = (np.abs(x.astype(np.int32)) >= 32600).mean(axis=1)
    m["flat_frac"] = np.array([runs_flat(x[i], fs) for i in range(len(x))])
    k50 = (f >= 49.5) & (f <= 50.5)
    side = ((f >= 44) & (f < 48)) | ((f >= 52) & (f < 56))
    m["line50_ratio"] = p[:, k50].max(axis=1) / p[:, side].mean(axis=1)
    fit = ((f >= 20) & (f <= 45)) | ((f >= 55) & (f <= 200))
    sl = np.array([np.polyfit(np.log10(f[fit]), np.log10(row[fit] + 1e-30), 1)[0] for row in p])
    m["slope_20_200"] = sl
    m["hf_250_500_dB"] = 10 * np.log10(p[:, (f >= 250) & (f < 500)].mean(axis=1) + 1e-30)
    sos = butter(3, [1, 80], btype="band", fs=fs, output="sos")
    y = sosfiltfilt(sos, uv[:, : min(uv.shape[1], 60 * fs)], axis=1)
    sh = [re.match(r"([A-Za-z]+)'(\d+)$", n) for n in nm]
    cor = np.corrcoef(y)
    nb = np.full(len(nm), np.nan)
    for i in range(len(nm)):
        vals = [cor[i, j] for j in (i - 1, i + 1) if 0 <= j < len(nm) and sh[i] and sh[j] and sh[i].group(1) == sh[j].group(1)
                and abs(int(sh[i].group(2)) - int(sh[j].group(2))) == 1]
        if vals:
            nb[i] = max(vals)  # best neighbour: a contact that fits neither neighbour stands out
    m["best_neighbour_corr"] = nb

    FLOOR = {"std_uV": lambda med: 0.1 * abs(med), "line50_ratio": lambda med: 0.1, "slope_20_200": lambda med: 0.1,
             "hf_250_500_dB": lambda med: 1.0, "best_neighbour_corr": lambda med: 0.01}

    def rz(k, v):
        """Robust z with a floor on the spread: when nearly all contacts are alike the MAD is ~0 and any tiny difference would look huge."""
        v = np.asarray(v, float)
        med = np.nanmedian(v)
        mad = max(1.4826 * np.nanmedian(np.abs(v - med)), FLOOR[k](med))
        return (v - med) / mad

    # rail and flat fractions are judged by absolute limits (see `hard` below), not by z
    z = {k: rz(k, v) for k, v in m.items() if k in FLOOR}
    flags = collections.defaultdict(list)
    for k, v in z.items():
        for i in range(len(nm)):
            zz = {"best_neighbour_corr": -v[i], "slope_20_200": abs(v[i])}.get(k, v[i])
            if np.isfinite(zz) and zz > 6.0:
                flags[nm[i]].append(k)
    hard = [nm[i] for i in range(len(nm)) if m["rail_frac"][i] > 0.001 or m["flat_frac"][i] > 0.05]
    res = dict(file=path.stem, window=[a.start_s, a.start_s + a.dur_s], n_contacts=len(nm),
               hard_fault_contacts=hard, flagged_by_robust_z_gt6={k: v for k, v in sorted(flags.items())},
               n_flagged=len(flags),
               median={k: float(np.nanmedian(v)) for k, v in m.items()},
               per_contact={nm[i]: {k: float(m[k][i]) for k in m} for i in range(len(nm))})
    OUT.mkdir(parents=True, exist_ok=True)
    (OUT / f"s3_{path.stem}_{int(a.start_s)}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    print(path.stem, a.start_s, "contacts", len(nm), "hard", hard, "flagged", len(flags))
    print(json.dumps(res["flagged_by_robust_z_gt6"], ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("names").set_defaults(fn=cmd_names)
    q = sub.add_parser("metrics")
    q.add_argument("file")
    q.add_argument("--start-s", type=float, default=0)
    q.add_argument("--dur-s", type=float, default=300)
    q.set_defaults(fn=cmd_metrics)
    args = ap.parse_args()
    args.fn(args)
