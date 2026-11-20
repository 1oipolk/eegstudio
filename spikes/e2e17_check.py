"""The viewer on the whole 88-hour timeline of the REAL work folder must stay fluid (needs the results of e2e15/e2e14 in the work folder):
interaction latency of drag and wheel at the whole-recording view and zoomed in, in one / two windows and the overlay; dense marks and masks; and what a drag
does depending on the drawer page (bad stretches / analysis / judging / moving).

    .venv/Scripts/python.exe -X utf8 -u spikes/e2e17_check.py [work folder]
"""
import os
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QMouseEvent, QWheelEvent  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402
import e2e12_check as h  # noqa: E402

W1 = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:/Projects/Motion/Epilepsy/d-example/eegstudio/w1")
check, pump, pump_until, find = h.check, h.pump, h.pump_until, h.find
results = h.results


def mouse(view, kind, p, down, mod=Qt.KeyboardModifier.NoModifier):
    QCoreApplication.sendEvent(view, QMouseEvent(kind, p, p, Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseMove or down else Qt.MouseButton.NoButton,
                                                 Qt.MouseButton.LeftButton if down else Qt.MouseButton.NoButton, mod))


def drag(view, p0, p1, steps=10, mod=Qt.KeyboardModifier.NoModifier):
    mouse(view, QEvent.Type.MouseButtonPress, p0, True, mod)
    for k in range(1, steps + 1):
        mouse(view, QEvent.Type.MouseMove, QPointF(p0.x() + (p1.x() - p0.x()) * k / steps, p0.y() + (p1.y() - p0.y()) * k / steps), True, mod)
    mouse(view, QEvent.Type.MouseButtonRelease, p1, False, mod)


def plot_point(root, fx, fy=0.5, name="wave_0_0"):
    w = find(root, name)
    return w.mapToScene(QPointF(w.width() * fx, w.height() * fy))


