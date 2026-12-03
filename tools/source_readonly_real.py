"""Check on a REAL source folder (e.g. the NAS) that an import only reads it: one recording is surveyed and extracted (both branches, with verification) into a scratch
folder; before and after, every file of its source folder is listed with size, modification time and last-access time. Prints the record id only (folder names may be
patient names).

    .venv/Scripts/python.exe -X utf8 tools/source_readonly_real.py <plan.json of an earlier survey> <record id> <scratch folder (local)> [--survey]
"""
import faulthandler
import json
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ingest import extract as ex  # noqa: E402
from eegstudio.ingest.nk import read_header  # noqa: E402
from eegstudio.ingest.plan import IngestPlan, confirm_layout, survey  # noqa: E402


T0 = time.time()


def say(msg: str) -> None:
    print(f"{time.time() - T0:7.1f} s  {msg}", flush=True)


def listing(folder: Path) -> dict:
    """One directory listing (on Windows the size and times come with it: no request per file, which on a network folder can stall)."""
    with os.scandir(folder) as it:
        return {e.name: (e.stat().st_size, e.stat().st_mtime_ns, e.stat().st_atime_ns) for e in it if e.is_file()}


def main(plan_path: str, rid: str, scratch: str) -> None:
    faulthandler.dump_traceback_later(1200, exit=True)  # (a stalled network read shows where it stalled)
    rec = next(r for r in json.loads(Path(plan_path).read_text(encoding="utf-8"))["records"] if r["id"] == rid)
    src = Path(rec["path"])
    folder = src.parent
    scratch = Path(scratch)
    ex.check_outside_source(folder, scratch)
    shutil.rmtree(scratch, ignore_errors=True)
    before = listing(folder)
    say(f"listed the source folder: {len(before)} files")
    t = time.time()
    if "--survey" in sys.argv:  # the survey itself (all files of the folder: slow on a network folder, ~1.7 s per header)
        plan = survey(folder)
    else:  # the earlier survey's plan, this one recording only
        plan = IngestPlan.load(plan_path)
        plan.records = [r for r in plan.records if r.id == rid]
        read_header(src)  # (the survey's read of this file, once more)
    say("plan ready")
    for lay in {x.layout for x in plan.records}:
        confirm_layout(plan, lay, by="readonly-check", branches=["eeg", "seeg"])
    res = ex.extract_batch(plan, scratch / "records", out_seeg=scratch / "records_seeg", only=[rid], verify=True)
    say(f"{rid}: {res} in {time.time() - t:.0f} s")
    after = listing(folder)
    print(f"files in the source folder: {len(before)} before, {len(after)} after; same names: {sorted(before) == sorted(after)}")
    changed_size = [n for n in before if n in after and before[n][0] != after[n][0]]
    changed_mtime = [n for n in before if n in after and before[n][1] != after[n][1]]
    changed_atime = [n for n in before if n in after and before[n][2] != after[n][2]]
    print(f"size changed: {len(changed_size)}; modification time changed: {len(changed_mtime)}; last-access time changed: {len(changed_atime)} "
          f"({', '.join(Path(n).suffix for n in changed_atime) or '-'})")
    try:
        ex.extract_batch(plan, folder / "records_inside_source")
        print("REFUSAL FAILED: an output folder inside the source was accepted")
    except ValueError as e:
        print("an output folder inside the source is refused:", "源文件夹只读" in str(e), "; nothing created:", not (folder / "records_inside_source").exists())
    shutil.rmtree(scratch, ignore_errors=True)


if __name__ == "__main__":
    main(*sys.argv[1:4])
