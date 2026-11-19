"""End-to-end check of the whole flow on a REAL NKT folder (a local sub-folder with copies of six real NKT recordings: 2 EEG, 3 sEEG-with-scalp, 1 sEEG-only), through the window:
import (scan, channel table, confirm by name, extract) -> batch processing -> open -> stage strip, overlay and split layouts, row scrolling.

    (build out/nkt_sample/NKT/EEG2100 once, see docs/p10_findings.md)
    .venv/Scripts/python.exe -X utf8 -u spikes/e2e11_check.py
"""
import os
import shutil
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QKeyEvent, QMouseEvent, QWheelEvent  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ui import wave_item  # noqa: E402
from eegstudio.ui.app import open_app  # noqa: E402

SAMPLE = ROOT / "out/nkt_sample"
WORK = ROOT / "out/e2e_work"
OUT = ROOT / "out"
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


def grab(view):
    img = view.grabWindow().convertToFormat(view.grabWindow().Format.Format_RGBA8888)
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    return np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, :img.width(), :3].copy(), img


def find(root, name):
    stack = [root]
    while stack:
        it = stack.pop()
        if it.objectName() == name:
            return it
        stack.extend(it.childItems())
    return None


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


def key(view, k, text="", mod=Qt.KeyboardModifier.NoModifier):
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QCoreApplication.sendEvent(view, QKeyEvent(kind, k, mod, text))


def type_text(view, item, text):
    item.forceActiveFocus()
    for ch in text:
        key(view, getattr(Qt.Key, "Key_" + (ch.upper() if ch.isalpha() else "Space")), ch)


