"""P17 on the person's test project, through the window: the graphics adapter (detected; the choice on the records page), "更多" unfolding under the toolbar,
the analysis page's box / start-end switches, adjusting a bad stretch that was found (handles, typed times, saved as decisions), and the export page (EDF+ /
NPZ with the labels). Everything it changes in the project is put back; the export goes to out/e2e21_export.

    .venv/Scripts/python.exe -X utf8 -u spikes/e2e21_check.py [work folder]
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

from PyQt6.QtCore import QEvent, QPointF  # noqa: E402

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
    view.grabWindow().save(str(OUT / name))


def tap(view, p):
    mouse(view, QEvent.Type.MouseButtonPress, p, True)
    mouse(view, QEvent.Type.MouseButtonRelease, p, False)


def main():
    t0 = time.time()
    app, view, be, prep, analysis = open_app(str(W / "records"), str(W), size=(1100, 680))
    keep = view._keep
    labels, timeline, gpu, exporter = keep[4], keep[7], keep[9], keep[10]
    root = view.rootObject()
    pages, tabs = find(root, "pages"), find(root, "tabs")
    for o in (prep, be, labels):
        o.operatorName = "e2e-check"
    pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 600)

    # ---------------------------------------------------------------- the graphics adapter
    pages.setProperty("currentIndex", 0)
    pump(app, 0.5)
    info = keep[9]._info
    chosen = info.get("chosen")
    check("the graphics adapters are detected and one is chosen before the window (auto: the discrete GPU)", chosen is not None and len(info["adapters"]) >= 1
          and os.environ.get("QT_D3D_ADAPTER_INDEX") == str(chosen["index"]), f"{chosen and chosen['text']} by {info['by']}; all: {[a['text'] for a in info['adapters']]}")
    check("the records page shows it and offers the choice", find(root, "gpuCurrent") is not None and "现在" in find(root, "gpuCurrent").property("text") and len(gpu.choices) >= 2,
          find(root, "gpuCurrent").property("text"))
    shot(view, "e2e21_1_records_gpu.png")

    # ---------------------------------------------------------------- "更多" unfolds under the toolbar
    pages.setProperty("currentIndex", 2)
    pump(app, 1.0)
    more = find(root, "moreMenu")
    y_wave = find(root, "wave_0_0").mapToScene(QPointF(0, 0)).y()
    click(view, find(root, "moreButton"))
    pump(app, 0.5)
    y_wave2 = find(root, "wave_0_0").mapToScene(QPointF(0, 0)).y()
    check("'更多' unfolds a row under the toolbar (the waveform moves down; no floating page)", more.isVisible() and more.mapToScene(QPointF(0, 0)).y() < 140 and y_wave2 > y_wave + 10,
          f"row at y {more.mapToScene(QPointF(0, 0)).y():.0f}, waveform {y_wave:.0f} -> {y_wave2:.0f}")
    shot(view, "e2e21_2_more_row.png")
    click(view, find(root, "moreButton"))
    pump(app, 0.3)

    # ---------------------------------------------------------------- the analysis page: box or start / end
    tl = be.vm.timeline
    seg = tl.segments[5]
    be.setMode("single")
    be.setStep(0, "S7")
    be.vm.jump_to(seg.offset + 3000.0, span=60.0)
    be.vm.set_selection(None)
    be.refresh()
    tabs.setProperty("currentIndex", 2)
    pump(app, 0.4)
    t_before = be.vm.vp(0).t0
    drag(view, plot_point(root, 0.7), plot_point(root, 0.4))
    pump(app, 0.4)
    check("analysis page: a drag moves the time until a way of choosing is switched on", be.tool == "browse" and abs(be.vm.vp(0).t0 - t_before) > 1.0)
    click(view, find(root, "anaLinesArm"))
    pump(app, 0.2)
    analysis._data = {}
    tap(view, plot_point(root, 0.3))
    pump(app, 0.3)
    tap(view, plot_point(root, 0.6))
    ok = pump_until(app, lambda: bool(analysis.data) and not analysis.busy, 60)
    check("'标起止': two clicks choose the span and it is analysed", ok and be.vm.selection is not None and analysis.data.get("sides"), f"{analysis.message[:80]}")
    click(view, find(root, "anaBoxArm"))
    pump(app, 0.2)
    analysis._data = {}
    drag(view, plot_point(root, 0.2), plot_point(root, 0.5))
    ok = pump_until(app, lambda: bool(analysis.data) and not analysis.busy, 60)
    check("'框选': a box is analysed", ok and be.tool == "analysis", analysis.message[:80])
    shot(view, "e2e21_3_analysis.png")

    # ---------------------------------------------------------------- adjusting a bad stretch that was found
    tabs.setProperty("currentIndex", 0)
    be.setStep(0, "S1")
    pump(app, 0.4)
    n0 = len(be.overrides)
    g = next(r for r in be.badGroups if r["seconds"] >= 3 and r["n"] >= 2)
    be.selectBadGroup(g["id"])
    pump(app, 0.5)
    check("selecting a bad stretch shows it with two handles and its times", find(root, "badEditor").isVisible() and find(root, "selHandle_start").isVisible()
          and be.editingBad["startText"] == g["clock"], f"{be.editingBad.get('startText')} ({g['n']} channels)")
    hs = find(root, "selHandle_end")
    p = hs.mapToScene(QPointF(3, hs.height() / 2))
    before = be.vm.selection
    drag(view, p, QPointF(p.x() + 40, p.y()), steps=6)
    pump(app, 0.4)
    after = be.vm.selection
    check("dragging the end handle moves the end (the start stays)", after[1] > before[1] + 0.5 and abs(after[0] - before[0]) < 1e-6, f"{before} -> {after}")
    find(root, "badStartField").setProperty("text", be._clock(before[0] - 1.0))
    click(view, find(root, "saveBadAdjust"))
    pump(app, 0.5)
    new = be.overrides[n0:]
    check("saving makes it decisions of the person: the old masks taken back, the same channels bad over the new span",
          len(new) == 2 * g["n"] and sum(o.action == "add" for o in new) == g["n"] and all(abs(o.start - (before[0] - 1.0)) < 0.05 for o in new if o.action == "add"),
          f"{len(new)} decisions; {be._status[:60]}")
    shot(view, "e2e21_4_bad_adjusted.png")
    for i in range(len(be.overrides) - 1, n0 - 1, -1):
        be.undoOverride(i)
    check("(and undone again)", len(be.overrides) == n0)

    # ---------------------------------------------------------------- the export page
    pages.setProperty("currentIndex", 3)
    pump(app, 1.0)
    rows = exporter.rows
    check("the export page lists the records with their state", len(rows) == len(tl.segments) and all(r["canExport"] for r in rows), f"{len(rows)} records")
    out = OUT / "e2e21_export"
    exporter.setFolder(str(out))
    exporter.pickAll(False)
    for r in rows[:2]:
        exporter.setPicked(r["id"], True)
    click(view, find(root, "fmtEdf"))
    t = time.time()
    click(view, find(root, "exportButton"))
    ok = pump_until(app, lambda: not exporter.busy, 600)
    secs = time.time() - t
    summary = json.loads((out / "export.json").read_text(encoding="utf-8")) if (out / "export.json").exists() else {}
    check("EDF+: one file per record, labels.csv and export.json", ok and [r["id"] for r in summary.get("records", [])] == [r["id"] for r in rows[:2]]
          and all((out / f"{r['id']}.edf").exists() for r in rows[:2]) and (out / "labels.csv").exists(), f"{secs:.1f} s; {exporter.message[:100]}")
    from eegstudio.io_edf import read_edf
    e = read_edf(out / f"{rows[0]['id']}.edf")
    check("the EDF+ file reads back: 19 channels at the output rate, the record's start, its labels as annotations", len(e.labels) == 19 and e.fs[0] == summary["records"][0]["fs"]
          and e.start.strftime("%Y-%m-%dT%H:%M:%S") == summary["records"][0]["start_local"][:19], f"{len(e.annotations)} annotations: {e.annotations[:3]}")
    click(view, find(root, "fmtNpz"))
    exporter.setFolder(str(OUT / "e2e21_export_npz"))
    exporter.pickAll(False)
    exporter.setPicked(rows[0]["id"], True)
    exporter.run()
    ok = pump_until(app, lambda: not exporter.busy, 600)
    check("NPZ too", ok and (OUT / "e2e21_export_npz" / f"{rows[0]['id']}.npz").exists(), exporter.message[:100])
    shot(view, "e2e21_5_export.png")
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed   ({time.time() - t0:.0f} s)")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
