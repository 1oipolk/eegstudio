"""The merged export on REAL records (headless): processes both branches of the given recordings in a scratch folder (the records are hard-linked, never changed), exports them in every
form, and prints what was written, how long it took and whether the manifest says the two branches share a clock.

    .venv/Scripts/python.exe -X utf8 tools/export_merged_real.py <the EEG branch's records folder> <the sEEG records folder> <id> [<id> ...]
"""
import os
import shutil
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from app_real_check import link_tree  # noqa: E402

from eegstudio import recordings as rc  # noqa: E402
from eegstudio.export_merged import FORMS, export_merged  # noqa: E402
from eegstudio.io_edf import read_edf  # noqa: E402
from eegstudio.project import Project, batch_process  # noqa: E402
from eegstudio.seeg import montage as mt  # noqa: E402
from eegstudio.seeg import process as pr  # noqa: E402
from eegstudio.seeg.record import SeegRecord  # noqa: E402
from eegstudio.seeg.session import SeegSession  # noqa: E402
from eegstudio.ui.app import make_store  # noqa: E402


def main(eeg_root: str, seeg_root: str, ids: list[str]) -> None:
    scratch = Path(eeg_root).parent / "merged_scratch"
    shutil.rmtree(scratch, ignore_errors=True)
    work = scratch / "work"
    for rid in ids:
        if (Path(eeg_root) / rid / "done.json").exists():
            link_tree(Path(eeg_root) / rid, work / "records" / rid)
        if (Path(seeg_root) / rid / "done.json").exists():
            link_tree(Path(seeg_root) / rid, work / "records_seeg" / rid)
    project = Project(work / "records", work)
    recs = {r.id: r for r in rc.list_recordings(work, records_dir=work / "records")}
    t = time.time()
    batch_process(project, ids=[i for i in ids if recs[i].on("eeg")])
    print(f"EEG branch processed in {time.time() - t:.0f} s", flush=True)
    entries = {}
    for rid in ids:
        if recs[rid].on("seeg"):
            rec = SeegRecord(recs[rid].seeg_dir)
            ses = SeegSession(rec, work / "seeg" / rid, "real-check")
            t = time.time()
            ses.set_params(pr.ProcessParams(montage=mt.MontageSpec("bipolar"), hfo_enabled=True, hfo_filter="fir", hfo_preset="ripple", out_fs=500.0, lowpass_hz=120.0))
            ses.run()
            print(f"{rid}: sEEG branch processed in {time.time() - t:.0f} s ({len(rec.contacts)} contacts)", flush=True)
            entries[rid] = (rec, ses)
    store_ops = {rid: make_store(SeegRecord(recs[rid].seeg_dir) if recs[rid].seeg_dir else None, recs[rid].labels_dir) for rid in ids if recs[rid].on("seeg")}
    for rid, st in store_ops.items():  # one event for both, made the way the window does
        st.operator = "real-check"
        st.modality = "both"
        st.add_manual(100.0, 130.0, "real-check")
    for form in FORMS:
        out = scratch / f"out_{form}"
        t = time.time()
        s = export_merged(out, ids, project=project, make_store=make_store, recordings=recs, seeg_entries=entries, form=form, operator="real-check")
        dt = time.time() - t
        size = sum(f.stat().st_size for f in out.rglob("*") if f.is_file()) / 2 ** 20
        print(f"{form}: {dt:.0f} s, {size:.0f} MB, files: {sorted(p.name for p in out.iterdir())}", flush=True)
        for m in s["records"]:
            print(f"   {m['id']}: branches {m['branches']}, shared clock {m['shared_clock']}, length difference {m['length_difference_s']} s, sets {m['sets']}")
        if form == "edf_single":
            e = read_edf(out / f"{ids[0]}.edf")
            print(f"   read back {ids[0]}.edf: {len(e.labels)} signals, rates {sorted(set(e.fs))}, {len(e.annotations)} annotations", flush=True)
    shutil.rmtree(scratch, ignore_errors=True)
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
