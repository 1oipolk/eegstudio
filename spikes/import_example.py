"""Import a real NKT folder into a work folder headlessly (the same steps as the window's import): survey, accept the automatic proposal by a named person,
extract. The source folder is only read; its path is a command line argument and is not written anywhere except the work folder's own import/plan.json.

    .venv/Scripts/python.exe -X utf8 -u spikes/import_example.py <NKT folder> <work folder> [name]
"""
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ingest.extract import extract_batch  # noqa: E402
from eegstudio.ingest.plan import confirm_all_defaults, survey  # noqa: E402


def main(src: str, work: str, by: str = "tester") -> int:
    work = Path(work)
    (work / "import").mkdir(parents=True, exist_ok=True)
    t = time.time()
    plan = survey(src)
    print(f"surveyed {len(plan.records)} files in {time.time() - t:.0f} s; types {sorted({r.record_type for r in plan.records})}", flush=True)
    n = confirm_all_defaults(plan, by=by)
    plan.save(work / "import" / "plan.json")
    print(f"confirmed {n} layouts by {by}", flush=True)
    t = time.time()
    last = [0.0]

    def progress(f, label=""):
        if time.time() - last[0] > 20:
            last[0] = time.time()
            print(f"  {f * 100:.0f} % {label}", flush=True)

    res = extract_batch(plan, work / "records", progress=progress)
    print(f"extracted in {time.time() - t:.0f} s:", {k: v for k, v in res.items() if v != 'done'} or "all done", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(*sys.argv[1:4]))
