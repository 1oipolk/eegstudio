"""The sEEG step page driven through the application's window on REAL records: every record of the patient of ``<record id>`` is hard-linked into a scratch folder next
to the records (read only: nothing is written beside the records themselves), the work folder is new. Offscreen platform + software scene graph: no window appears.

    .venv/Scripts/python.exe -X utf8 tools/seeg_ui_real.py <records_seeg folder> <record id> [--aids <folder of <id>/ aids>] [--shots <folder>] [--stages] [--process] [--keep]

Opens the record and looks at contacts' pictures; step ①: the assessments over the patient's timeline from the step's button (the aids of every record, in worker
processes; ``--aids``: aids computed before, e.g. by ``seeg_assess_real.py``, are linked instead); ①'s suggestions (correlation, negative gain) ticked and
confirmed, then ②'s (bad-stretch shares); step ②: the stretches in the viewer; a preview of ③; ``--hfo``: the HFO band switched on and its two stages looked at; ``--stages``: ③ run for every record; ``--process``: the
whole run. Prints the time of every step.
(Not part of the test suite: it needs the data.)
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import seeg_ui_check as u  # noqa: E402  (sets the offscreen platform and the paths)
from PyQt6.QtGui import QGuiApplication  # noqa: E402


def link_tree(src: Path, dst: Path) -> None:
    dst.mkdir(parents=True, exist_ok=True)
    for f in src.iterdir():
        if f.is_dir():
            link_tree(f, dst / f.name)
        elif f.is_file():
            try:
                os.link(f, dst / f.name)  # (no copy of the 8-20 GB signal: a hard link on the same volume)
            except OSError:
                shutil.copy2(f, dst / f.name)


def main(argv):
    from eegstudio.seeg.record import SeegRecord, list_records
    from eegstudio.seeg.session import SeegSession
    recs_dir, rid = Path(argv[0]), argv[1]
    u.SHOTS = Path(argv[argv.index("--shots") + 1]) if "--shots" in argv else None
    aids = Path(argv[argv.index("--aids") + 1]) if "--aids" in argv else None
    pk = SeegRecord(recs_dir / rid).meta.get("patient_key", "")
    same = [d for d in list_records(recs_dir) if SeegRecord(d).meta.get("patient_key", "") == pk]
    scratch = recs_dir.parent / "ui_scratch"
    if scratch.exists():
        shutil.rmtree(scratch, ignore_errors=True)
    work = scratch / "work"
    for d in same:
        link_tree(d, work / "records_seeg" / d.name)
    (work / "records").mkdir()
    linked = 0
    if aids is not None:
        for d in same:
            a = aids / d.name
            if (a / "done.json").exists():
                s = SeegSession(SeegRecord(work / "records_seeg" / d.name), work / "seeg" / d.name)
                link_tree(a, s.quality_dir)
                q = s.quality_dir / "quality.json"
                info = json.loads(q.read_text(encoding="utf-8"))
                q.unlink()  # (a copy with this work folder's key, not the linked file)
                q.write_text(json.dumps(dict(info, key=s.quality_key()), ensure_ascii=False), encoding="utf-8")
                linked += s.quality_state() == "fresh"
    print(f"{len(same)} records of the patient ({', '.join(d.name for d in same)}); aids linked: {linked}", flush=True)
    app = QGuiApplication(sys.argv)
    parts = u.build_app(str(work / "records"), str(work), operator="", branch="seeg")  # (the application's one window, on its sEEG branch)
    from eegstudio.ui import gpu as gpu_mod
    view = u.make_app_view(parts, (1500, 900), gpu_mod.backend(dict(adapters=[], chosen=None, choice="auto", by="none")))
    view.show()
    ui = u.Ui(app, view, parts)
    seeg, backend, sp = parts["seeg"], parts["backend"], parts["seeg_prep"]
    u.pump(app, 300)
    T = u.step

    def sp_idle(seconds):
        assert u.wait(app, lambda: not sp.running and not sp.previewing, seconds), sp.message
        assert u.wait(app, lambda: not parts["timeline"].busy, 600)
        u.pump(app, 200)

    @T("open the record: the step page of its patient, focus, pictures (time to the first picture)")
    def _():
        t = time.time()
        parts["shell"].openRecording(rid)
        u.pump(app, 50)
        assert u.wait(app, lambda: not seeg.tfBusy, 120), "no picture"
        assert seeg.tfError == "", seeg.tfError
        assert sp.session.ids == sorted(sp.session.ids, key=lambda i: sp.session.sessions[i].record.start_local) and len(sp.session.ids) == len(same), sp.session.ids
        ui.shot("r01_first_contact")
        return f"{ui.prop('seegPrepTitle', 'text')}; {seeg.focus}; {len(seeg.contacts)} contacts; picture after {time.time() - t:.1f} s"

    @T("switch contacts: five steps by button and one by key, timed")
    def _():
        ui.click("step_s_corr")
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

    @T("step ①: the assessments over the patient's timeline from the step's button (time); ① correlation / negative gain, ② bad-stretch shares")
    def _():
        t = time.time()
        ui.click("runStepButton")
        sp_idle(3600)
        a, c = sp.session.assessment(), sp.session.corr_assessment()
        assert a is not None and c is not None and sp.cards[0]["ranState"] == "ran", sp.message
        assert seeg.qualityName == "最新", seeg.qualityName
        ui.shot("r02_wall")
        tl, ctl = a["timeline"], c["timeline"]
        top = sorted(tl["contacts"], key=lambda r: -r["share"])[:6]
        neg = sorted(ctl["contacts"], key=lambda r: -r["neg_share"])[:3]
        return (f"{time.time() - t:.0f} s; ① candidates {ctl['candidates']} (top inverted " + ", ".join(f"{r['name']} {r['neg_share'] * 100:.1f} %" for r in neg)
                + f"); ② candidates {tl['candidates']}; top shares " + ", ".join(f"{r['name']} {r['share'] * 100:.0f} %" for r in top))

    @T("step ①'s list and picture: a contact over every record from the aids (the time per selection), a shaft stacked; a click in another record opens it at that moment")
    def _():
        g = sp.session
        sh = sp.corrList["shafts"][0]  # (the first shaft: on screen without scrolling the list)
        first = sh["contacts"][0]["name"]
        ui.click("fold_" + sh["shaft"])
        assert ui.has("corrRow_" + first)
        t = time.time()
        ui.click("corrRow_" + first)
        assert u.wait(app, lambda: seeg.timelineLayout.get("name") == first, 30), seeg.timelineLayout
        t_first = time.time() - t  # (the first one maps the records' spectrograms and finds the common colour range)
        ms = []
        for c in [x["name"] for x in sh["contacts"][1:9]]:
            seeg.selectTimeline("contact", c)
            seeg._put_timeline()  # (drawn at once here, not after the short timer: the time of the drawing itself)
            ms.append(seeg.timelineLayout["ms"])
        lay = seeg.timelineLayout
        ui.shot("r02b_timeline_contact")
        t = time.time()
        ui.click("shaft_" + sh["shaft"])
        assert u.wait(app, lambda: seeg.timelineLayout.get("kind") == "shaft", 30)
        ms_shaft = seeg.timelineLayout["ms"]
        ui.shot("r02c_timeline_shaft")
        seeg.selectTimeline("contact", first)
        assert u.wait(app, lambda: seeg.timelineLayout.get("name") == first, 30)
        lay = seeg.timelineLayout
        other = next(r for r in lay["records"] if r["id"] != seeg.currentId)
        area = ui.item("timelineArea")
        t = time.time()
        ui.click(area, (other["x0"] + 0.3 * (other["x1"] - other["x0"])) / area.width(), 20 / area.height())
        assert u.wait(app, lambda: not seeg.tfBusy, 120)
        t_click = time.time() - t
        assert seeg.currentId == other["id"] and parts["shell"].current == other["id"] and seeg.focus == first, (seeg.currentId, seeg.focus)
        ui.shot("r02d_timeline_clicked")
        assert max(ms) < 100, ms
        return (f"{len(lay['records'])} records, {lay['width']} x {lay['height']} px; first selection {t_first:.2f} s; a contact {np.median(ms):.0f} ms "
                f"(max {max(ms):.0f}); shaft {sh['shaft']} ({sh['n']}) {ms_shaft:.0f} ms; a click in {other['id']}: opened and detail in {t_click:.1f} s")

    @T("steps ① and ②: each step's suggestions are listed with share and reason, NOT ticked; the person ticks them; confirming asks for the name, then removes them in every record")
    def _():
        out, removed, t_conf = [], [], []
        for k, (step, which) in enumerate((("s_corr", "corr"), ("s_bad", "bad"))):
            ui.click("step_" + step)
            cand = [r["name"] for r in sp.session.contact_candidates(which) if r["candidate"]]
            for c in cand:
                assert ui.has(f"cand_{c}") and ui.prop(f"cand_{c}", "checked") is False, c
                ui.click(f"cand_{c}")
                assert ui.prop(f"cand_{c}", "checked") is True, c
            if k == 0:
                ui.click("confirmStepButton")
                assert "操作者" in sp.message, sp.message
                ui.type("Dr Real")
                ui.click("step_" + step)
            t = time.time()
            ui.click("confirmStepButton")
            u.pump(app, 200)
            t_conf.append(time.time() - t)
            assert sp.cards[k]["confirmed"], sp.message
            removed += cand
            out.append(f"{step} {cand}")
        for i in sp.session.ids:
            assert sorted(sp.session.removed_in(i)) == sorted(removed), (i, sp.session.removed_in(i))  # (the same contacts; the order is the order they were ticked in)
        ui.shot("r03_step3")
        return f"confirmed in {max(t_conf):.1f} s; " + "; ".join(out)

    @T("step ②: the stretches in the viewer (the marks tab lists them)")
    def _():
        ui.click("step_s_bad")
        t = time.time()
        ui.click("checkMarks")
        u.pump(app, 300)
        assert u.wait(app, lambda: not parts["timeline"].busy, 600)
        ui.shot("r04_viewer_marks")
        reasons = {}
        for g in backend.badGroups:
            reasons[g["reason"]] = reasons.get(g["reason"], 0) + 1
        return f"{time.time() - t:.1f} s; {len(backend.badGroups)} spans; by reason {reasons}"

    @T("a preview of ③ (the filters, the main band before the reference) against ② on the viewer")
    def _():
        ui.item("pages").setProperty("currentIndex", 1)
        u.pump(app, 100)
        ui.click("step_s_filter")
        t = time.time()
        ui.click("previewButton")
        sp_idle(600)
        assert backend.paneKeys == ["S2", "S3"], backend.paneKeys
        w = backend.vm.sources["S3"].window(600.0, 610.0)
        ui.shot("r05_preview_lp")
        return f"{time.time() - t:.1f} s; a 10 s window {w.shape}"

    @T("the HFO band with its switch off (view only, 2026-12-10): chips ③HFO / ④HFO there, a 10 s window of each on demand (time)")
    def _():
        ui.item("pages").setProperty("currentIndex", 1)
        u.pump(app, 100)
        ui.click("step_s_filter")
        assert not sp.session.cfg["hfo"]["enabled"]
        ui.click("previewButton")
        sp_idle(600)
        keys = [s["key"] for s in backend.steps]
        assert "S4" in keys and "S6" in keys, keys
        s4, s6 = backend.vm.sources["S4"], backend.vm.sources["S6"]
        assert "仅查看" in s4.label and "仅查看" in s6.label, (s4.label, s6.label)
        t = time.time()
        w4 = s4.window(600.0, 610.0)
        t4 = time.time() - t
        t = time.time()
        w6 = s6.window(600.0, 610.0)
        t6 = time.time() - t
        assert np.isfinite(w4).any() and np.isfinite(w6).any()
        return f"chips {keys}; S4 {w4.shape} in {t4:.2f} s; S6 {w6.shape} in {t6:.2f} s"

    if "--hfo" in argv:
        @T("③ with the HFO band on: ③'s HFO band (before the reference) and ④'s preview, a 10 s window of each on demand (time)")
        def _():
            ui.item("pages").setProperty("currentIndex", 1)
            u.pump(app, 100)
            ui.click("step_s_filter")
            if not sp.session.cfg["hfo"]["enabled"]:
                ui.click("part_hfo.enabled")
            ui.click("previewButton")
            sp_idle(600)
            s4, s6 = backend.vm.sources["S4"], backend.vm.sources["S6"]
            t = time.time()
            w4 = s4.window(600.0, 610.0)
            t4 = time.time() - t
            t = time.time()
            w6 = s6.window(600.0, 610.0)
            t6 = time.time() - t
            assert np.isfinite(w4).any() and np.isfinite(w6).any() and "预览" in s6.label
            return f"S4 {w4.shape} in {t4:.2f} s; S6 preview {w6.shape} in {t6:.2f} s (fs {s4.fs:g} Hz)"

    if "--stages" in argv:
        @T("③ run for every record of the patient (stored stage pyramids, with the HFO band when it is on; time)")
        def _():
            ui.item("pages").setProperty("currentIndex", 1)
            u.pump(app, 100)
            ui.click("step_s_filter")
            t = time.time()
            ui.click("runStepButton")
            sp_idle(7200)
            c = next(c for c in sp.cards if c["name"] == "s_filter")
            assert c["ranState"] == "ran", (c["ranState"], sp.message)
            return f"{time.time() - t:.0f} s; {c['ranText']}"

    if "--process" in argv:
        @T("the whole run from the header: every record; the results (time)")
        def _():
            ui.item("pages").setProperty("currentIndex", 1)
            u.pump(app, 100)
            t = time.time()
            ui.click("seegRunAll")
            sp_idle(7200)
            assert sp.state == "fresh" and "失败" not in sp.message, sp.message
            info = seeg.session.result_info()
            ui.shot("r06_after_run")
            return f"{time.time() - t:.0f} s; handling {info['handling']}; left out {info['left_out']}"

    seeg.wait_idle(10000)
    view.close()
    print(json.dumps(dict(ok=all(s["ok"] for s in u.STEPS), steps=u.STEPS), ensure_ascii=False), flush=True)
    del ui, view
    if "--keep" not in argv:  # (--keep: the scratch folder stays, for a look at the results)
        shutil.rmtree(scratch, ignore_errors=True)
    return 0 if all(s["ok"] for s in u.STEPS) else 1


if __name__ == "__main__":
    code = main(sys.argv[1:])
    sys.stdout.flush()
    os._exit(code)
