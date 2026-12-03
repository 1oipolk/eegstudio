"""Step ② (assessment over the whole patient timeline) on REAL sEEG records: the aids of every record are computed into a scratch folder (worker processes; the records
and any work folder are only read), then the records of each patient are assessed together. Prints, per patient, the distribution of the contacts' bad-time shares,
the candidates for removal with their reasons, and what the short stretches add up to; writes it all to <scratch>/assessment.json. Folder names are never printed.

    .venv/Scripts/python.exe -X utf8 tools/seeg_assess_real.py <records_seeg folder> <scratch folder> [--jobs 4] [--ids A B ...]
"""
import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def _aids(record_dir: str, out: str) -> tuple[str, float]:
    from eegstudio.seeg.quality import QUALITY_VERSION, compute_quality
    from eegstudio.seeg.record import SeegRecord
    rec = SeegRecord(record_dir)
    o = Path(out)
    try:
        if (o / "done.json").exists() and json.loads((o / "quality.json").read_text(encoding="utf-8")).get("version") == QUALITY_VERSION:
            return rec.id, 0.0
    except (OSError, ValueError):
        pass
    t = time.time()
    compute_quality(rec, o)
    return rec.id, time.time() - t


def main(argv: list[str]) -> None:
    import numpy as np

    from eegstudio.seeg import assess as asx
    from eegstudio.seeg import config as sc
    from eegstudio.seeg.quality import Quality
    from eegstudio.seeg.record import SeegRecord, list_records
    recs_dir, scratch = Path(argv[0]), Path(argv[1])
    jobs = int(argv[argv.index("--jobs") + 1]) if "--jobs" in argv else 4
    ids = argv[argv.index("--ids") + 1:] if "--ids" in argv else None
    dirs = [d for d in list_records(recs_dir) if ids is None or d.name in ids]
    t0 = time.time()
    with ProcessPoolExecutor(jobs) as pool:
        futs = [pool.submit(_aids, str(d), str(scratch / "aids" / d.name)) for d in dirs]
        for f in as_completed(futs):
            rid, secs = f.result()
            print(f"aids {rid}: {secs:.0f} s", flush=True)
    print(f"all aids in {time.time() - t0:.0f} s ({jobs} workers)", flush=True)
    by_patient: dict[str, list] = {}
    for d in dirs:
        rec = SeegRecord(d)
        by_patient.setdefault(rec.meta.get("patient_key", ""), []).append(rec)
    cfg = sc.defaults()
    report = {}
    for n, (pk, recs) in enumerate(sorted(by_patient.items(), key=lambda kv: kv[1][0].id)):
        t = time.time()
        items = [asx.assess_record(r, Quality(scratch / "aids" / r.id), cfg) for r in sorted(recs, key=lambda r: r.start_local)]
        tl = asx.timeline(items, cfg)
        shares = np.array([r["share"] for r in tl["contacts"]])
        hours = sum(r.duration for r in recs) / 3600
        name = f"patient {n + 1} ({', '.join(r.id for r in recs)})"
        print(f"\n{name}: {len(recs)} records, {hours:.2f} h, {len(tl['contacts'])} contacts, assessed in {time.time() - t:.1f} s")
        print("  share quantiles 50/75/90/95/99/max: " + " / ".join(f"{np.quantile(shares, q) * 100:.1f} %" for q in (0.5, 0.75, 0.9, 0.95, 0.99, 1.0)))
        print("  contacts with share > 5/10/20/30/50 %: " + " / ".join(str(int((shares > x).sum())) for x in (0.05, 0.1, 0.2, 0.3, 0.5)))
        for r in sorted(tl["contacts"], key=lambda r: -r["share"])[:12]:
            print(f"  {r['name']:6s} share {r['share'] * 100:5.1f} %  hard {r['hard_share'] * 100:4.1f} %  {'CANDIDATE' if r['candidate'] else '':9s}  "
                  + ", ".join(f"{asx.REASON_TEXT.get(k, k)} {v:.0f} s" for k, v in list(r["reasons"].items())[:4]))
        n_spans = sum(len(v) for it in items for v in it.spans.values())
        print(f"  candidates: {tl['candidates']}; bad stretches in all: {n_spans}")
        report[name] = dict(timeline=tl, records=[it.to_json() for it in items])
    (scratch / "assessment.json").write_text(json.dumps(report, ensure_ascii=False, indent=1, default=float), encoding="utf-8")
    print(f"\nwritten {scratch / 'assessment.json'}")


if __name__ == "__main__":
    main(sys.argv[1:])
