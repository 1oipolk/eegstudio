"""The viewer as ONE timeline on the person's test project (24 four-hour EEG records, processed): no record scope any more; judging, drafting, lines, undo across
records, jumping to marks of any record, the record list, the detector over every record with its progress, the preprocessing page's switch, the waveform at
sample resolution (continuous, channels aligned), and only seizure starts / ends of the doctor drawn on the waveform.

Nothing is reset: the drafts made here are deleted again (their audit entries stay, as for any action).

    .venv/Scripts/python.exe -X utf8 -u spikes/e2e19_check.py [work folder]
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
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


def centre_record(be):
    vp = be.vm.vp(0)
    seg = be.vm.timeline.locate((vp.t0 + vp.t1) / 2)[0]
    return seg.id if seg else None


def main():
    t0 = time.time()
    app, view, be, prep, analysis = open_app(str(W / "records"), str(W), size=(1100, 680))
    projects, labels, timeline = view._keep[5], view._keep[4], view._keep[7]
    root = view.rootObject()
    pages, tabs = find(root, "pages"), find(root, "tabs")
    prep.operatorName = "e2e-check"
    be._operator = "e2e-check"
    labels.operatorName = "e2e-check"
    ok = pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 600)
    pages.setProperty("currentIndex", 2)
    pump(app, 1.5)
    tl = be.vm.timeline
    n = len(tl.segments)
    want = sum(1 for e in projects.project.entries() if e.record_type in ("eeg_only", "seeg_with_scalp"))
    check("the viewer is one timeline of every record (no record / all-records switch)", ok and n == want and find(root, "scopeRecord") is None and find(root, "scopeTimeline") is None,
          f"{n} of {want} processable records, {tl.total / 3600:.1f} h")
    check("the drawer has five pages: no 调参, no 时间线", find(root, "tunePage") is None and find(root, "timelinePage") is None and find(root, "doctorTab").property("text") == "标签")
    check("the record list of the toolbar lists every record", len(be.recordList) == n and find(root, "recordBox").isVisible(), be.recordList[0]["text"])
    check("the labels of every record are on the labelling page", labels.recordCount == n and len({r["record"] for r in labels.doctorLines}) > 1,
          f"{len(labels.doctorLines)} doctor marks in {len({r['record'] for r in labels.doctorLines})} records")
    cats = {l.category for l in be.vm.labels if l.track == "doctor"}
    listed = {r["category"] for r in labels.doctorLines}
    check("only seizure starts / ends of the doctor are drawn on the waveform; the list has every category", cats <= {"onset", "end"} and len(listed) > len(cats),
          f"drawn {sorted(cats)}, listed {sorted(listed)}")

    # ---------------------------------------------------------------- the record list and dragging across records
    be.setMode("split")
    be.setStep(0, "S0")
    be.setStep(1, "S7")
    be.jumpToRecordIndex(5)
    pump(app, 0.5)
    check("choosing a record in the list goes to its start", be.recordIndex == 5 and centre_record(be) == tl.segments[5].id, f"{centre_record(be)}")
    seg5 = tl.segments[5]
    be.vm.jump_to(seg5.end - 20.0, span=60.0)
    be.refresh()
    pump(app, 0.5)
    tabs.setProperty("currentIndex", 1)  # channels page: a drag moves the time
    pump(app, 0.2)
    drag(view, plot_point(root, 0.9), plot_point(root, 0.1), steps=20)
    pump(app, 0.6)
    check("a drag goes straight on into the next record (and the list follows)", be.recordIndex == 6 and centre_record(be) == tl.segments[6].id, f"centre {centre_record(be)}")

    # ---------------------------------------------------------------- judging directly on the timeline
    rid_a, rid_b = tl.segments[8].id, tl.segments[9].id
    store_a, store_b = labels.store.store_of(rid_a), labels.store.store_of(rid_b)
    before_a, before_b = len(store_a.state["drafts"]), len(store_b.state["drafts"])
    sa = tl.segment(rid_a)
    be.vm.jump_to(sa.offset + 1800.0, span=120.0)
    be.vm.set_selection(None)
    be.refresh()
    tabs.setProperty("currentIndex", 3)
    pump(app, 0.3)
    click(view, find(root, "armBox"))
    pump(app, 0.2)
    mode_before = be.mode
    drag(view, plot_point(root, 0.3), plot_point(root, 0.5))
    pump(app, 0.8)
    check("a box on the timeline drafts a label right there (in the record it falls in; the layout stays)",
          be.scope == "timeline" and len(store_a.state["drafts"]) == before_a + 1 and be.mode == mode_before == "split",
          f"drafts {len(store_a.state['drafts'])} (was {before_a}), mode {be.mode}, msg {labels.message}")
    d1 = labels.selected.get("id", "")
    check("the draft's times are clock times and it belongs to that record", d1.startswith(rid_a + "|") and labels.selected["startText"][:2].isdigit() and ":" in labels.selected["startText"],
          f"{d1} {labels.selected.get('startText')}")
    # a box across the boundary of two records is refused with the reason
    be.vm.jump_to(sa.end, span=120.0)
    be.refresh()
    pump(app, 0.3)
    drag(view, plot_point(root, 0.3), plot_point(root, 0.7))
    pump(app, 0.5)
    check("a box over a record boundary is refused (and says why)", len(store_a.state["drafts"]) == before_a + 1 and len(store_b.state["drafts"]) == before_b and "跨记录" in labels.message, labels.message)
    # start / end lines by two clicks, in the next record
    sb = tl.segment(rid_b)
    be.vm.jump_to(sb.offset + 600.0, span=120.0)
    be.refresh()
    click(view, find(root, "armLines"))
    pump(app, 0.2)
    for fx in (0.3, 0.6):
        p = plot_point(root, fx)
        mouse(view, QEvent.Type.MouseButtonPress, p, True)
        mouse(view, QEvent.Type.MouseButtonRelease, p, False)
        pump(app, 0.4)
    dr = [c for c in store_b.draft_candidates() if c.meta.get("by") == "e2e-check"]
    check("two clicks in the lines mode: a start line then an end line, in that record", len(store_b.state["drafts"]) == before_b + 1 and dr and dr[-1].start is not None and dr[-1].end is not None
          and dr[-1].end > dr[-1].start, f"{[(c.start, c.end) for c in dr[-1:]]}")
    shot(view, "e2e19_1_drafts_on_the_timeline.png")
    # undo across records: the last actions first (the line pair in B: the start line, then its end), then the box in A
    labels.undo()
    labels.undo()
    check("undo goes back across records, latest first", len(store_b.state["drafts"]) == before_b and len(store_a.state["drafts"]) == before_a + 1, labels.message)
    labels.undo()
    check("…and then the draft of the other record", len(store_a.state["drafts"]) == before_a, labels.message)

    # ---------------------------------------------------------------- jumping to a mark of any record from the list
    tabs.setProperty("currentIndex", 4)
    pump(app, 0.3)
    far = next((r for r in reversed(labels.doctorLines) if r["record"] != centre_record(be)), None)
    if far is not None:
        labels.jumpToLine(far["id"])
        pump(app, 0.5)
        check("a click on a mark of another record goes there on the timeline (nothing to enter)", be.scope == "timeline" and centre_record(be) == far["record"] and abs(be.vm.cursor - far["time"]) < 1e-6,
              f"{far['record']} {far['timeText']} {far['text'][:20]}")
        shot(view, "e2e19_6_labels_page.png")
    # an analysis across a record boundary is refused, inside one record it runs
    tabs.setProperty("currentIndex", 2)
    be.vm.set_selection(sa.end - 10.0, sb.offset + 10.0)
    be.selectionChanged.emit()
    analysis.run()
    check("an analysis over a record boundary says why it cannot", "跨了记录边界" in be._status, be._status)

    # ---------------------------------------------------------------- the waveform at sample resolution
    be.setMode("single")
    be.setStep(0, "S0")
    be.vm.jump_to(sa.offset + 1000.0, span=0.001)  # the closest zoom: 16 samples
    be.vm.set_selection(None)
    be.refresh()
    pump(app, 0.8)
    v = be._pane_info and be.vm.render(*be._size()).panes[0].layers[0]["vertices"]
    y_hi, y_lo = v[:, 1:-1:2, 1], v[:, 2:-1:2, 1]
    thick = y_lo - y_hi
    joined = np.all(np.maximum(y_hi[:, 1:], y_hi[:, :-1]) <= np.minimum(y_lo[:, 1:], y_lo[:, :-1]) + 1e-3)
    check("zoomed in to the samples the traces are continuous and never thinner than 1 px", float(thick.min()) >= 0.999 and bool(joined), f"min thickness {thick.min():.2f} px over {v.shape[1]} vertices")
    shot(view, "e2e19_2_sample_zoom.png")
    be.vm.jump_to(sa.offset + 1000.0, span=0.2)
    be.refresh()
    pump(app, 0.5)
    shot(view, "e2e19_3_sample_zoom_02s.png")

    # ---------------------------------------------------------------- the detector over every record
    tabs.setProperty("currentIndex", 3)
    pump(app, 0.3)
    t = time.time()
    labels.startScan("all")
    pump(app, 1.0)
    check("a scan of every record starts, with a progress bar in the toolbar", labels.scanning and find(root, "scanBar").isVisible(), labels.scanLabel)
    pages.setProperty("currentIndex", 1)
    pump(app, 1.0)
    check("…and on the preprocessing page", find(root, "prepScanBar").isVisible() or not labels.scanning, labels.scanLabel)
    pump_until(app, lambda: not labels.scanning, 1800)
    secs = time.time() - t
    pages.setProperty("currentIndex", 2)
    pump(app, 1.0)
    check("every record was scanned; the candidates are in the automatic column and on the waveform", labels.scannedRecords == n and len(labels.autoLines) > 0
          and any(l.track == "model" for l in be.vm.labels), f"{secs:.0f} s; {labels.scanInfo}; {labels.message[:120]}")
    print(f"   detector over {n} records: {secs:.0f} s")
    if labels.autoLines:
        a = labels.autoLines[len(labels.autoLines) // 2]
        labels.jumpToMark(a["id"])
        pump(app, 0.4)
        check("a click on an automatic label jumps to it on the timeline", centre_record(be) == a["record"] and labels.selected.get("id") == a["id"], f"{a['record']} {a['timeText']}")
        be.setMode("single")
        be.setStep(0, "S7")
        be.vm.jump_to(a["time"] + 30, span=300.0)
        be.refresh()
        pump(app, 1.0)
        shot(view, "e2e19_4_auto_label.png")

    # ---------------------------------------------------------------- the preprocessing page's switch
    was = prep.autoDetect
    pages.setProperty("currentIndex", 1)
    pump(app, 0.5)
    box = find(root, "autoDetectBox")
    click(view, box)
    pump(app, 0.3)
    p = W / "group" / "detect.json"
    check("the preprocessing page switches the scan after a run on and keeps it with the work folder", prep.autoDetect != was and p.exists() and json.loads(p.read_text(encoding="utf-8"))["auto"] == prep.autoDetect)
    prep.setAutoDetect(was)
    check("(and back as it was)", prep.autoDetect == was)
    shot(view, "e2e19_5_prep_page.png")
    pages.setProperty("currentIndex", 2)
    pump(app, 0.3)
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed   ({time.time() - t0:.0f} s)")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
