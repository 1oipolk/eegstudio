"""Step ① (correlation only: neighbour correlation, negative gain against the shaft's median) on REAL sEEG records: the aids of every record are computed into a
scratch folder (worker processes; the records are only read), then each patient's records are assessed together. Prints, per patient, the distribution of the
contacts' median gain / correlation against their shaft and of their shares, every contact with any inverted segments, and the suggestions of each criterion; writes
it all to <scratch>/correlation.json. Folder names are never printed.

    .venv/Scripts/python.exe -X utf8 tools/seeg_corr_real.py <records_seeg folder> <scratch folder> [--jobs 4] [--ids A B ...]
"""
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "tools"))


def main(argv: list[str]) -> None:
    import numpy as np

    from eegstudio.seeg import assess as asx
    from eegstudio.seeg import config as sc
    from eegstudio.seeg.quality import Quality
    from eegstudio.seeg.record import SeegRecord, list_records
    from seeg_assess_real import _aids
    recs_dir, scratch = Path(argv[0]), Path(argv[1])
    jobs = int(argv[argv.index("--jobs") + 1]) if "--jobs" in argv else 4
    ids = argv[argv.index("--ids") + 1:] if "--ids" in argv else None
    dirs = [d for d in list_records(recs_dir) if ids is None or d.name in ids]
    scratch.mkdir(parents=True, exist_ok=True)
    t = time.time()
    with ProcessPoolExecutor(jobs) as pool:
        futs = [pool.submit(_aids, str(d), str(scratch / d.name)) for d in dirs]
        for f in as_completed(futs):
            rid, sec = f.result()
            print(f"  aids {rid}: {sec:.0f} s", flush=True)
    print(f"aids of {len(dirs)} records in {time.time() - t:.0f} s", flush=True)
    cfg = sc.defaults()
    by_patient: dict[str, list] = {}
    for d in dirs:
        rec = SeegRecord(d)
        by_patient.setdefault(rec.meta.get("patient_key", ""), []).append(rec)
    out = {}
    for k, (pk, recs) in enumerate(sorted(by_patient.items())):
        recs.sort(key=lambda r: r.start_local)
        items = [asx.assess_correlation(r, Quality(scratch / r.id), cfg) for r in recs]
        tl = asx.timeline_correlation(items, cfg)
        rows = tl["contacts"]
        gains = np.array([r["gain"] for r in rows if r["gain"] is not None])
        corrs = np.array([r["corr"] for r in rows if r["corr"] is not None])
        neg = np.array([r["neg_share"] for r in rows])
        cs = np.array([r["corr_share"] for r in rows])
        hours = sum(r.duration for r in recs) / 3600
        print(f"\npatient {k + 1}: {len(recs)} records, {hours:.2f} h, {len(rows)} contacts", flush=True)
        q = lambda v: " ".join(f"{p}%={np.percentile(v, p):.2f}" for p in (1, 5, 50, 95, 99))  # noqa: E731
        print(f"  median gain against the shaft: {q(gains)}; min {gains.min():.2f}", flush=True)
        print(f"  median correlation with the shaft: {q(corrs)}; min {corrs.min():.2f}", flush=True)
        print(f"  inverted-segment share: {q(neg)}; contacts with any inverted segment: {int((neg > 0).sum())}, with >= 10 %: {int((neg >= 0.1).sum())}", flush=True)
        print(f"  neighbour-correlation share: {q(cs)}; > 50 %: {int((cs > 0.5).sum())}", flush=True)
        for r in sorted(rows, key=lambda r: -r["neg_share"]):
            if r["neg_share"] > 0:
                print(f"    {r['name']:6s} inverted {r['neg_share'] * 100:5.1f} % of {r['neg_usable']} segments; gain {r['gain']}, corr {r['corr']}; neighbour share {r['corr_share'] * 100:.0f} %"
                      f"; per record {', '.join(f'{rid} {v['neg'] * 100:.0f}%' for rid, v in r['per_record'].items())}", flush=True)
        print(f"  suggested: {tl['candidates']}", flush=True)
        for r in rows:
            if r["candidate"]:
                print(f"    {r['name']:6s} {r['why']}", flush=True)
        out[f"patient {k + 1}"] = dict(records=[r.id for r in recs], hours=round(hours, 2), timeline=tl)
    (scratch / "correlation.json").write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\nwritten {scratch / 'correlation.json'}", flush=True)


if __name__ == "__main__":
    main(sys.argv[1:])
