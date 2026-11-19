"""Run the steps ONE BY ONE on the real 23-record folder ("运行到此步" for all records, whole-timeline stages), then the marks page (two columns + table of all labels,
colours, start/end), and what a drag does on the bad-channel and judging pages (off until switched on; boxes and lines are two different things; the display
options stay).

    .venv/Scripts/python.exe -X utf8 -u spikes/e2e18_check.py [work folder]
"""
import os
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from PyQt6.QtCore import QEvent, QPointF, Qt  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402
import e2e12_check as h  # noqa: E402
from e2e14_check import reset, shot  # noqa: E402
from e2e17_check import drag, mouse, plot_point  # noqa: E402

W1 = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:/Projects/Motion/Epilepsy/d-example/eegstudio/w1")
check, pump, pump_until, find, click = h.check, h.pump, h.pump_until, h.find, h.click
results = h.results


def card(prep, name):
    return next(c for c in prep.cards if c["name"] == name)


def run_step(app, view, root, prep, timeline, be, name, limit=1500):
    find(root, "pages").setProperty("currentIndex", 1)  # (a finished run takes the window to the viewer: back to the preprocessing page for the next click)
    pump(app, 0.3)
    prep.select(name)
    pump(app, 0.3)
    t = time.time()
    click(view, find(root, "runStepButton"))
    started = pump_until(app, lambda: prep.running, 10)
    pump_until(app, lambda: not prep.running, limit)
    pump_until(app, lambda: not timeline.busy, 600)
    pump(app, 1.0)
    return started, time.time() - t