def main():
    t0 = time.time()
    app, view, be, prep, analysis = open_app(str(W1 / "records"), str(W1), size=(1100, 680))
    projects, labels, timeline, grp = view._keep[5], view._keep[4], view._keep[7], view._keep[8]
    root = view.rootObject()
    pages = find(root, "pages")
    prep.operatorName = "tester"
    be._operator = "tester"
    ok = pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 300)
    pages.setProperty("currentIndex", 2)
    pump(app, 2.0)
    pump_until(app, lambda: not be._pending, 60)
    tl = be.vm.timeline
    check("the whole folder is on the timeline with results", ok and len(tl.segments) == 23 and "S7" in [k for k, _ in be._steps], f"{[k for k, _ in be._steps]}")
    frames = []
    view.frameSwapped.connect(lambda: frames.append(time.perf_counter()))

    def drag_cost(n=100):
        p0 = plot_point(root, 0.8)
        mouse(view, QEvent.Type.MouseButtonPress, p0, True, Qt.KeyboardModifier.ShiftModifier)  # (Shift: moves in every drawer page)
        ts = []
        for k in range(1, n + 1):
            t = time.perf_counter()
            mouse(view, QEvent.Type.MouseMove, QPointF(p0.x() - k * 4, p0.y()), True, Qt.KeyboardModifier.ShiftModifier)
            app.processEvents()
            ts.append((time.perf_counter() - t) * 1000)
        mouse(view, QEvent.Type.MouseButtonRelease, QPointF(p0.x() - n * 4, p0.y()), False, Qt.KeyboardModifier.ShiftModifier)
        app.processEvents()
        return sorted(ts)

    def wheel_cost(n=60):
        p0 = plot_point(root, 0.5)
        ts = []
        for k in range(n):
            t = time.perf_counter()
            QCoreApplication.sendEvent(view, QWheelEvent(p0, p0, QPoint(0, 0), QPoint(0, 120 if k % 20 < 10 else -120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier,
                                                         Qt.ScrollPhase.NoScrollPhase, False))
            app.processEvents()
            ts.append((time.perf_counter() - t) * 1000)
        return sorted(ts)

    limits = {("single", "whole"): 20, ("single", "2 h"): 12, ("split", "whole"): 35, ("split", "2 h"): 20, ("overlay", "whole"): 22}
    for mode in ("single", "split", "overlay"):
        be.setMode(mode)
        if mode == "single":
            be.setStep(0, "S7")
        else:
            be.setStep(0, "S0")
            be.setStep(1, "S7")
        for name, span in (("whole", None), ("2 h", 7200)):
            if (mode, name) not in limits:
                continue
            if span is None:
                be.fitAll()
            else:
                be.vm.jump_to(tl.total * 0.4, span=span)
            be.refresh()
            pump(app, 0.8)
            pump_until(app, lambda: not be._pending, 60)
            d, w = drag_cost(), wheel_cost()
            md, mw = d[len(d) // 2], w[len(w) // 2]
            check(f"{mode} / {name}: drag and wheel stay fluid", md < limits[(mode, name)] and mw < limits[(mode, name)], f"drag median {md:.1f} ms (p95 {d[int(len(d) * .95)]:.1f}), wheel median {mw:.1f} ms; limit {limits[(mode, name)]} ms")
    be.setMode("single")
    be.setStep(0, "S7")
    be.fitAll()
    pump(app, 1.0)
    p = be._pane_info[0]
    n_lab = len(be._dense[0]["id"]) if be._dense[0] else len(p["labels"])
    check("the whole-recording view holds thousands of masks (one scene-graph item) and the marks (only seizure starts / ends are drawn: few)", p["maskCount"] > 1000
          and (be._dense[0] is not None or len(p["labels"]) <= 40), f"{p['maskCount']} masks, {n_lab} labels drawn{' as rectangles' if be._dense[0] else ''}")
    pump(app, 0.5)
    view.grabWindow().save(str(ROOT / "out/e2e17_1_whole.png"))

    # a click on a dense mark selects it (on the timeline: there is no record to enter any more)
    d0 = be._dense[0]
    if d0 is not None:
        k = int(len(d0["id"]) // 2)
        lane_item = find(root, "laneRects_0")
        pt = lane_item.mapToScene(QPointF(float(d0["x"][k]) + 1.0, float(d0["lane"][k]) * 14 + 5))
        picked = []
        be.labelPicked.connect(picked.append)
        mouse(view, QEvent.Type.MouseButtonPress, pt, True)
        mouse(view, QEvent.Type.MouseButtonRelease, pt, False)
        pump(app, 1.0)
        check("clicking a mark drawn as a rectangle picks it (and selects it, on the timeline)", picked and be.scope == "timeline" and labels.selected.get("id") in (picked[0], labels.store.candidate_for_line(picked[0])),
              f"{picked[:1]} scope {be.scope}")

    # what a drag does follows the open drawer page
    tabs = find(root, "tabs")
    seg = tl.segments[8]
    be.vm.jump_to(seg.offset + 1200.0, span=120.0)
    be.vm.set_selection(None)
    be.refresh()
    pump(app, 1.0)
    for idx, tool in ((0, "browse"), (1, "browse"), (2, "browse"), (3, "browse"), (4, "browse")):  # (the switches of pages 0, 2 and 3 start off)
        tabs.setProperty("currentIndex", idx)
        pump(app, 0.15)
        check(f"drawer page {idx} -> tool {tool}", be.tool == tool, be.toolHint)
    tabs.setProperty("currentIndex", 0)
    pump(app, 0.3)
    click_arm = find(root, "boxArm")
    h.click(view, click_arm)  # the box is a switch on this page (off until turned on)
    pump(app, 0.3)
    t_before = be.vm.vp(0).t0
    drag(view, plot_point(root, 0.3), plot_point(root, 0.5))
    pump(app, 0.5)
    check("bad-channel page: a drag boxes a time span (no panning, no jump to another page)", be.vm.selection is not None and abs(be.vm.vp(0).t0 - t_before) < 1e-6 and tabs.property("currentIndex") == 0
          and find(root, "markBad").isEnabled(), f"selection {be.vm.selection}")
    n0 = len(be.overrides)
    be.addBadFromSelection("F3")
    check("and the box is what 'mark bad' uses", len(be.overrides) == n0 + 1)
    be.undoOverride(len(be.overrides) - 1)
    t_before = be.vm.vp(0).t0
    drag(view, plot_point(root, 0.7), plot_point(root, 0.5), mod=Qt.KeyboardModifier.ShiftModifier)
    pump(app, 0.5)
    check("Shift+drag moves the time on any page", abs(be.vm.vp(0).t0 - t_before) > 1.0, f"t0 {t_before:.1f} -> {be.vm.vp(0).t0:.1f}")
    tabs.setProperty("currentIndex", 1)
    pump(app, 0.2)
    t1 = be.vm.vp(0).t0
    drag(view, plot_point(root, 0.7), plot_point(root, 0.4))
    pump(app, 0.5)
    check("channels page: a plain drag moves the time", abs(be.vm.vp(0).t0 - t1) > 1.0)
    ax = find(root, "timeAxis0")
    t2 = be.vm.vp(0).t0
    drag(view, ax.mapToScene(QPointF(ax.width() * 0.7, ax.height() / 2)), ax.mapToScene(QPointF(ax.width() * 0.4, ax.height() / 2)))
    pump(app, 0.5)
    check("the time axis always moves the time, whatever the page", abs(be.vm.vp(0).t0 - t2) > 1.0)

    be.vm.jump_to(seg.offset + 1200.0, span=120.0)
    be.vm.set_selection(None)
    be.refresh()
    tabs.setProperty("currentIndex", 2)
    pump(app, 0.3)
    h.click(view, find(root, "anaBoxArm"))  # the analysis page boxes once its switch is on
    pump(app, 0.2)
    drag(view, plot_point(root, 0.3), plot_point(root, 0.5))
    ok = pump_until(app, lambda: analysis.data and analysis.data.get("psd") is not None or "psd" in str(analysis.data)[:2000] or (analysis.message and "正在分析" not in analysis.message and be.scope == "timeline" and analysis.data), 60)
    check("analysis page: the box inside ONE record is analysed on the timeline itself (no switching)", be.scope == "timeline" and bool(analysis.data), f"{analysis.message[:80]}")
    be.vm.set_selection(tl.segments[8].end - 20.0, tl.segments[9].offset + 20.0)
    be.selectionChanged.emit()
    analysis._data = {}
    analysis.run()
    check("an analysis across a record boundary is refused with the reason", "跨了记录边界" in be._status, be._status)

    be.vm.jump_to(seg.offset + 1200.0, span=120.0)
    be.vm.set_selection(None)
    be.refresh()
    tabs.setProperty("currentIndex", 3)
    pump(app, 0.3)
    h.click(view, find(root, "armBox"))  # judging: boxing is a switch too
    pump(app, 0.3)
    drag(view, plot_point(root, 0.3), plot_point(root, 0.5))
    pump(app, 2.0)
    drafts = labels.store.store_of(seg.id).state["drafts"]
    mine = [c for c in labels.store.draft_candidates() if labels.store.record_of(c.id) == seg.id and c.meta.get("by") == "tester"]
    check("judging page: a box on the timeline drafts the label right there (in its record)", be.scope == "timeline" and len(mine) >= 1, f"{be.scope} drafts {len(drafts)}")
    for c in mine:
        labels._selected = c.id
        labels.deleteDraft()
    check("(the test draft is removed again)", not [c for c in labels.store.draft_candidates() if c.meta.get("by") == "tester"])
    view.grabWindow().save(str(ROOT / "out/e2e17_2_label_draft.png"))
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed   ({time.time() - t0:.0f} s)")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
