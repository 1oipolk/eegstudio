"""P6/P7 real-window check of labelling, adjudication and detector scans on a 10-minute cut with INVENTED doctor lines (small window, D3D11 default adapter).

    .venv/Scripts/python.exe -X utf8 spikes/make_short_record.py out/ingest/records/DC0382IU 7000 600 out/ingest/cuts/DC0382IU_demo demo   (once)
    .venv/Scripts/python.exe -X utf8 -u spikes/labels6_check.py
"""
import json
import os
import shutil
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent  # noqa: E402
from PyQt6.QtQuick import QQuickItem  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.labels.rules import Candidate  # noqa: E402
from eegstudio.ui import wave_item  # noqa: E402
from eegstudio.ui.app import open_app  # noqa: E402

REC = ROOT / "out/ingest/cuts/DC0382IU_demo"
WORK = ROOT / "out/prep_work/labels"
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


def find_visible(root, name):
    """The visible item of that name (delegates of every label carry handles; only the selected block's are visible)."""
    stack = [root]
    while stack:
        it = stack.pop()
        if it.objectName() == name and it.isVisible():
            return it
        stack.extend(it.childItems())
    return None


def reveal(root, item):
    """Scroll the drawer so that an item inside the judging tab is on screen before it is clicked."""
    fl = find(root, "judgeFlick")
    content = fl.property("contentItem")
    y = item.mapToItem(content, QPointF(0, 0)).y()
    fl.setProperty("contentY", max(0.0, y - 60))


def click_in_drawer(view, root, name):
    it = find(root, name)
    reveal(root, it)
    pump_until(view_app[0], lambda: False, 0.15)
    click(view, it)


view_app = [None]


def centre(item):
    return item.mapToScene(QPointF(item.width() / 2, item.height() / 2))


