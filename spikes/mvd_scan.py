"""Run a detector over every record of the six cases (read only on the cases; the scans go to ``out/model_vs_doctor/cache/<detector>``), resumable.

    .venv/Scripts/python.exe -X utf8 -u spikes/mvd_scan.py <EventNet | DINO-EEG> [<case> ...]       cases: T p2 p3 p4 p5 p6 (default: all)

The input is the raw record, no quality masks (the model does its own preprocessing; the masks of the stored results come from several versions of the quality
round, so they are left out to keep the cases comparable). One worker process per case loads the model once. Writes ``out/model_vs_doctor/<detector>_scans.json``:
{case: {record id: scan folder}}.
"""
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.detectors.registry import run_job  # noqa: E402
from mvd_doctor_marks import CASES  # noqa: E402

OUT = ROOT / "out" / "model_vs_doctor"


def main():
    detector = sys.argv[1]
    want = sys.argv[2:] or list(CASES)
    cache = OUT / "cache" / detector
    cache.mkdir(parents=True, exist_ok=True)
    index_file = OUT / f"{detector}_scans.json"
    index = json.loads(index_file.read_text(encoding="utf-8")) if index_file.exists() else {}
    for case in want:
        ids = sorted(d.name for d in (CASES[case] / "records").iterdir() if d.is_dir())
        recs = [dict(id=i, record=str(CASES[case] / "records" / i), kind="scalp", masks=None, cache=str(cache), a=0.0, b=None, source="raw") for i in ids]
        t = time.time()
        job = dict(detector=detector, params={}, chunk_s=1200.0, records=recs)
        seen = set()

        def progress(f, m, case=case, t=t):
            head = m.split(" ")[0]
            if head not in seen:  # one line per record
                seen.add(head)
                print(f"  {case} {f * 100:5.1f} % {m}  ({time.time() - t:.0f} s)", flush=True)

        res = run_job(job, progress=progress)
        index[case] = {r["id"]: r["folder"] for r in res.get("results", [])}
        if res.get("failed"):
            print("  failed:", res["failed"], flush=True)
        index_file.write_text(json.dumps(index, indent=1), encoding="utf-8")
        print(f"{detector} {case}: {len(index[case])}/{len(ids)} records in {time.time() - t:.0f} s", flush=True)


if __name__ == "__main__":
    main()