def main():
    reset(W1)
    t0 = time.time()
    app, view, be, prep, analysis = open_app(str(W1 / "records"), str(W1), size=(1100, 680))
    projects, labels, timeline, grp = view._keep[5], view._keep[4], view._keep[7], view._keep[8]
    root = view.rootObject()
    pages = find(root, "pages")
    prep.operatorName = "tester"
    be._operator = "tester"
    pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 300)
    pages.setProperty("currentIndex", 1)
    pump(app, 0.8)
    check("no step has been run yet", all(c["ranState"] == "none" for c in prep.cards))
    check("the page has a button that runs the current step", find(root, "runStepButton") is not None and find(root, "runStepButton").isEnabled() and "质量检测" in str(find(root, "runStepButton").property("text")))

    # ---------------------------------------------------------------- one step at a time, over all records
    started, secs = run_step(app, view, root, prep, timeline, be, "qc_mask")
    check("step 1 (quality check) ran for all records", started and card(prep, "qc_mask")["ranState"] == "ran" and "23/23" in card(prep, "qc_mask")["ranText"], f"{secs:.0f} s")
    check("only the quality-check stage is on the timeline, the later ones are locked", sorted(be.lockedStages) == ["S2", "S3", "S6"], f"{be.lockedStages}")
    prep.confirmStep("qc_mask")
    started, secs = run_step(app, view, root, prep, timeline, be, "repair")
    check("step 2 (repair) ran for all records (workers)", started and card(prep, "repair")["ranState"] == "ran" and card(prep, "hp_notch")["ranState"] == "none", f"{secs:.0f} s, {card(prep, 'repair')['ranText']} | msg: {prep.message}")
    check("the viewer moved to the page and shows step 2 against step 1", pages.property("currentIndex") == 2 and list(be.vm.pane_keys) == ["S1", "S2"], f"{list(be.vm.pane_keys)}")
    be.setMode("single")
    be.setStep(0, "S2")
    be.fitAll()
    pump(app, 2.0)
    pump_until(app, lambda: not be._pending, 120)
    s2 = be.vm.sources["S2"]
    check("the stage that was run is drawn over the WHOLE 88 h at once (no 'zoom in', nothing to compute)", s2.pyramid_for(0.0, be.vm.duration) and be.panes[0]["notice"] == "" and not be._pending, f"{be.panes[0]['notice']!r}")
    check("and the stage that was not run is still locked", be.lockedStages == ["S3", "S6"], f"{be.lockedStages}")
    shot(view, "e2e18_1_step2_whole.png")
    prep.confirmStep("repair")
    prep.setParam("processing.highpass_hz", 1.0)
    started, secs = run_step(app, view, root, prep, timeline, be, "hp_notch")
    check("step 3 (high-pass + notch) ran; the table of states follows the parameters", card(prep, "hp_notch")["ranState"] == "ran" and card(prep, "repair")["ranState"] == "ran", f"{secs:.0f} s")
    prep.setParam("processing.highpass_hz", 0.5)
    check("changing step 3 makes ITS run old, not step 2's", card(prep, "hp_notch")["ranState"] == "stale" and card(prep, "repair")["ranState"] == "ran")
    prep.setParam("processing.highpass_hz", 1.0)
    be.setStep(0, "S3")
    be.fitAll()
    pump(app, 1.5)
    ts = []
    pg = plot_point(root, 0.8)
    mouse(view, QEvent.Type.MouseButtonPress, pg, True, Qt.KeyboardModifier.ShiftModifier)
    for k in range(1, 61):
        t = time.perf_counter()
        mouse(view, QEvent.Type.MouseMove, QPointF(pg.x() - k * 4, pg.y()), True, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        ts.append((time.perf_counter() - t) * 1000)
    mouse(view, QEvent.Type.MouseButtonRelease, QPointF(pg.x() - 240, pg.y()), False, Qt.KeyboardModifier.ShiftModifier)
    ts.sort()
    check("a stage that was run stays fluid over the whole timeline", ts[30] < 25, f"drag median {ts[30]:.1f} ms")
    prep.confirmStep("hp_notch")
    prep.confirmStep("asr")
    prep.confirmStep("reref")
    started, secs = run_step(app, view, root, prep, timeline, be, "lp_decimate")
    check("step 6 (low-pass + down-sampling) ran; its stage is at the output rate", card(prep, "lp_decimate")["ranState"] == "ran" and abs(be.vm.sources["S6"].fs - 250.0) < 1e-6, f"{secs:.0f} s")
    prep.confirmStep("lp_decimate")
    started, secs = run_step(app, view, root, prep, timeline, be, "residual", limit=3000)
    check("the last step is the whole run: every record processed, results on the timeline", prep.state == "fresh" and "S7" in [k for k, _ in be._steps] and be.lockedStages == [], f"{secs:.0f} s, {prep.stateText}")
    be.setMode("split")
    be.setStep(0, "S0")
    be.setStep(1, "S7")
    be.fitAll()
    pump(app, 1.5)
    pump_until(app, lambda: not be._pending, 120)
    check("after the run every stage is drawn whole", all(be.vm.sources[k].pyramid_for(0.0, be.vm.duration) for k in ("S2", "S3", "S6", "S7") if k in be.vm.sources), "")
    shot(view, "e2e18_2_all_run.png")

    # ---------------------------------------------------------------- what a drag does; the display options stay
    tabs = find(root, "tabs")
    tl = be.vm.timeline
    seg = tl.segments[8]
    be.vm.jump_to(seg.offset + 1200.0, span=120.0)
    be.vm.set_selection(None)
    be.refresh()
    pages.setProperty("currentIndex", 2)
    tabs.setProperty("currentIndex", 0)
    pump(app, 0.5)
    t_before = be.vm.vp(0).t0
    drag(view, plot_point(root, 0.7), plot_point(root, 0.4))
    pump(app, 0.5)
    check("bad-channel page: a drag moves the time until the box is switched on", be.vm.selection is None and abs(be.vm.vp(0).t0 - t_before) > 1.0 and be.tool == "browse" and be.armed == "")
    click(view, find(root, "boxArm"))
    pump(app, 0.3)
    drag(view, plot_point(root, 0.3), plot_point(root, 0.5))
    pump(app, 0.5)
    check("switched on: the drag boxes a time span", be.armed == "box" and be.tool == "badbox" and be.vm.selection is not None, f"{be.vm.selection}")
    tabs.setProperty("currentIndex", 1)
    pump(app, 0.3)
    check("another page: the switch is off again", be.armed == "" and be.tool == "browse")
    be.vm.set_selection(None)

    tabs.setProperty("currentIndex", 3)
    pump(app, 0.4)
    mode_before, panes_before = be.vm.mode, list(be.vm.pane_keys)
    check("judging page: a drag moves the time until a way of marking is chosen", be.tool == "browse" and find(root, "armBox") is not None and find(root, "armLines") is not None)
    t_before = be.vm.vp(0).t0
    drag(view, plot_point(root, 0.7), plot_point(root, 0.4))
    pump(app, 0.4)
    check("(and it did move)", abs(be.vm.vp(0).t0 - t_before) > 1.0 and be.vm.selection is None)
    click(view, find(root, "armBox"))
    pump(app, 0.3)
    drag(view, plot_point(root, 0.3), plot_point(root, 0.45))
    pump(app, 2.0)
    mine = lambda: [c for c in labels.store.draft_candidates() if c.meta.get("by") == "tester"]  # noqa: E731
    check("a box on the timeline drafts the label right there (in the record it falls in)", be.scope == "timeline" and len(mine()) == 1 and labels.store.record_of(mine()[0].id) == seg.id,
          f"{be.scope} {[c.id for c in mine()]}")
    check("the display options stay as they were (layout, stages)", be.vm.mode == mode_before and list(be.vm.pane_keys) == panes_before, f"{be.vm.mode} {list(be.vm.pane_keys)} (before {mode_before} {panes_before})")
    for c in mine():
        labels._selected = c.id
        labels.deleteDraft()
    # lines: two clicks, the start red and the end blue, apart from the box
    click(view, find(root, "armLines"))
    pump(app, 0.3)
    check("'标线' is a different mode from the box", be.armed == "lines" and be.tool == "lines" and "开始线" in be.toolHint)
    a, b = plot_point(root, 0.35), plot_point(root, 0.6)
    for p in (a, b):
        mouse(view, QEvent.Type.MouseButtonPress, p, True)
        mouse(view, QEvent.Type.MouseButtonRelease, p, False)
        pump(app, 0.6)
    drafts = mine()
    check("two clicks make one draft: a start line, then its end line", len(drafts) == 1 and drafts[0].start is not None and drafts[0].end is not None and drafts[0].end > drafts[0].start, f"{[(d.start, d.end) for d in drafts]}")
    be.vm.set_selection(None)
    flags = [l for l in be.vm.labels if l.track == "manual"]
    shot(view, "e2e18_3_lines.png")
    for d in drafts:
        labels._selected = d.id
        labels.deleteDraft()

    # ---------------------------------------------------------------- the marks page
    tabs.setProperty("currentIndex", 4)
    pump(app, 0.6)
    from eegstudio.labels.rules import Candidate
    rec_dur = be.vm.duration
    labels.store.set_model_candidates(seg.id, [Candidate(f"m{i}", "model", 100.0 + 200 * i, 130.0 + 200 * i, f"auto{i}", score=0.55 + 0.1 * i, channels=("F3", "C3", "P3")) for i in range(4)], {})
    labels._changed()
    m = lambda i: f"{seg.id}|m{i}"  # noqa: E731  (ids of the labels of a record on the timeline)
    pump(app, 0.5)
    check("the marks page has two columns and the table of all labels", all(find(root, n) is not None and find(root, n).isVisible() for n in ("lineView", "autoView", "allView")))
    check("left: the doctor's labels, right: the automatic ones", len(labels.doctorLines) >= 1 and len(labels.autoLines) == 4, f"{len(labels.doctorLines)} / {len(labels.autoLines)}")
    check("the table holds both, in time order", [r["sourceName"] for r in labels.allLabels].count("自动") == 4 and [r["time"] for r in labels.allLabels] == sorted(r["time"] for r in labels.allLabels))
    labels.setAllFilter("自动")  # (the table of the automatic labels only: its rows are in view)
    pump(app, 0.5)
    row = find(root, "auto_" + m(1))
    click(view, row)
    pump(app, 0.6)
    check("a click on an automatic label jumps there and selects it", labels.selected.get("id") == m(1) and abs((be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2 - (seg.offset + 300.0)) < 5.0, f"{labels.selected.get('id')}")
    click(view, find(root, "toTop_" + m(1)))
    pump(app, 0.5)
    check("'移出' takes it off the waveform; the column and the table keep it (with '加入')", len(labels.autoLines) == 4 and not next(r for r in labels.autoLines if r["id"] == m(1))["onWave"]
          and next(r for r in labels.allLabels if r["id"] == m(1))["inTop"] is False and m(1) not in {l.id for l in be.vm.labels})
    click(view, find(root, "toTop_" + m(1)))
    pump(app, 0.5)
    check("and '加入' puts it back", m(1) in {l.id for l in be.vm.labels})
    first = labels.doctorLines[0]
    other = next(c for c in labels.markCategories if c["id"] == ("end" if first["category"] != "end" else "onset"))
    labels.setMarkCategory(first["id"], other["id"])
    pump(app, 0.4)
    check("the colour of a line follows the category chosen for it", next(l for l in be.vm.labels if l.id == first["id"]).color == other["color"])
    cats = {c["id"]: c["color"] for c in labels.markCategories}
    check("start (red ▶) and end (blue ◀) are different colours", cats["onset"] != cats["end"] and cats["onset"] == "#d0364a" and cats["end"] == "#1f6fe0")
    shot(view, "e2e18_4_marks.png")
    labels.setMarkCategory(first["id"], "")
    labels.store.set_model_candidates(seg.id, [], {})
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed   ({time.time() - t0:.0f} s)")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
