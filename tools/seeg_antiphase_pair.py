"""Two neighbouring contacts that look like mirror images of each other (e.g. A'5 / A'6 of the development set): what they are against each other, against their other
neighbours and against their shaft's median, segment by segment, on REAL records (read only).

    .venv/Scripts/python.exe -X utf8 tools/seeg_antiphase_pair.py <records_seeg folder> <contact a> <contact b> [--ids <record id> ...] [--every <k>] [--out <json>]

Per 10 s segment (every ``k``-th, 1-80 Hz, as the aids): corr(a, b), the gain of b on a, the correlation and gain of each against the shaft's median (the negative gain of
step 1), against its other neighbour, the amplitude of a, b, a + b and a - b; and whether the segment is inside a stimulation window, with the stimulated pairs.
(Not part of the test suite: it needs the data.)
"""
import json
import sys
from pathlib import Path

import numpy as np
from scipy import signal

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main(argv):
    from eegstudio.seeg import marks as mk
    from eegstudio.seeg.record import SeegRecord, list_records
    from eegstudio.seeg.shafts import parse_contact
    recs_dir, a, b = Path(argv[0]), argv[1], argv[2]
    ids = argv[argv.index("--ids") + 1:] if "--ids" in argv else None
    if ids:
        ids = [i for i in ids if not i.startswith("--")]
    every = int(argv[argv.index("--every") + 1]) if "--every" in argv else 3
    out_path = Path(argv[argv.index("--out") + 1]) if "--out" in argv else None
    shaft = parse_contact(a)[0]
    result = {}
    for d in list_records(recs_dir):
        if ids and d.name not in ids:
            continue
        rec = SeegRecord(d)
        if a not in rec.contacts or b not in rec.contacts:
            continue
        sh = next(s for s in rec.shafts if s.name == shaft)
        names = list(sh.contacts)
        ia, ib = names.index(a), names.index(b)
        fs = rec.fs
        sos = signal.butter(4, [1.0, 80.0], "bandpass", fs=fs, output="sos")
        seg = int(10 * fs)
        nseg = rec.samples // seg
        stim = mk.stim_windows(rec)
        rows = []
        for k in range(0, nseg, every):
            x = rec.read_uv(k * seg, (k + 1) * seg, names).astype(np.float64)
            y = signal.sosfiltfilt(sos, x - x.mean(axis=1, keepdims=True), axis=1)[:, ::8]
            ya, yb = y[ia], y[ib]
            if ya.std() < 1e-6 or yb.std() < 1e-6:
                continue
            med = np.median(y, axis=0)

            def corr(u, v):
                return float(np.corrcoef(u, v)[0, 1])

            def gain(u, ref):
                return float((u * ref).sum() / max((ref * ref).sum(), 1e-12))
            others = {n: corr(y[names.index(n)], ya if n != a else yb) for n in names}
            na = [names[j] for j in (ia - 1, ia + 1) if 0 <= j < len(names) and names[j] != b]
            nb = [names[j] for j in (ib - 1, ib + 1) if 0 <= j < len(names) and names[j] != a]
            t0 = k * 10.0
            in_stim = [f"{w['contacts'][0]}-{w['contacts'][1]}" for w in stim if w["end"] > t0 and w["start"] < t0 + 10]
            rows.append(dict(t=t0, r_ab=corr(ya, yb), g_ba=gain(yb, ya), r_a_med=corr(ya, med), g_a_med=gain(ya, med), r_b_med=corr(yb, med), g_b_med=gain(yb, med),
                             r_a_other=max((corr(ya, y[names.index(n)]) for n in na), default=np.nan),
                             r_b_other=max((corr(yb, y[names.index(n)]) for n in nb), default=np.nan),
                             sd_a=float(ya.std()), sd_b=float(yb.std()), sd_sum=float((ya + yb).std()), sd_diff=float((ya - yb).std()),
                             sd_med=float(med.std()), stim=in_stim))
        if not rows:
            continue
        arr = {k2: np.array([r[k2] for r in rows], float) for k2 in rows[0] if k2 not in ("stim",)}
        out_stim = np.array([not r["stim"] for r in rows])
        q = lambda v: [round(float(x), 3) for x in np.nanpercentile(v, [10, 50, 90])]  # noqa: E731
        summ = dict(segments=len(rows), stim_segments=int((~out_stim).sum()), shaft=names, pairs_stimulated=sorted({p for r in rows for p in r["stim"]}),
                    **{k2: q(v[out_stim]) for k2, v in arr.items() if k2 != "t"})
        summ["share_r_ab_below_-0.5"] = round(float(np.mean(arr["r_ab"][out_stim] < -0.5)), 3)
        result[d.name] = dict(summary=summ, rows=rows)
        print(d.name, json.dumps(summ, ensure_ascii=False), flush=True)
    if out_path is not None:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(result, ensure_ascii=False, default=float), encoding="utf-8")


if __name__ == "__main__":
    main(sys.argv[1:])
