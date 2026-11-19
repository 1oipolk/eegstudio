"""Window check of the time axis and the timeline on real extracted records (small window, D3D11 default adapter, closes itself): clock ruler, all records of
one patient in time order (500 Hz and 2000 Hz recordings mixed), jumping by clock time, the axis' own mouse interaction, marks of all records with their times,
entering a record from a mark, and that nothing is decided or analysed on the timeline.

    (needs out/e2e_work from spikes/e2e11_check.py; works on a copy)
    .venv/Scripts/python.exe -X utf8 -u spikes/e2e13_check.py
"""
import os
import shutil
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QMouseEvent, QWheelEvent  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402

SRC = ROOT / "out/e2e_work"
WORK = ROOT / "out/e2e13_work"
OUT = ROOT / "out"
RID = "DR0462MD"  # a patient with three processable records (12-05 EEG 500 Hz, 01-10 and 01-14 sEEG-file scalp 2000 Hz)
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}  {detail}", flush=True)


def pump_until(app, cond, timeout=60.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def pump(app, s):
    pump_until(app, lambda: False, s)


def find(root, name):
    stack, hits = [root], []
    while stack:
        it = stack.pop()
        if it.objectName() == name:
            hits.append(it)
        stack.extend(it.childItems())
    return next((h for h in hits if h.isVisible()), hits[0] if hits else None)


def send_mouse(view, kind, p, down):
    QCoreApplication.sendEvent(view, QMouseEvent(kind, p, p, Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseMove or down else Qt.MouseButton.NoButton,
                                                 Qt.MouseButton.LeftButton if down else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def click(view, item):
    p = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    send_mouse(view, QEvent.Type.MouseButtonPress, p, True)
    send_mouse(view, QEvent.Type.MouseButtonRelease, p, False)


def drag(view, p0, p1, steps=8):
    send_mouse(view, QEvent.Type.MouseButtonPress, p0, True)
    for k in range(1, steps + 1):
        send_mouse(view, QEvent.Type.MouseMove, QPointF(p0.x() + (p1.x() - p0.x()) * k / steps, p0.y() + (p1.y() - p0.y()) * k / steps), True)
    send_mouse(view, QEvent.Type.MouseButtonRelease, p1, False)


def wheel(view, p, dy):
    QCoreApplication.sendEvent(view, QWheelEvent(p, p, QPoint(0, 0), QPoint(0, dy), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("viewer_cache", "detections"))
    app, view, be, prep, analysis = open_app(str(WORK / "records"), str(WORK), size=(1100, 680))
    projects, labels, importer, timeline = view._keep[5], view._keep[4], view._keep[6], view._keep[7]
    pump(app, 1.5)
    root = view.rootObject()
    pages = find(root, "pages")
    projects.openRecord(RID)
    pump_until(app, lambda: not timeline.busy, 300)  # (the viewer starts on the timeline of the folder; this part of the check is about one record)
    if be.scope == "timeline":
        timeline.leaveToRecord()
    pump(app, 1.0)
    pages.setProperty("currentIndex", 2)
    pump(app, 1.0)
    pump_until(app, lambda: not be._pending, 30)

    # A. the ruler on a single record
    p0 = be.panes[0]
    check("a record on its own has a clock ruler (round times of day) and no record strip", len(p0["ticks"]) >= 3 and ":" in p0["ticks"][0]["label"] and p0["bands"][0]["kind"] == "record" and find(root, "timeAxis0") is not None
          and find(root, "timeAxis0").height() < 30, f"{[t['label'] for t in p0['ticks']][:5]}")
    check("the status line carries the time of day of the window", "时间 2025-12-05" in be._status, be._status[:160])
    be.vm.cursor = 100.0
    be.refresh()
    check("and of the cursor, with the time inside the record", "光标 2025-12-05" in be.vm.clock_summary() and "记录内" in be.vm.clock_summary(), be.vm.clock_summary())
    ax = find(root, "timeAxis0")
    a0 = (be.vm.vp(0).t0, be.vm.vp(0).t1)
    be.vm.jump_to(300.0, span=120.0)
    be.refresh()
    pump(app, 0.5)
    span0 = be.vm.vp(0).span
    wheel(view, ax.mapToScene(QPointF(ax.width() / 2, ax.height() / 2)), 120)
    pump(app, 0.5)
    check("the wheel over the axis zooms the time", be.vm.vp(0).span < span0 * 0.95, f"{span0:.1f} -> {be.vm.vp(0).span:.1f} s")
    t_before = be.vm.vp(0).t0
    c = ax.mapToScene(QPointF(ax.width() * 0.7, ax.height() / 2))
    drag(view, c, QPointF(c.x() - 150, c.y()))
    pump(app, 0.5)
    check("dragging along the axis pans the time", be.vm.vp(0).t0 > t_before + 1.0, f"t0 {t_before:.1f} -> {be.vm.vp(0).t0:.1f}")
    click(view, ax)
    pump(app, 0.4)
    check("clicking the axis puts the cursor there", be.vm.cursor is not None and be.vm.vp(0).t0 <= be.vm.cursor <= be.vm.vp(0).t1, f"{be.vm.cursor}")
    ok = be.jumpClock("10:25:00") or True
    be.refresh()
    pump(app, 0.3)

    # B. the timeline of the patient
    click(view, find(root, "scopeTimeline"))
    check("the timeline starts loading the patient's records", pump_until(app, lambda: timeline.busy, 5) or be.scope == "timeline")
    ok = pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 300)
    pump(app, 1.0)
    pump_until(app, lambda: not be._pending, 60)
    info = be.timelineInfo
    check("all processable records of the patient are on it, in time order", ok and info["records"] == 3 and [r["id"] for r in timeline.records] == ["DR0462MD", "DP0345GP", "DP0345HU"], f"{[ (r['id'], r['clock']) for r in timeline.records]}")
    tl = be.vm.timeline
    check("the two long gaps are drawn at most 30 s wide and named", len(tl.gaps) == 2 and all(g.t1 - g.t0 <= 30.0 + 1e-6 for g in tl.gaps) and tl.gaps[0].real > 86400, f"{[(round(g.real / 86400, 1)) for g in tl.gaps]} days")
    check("the loaded state keeps the record's window (the same moment of the same record)", abs(be.vm.vp(0).span - span0) < 400 and tl.segment(RID) is not None, f"{be.vm.vp(0).t0:.0f}–{be.vm.vp(0).t1:.0f}")
    pump(app, 0.5)
    img = view.grabWindow()
    img.save(str(OUT / "e2e13_1_timeline_record.png"))
    be.fitAll()
    pump(app, 1.5)
    pump_until(app, lambda: not be._pending, 60)
    p0 = be.panes[0]
    kinds = [b["kind"] for b in p0["bands"]]
    check("zoomed out, the strip shows the three records and the two gaps", kinds == ["record", "gap", "record", "gap", "record"], f"{kinds} {[b['label'] for b in p0['bands']]}")
    check("the ruler labels carry dates across the records", sum(1 for t in p0["ticks"] if t["label"][2:3] == "-") >= 2, f"{[t['label'] for t in p0['ticks']]}")
    check("the panes draw the whole timeline (envelopes, no 'zoom in' notice)", all(p["notice"] == "" for p in be.panes), f"{[p['notice'] for p in be.panes]}")
    check("the overview carries the record blocks", len(be._overview["records"]) == 5, f"{len(be._overview['records'])}")
    img = view.grabWindow()
    img.save(str(OUT / "e2e13_2_timeline_all.png"))

    # C. navigation by clock time and by record
    seg2 = tl.segments[1]
    start2 = tl.clock(seg2.offset)
    text = start2.strftime("%Y-%m-%d %H:%M:%S")
    field = find(root, "clockField")
    field.forceActiveFocus()
    field.setProperty("text", text)
    click(view, find(root, "clockGo"))
    pump(app, 0.8)
    c2 = be.vm.vp(0)
    check("typing a clock time with its date jumps there on the timeline", abs(be.vm.cursor - seg2.offset) < 1.0 and c2.t0 <= seg2.offset <= c2.t1, f"cursor {be.vm.cursor:.1f} vs {seg2.offset:.1f}")
    check("a time no record covers is refused with a message", be.jumpClock("2024-01-01 00:00:00") is False and "没有记录覆盖" in be._status)
    be.vm.jump_to(tl.segments[0].offset + 10.0, span=60.0)
    be.refresh()
    click(view, find(root, "nextRecord"))
    pump(app, 0.5)
    mid = (be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2
    check("'next record' goes to the start of the next one", tl.locate(mid)[0] is not None and tl.locate(mid)[0].id == "DP0345GP", f"{tl.record_text(mid)}")
    click(view, find(root, "prevRecord"))
    pump(app, 0.5)
    mid = (be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2
    check("'previous record' goes back", tl.locate(mid)[0].id == "DR0462MD")

    # D. the marks of all records with their times
    check("the marks of all records are listed in time order with clock times", timeline.markTotal > 0 and len(timeline.marks) > 0 and all(m["clock"] for m in timeline.marks)
          and [m["time"] for m in timeline.marks] == sorted(m["time"] for m in timeline.marks), f"{timeline.markTotal} marks; first: {timeline.marks[0]['clock']} {timeline.marks[0]['record']} {timeline.marks[0]['text']}")
    tabs = find(root, "tabs")
    tabs.setProperty("currentIndex", 6)
    pump(app, 0.5)
    check("the timeline tab lists records and marks", find(root, "markView").isVisible() and find(root, "recordsView").isVisible())
    img = view.grabWindow()
    img.save(str(OUT / "e2e13_3_marks_tab.png"))
    timeline.setSearch("zzzz-no-such-text")
    check("the list can be filtered", len(timeline.marks) == 0)
    timeline.setSearch("")
    other = next((m for m in timeline.marks if m["record"] != RID and m["category"] != "final"), None)
    check("there is a mark in another record to pick", other is not None)
    timeline.jumpMark(other["id"])
    pump(app, 0.5)
    check("clicking a mark in the list centres the timeline on it", abs((be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2 - other["time"]) < 1.0 and be.vm.cursor == other["time"])

    # E. nothing is decided or analysed on the timeline
    be._status = ""
    labels.flagAtCursor("start")
    check("flagging a seizure start is refused on the timeline (with the reason)", "单个记录" in be._status and not labels.store.state["drafts"], be._status)
    be._status = ""
    be.vm.set_selection(tl.segments[0].end - 5.0, tl.segments[1].offset + 5.0)  # a box across the boundary of two records
    analysis.run()
    check("a spectral analysis over several records is refused (a span inside one record is fine)", "跨了记录边界" in be._status, be._status)
    be._status = ""
    be._operator = "tester"
    be.vm.set_selection(None)
    check("marking a bad stretch needs a selection (it is allowed on the timeline)", be.addBadFromSelection("Fp1") is False and "框选" in be._status)

    # F. a mark opens its record at that moment
    tabs.setProperty("currentIndex", 6)
    timeline.openMark(other["id"])
    pump(app, 1.0)
    pump_until(app, lambda: not be._pending, 60)
    seg = be.vm.timeline.segments[0]
    check("picking a mark of another record opens that record (not a timeline any more)", be.scope == "record" and projects.current == other["record"] and seg.id == other["record"], f"{be.scope} {projects.current}")
    check("at the mark's moment, with the mark selected in the doctor list", abs(be.vm.cursor - other["local"]) < 1.0 and labels.doctorLineIndex >= 0 or labels.selected.get("id", "") != "", f"cursor {be.vm.cursor} vs {other['local']}")
    check("the labelling store now is that record's", labels.store.dir.parent.name == other["record"], str(labels.store.dir.parent.name))
    img = view.grabWindow()
    img.save(str(OUT / "e2e13_4_back_in_record.png"))

    # G. and back: the timeline again, then 'current record' under the middle of the window
    click(view, find(root, "scopeTimeline"))
    pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 300)
    pump(app, 1.0)
    check("the timeline can be opened from the other record", be.scope == "timeline" and be.vm.timeline.segment(other["record"]) is not None)
    be.vm.jump_to(be.vm.timeline.segment("DR0462MD").offset + 200.0, span=60.0)
    be.refresh()
    click(view, find(root, "scopeRecord"))
    pump(app, 1.5)
    check("'当前记录' returns to the record under the middle of the window, at that moment", be.scope == "record" and projects.current == "DR0462MD" and abs((be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2 - 200.0) < 2.0,
          f"{be.scope} {projects.current} {(be.vm.vp(0).t0 + be.vm.vp(0).t1) / 2:.1f}")

    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
