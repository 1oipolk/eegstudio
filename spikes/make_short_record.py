"""Cut a short window out of an extracted scalp record (our own derived data under out/) for UI checks that need a quick pipeline run.

    .venv/Scripts/python.exe spikes/make_short_record.py [src_record] [start_s] [seconds] [dst_record]
"""
import json
import shutil
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
src = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "out/ingest/records/DC0382IU"
start = float(sys.argv[2]) if len(sys.argv) > 2 else 7000.0
seconds = float(sys.argv[3]) if len(sys.argv) > 3 else 600.0
dst = Path(sys.argv[4]) if len(sys.argv) > 4 else ROOT / "out/ingest/records/DC0382IU_10min"

meta = json.loads((src / "meta.json").read_text(encoding="utf-8"))
fs = float(meta["fs"])
a, b = int(start * fs), int((start + seconds) * fs)
sig = np.load(src / "signal.npy", mmap_mode="r")
if dst.exists():
    shutil.rmtree(dst)
dst.mkdir(parents=True)
np.save(dst / "signal.npy", np.asarray(sig[:, a:b]))
meta["samples"] = b - a
meta["id"] = meta["id"] + "_cut"
(dst / "meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
ev = json.loads((src / "doctor_events.json").read_text(encoding="utf-8"))
for key in ("log",):
    ev[key] = [dict(e, time_seconds=e["time_seconds"] - start) for e in ev.get(key, []) if start <= e["time_seconds"] < start + seconds]
(dst / "doctor_events.json").write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")
shutil.copy(src / "seeg_registry.json", dst / "seeg_registry.json")
shutil.copy(src / "done.json", dst / "done.json")
print(f"{dst}: {(b - a) / fs:.0f} s, {len(ev['log'])} log events in the window")

if len(sys.argv) > 5 and sys.argv[5] == "demo":
    # test data only: invented doctor lines so the labelling UI has candidates (never use this record for anything but UI checks)
    ev = json.loads((dst / "doctor_events.json").read_text(encoding="utf-8"))
    ev["log"] += [dict(text=t, time_seconds=s) for t, s in (("seizure (demo)", 100.0), ("epc (demo)", 140.0), ("EEGs  // (demo)", 300.0), ("end (demo)", 345.0),
                                                                ("seizure? (demo)", 450.0), ("Ss (demo)", 480.0), ("end (demo)", 500.0), ("end (demo)", 520.0))]
    (dst / "doctor_events.json").write_text(json.dumps(ev, ensure_ascii=False), encoding="utf-8")
    print("demo doctor lines added")
