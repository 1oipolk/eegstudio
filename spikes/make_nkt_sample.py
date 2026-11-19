"""Build out/nkt_sample/NKT/EEG2100: a small local NKT folder with copies of six real recordings of 5-6 (2 EEG, 3 sEEG with scalp leads, 1 sEEG only).
The NAS is only read. The electrode-name file (.21E) must come along: without it the channel names fall back to the NK default table.

    .venv/Scripts/python.exe -X utf8 spikes/make_nkt_sample.py          (needs out/ingest/plan_5-6.json from `eegstudio ingest-survey`)
"""
import json
import shutil
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
plan = json.loads((ROOT / "out/ingest/plan_5-6.json").read_text(encoding="utf-8"))
ids = ["DR0462MD", "DC0382IZ", "DP0345GP", "DT0306BX", "DP0345HU", "DT03068V"]
dst = ROOT / "out/nkt_sample/NKT/EEG2100"
dst.mkdir(parents=True, exist_ok=True)
total = 0
for r in plan["records"]:
    if r["id"] in ids:
        src = Path(r["path"])
        for suffix in (".EEG", ".21E", ".PNT", ".LOG", ".CMT"):
            f = src.with_suffix(suffix)
            if f.exists():
                shutil.copy2(f, dst / f.name)
                total += f.stat().st_size
        print(r["id"], r["record_type"], r["fs"], f"{r['duration'] / 3600:.2f} h")
print(f"{total / 1e6:.0f} MB copied to {dst}")