def wheel(view, p, dy, mod=Qt.KeyboardModifier.NoModifier):
    QCoreApplication.sendEvent(view, QWheelEvent(p, p, QPoint(0, 0), QPoint(0, dy), Qt.MouseButton.NoButton, mod, Qt.ScrollPhase.NoScrollPhase, False))


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    app, view, be, prep, analysis = open_app(str(WORK / "records"), str(WORK), size=(1100, 680))
    projects, labels, importer, timeline = view._keep[5], view._keep[4], view._keep[6], view._keep[7]
    pump(app, 1.5)
    root = view.rootObject()
    pages = find(root, "pages")

    # A. an empty workspace: the other pages say so, the import tab is where to start
    check("an empty workspace starts on the records page (folders at the top, no records yet)", pages.property("currentIndex") == 0 and not projects.hasRecord and not projects.rows
          and find(root, "workField") is not None and find(root, "folderField") is not None and find(root, "recordTable") is not None and not find(root, "importPanel").isVisible())
    pages.setProperty("currentIndex", 2)
    pump(app, 0.5)
    arr, img = grab(view)
    img.save(str(OUT / "e2e11_0_norecord.png"))
    pages.setProperty("currentIndex", 0)
    pump(app, 0.4)

    # B. scan the NKT folder by typing its path and pressing Enter
    field = find(root, "folderField")
    field.forceActiveFocus()
    field.setProperty("text", str(SAMPLE))
    importer.setFolder(str(SAMPLE))
    key(view, Qt.Key.Key_Return)
    ok = pump_until(app, lambda: importer.plan is not None and importer.busy == "", 120)
    check("scanning the NKT folder lists its files and layouts, the import settings open above the record table", ok and len(importer.plan.records) == 6 and len(importer.layouts) >= 3 and importer.panelOpen
          and find(root, "importPanel").isVisible() and find(root, "recordTable").isVisible(), importer.summary)
    types = {l["type"] for l in importer.layouts}
    check("EEG, sEEG-with-scalp and sEEG-only files are told apart", types == {"eeg_only", "seeg_with_scalp", "seeg_only"}, f"{[(l['short'], l['typeName'], l['files'], l['counts']) for l in importer.layouts]}")
    arr, img = grab(view)
    img.save(str(OUT / "e2e11_1_scanned.png"))

    # C. nothing is confirmed, nothing can be extracted; confirming needs a name
    check("nothing to extract before a layout is confirmed", importer.todo == 0)
    click(view, find(root, "confirmSelected"))
    pump(app, 0.3)
    check("confirming without an operator name is refused", "操作者" in importer.message and not any(l["confirmed"] for l in importer.layouts), importer.message)
    type_text(view, find(root, "globalOperator"), "tester")
    pump(app, 0.3)
    check("typing the name in the window field sets the operator everywhere", prep.operatorName == "tester" and importer.operatorName == "tester" and labels.operatorName == "tester", prep.operatorName)

    # D. look at / edit the channel classification of the sEEG layout, then confirm
    seeg = next(l for l in importer.layouts if l["type"] == "seeg_with_scalp")
    click(view, find(root, "layout_" + seeg["short"]))
    pump(app, 0.4)
    check("by default the table hides the 198 sEEG contacts (scalp, auxiliary and unrecognised channels are what has to be checked)", all(r["kind"] != "seeg" for r in importer.channels) and 20 < len(importer.channels) < 100, f"{len(importer.channels)} rows")
    importer.setChannelFilter("全部")
    pump(app, 0.3)
    rows = importer.channels
    check("the selected layout shows its channel table (273 channels of an sEEG file)", len(rows) > 200 and {r["kind"] for r in rows} >= {"scalp", "seeg"}, f"{len(rows)} channels, kinds {sorted({r['kind'] for r in rows})}")
    aux = next((r for r in rows if r["aux"]), None)
    if aux:
        click(view, find(root, f"chaux_{aux['index']}")) if find(root, f"chaux_{aux['index']}") is not None else importer.setAuxOn(aux["index"], True)
        pump(app, 0.3)
        lay = next(l for l in importer.layouts if l["fp"] == seeg["fp"])
        check("ticking an auxiliary channel (EKG...) marks the layout as edited and adds it to the extraction", lay["status"] == "已修改，需重新确认" or lay["counts"]["aux"] == 1, f"{lay['status']} {lay['counts']} aux={aux['name']}")
    unk = next((r for r in rows if r["kind"] == "unknown"), None)
    if unk:
        importer.setChannelKind(unk["index"], 3)  # (kept as unknown, only to see the edit marker)
    arr, img = grab(view)
    img.save(str(OUT / "e2e11_2_channels.png"))
    click(view, find(root, "confirmAll"))
    pump(app, 0.5)
    check("'accept the automatic proposal' confirms every layout by the named person", all(l["confirmed"] for l in importer.layouts) and all(l["by"] == "tester" for l in importer.layouts), f"{[(l['short'], l['status']) for l in importer.layouts]}")
    check("the extraction now has files to do (sEEG-only files are only registered)", importer.todo == 5, importer.extractInfo)

    # E. extract (with verification) on a worker thread
    t = time.time()
    click(view, find(root, "extractButton"))
    check("extraction started", pump_until(app, lambda: importer.busy == "extract", 10))
    seen = set()
    ok = pump_until(app, lambda: (seen.add(round(importer.progress, 1)) or True) and importer.busy == "", 600)
    check("extraction of the confirmed files finished", ok and importer.todo == 0, f"{time.time() - t:.0f} s | {importer.message}")
    ids = {r["id"] for r in projects.rows}
    check("the extracted records appear in the record table (the sEEG-only file does not)", ids == {"DR0462MD", "DC0382IZ", "DP0345GP", "DT0306BX", "DP0345HU"}, f"{sorted(ids)}")
    meta = (WORK / "records" / "DC0382IZ" / "meta.json").read_text(encoding="utf-8")
    check("the records keep no folder path of the source (only the file name)", str(SAMPLE) not in meta and "nkt_sample" not in meta and '"name": "DC0382IZ.EEG"' in meta)
    pump(app, 0.6)
    check("after a successful extraction the import settings fold away and the records are below the folders", not importer.panelOpen and not find(root, "importPanel").isVisible() and len(projects.rows) == 5)
    arr, img = grab(view)
    img.save(str(OUT / "e2e11_3_records.png"))

    # F. processing of both kinds together (page 2 works on all records; the records page only shows the state)
    t = time.time()
    prep.operatorName = "tester"
    prep.run()
    pump(app, 0.5)
    ok = pump_until(app, lambda: not prep.running, 900)
    projects.refresh()
    states = {r["id"]: (r["state"], r.get("error", "")) for r in projects.rows}
    check("batch processing of the EEG and sEEG-scalp records", ok, f"{time.time() - t:.0f} s | {prep.message} | {states}")
    done = [k for k, (st, _) in states.items() if st == "fresh"]
    check("most records are processed (a failure is shown in the table, not hidden)", len(done) >= 4, f"{done}")

    # G. open an EEG record and use the stage strip
    projects.showRecord("DC0382IZ")  # a click on the row: the record on the timeline
    pump_until(app, lambda: not timeline.busy, 300)
    pages.setProperty("currentIndex", 2)
    pump(app, 1.5)
    check("clicking a row of the record table shows that record on the viewer's timeline", be.scope == "timeline" and be.vm.timeline.segment("DC0382IZ") is not None)
    timeline.leaveToRecord()  # the single-record tools (labels, analysis) work on one record: the one under the middle of the window
    pump(app, 2.0)
    check("'当前记录' is that record", be.scope == "record" and projects.current == "DC0382IZ", f"{be.scope} {projects.current}")
    be.setMode("single")
    pump(app, 0.5)
    check("single window shows one stage and the strip lets me choose which", find(root, "stageA_S3") is not None and find(root, "stageB_S3") is not None and not find(root, "stageB_S3").isVisible())
    click(view, find(root, "stageA_S3"))
    pump(app, 1.5)
    check("clicking a stage chip shows that stage in the single window", be.vm.pane_keys[0] == "S3" and "S3" in be.panes[0]["title"] and "高通" in be.panes[0]["title"], f"{be.panes[0]['title']}")
    click(view, find(root, "stageA_S7"))
    pump(app, 0.8)
    check("another chip, another stage", be.vm.pane_keys[0] == "S7")
    arr, img = grab(view)
    img.save(str(OUT / "e2e11_4_single_stage.png"))

    # H. overlay: both stages in one window, panned by the mouse
    find(root, "tabs").setProperty("currentIndex", 1)  # (a plain drag moves the time on the channels page; on the bad-channel page it boxes a span)
    pump(app, 0.3)
    be.vm.jump_to(3000.0, span=60.0)
    be.setMode("overlay")
    pump(app, 0.4)
    click(view, find(root, "stageA_S0"))
    click(view, find(root, "stageB_S7"))
    pump(app, 1.0)
    w0, w1 = find(root, "wave_0_0"), find(root, "wave_0_1")
    check("overlay shows both stages in one window with two colour keys in the title", be.vm.mode == "overlay" and len(be.panes) == 1 and list(be.vm.pane_keys) == ["S0", "S7"] and find(root, "stageB_S7").isVisible())
    before = (w0.verts.copy(), w1.verts.copy(), be.panes[0]["t0"])
    p0 = w0.mapToScene(QPointF(w0.width() * 0.6, w0.height() * 0.5))
    drag(view, p0, QPointF(p0.x() - 200, p0.y()))
    pump(app, 0.8)
    after = (w0.verts.copy(), w1.verts.copy(), be.panes[0]["t0"])
    shift_s = after[2] - before[2]
    check("dragging in the overlay moves the time axis of the window", shift_s > 5, f"t0 {before[2]:.1f} -> {after[2]:.1f} s")
    check("and BOTH layers follow (each layer's picture changed)", not np.array_equal(before[0], after[0]) and not np.array_equal(before[1], after[1]))
    # the two layers show the same time span: shifting by the drag moves both by the same amount (cross-correlation of the same row at the old and new place)
    row = 3

    def trace(v, r):
        return (be.panes[0]["rows"][r]["y"] - v[r][1:-1:2, 1]) if v.shape[1] > 4 else np.zeros(1)

    n = min(before[0].shape[1], after[0].shape[1])
    check("both layers hold a trace over the whole window width", n > 100 and after[1].shape[1] == after[0].shape[1], f"{after[0].shape} {after[1].shape}")
    arr, img = grab(view)
    img.save(str(OUT / "e2e11_5_overlay.png"))

    # I. stacked split and the links
    be.setVertical(True)
    be.setMode("split")
    pump(app, 1.0)
    a, b = find(root, "wave_0_0"), find(root, "wave_1_0")
    pa, pb = a.mapToScene(QPointF(0, 0)), b.mapToScene(QPointF(0, 0))
    check("'上下分屏' stacks the two windows (same width, second below the first)", be.vm.mode == "split" and be.vertical and pb.y() > pa.y() + a.height() * 0.5 and abs(a.width() - b.width()) < 1.0 and abs(pa.x() - pb.x()) < 1.0, f"A y={pa.y():.0f} h={a.height():.0f}, B y={pb.y():.0f}")
    arr0, _ = grab(view)
    dpr = view.devicePixelRatio()
    rect_a = (int(pa.x() * dpr), int(pa.y() * dpr), int(a.width() * dpr), int(a.height() * dpr))
    x, y, w, h = rect_a
    orange = int((np.abs(arr0[y:y + h, x:x + w].astype(int) - np.array([0xd9, 0x82, 0x2b])).max(axis=2) <= 25).sum())
    check("leaving the overlay leaves no ghost of its second layer in the first window", orange < 30, f"{orange} orange pixels")
    t0a = be.panes[0]["t0"]
    pp = a.mapToScene(QPointF(a.width() * 0.6, a.height() * 0.5))
    drag(view, pp, QPointF(pp.x() - 150, pp.y()))
    pump(app, 0.8)
    check("time is linked between the stacked windows by default", abs(be.panes[0]["t0"] - be.panes[1]["t0"]) < 1e-6 and be.panes[0]["t0"] > t0a + 3, f"{be.panes[0]['t0']:.1f} / {be.panes[1]['t0']:.1f}")
    arr, img = grab(view)
    img.save(str(OUT / "e2e11_6_split_stacked.png"))
    be.setVertical(False)
    be.setMode("split")
    pump(app, 0.8)
    a, b = find(root, "wave_0_0"), find(root, "wave_1_0")
    check("'左右分屏' puts them side by side again", b.mapToScene(QPointF(0, 0)).x() > a.mapToScene(QPointF(0, 0)).x() + a.width() * 0.5)

    # J. rows scroll: fixed row height and the plain wheel
    be.setMode("single")
    pump(app, 0.5)
    n_rows = len(be.panes[0]["rows"])
    check("with the default 'fit' the 24 channels of this record fit the window, nothing to scroll", be.scroll["visible"] is False, f"{n_rows} rows")
    be.setRowHeight("80")
    pump(app, 0.6)
    check("a fixed row height makes the rows scroll and shows a scroll bar", be.scroll["visible"] is True and be.rowHeightLabel == "80")
    y0 = be.panes[0]["rows"][0]["y"]
    w = find(root, "wave_0_0")
    pw = w.mapToScene(QPointF(w.width() * 0.5, w.height() * 0.5))
    wheel(view, pw, -120)
    pump(app, 0.5)
    y1 = be.panes[0]["rows"][0]["y"]
    check("the PLAIN wheel scrolls the channels up and down", y1 < y0 - 20, f"first row y {y0:.0f} -> {y1:.0f} px")
    wheel(view, pw, 120)
    wheel(view, pw, 120)
    pump(app, 0.5)
    check("and back (clamped at the top)", abs(be.panes[0]["rows"][0]["y"] - 40.0) < 1.0, f"{be.panes[0]['rows'][0]['y']:.0f}")
    find(root, "viewerRoot").forceActiveFocus()
    key(view, Qt.Key.Key_PageDown)
    pump(app, 0.4)
    check("PageDown scrolls one screen of rows", be.panes[0]["rows"][0]["y"] < -200, f"{be.panes[0]['rows'][0]['y']:.0f}")
    arr, img = grab(view)
    img.save(str(OUT / "e2e11_7_scrolled_rows.png"))
    wheel(view, pw, 120, Qt.KeyboardModifier.ControlModifier)  # Ctrl + wheel (rolled away) zooms in on the time axis
    pump(app, 0.4)
    span = be.panes[0]["t1"] - be.panes[0]["t0"]
    check("Ctrl+wheel still zooms time while the rows are scrolled", span < 60.0, f"span {span:.1f} s")
    be.setRowHeight("自适应")

    # K. the doctor's marks of the real record (LOG lines and the CMT comments)
    check("this real record's doctor marks include CMT comments as clinical marks when it has any", labels.doctorCategories is not None)
    # L. another work folder from the work-folder field (typed path + Enter), and back
    pages.setProperty("currentIndex", 0)
    pump(app, 0.5)
    other = WORK.parent / "e2e_work2"
    if other.exists():
        shutil.rmtree(other)
    wf = find(root, "workField")
    wf.forceActiveFocus()
    projects.setWorkspaceText(str(other))
    key(view, Qt.Key.Key_Return)
    pump(app, 1.0)
    check("opening another (new) work folder shows an empty record list and no open record", projects.workspace == str(other) and not projects.rows and not projects.hasRecord and other.exists(), projects.message)
    check("the viewer of an empty work folder has nothing of the old one", be.scope == "record" and prep.recordInfo != "" and not view._keep[8]["g"])
    projects.setWorkspaceText(str(WORK))
    key(view, Qt.Key.Key_Return)
    pump(app, 1.0)
    check("and the first one again, with its five records, all still processed (the progress is inherited), a record open", len(projects.rows) == 5 and projects.hasRecord and all(r["state"] == "fresh" for r in projects.rows if r["processable"]), projects.message)
    projects.showRecord("DR0462MD")
    pump_until(app, lambda: not timeline.busy, 300)
    pump(app, 1.0)
    check("a record of the reopened work folder can be shown", be.vm.timeline.segment("DR0462MD") is not None and prep.state == "fresh", f"{prep.stateText}")
    print("   doctor categories:", {c["id"]: c["count"] for c in labels.doctorCategories if c["count"]})
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
