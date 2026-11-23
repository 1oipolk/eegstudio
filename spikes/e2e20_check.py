"""P16 details on the person's test project (23 four-hour EEG records), through the window: the bad list as time spans of all channels, marking bad on some
channels with two clicks, the legend; the "bad" label lane and choosing the lanes; the row-height buttons; on the labels page a doctor mark made a start /
put back to none; the judging page: references | the person's segments, a box and two clicks make final segments, edit and delete, the model and the audit
folded away.

Everything it changes is put back (the decisions on bad stretches are undone, the role of the mark is reset, the segments are deleted).

    .venv/Scripts/python.exe -X utf8 -u spikes/e2e20_check.py [work folder]
"""
import os
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from PyQt6.QtCore import QEvent  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "spikes"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402
import e2e12_check as h  # noqa: E402
from e2e17_check import drag, mouse, plot_point  # noqa: E402

W = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(r"D:/Projects/Motion/Epilepsy/d-example/eegstudio/test")
check, pump, pump_until, find, click = h.check, h.pump, h.pump_until, h.find, h.click
results = h.results
OUT = ROOT / "out"


def shot(view, name):
    OUT.mkdir(exist_ok=True)
    view.grabWindow().save(str(OUT / name))


def tap(view, p):
    mouse(view, QEvent.Type.MouseButtonPress, p, True)
    mouse(view, QEvent.Type.MouseButtonRelease, p, False)


