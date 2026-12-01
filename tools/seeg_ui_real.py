"""The same driving as ``seeg_ui_check.py``, but on REAL sEEG records (read only: the records are hard-linked into a scratch folder next to them, the work folder is new and empty).

    .venv/Scripts/python.exe -X utf8 tools/seeg_ui_real.py <records_seeg folder> <record id> [--shots <folder>] [--process]

Offscreen platform + software scene graph: no window appears. Opens the record, looks at contacts' pictures, computes the aids (a real minute or so), clicks the wall, looks at the
marks in the viewer, and with ``--process`` runs the chain with FIR + bridging. Prints the time of every step. (Not part of the test suite: it needs the data.)
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import seeg_ui_check as u  # noqa: E402  (sets the offscreen platform and the paths)
from PyQt6.QtGui import QGuiApplication  # noqa: E402


def main(argv):
    recs_dir, rid = Path(argv[0]), argv[1]
    u.SHOTS = Path(argv[argv.index("--shots") + 1]) if "--shots" in argv else None
    scratch = recs_dir.parent / "ui_scratch"
    if scratch.exists():
        shutil.rmtree(scratch, ignore_errors=True)
    (scratch / "records_seeg" / rid).mkdir(parents=True)
    for f in (recs_dir / rid).iterdir():
        dst = scratch / "records_seeg" / rid / f.name
        if f.is_file():
            try:
                os.link(f, dst)  # (no copy of the 8-20 GB signal: a hard link on the same volume)
            except OSError:
                shutil.copy2(f, dst)
    work = scratch / "work"
    work.mkdir()
    shutil.move(str(scratch / "records_seeg"), str(work / "records_seeg"))
    (work / "records").mkdir()
    app = QGuiApplication(sys.argv)
    parts = u.build_app(str(work / "records"), str(work), operator="Dr Real", branch="seeg")  # (the application's one window, on its sEEG branch)
    from eegstudio.ui import gpu as gpu_mod
    view = u.make_app_view(parts, (1500, 900), gpu_mod.backend(dict(adapters=[], chosen=None, choice="auto", by="none")))
    view.show()
    ui = u.Ui(app, view, parts)
    seeg, backend = parts["seeg"], parts["backend"]
    u.pump(app, 300)
    T = u.step

    @T("open the record: focus, pictures (time to the first picture)")
    def _():
        t = time.time()
        parts["shell"].openRecording(rid)
        u.pump(app, 50)
        assert u.wait(app, lambda: not seeg.tfBusy, 120), "no picture"
        assert seeg.tfError == "", seeg.tfError
        ui.shot("r01_first_contact")
        return f"{seeg.focus} {seeg.record.duration / 60:.0f} min, {len(seeg.contacts)} contacts, picture after {time.time() - t:.1f} s"

    @T("switch contacts: five steps by button and key, timed")
    def _():
        ts = []
        for _i in range(5):
            t = time.time()
            ui.click("focusNext")
            assert u.wait(app, lambda: not seeg.tfBusy, 60)
            ts.append(time.time() - t)
        t = time.time()
        ui.key(u.Qt.Key.Key_Down)
        assert u.wait(app, lambda: not seeg.tfBusy, 60)
        return f"per switch {sum(ts) / len(ts):.2f} s (max {max(ts):.2f}); a same-shaft step {time.time() - t:.2f} s; now {seeg.focus}"

    @T("overview click and detail spans on the real record")
    def _():
        ui.click("tfOverviewArea", 0.4, 0.5)
        assert u.wait(app, lambda: not seeg.tfBusy, 60)
        for sp in (30, 600, 1800):
            if ui.has(f"detailSpan_{sp}"):
                ui.click(f"detailSpan_{sp}")
                assert u.wait(app, lambda: not seeg.tfBusy, 60)
        ui.shot("r02_detail")
        return seeg.tfInfo["detail"]

    @T("the aids: computed from the button (time), the wall and the table")
    def _():
        t = time.time()
        ui.click("qualityButton")
        assert u.wait(app, lambda: seeg.busy == "", 900), seeg.message
        u.pump(app, 300)
        assert seeg.qualityName == "最新", (seeg.qualityName, seeg.message)
        ui.shot("r03_wall")
        top = seeg.contacts[0]
        return f"{time.time() - t:.0f} s; first in the table: {top['name']} score {top['score']} ({top['flagged']}); marks {[(m['key'], m['marks'], m['contacts']) for m in seeg.marksSummary]}"

    @T("a click on the wall's cell, and the first contact of the table (the most flagged) in focus")
    def _():
        lay = seeg.wallLayout
        wall = ui.item("wallArea")
        ui.click(wall, (lay["cw"] * 1.5) / wall.width(), (lay["ch"] * 0.5) / wall.height())
        want = lay["rows"][0]["names"][1]
        assert seeg.focus == want, (seeg.focus, want)
        ui.click(ui.row_of_table(seeg.contacts[0]["name"]))
        assert u.wait(app, lambda: not seeg.tfBusy, 60)
        ui.shot("r04_top_contact")
        return seeg.focus

    @T("look at the marks in the viewer")
    def _():
        ui.click("checkMarks")
        u.pump(app, 300)
        assert u.wait(app, lambda: not parts["timeline"].busy, 300)
        ui.shot("r05_viewer_marks")
        return f"{len(backend.badGroups)} spans; first: {backend.badGroups[0] if backend.badGroups else None}"

    if "--process" in argv:
        @T("S2 bridge + FIR, run (time)")
        def _():
            ui.item("pages").setProperty("currentIndex", 1)
            u.pump(app, 200)
            ui.click("stim_linear")
            ui.click("scopeNear")
            ui.click("bad_linear")
            ui.click("mainFir")
            seeg.setParam("outFs", 500.0)
            t = time.time()
            ui.click("runButton")
            assert u.wait(app, lambda: seeg.busy == "", 3600), seeg.message
            u.pump(app, 300)
            assert seeg.resultName == "最新", seeg.message
            info = seeg.session.result_info()
            ui.shot("r06_after_run")
            return f"{time.time() - t:.0f} s; {seeg.resultSummary}; handling {info['handling']}; FIR taps {info['main'].get('taps')} delay {info['main'].get('delay_s')}"

    seeg.wait_idle(10000)
    view.close()
    print(json.dumps(dict(ok=all(s["ok"] for s in u.STEPS), steps=u.STEPS), ensure_ascii=False), flush=True)
    del ui, view
    shutil.rmtree(scratch, ignore_errors=True)
    return 0 if all(s["ok"] for s in u.STEPS) else 1


if __name__ == "__main__":
    code = main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(code)
