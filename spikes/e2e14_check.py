"""Whole flow on a REAL NKT folder (23 EEG files, 88 h, imported by spikes/import_example.py into a work folder), step by step, through the window:
records page (status only) -> the whole folder as one timeline -> step-by-step preprocessing of ALL records (quality check, preview against the previous step,
locked stages, tuning, a stretch marked bad by hand, confirmations) -> the final run -> the viewer on the results.

    .venv/Scripts/python.exe -X utf8 -u spikes/e2e14_check.py [work folder]
Small window (1100 x 680), D3D11 default adapter. The work folder's per-record work folders are reset first (records and import are kept).
"""
import os
import shutil
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
from PyQt6.QtCore import QPointF  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402
import e2e12_check as h  # noqa: E402


def drag(view, p0, p1, steps=8):
    from PyQt6.QtCore import QEvent, QPointF
    h.send_mouse(view, QEvent.Type.MouseButtonPress, p0, True)
    for k in range(1, steps + 1):
        h.send_mouse(view, QEvent.Type.MouseMove, QPointF(p0.x() + (p1.x() - p0.x()) * k / steps, p0.y() + (p1.y() - p0.y()) * k / steps), True)
    h.send_mouse(view, QEvent.Type.MouseButtonRelease, p1, False)


def wheel(view, p, dy):
    from PyQt6.QtCore import QCoreApplication, QPoint, Qt
    from PyQt6.QtGui import QWheelEvent
    QCoreApplication.sendEvent(view, QWheelEvent(p, p, QPoint(0, 0), QPoint(0, dy), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


W1 = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:/Projects/Motion/Epilepsy/d-example/eegstudio/w1")
OUT = ROOT / "out"
check, pump, pump_until, find, click = h.check, h.pump, h.pump_until, h.find, h.click
results = h.results


def reset(work: Path) -> None:
    if os.environ.get("E2E_KEEP"):  # iterate on the later steps without redoing the quality check
        return
    for rec in (work / "records").iterdir():
        d = work / rec.name
        if d.is_dir() and rec.is_dir():
            shutil.rmtree(d, ignore_errors=True)
    for name in ("group", ".placeholder_work"):
        shutil.rmtree(work / name, ignore_errors=True)
    for f in ("batch_report.json",):
        (work / f).unlink(missing_ok=True)


def shot(view, name):
    view.grabWindow().save(str(OUT / name))


def main():
    reset(W1)
    t0 = time.time()
    app, view, be, prep, analysis = open_app(str(W1 / "records"), str(W1), size=(1100, 680))
    projects, labels, importer, timeline, grp = view._keep[5], view._keep[4], view._keep[6], view._keep[7], view._keep[8]
    root = view.rootObject()
    pages = find(root, "pages")
    prep.operatorName = "tester"
    pump(app, 1.0)

    # A. page 1 is the status of the records; the viewer is the whole folder on one timeline
    rows = projects.rows
    check("23 records, in time order", len(rows) == 23 and [r["start"] for r in rows] == sorted(r["start"] for r in rows), f"{rows[0]['start']} .. {rows[-1]['start']}")
    check("the records page only shows status: no process/open buttons, no batch button", find(root, "process_" + rows[0]["id"]) is None and find(root, "open_" + rows[0]["id"]) is None and find(root, "batchTodo") is None)
    shot(view, "e2e14_1_records.png")
    ok = pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 300)
    check("the viewer starts on the timeline of all records", ok and len(be.vm.timeline.segments) == 23, timeline.message)
    pages.setProperty("currentIndex", 2)
    pump(app, 1.5)
    be.fitAll()
    pump(app, 1.5)
    pump_until(app, lambda: not be._pending, 60)
    check("before any processing only the raw stage exists", [k for k, _ in be._steps] == ["S0"], f"{[k for k, _ in be._steps]}")
    shot(view, "e2e14_2_timeline_raw.png")
    seg = be.vm.timeline.segments[5]
    projects.showRecord(seg.id)
    pump(app, 1.0)
    mid = (be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2
    check("clicking a record in the table shows it on the timeline", pages.property("currentIndex") == 2 and seg.offset <= mid <= seg.end, f"{be.vm.timeline.record_text(mid)}")

    # B. page 2: all records, one table; quality check of all records, then the preview
    pages.setProperty("currentIndex", 1)
    pump(app, 0.8)
    check("the preprocessing page works on all 23 records together", "23 个记录" in prep.recordInfo and prep.stateText == "尚无处理结果" or "23" in prep.stateText, prep.recordInfo)
    shot(view, "e2e14_3_prep_page.png")
    click(view, find(root, "step_qc_mask"))
    pump(app, 0.3)
    t = time.time()
    click(view, find(root, "previewButton"))
    check("the preview starts the quality check of all records on workers", pump_until(app, lambda: prep.previewing, 10))
    ticks = set()
    pump_until(app, lambda: (ticks.add(round(prep.progress, 1)) or True) and not prep.previewing, 2400)
    print(f"      quality check of 23 records: {time.time() - t:.0f} s, progress seen {sorted(ticks)}", flush=True)
    check("quality check done for every record", prep.workActive and "23/23" in prep.workText, prep.workText)
    ok = pump_until(app, lambda: not timeline.busy and "S2" in [k for k, _ in be._steps], 600)
    check("the timeline now holds the steps (no final stage)", ok and "S7" not in [k for k, _ in be._steps] and pages.property("currentIndex") == 2, f"{[k for k, _ in be._steps]}")
    pump(app, 1.5)
    pump_until(app, lambda: not be._pending, 120)
    shot(view, "e2e14_4_preview_qc.png")
    check("stages of the steps not worked out yet are locked (S2, S3, S6)", sorted(be.lockedStages) == ["S2", "S3", "S6"] and not find(root, "stageA_S2").isEnabled() and find(root, "stageA_S1").isEnabled(), f"{be.lockedStages}")
    before = list(be.vm.pane_keys)
    be.setStep(0, "S3")
    check("a locked stage cannot be picked (and says why)", list(be.vm.pane_keys) == before and "还没有处理" in be._status, be._status)

    # C. a stretch marked bad by hand
    tl = be.vm.timeline
    s3 = tl.segments[2]
    be.vm.jump_to(s3.offset + 900.0, span=120.0)
    be.stateChanged.emit()
    be.refresh()
    pump(app, 1.0)
    be.vm.set_selection(s3.offset + 880.0, s3.offset + 920.0)
    be.selectionChanged.emit()
    tabs = find(root, "tabs")
    tabs.setProperty("currentIndex", 0)
    pump(app, 0.5)
    check("the bad-channel tab has the manual marking controls", find(root, "markBad").isVisible() and find(root, "badChannelBox").isVisible() and find(root, "markBad").isEnabled())
    shot(view, "e2e14_5_mark_bad.png")
    be._operator = "tester"
    vm_before = be.vm
    n_masks = len(be.vm.masks_raw)
    check("marking F3 bad over the selection works on the timeline", be.addBadFromSelection("F3") is True and len(be.overrides) == 1)
    check("it is shown in the bad list as a manual stretch and in 'my edits'", any(m.get("reason") == "manual" and m["channel"] == "F3" for m in be.vm.masks_raw) and len(be.overridesList) == 1 and len(be.vm.masks_raw) == n_masks + 1)
    mine = grp["g"].sessions[2].overrides()
    check("and it is saved in the work folder of THAT record, in the record's own time", len(mine) == 1 and abs(mine[0].start - 880.0) < 1.0 and mine[0].channel == "F3", f"{[(o.channel, o.start, o.end) for o in mine]}")
    ok = pump_until(app, lambda: be.vm is not vm_before and not timeline.busy, 400)
    check("the preview refreshes by itself after the decision", ok)
    pump(app, 1.0)
    be.undoOverride(0)
    check("a decision can be taken back", be.overrides == [] and grp["g"].sessions[2].overrides() == [] and not any(m.get("reason") == "manual" for m in be.vm.masks_raw))
    pump_until(app, lambda: not timeline.busy, 400)
    be.vm.set_selection(s3.offset + 880.0, s3.offset + 920.0)
    be.addBadFromSelection("F3")  # kept for the final result
    pump_until(app, lambda: not timeline.busy, 400)

    # D. step by step: confirm, preview the next, tune, with the locks following
    pages.setProperty("currentIndex", 1)
    pump(app, 0.5)
    click(view, find(root, "step_qc_mask"))
    pump(app, 0.2)
    click(view, find(root, "confirmStepButton"))
    pump(app, 0.5)
    check("confirming a step moves on to the next one; the page shows it as confirmed", prep.selected == "repair" and prep.reviewed >= 1, f"selected {prep.selected} reviewed {prep.reviewed}")
    click(view, find(root, "previewButton"))
    pump(app, 1.0)
    import faulthandler
    stacks = open(OUT / "e2e14_stacks.txt", "w")
    faulthandler.dump_traceback_later(60, repeat=False, file=stacks)  # if the next wait hangs, every thread's stack is written here
    print(f"      after the click: selected {prep.selected} previewing {prep.previewing} busy {timeline.busy} active {prep.workActive} msg {prep.message!r}", flush=True)
    pump_until(app, lambda: not prep.previewing, 120)
    ok = pump_until(app, lambda: not timeline.busy and list(be.vm.pane_keys) == ["S1", "S2"], 120)
    faulthandler.cancel_dump_traceback_later()
    print(f"      panes {list(be.vm.pane_keys)} busy {timeline.busy} msg {timeline.message[:80]!r}", flush=True)
    pump(app, 1.0)
    check("previewing the next step shows it against the previous one (no new quality check needed)", ok, f"{list(be.vm.pane_keys)}")
    check("the stages follow: S2 is open, S3 and S6 still locked", be.lockedStages == ["S3", "S6"], f"{be.lockedStages}")
    pump_until(app, lambda: not be._pending, 120)
    shot(view, "e2e14_6_preview_repair.png")
    prep.confirmStep("repair")
    prep.select("hp_notch")
    prep.preview("hp_notch")
    pump_until(app, lambda: not prep.previewing, 120)
    pump_until(app, lambda: not timeline.busy and list(be.vm.pane_keys) == ["S2", "S3"], 400)
    pump(app, 1.0)
    old_vm = be.vm
    prep.setParam("processing.highpass_hz", 1.0)  # tuning: the preview of all records follows by itself
    ok = pump_until(app, lambda: be.vm is not old_vm and not timeline.busy, 400)
    pump_until(app, lambda: not be._pending, 120)
    check("tuning a parameter rebuilds the preview for all records and keeps the window and the panes", ok and list(be.vm.pane_keys) == ["S2", "S3"] and abs(be.vm.vp(0).span - 120.0) < 1.0, f"{list(be.vm.pane_keys)} {be.vm.vp(0).span:.0f}")
    check("all 23 records got the new value", all(s.cfg["processing"]["highpass_hz"] == 1.0 for s in grp["g"].sessions))
    shot(view, "e2e14_7_tuned.png")
    prep.setParam("processing.highpass_hz", 0.5)
    pump_until(app, lambda: not timeline.busy, 400)
    for name in ("hp_notch", "asr", "reref", "lp_decimate", "residual"):
        if name == "lp_decimate" or name == "residual":
            prep.select(name)
            prep.preview(name)
            pump_until(app, lambda: not prep.previewing, 120)
            pump_until(app, lambda: not timeline.busy, 400)
        prep.confirmStep(name)
    check("every step is confirmed (the ones left out too)", prep.reviewed == 7, f"{prep.reviewed}")
    check("with everything reached no stage is locked", prep.lockedStages == [], f"{prep.lockedStages}")

    # E. the final run, all records, reusing the quality checks that were looked at
    pages.setProperty("currentIndex", 1)
    pump(app, 0.5)
    t = time.time()
    click(view, find(root, "runButton"))
    check("'全部自动运行' starts", pump_until(app, lambda: prep.running, 10))
    seen = []
    pump_until(app, lambda: (seen.append(prep.progressLabel) or True) and not prep.running, 3600)
    print(f"      run of 23 records: {time.time() - t:.0f} s; {prep.message}", flush=True)
    check("all records are processed with the shared parameters", prep.state == "fresh" and grp["g"].counts()["fresh"] == 23, prep.stateText)
    check("progress was reported per record", any("处理" in s and "/23" in s for s in seen))
    ok = pump_until(app, lambda: not timeline.busy and "S7" in [k for k, _ in be._steps], 600)
    check("the viewer shows the stored results of the timeline again (final stage present, nothing locked)", ok and be.lockedStages == [] and be.scope == "timeline", f"{[k for k, _ in be._steps]}")
    pump(app, 1.5)
    be.fitAll()
    pump(app, 1.5)
    pump_until(app, lambda: not be._pending, 120)
    shot(view, "e2e14_8_timeline_final.png")
    # the hand-marked stretch is in the result of that record
    sess = grp["g"].sessions[2]
    res = np.load(sess.result_dir / "processed.npy", mmap_mode="r")
    i = sess.names.index("F3")
    seg_part = np.asarray(res[i, int(890 * 250):int(910 * 250)])
    check("the stretch marked bad by hand is quarantined in that record's result (zeros)", np.abs(seg_part).max() < 1e-3, f"max {np.abs(seg_part).max():.4f}")
    other = np.asarray(res[sess.names.index("C3"), int(890 * 250):int(910 * 250)])
    check("other channels in that stretch are untouched", np.abs(other).max() > 1.0)
    items = prep.cards[0]["items"]
    check("the manual checks of all records are merged into one list", len(items) >= 1 and any("个记录" in i["value"] or "/" in i["value"] for i in prep.cards[0]["items"] + prep.cards[1]["items"]) or prep.pending >= 1, f"{prep.pending} pending")
    shot(view, "e2e14_9_checks.png")

    # F. interaction on the finished timeline
    pages.setProperty("currentIndex", 2)
    pump(app, 0.5)
    be.setStep(0, "S7")
    be.setMode("single")
    pump(app, 1.0)
    be.vm.jump_to(tl.segments[10].offset + 100.0, span=60.0)
    be.refresh()
    pump(app, 1.5)
    pump_until(app, lambda: not be._pending, 60)
    ax = find(root, "timeAxis0")
    span0 = be.vm.vp(0).span
    wheel(view, ax.mapToScene(QPointF(ax.width() / 2, ax.height() / 2)), 120)
    pump(app, 0.5)
    check("zooming on the axis works on the processed timeline", be.vm.vp(0).span < span0 * 0.95)
    shot(view, "e2e14_10_final_zoom.png")
    check("a clock time on the second day is found", be.jumpClock(tl.clock(tl.segments[12].offset + 30).strftime("%Y-%m-%d %H:%M:%S")) is True)
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed   ({time.time() - t0:.0f} s)")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