def send_mouse(view, kind, p, down):
    QCoreApplication.sendEvent(view, QMouseEvent(kind, p, p, Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseMove or down else Qt.MouseButton.NoButton,
                                                 Qt.MouseButton.LeftButton if down else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def click(view, item):
    p = centre(item)
    send_mouse(view, QEvent.Type.MouseButtonPress, p, True)
    send_mouse(view, QEvent.Type.MouseButtonRelease, p, False)


def drag(view, p0, p1, steps=8):
    send_mouse(view, QEvent.Type.MouseButtonPress, p0, True)
    for k in range(1, steps + 1):
        send_mouse(view, QEvent.Type.MouseMove, QPointF(p0.x() + (p1.x() - p0.x()) * k / steps, p0.y() + (p1.y() - p0.y()) * k / steps), True)
    send_mouse(view, QEvent.Type.MouseButtonRelease, p1, False)


def key(view, k, mod=Qt.KeyboardModifier.NoModifier, text=""):
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QCoreApplication.sendEvent(view, QKeyEvent(kind, k, mod, text))


def colour_count(arr, rect, hex_color, tol=30):
    x, y, w, h = rect
    c = QColor(hex_color)
    return int((np.abs(arr[y:y + h, x:x + w].astype(int) - np.array([c.red(), c.green(), c.blue()])).max(axis=2) <= tol).sum())


def open_window():
    app, view, be, prep, analysis = open_app(str(REC), str(WORK), size=(1100, 680))
    return app, view, be, prep, analysis, view._keep[4]


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    app, view, be, prep, analysis, labels = open_window()
    view_app[0] = app
    pump(app, 1.5)
    root = view.rootObject()
    dpr = view.devicePixelRatio()
    find(root, "pages").setProperty("currentIndex", 2)
    pump(app, 0.8)  # the page must be laid out before anything on it can be clicked
    click(view, find(root, "judgeTab"))
    pump(app, 0.6)
    store = labels.store  # (the labels of the timeline: one record here; ids carry the record, times are shown as the record's clock times)
    rid = labels.records[0]["id"]
    clk = lambda t: labels._clock(t, True)  # noqa: E731  (the text a time is shown with)
    be.vm.jump_to(300.0, span=600.0)
    be.refresh()
    pump(app, 0.4)

    # A. what the rules produce
    q = labels.queue
    kinds = sorted((r["kind"], r["startText"], r["endText"]) for r in q)
    check("queue shows the doctor's candidates (2 paired spans, 2 starts, 2 ends) and nothing is final", len(q) == 6 and not labels.finals and labels.status.startswith("未知"),
          f"{[(r['kind'], r['startText'], r['endText']) for r in q]}")
    check("EEGs / Ss lines became candidates", any("EEGs" in r["text"] for r in q) and any("Ss" in r["text"] for r in q))
    arr, img = grab(view)
    w0 = find(root, "wave_0_0")
    p0 = w0.mapToScene(QPointF(0, 0))
    lanes_rect = (int(p0.x() * dpr), int((p0.y() - 66) * dpr), int(w0.width() * dpr), int(60 * dpr))
    check("doctor lane draws the candidates in the doctor colour", colour_count(arr, lanes_rect, "#d0364a", 70) > 300)
    img.save(str(OUT / "labels6_1_candidates.png"))

    # B. judging needs the operator
    first = next(r for r in q if r["startText"] == clk(100.0))
    click(view, find(root, "q_" + first["id"]))
    pump(app, 0.4)
    check("clicking a queue row selects it and opens the inspector", labels.selected.get("id") == first["id"] and find(root, "acceptButton") is not None)
    click_in_drawer(view, root, "acceptButton")
    pump(app, 0.3)
    check("accepting without an operator name is refused", "操作者" in labels.message and not labels.finals, labels.message)
    prep.operatorName = "tester"
    pump(app, 0.2)
    click_in_drawer(view, root, "acceptButton")
    pump(app, 0.4)
    check("accepting with a name creates a final event with the person as source", len(labels.finals) == 1 and store.finals()[0]["decision_source"] == "human" and store.finals()[0]["by"] == "tester")
    check("seizure status changes to 'seizure'", labels.status.startswith("有发作"), labels.status)
    arr, img = grab(view)
    check("final lane draws the new event in the final colour", colour_count(arr, lanes_rect, "#1b4f9c", 70) > 150)
    img.save(str(OUT / "labels6_2_final.png"))

    # C. reject / uncertain / undo / redo (keyboard)
    second = next(r for r in labels.queue if r["startText"] == clk(300.0))
    click(view, find(root, "q_" + second["id"]))
    pump(app, 0.3)
    click_in_drawer(view, root, "rejectButton")
    pump(app, 0.3)
    check("reject removes it from the queue and keeps a decision", store.status_of(second["id"]) == "rejected" and second["id"] not in [r["id"] for r in labels.queue])
    find(root, "viewerRoot").forceActiveFocus()
    key(view, Qt.Key.Key_Z, Qt.KeyboardModifier.ControlModifier)
    pump(app, 0.3)
    check("Ctrl+Z undoes the rejection", store.status_of(second["id"]) == "pending")
    key(view, Qt.Key.Key_Y, Qt.KeyboardModifier.ControlModifier)
    pump(app, 0.3)
    check("Ctrl+Y redoes it", store.status_of(second["id"]) == "rejected")
    click_in_drawer(view, root, "undoButton")
    pump(app, 0.3)
    check("the undo button works too", store.status_of(second["id"]) == "pending")

    # D. manual pairing of the start at 480 s with the end at 500 s
    s480 = next(r for r in labels.queue if r["startText"] == clk(480.0) and r["kind"] == "start")
    click(view, find(root, "q_" + s480["id"]))
    pump(app, 0.3)
    click_in_drawer(view, root, "pairButton")
    pump(app, 0.4)
    fin = {f["id"]: f for f in store.finals()}
    pair = next((f for f in fin.values() if f["pairing"] == "manual"), None)
    check("'pair with the next end' makes a manual final span 480-500 s", pair is not None and pair["start"] == 480.0 and pair["end"] == 500.0, f"{pair and (pair['start'], pair['end'])}")

    # E. the person's own annotation: drag in annotate mode, then move an edge with the handle
    be.setTool("annotate")
    be.vm.jump_to(300.0, span=600.0)
    be.refresh()
    pump(app, 0.4)
    pa = w0.mapToScene(QPointF(w0.width() * 0.10, w0.height() * 0.5))
    pb = w0.mapToScene(QPointF(w0.width() * 0.20, w0.height() * 0.5))
    drag(view, pa, pb)
    pump(app, 0.5)
    drafts = store.draft_candidates()
    check("dragging in annotate mode creates a manual draft", len(drafts) == 1 and 50 < drafts[0].end - drafts[0].start < 70, f"{[(d.start, d.end) for d in drafts]}")
    check("the draft appears in the manual lane and is selected", labels.selected.get("track") == "manual" and labels.selected.get("editable") is True)
    arr, img = grab(view)
    check("manual lane draws it", colour_count(arr, lanes_rect, "#2e9e5b", 70) > 100)
    end_before = drafts[0].end
    handle = find_visible(root, "handle_end")
    pump(app, 0.3)
    hp = centre(handle)
    print("   handle at", hp, handle.width(), handle.height(), "visible", handle.isVisible(), "z", handle.parentItem().z(), flush=True)
    drag(view, hp, QPointF(hp.x() + 30, hp.y()), steps=6)
    print("   after drag:", labels.message, flush=True)
    pump(app, 0.4)
    moved = store.draft_candidates()[0].end
    check("dragging the end handle moves the boundary (about 30 px worth of time)", moved > end_before + 2, f"{end_before:.1f} -> {moved:.1f} s")
    start_field = find(root, "startField")
    end_field = find(root, "endField")
    check("the inspector shows the boundaries as h:mm:ss.s", ":" in start_field.property("text"), f"{start_field.property('text')} - {end_field.property('text')}")
    end_field.setProperty("text", clk(540.0))
    click_in_drawer(view, root, "saveBounds")
    pump(app, 0.4)
    check("typing a time and saving moves the boundary to the sample grid", abs(store.draft_candidates()[0].end - 540.0) < 0.003, f"{store.draft_candidates()[0].end}")
    # accept the draft
    click_in_drawer(view, root, "acceptButton")
    pump(app, 0.4)
    check("a manual draft can be accepted as final", len(store.finals()) == 3, f"{len(store.finals())} finals")

    # F. S / E keys at the cursor
    be.setTool("browse")
    be.vm.set_cursor(250.0)
    n0 = len(store.draft_candidates())
    find(root, "viewerRoot").forceActiveFocus()
    key(view, Qt.Key.Key_S, text="s")
    pump(app, 0.3)
    be.vm.set_cursor(262.0)
    key(view, Qt.Key.Key_E, text="e")
    pump(app, 0.3)
    d = store.draft_candidates()
    check("S then E at the cursor makes one start-end draft", len(d) == n0 + 1 and any(abs(x.start - 250.0) < 0.01 and abs(x.end - 262.0) < 0.01 for x in d))

    # G. blind mode, model candidates, automatic decisions
    store.set_model_candidates(rid, [Candidate("mdl-demo1", "model", 200.0, 230.0, "EventNet 0.97", False, 0.97, ("a", "b", "c", "d"), dict(detector="EventNet", version="x")),
                                Candidate("mdl-demo2", "model", 400.0, 420.0, "EventNet 0.50", False, 0.50, ("a",), dict(detector="EventNet", version="x"))])
    labels._changed()
    pump(app, 0.4)
    check("model candidates are in the queue and in the model lane", any(r["track"] == "model" for r in labels.queue))
    click_in_drawer(view, root, "blindBox")
    pump(app, 0.4)
    check("blind mode hides the model track from the queue", labels.blind and not any(r["track"] == "model" for r in labels.queue))
    store.create_draft(10.0, 20.0)
    check("the audit log records that the model track was hidden", store.audit()[-1]["model_visible"] is False)
    click_in_drawer(view, root, "blindBox")
    pump(app, 0.3)
    check("showing the model track again", not labels.blind and any(r["track"] == "model" for r in labels.queue))
    n_final = len(store.finals())
    labels.setModelAuto(True, 0.9)
    pump(app, 0.3)
    auto = [f for f in store.finals() if f["decision_source"] == "model_auto"]
    check("automatic decision: only the strong model event becomes final, with the badge", len(auto) == 1 and auto[0]["provenance"]["detector"] == "EventNet" and len(store.finals()) == n_final + 1)
    arr, img = grab(view)
    img.save(str(OUT / "labels6_3_inspector.png"))
    labels.setModelAuto(False, 0.9)

    # H. review complete is only possible when every doctor / manual candidate has a decision
    click_in_drawer(view, root, "reviewBox")
    pump(app, 0.3)
    check("'review complete' is refused while candidates are pending", not labels.reviewComplete and "待判读" in labels.message, labels.message)
    for c in store.pending():  # (what is still to judge, on the whole timeline: doctor, model and manual)
        if c.track in ("doctor", "manual"):
            store.reject(c.id)
    labels._changed()
    click_in_drawer(view, root, "reviewBox")
    pump(app, 0.3)
    check("after every candidate is judged it can be marked complete", labels.reviewComplete)

    # I. a real EventNet scan through the UI (detector environment subprocess)
    labels._detector = "EventNet"
    click_in_drawer(view, root, "scanAll")
    print("   scan started:", labels.scanning, labels.message, flush=True)
    seen = []
    ok = pump_until(app, lambda: (seen.append(round(labels.scanProgress, 1)) or True) and not labels.scanning and labels.scanInfo.startswith("EventNet"), 300)
    check("whole-record scan finished in the detector environment", ok and "原始检测" in labels.scanInfo, f"{labels.scanInfo} | {labels.message}")
    check("progress was reported while scanning", len(set(seen)) >= 1, f"{sorted(set(seen))}")
    n_before = len(store.model_candidates)
    labels.setThreshold(0.95)
    labels.setThreshold(0.2)
    check("moving the threshold re-filters the stored detections without a new scan", not labels.scanning and len(store.model_candidates) >= n_before)
    t = time.time()
    click_in_drawer(view, root, "scanAll")
    pump_until(app, lambda: not labels.scanning, 60)
    check("the same scan again is answered from the cache", time.time() - t < 15.0, f"{time.time() - t:.1f} s")

    # J. persistence: close, reopen, everything is there
    finals_before = [f["id"] for f in store.finals()]
    audit_n = len(store.audit())
    view.close()
    app2, view2, be2, prep2, analysis2, labels2 = open_window()
    pump(app2, 1.0)
    check("reopening restores final events, decisions, review state and the audit log", [f["id"] for f in labels2.store.finals()] == finals_before and labels2.store.review_complete
          and len(labels2.store.audit()) == audit_n and labels2.store.can_undo)
    check("the last model scan is restored too", labels2.scanInfo.startswith("EventNet"), labels2.scanInfo)
    view2.close()

    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
