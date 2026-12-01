"""The application's one window on REAL records, headless (no window): the table of recordings with both branches, the switch between the EEG and the sEEG branch (time to show each),
a label made in one branch seen in the other, 'both' offered or not. Read only on the records: they are hard-linked into a scratch folder next to them.

    .venv/Scripts/python.exe -X utf8 tools/app_real_check.py <the EEG branch's records folder> <the sEEG records folder> <id> [<id> ...]
"""
import os
import shutil
import sys
import time
from pathlib import Path

os.environ["QT_QPA_PLATFORM"] = "offscreen"
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from PyQt6.QtCore import QCoreApplication  # noqa: E402

from eegstudio.ui.app import build_app  # noqa: E402


def link_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True)
    for f in src.iterdir():
        if f.is_file():
            try:
                os.link(f, dst / f.name)
            except OSError:
                shutil.copy2(f, dst / f.name)


def main(eeg_root: str, seeg_root: str, ids: list[str]) -> None:
    scratch = Path(eeg_root).parent / "app_scratch"
    shutil.rmtree(scratch, ignore_errors=True)
    for rid in ids:
        if (Path(eeg_root) / rid / "done.json").exists():
            link_tree(Path(eeg_root) / rid, scratch / "work" / "records" / rid)
        if (Path(seeg_root) / rid / "done.json").exists():
            link_tree(Path(seeg_root) / rid, scratch / "work" / "records_seeg" / rid)
    app = QCoreApplication([])
    t = time.time()
    parts = build_app(str(scratch / "work" / "records"), str(scratch / "work"), "real-check")
    sh, be, tl = parts["shell"], parts["backend"], parts["timeline"]
    print(f"built in {time.time() - t:.1f} s; branch {sh.branch}, current {sh.current}", flush=True)

    def settle(label):
        t0 = time.time()
        while time.time() - t0 < 600:
            app.processEvents()
            if not tl.busy:
                break
            time.sleep(0.01)
        print(f"  {label}: {time.time() - t0:.1f} s -> branch {sh.branch}, seegMode {be.seegMode}, {len(be.vm.names)} rows ({be.vm.names[0]}...), stages {[s['key'] for s in be.steps]}, records {be.timelineInfo['records']}", flush=True)

    for r in sh.recordings:
        print(" ", r["id"], r["typeName"], "EEG" if r["hasEeg"] else "-", "sEEG" if r["hasSeeg"] else "-", "pairable" if r["pairable"] else r["pairReason"], flush=True)
    settle("first state")
    pair = next((r["id"] for r in sh.recordings if r["pairable"]), None)
    if pair:
        sh.openRecording(pair)
        settle(f"open {pair}")
        sh.setBranch("seeg")
        settle("switch to sEEG")
        parts["labels"].store.operator = "real-check"
        lb = parts["labels"]
        lb.store.add_manual(100.0, 130.0, "check")
        lb._changed()
        print("  event made in sEEG:", [(f["record"], f["modalityName"], f["canBoth"]) for f in lb.finals], flush=True)
        sh.setBranch("eeg")
        settle("back to EEG")
        print("  seen from EEG:", [(f["record"], f["modalityName"], f["canBoth"]) for f in lb.finals], flush=True)
        lb._selected = lb.finals[0]["id"]
        lb.setSelectedModality("both")
        print("  'both':", [f["modalityName"] for f in lb.finals], lb.message, flush=True)
        sh.setBranch("seeg")
        settle("to sEEG again")
        print("  in sEEG:", [f["modalityName"] for f in lb.finals], flush=True)
    only_e = next((r["id"] for r in sh.recordings if r["hasEeg"] and not r["hasSeeg"]), None)
    if only_e:
        sh.openRecording(only_e)
        settle(f"open {only_e} (EEG only)")
    parts["seeg"].wait_idle(60000)
    shutil.rmtree(scratch, ignore_errors=True)
    os._exit(0)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2], sys.argv[3:])