def main():
    t0 = time.time()
    app, view, be, prep, analysis = open_app(str(W / "records"), str(W), size=(1100, 680))
    labels, timeline = view._keep[4], view._keep[7]
    root = view.rootObject()
    pages, tabs = find(root, "pages"), find(root, "tabs")
    for o in (prep, be, labels):
        o.operatorName = "e2e-check"
    pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 600)
    pages.setProperty("currentIndex", 2)
    pump(app, 1.0)
    tl = be.vm.timeline

    # ---------------------------------------------------------------- the bad page
    tabs.setProperty("currentIndex", 0)
    pump(app, 0.5)
    g, per = be.badGroups, be.badList
    check("the bad list is one row per time span of all channels (far fewer rows)", 0 < len(g) < len(per) and any(r["n"] > 1 for r in g),
          f"{len(g)} spans instead of {len(per)} per-channel rows; widest {max(r['n'] for r in g)} channels")
    check("each row says when, how long, which channels and why", all(r["clock"] and r["seconds"] > 0 and r["channels"] for r in g[:20]), f"{g[0]['clock']} {g[0]['seconds']} s {g[0]['channels']} {g[0]['reason']}")
    be.setMode("single")
    be.setStep(0, "S7")
    seg = tl.segments[3]
    be.vm.jump_to(seg.offset + 1500.0, span=60.0)
    be.vm.set_selection(None)
    be.refresh()
    pump(app, 0.4)
    n0 = len(be.overrides)
    click(view, find(root, "badLinesArm"))
    pump(app, 0.2)
    tap(view, plot_point(root, 0.3))
    pump(app, 0.3)
    tap(view, plot_point(root, 0.45))
    pump(app, 0.3)
    sel = be.vm.selection
    check("'标起止': two clicks make the stretch", be.tool == "badlines" and sel is not None and 7.0 < sel[1] - sel[0] < 11.0, f"{sel}")
    find(root, "badTab").setProperty("picked", ["F3", "C3"])  # (what the channel menu's ticks set)
    pump(app, 0.2)
    click(view, find(root, "markBad"))
    pump(app, 0.5)
    mine = be.overrides[n0:]
    check("…and it is marked bad on the chosen channels only", sorted(o.channel for o in mine) == ["C3", "F3"] and all(o.action == "add" for o in mine), f"{[(o.channel, o.action) for o in mine]}")
    row = next((r for r in be.badGroups if r["start"] <= sel[0] + 1e-6 and r["end"] >= sel[1] - 1e-6), None)
    check("the new stretch is a row of the list (2 channels, by hand)", row is not None and row["manual"], f"{row}")
    shot(view, "e2e20_1_bad_page.png")
    for i in range(len(be.overrides) - 1, n0 - 1, -1):
        be.undoOverride(i)
    check("(and undone again)", len(be.overrides) == n0)
    click(view, find(root, "badLinesArm"))

    # ---------------------------------------------------------------- the lanes and the row height
    lanes = [l["id"] for l in be.lanes]
    check("the label lanes start with the bad lane", lanes == ["bad", "doctor", "model", "manual"])
    be.vm.jump_to(seg.offset + 1500.0, span=1800.0)
    be.refresh()
    pump(app, 0.5)
    bl = find(root, "badLane_0")
    check("the bad lane is drawn (where any channel is masked)", bl is not None and len(be.panes) and len(be.vm.render(*be._size()).panes[0].bad_spans) > 0)
    be.setLaneShown("model", False)
    pump(app, 0.3)
    check("a lane can be switched off (更多 ▾ → 标签色带)", [l["id"] for l in be.lanes] == ["bad", "doctor", "manual"] and not any(l["track"] == "model" for l in be.panes[0]["labels"]))
    be.setLaneShown("model", True)
    rh = be.vm.row_px
    click(view, find(root, "rowsTallerBar"))
    pump(app, 0.3)
    taller = be.vm._row_h
    click(view, find(root, "rowsThinnerBar"))
    click(view, find(root, "rowsThinnerBar"))
    pump(app, 0.3)
    check("the toolbar has row-height buttons", taller > 0 and be.vm._row_h < taller, f"{taller:.1f} -> {be.vm._row_h:.1f} px")
    be.vm.set_row_height(rh)

    # ---------------------------------------------------------------- the labels page: start / end / none on a doctor mark
    tabs.setProperty("currentIndex", 4)
    pump(app, 0.5)
    plain = next((r for r in labels.doctorLines if r["role"] == "none" and not labels.store.store_of(r["record"]).mark_view(r["id"].split("|", 1)[1])), None)
    if plain is not None:
        n_table = len(labels.allLabels)
        labels.setMarkRole(plain["id"], "start")
        pump(app, 0.3)
        check("a doctor mark set to 'start' joins the starts / ends below and the waveform", len(labels.allLabels) == n_table + 1 and any(l.id == plain["id"] for l in be.vm.labels),
              f"{plain['text']} {plain['timeText']}")
        labels.setMarkRole(plain["id"], "none")
        pump(app, 0.3)
        check("…and 'none' takes it out again", len(labels.allLabels) == n_table and not labels.store.store_of(plain["record"]).mark_view(plain["id"].split("|", 1)[1]))
    check("the table below holds only the doctor's starts / ends and the model's labels", all(r["source"] == "auto" or r["category"] in ("onset", "end") for r in labels.allLabels), f"{len(labels.allLabels)} rows")
    shot(view, "e2e20_2_labels_page.png")

    # ---------------------------------------------------------------- the judging page
    tabs.setProperty("currentIndex", 3)
    pump(app, 0.5)
    check("the model and the audit are folded away", find(root, "autoToggle") is not None and not find(root, "scanAll").isVisible() and find(root, "acceptButton") is None)
    check("two columns: the references (doctor / model) and the person's segments", find(root, "doctorRefView").isVisible() and find(root, "modelRefView").isVisible() and find(root, "manualView").isVisible() and len(labels.references) == len(
        [r for r in labels.store.all_items()]), f"{len(labels.references)} references, {len(labels.manualSegments)} segments")
    before = {r["id"] for r in labels.manualSegments}
    be.vm.jump_to(seg.offset + 2000.0, span=120.0)
    be.refresh()
    click(view, find(root, "armBox"))
    pump(app, 0.2)
    drag(view, plot_point(root, 0.3), plot_point(root, 0.45))
    pump(app, 0.6)
    new = [r for r in labels.manualSegments if r["id"] not in before]
    check("a box is a final segment at once (in the person's column, selected, its times shown)", len(new) == 1 and new[0]["track"] == "final" and find(root, "segmentEditor").isVisible()
          and find(root, "startField").property("text") == new[0]["startText"], f"{[(r['startText'], r['endText']) for r in new]}")
    find(root, "endField").setProperty("text", labels._clock(new[0]["endT"] + 5.0, True))
    click(view, find(root, "saveBounds"))
    pump(app, 0.3)
    now = next(r for r in labels.manualSegments if r["id"] == new[0]["id"])
    check("its end can be typed and saved", abs(now["endT"] - (new[0]["endT"] + 5.0)) < 0.01, f"{now['endText']}")
    shot(view, "e2e20_3_judging.png")
    click(view, find(root, "deleteSegment"))
    pump(app, 0.4)
    check("'删除这段' deletes it", {r["id"] for r in labels.manualSegments} == before and not find(root, "segmentEditor").isVisible(), labels.message)
    click(view, find(root, "armLines"))
    pump(app, 0.2)
    tap(view, plot_point(root, 0.55))
    pump(app, 0.3)
    mid = [r for r in labels.manualSegments if r["id"] not in before]
    check("lines: the first click is an unfinished segment (start only)", len(mid) == 1 and mid[0]["kind"] == "start" and labels.unfinishedCount >= 1)
    tap(view, plot_point(root, 0.7))
    pump(app, 0.4)
    new = [r for r in labels.manualSegments if r["id"] not in before]
    check("…the second click finishes it: one final segment", len(new) == 1 and new[0]["kind"] == "span" and new[0]["track"] == "final", f"{[(r['kind'], r['startText'], r['endText']) for r in new]}")
    for r in new:
        labels._selected = r["id"]
        labels.deleteSelected()
    pump(app, 0.3)
    check("(the test segments are deleted again)", {r["id"] for r in labels.manualSegments} == before)
    click(view, find(root, "autoToggle"))
    pump(app, 0.3)
    check("'自动判别 ▸' unfolds the model's controls", find(root, "scanAll").isVisible())
    click(view, find(root, "autoToggle"))
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed   ({time.time() - t0:.0f} s)")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
