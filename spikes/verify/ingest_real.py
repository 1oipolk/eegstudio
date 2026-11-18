"""P1 acceptance on the real data (read-only on Z:). Outputs go to eegstudio/out/ingest/.

    .venv/Scripts/python.exe -I spikes/verify/ingest_real.py survey            # all 374 records: types, layouts
    .venv/Scripts/python.exe -I spikes/verify/ingest_real.py eeg                # extract one EEG record, compare with the converter's NPZ
    .venv/Scripts/python.exe -I spikes/verify/ingest_real.py seeg [record_id]   # extract the scalp channels of one 16 GB sEEG file
"""
import collections
import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import numpy as np  # noqa: E402

from eegstudio.ingest import extract as ex  # noqa: E402
from eegstudio.ingest.plan import IngestPlan, confirm_all_defaults, survey  # noqa: E402
from eegstudio.ingest.raw_npz import RawNpz  # noqa: E402
from eegstudio.ingest.scalp_record import ScalpRecord  # noqa: E402

OUT = Path(__file__).resolve().parents[2] / "out" / "ingest"
OUT.mkdir(parents=True, exist_ok=True)
PLAN = OUT / "plan_5-6.json"
mode = sys.argv[1] if len(sys.argv) > 1 else "survey"


def load_plan():
    if PLAN.exists():
        return IngestPlan.load(PLAN)
    plan = survey(r"Z:/5-6")
    plan.save(PLAN)
    return plan


def show(f, name):
    print(f"  {name}: {f*100:5.1f}%", end="\r", flush=True)


if mode == "survey":
    t = time.time()
    plan = survey(r"Z:/5-6", progress=lambda f, n: None)
    print(f"surveyed {len(plan.records)} records in {time.time()-t:.1f}s; summary {plan.summary()}")
    by = collections.defaultdict(collections.Counter)
    for r in plan.records:
        by[r.layout][r.record_type] += 1
    for layout, c in sorted(by.items(), key=lambda kv: -sum(kv[1].values())):
        ex_ = next(r for r in plan.records if r.layout == layout)
        print(f"  layout {layout}: {dict(c)}  fs={ex_.fs}  channels={len(ex_.channels)}  e.g. {ex_.id}")
    print(f"patients (pseudonymous keys): {len({r.patient_key for r in plan.records})}")
    n = confirm_all_defaults(plan, by="ingest_real.py (explicit bulk confirmation of the automatic proposal)")
    plan.save(PLAN)
    print(f"confirmed {n} layouts (default proposal), plan saved to {PLAN}")
elif mode == "eeg":
    plan = load_plan()
    rec = next(r for r in plan.records if r.id == "DC0382IU")
    t = time.time()
    out = ex.extract_record(rec, plan, OUT / "records", verify=True, progress=show)
    print(f"\nextracted {rec.id} in {time.time()-t:.1f}s -> {out}")
    with ScalpRecord(out) as s, RawNpz(r"D:/Projects/Motion/Epilepsy/d-example/NPZ/P3/records/record_00001.npz") as npz:
        print(f"scalp record: {len(s.names)} channels {s.names}, fs {s.fs}, {s.duration/3600:.2f} h")
        names = [n for n in s.names if n in npz.names]
        bad = 0
        for a in range(0, s.samples, 1 << 20):
            bad += int((s.read_digital(a, a + (1 << 20), names) != npz.read_digital(a, a + (1 << 20), names)).sum())
        print(f"independent comparison with the old converter's NPZ: {len(names)} channels x {s.samples} samples, mismatching words = {bad}")
        print("doctor events:", [(e['text'], round(e['time_seconds'])) for e in s.doctor_events['log']][:6], "...")
else:
    plan = load_plan()
    rid = sys.argv[2] if len(sys.argv) > 2 else next(r.id for r in plan.records if r.record_type == "seeg_with_scalp")
    rec = next(r for r in plan.records if r.id == rid)
    print(f"extracting {rid} ({rec.record_type}, {rec.fs} Hz, {rec.samples/rec.fs/3600:.2f} h) with verification; this reads the 16 GB file twice")
    t = time.time()
    out = ex.extract_record(rec, plan, OUT / "records", verify=True, progress=show)
    with ScalpRecord(out) as s:
        print(f"\ndone in {time.time()-t:.0f}s: {len(s.names)} scalp channels, {s.duration/3600:.2f} h, registered sEEG contacts: {len(s.seeg_registry['contacts'])}")
