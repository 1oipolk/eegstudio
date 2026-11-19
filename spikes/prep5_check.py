"""P5 real-window check of the two-page application on a 10-minute cut of a real record (small window, D3D11 default adapter, closes itself).

    .venv/Scripts/python.exe -X utf8 -I spikes/prep5_check.py        (run spikes/make_short_record.py first)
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
from PyQt6.QtGui import QKeyEvent, QMouseEvent  # noqa: E402
from PyQt6.QtQuick import QQuickItem  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ui import wave_item  # noqa: E402
from eegstudio.ui.app import open_app  # noqa: E402

REC = ROOT / "out/ingest/cuts/DC0382IU_10min"
WORK = ROOT / "out/prep_work/cut"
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
    """The VISIBLE item of this name (the step palette exists twice: on page 2 and in the viewer drawer); any one if none is visible."""
    stack, hits = [root], []
    while stack:
        it = stack.pop()
        if it.objectName() == name:
            hits.append(it)
        stack.extend(it.childItems())
    return next((h for h in hits if h.isVisible()), hits[0] if hits else None)


def click(view, item):
    p = item.mapToScene(QPointF(item.width() / 2, item.height() / 2))
    for kind, down in ((QEvent.Type.MouseButtonPress, True), (QEvent.Type.MouseButtonRelease, False)):
        QCoreApplication.sendEvent(view, QMouseEvent(kind, p, p, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton if down else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def key(view, k):
    for kind in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        QCoreApplication.sendEvent(view, QKeyEvent(kind, k, Qt.KeyboardModifier.NoModifier))


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    app, view, be, prep, analysis = open_app(str(REC), str(WORK), size=(1100, 680))
    pump(app, 1.5)
    root = view.rootObject()
    dpr = view.devicePixelRatio()
    check("raw viewer state exists before any processing", list(be.vm.sources) == ["S0"] and prep.state == "none")
    cards = prep.cards
    check("seven step cards, key parameters visible and advanced folded", [c["name"] for c in cards] == ["qc_mask", "repair", "hp_notch", "asr", "reref", "lp_decimate", "residual"]
          and all(len(c["key"]) >= 1 for c in cards[:6]) and len(cards[0]["advanced"]) >= 5, f"{[(c['name'], len(c['key']), len(c['advanced'])) for c in cards]}")
    arr, img = grab(view)
    img.save(str(OUT / "prep5_1_page.png"))
    check("the page shows the first card with its key parameters", find(root, "cardTitle") is not None and find(root, "param_quality.abs_max_uv") is not None)

    # A. select the low-pass card with the mouse and type an invalid value into the real text field
    click(view, find(root, "step_lp_decimate"))
    pump(app, 0.4)
    tf = find(root, "param_processing.lowpass_pass_hz")
    check("clicking a step shows its card", tf is not None and find(root, "param_quality.abs_max_uv") is None)
    tf.forceActiveFocus()
    tf.setProperty("text", "150")
    key(view, Qt.Key.Key_Return)
    pump(app, 0.4)
    issues = [i["text"] for i in prep.issues]
    check("an out-of-range value is refused with a message and the table is unchanged", prep.session.cfg["processing"]["lowpass_pass_hz"] == 40.0 and any("20" in m and "100" in m for m in [c for c in prep._param_errors.values()]), f"{prep._param_errors}")
    tf = find(root, "param_processing.lowpass_pass_hz")
    tf.forceActiveFocus()
    tf.setProperty("text", "100")  # inside the card range but not below the stop band edge (100 Hz): the engine design refuses it
    key(view, Qt.Key.Key_Return)
    pump(app, 0.4)
    errors = [i for i in prep.issues if i["level"] == "error"]
    check("a combination the engine would refuse is shown as an error and blocks running", len(errors) >= 1 and not prep.canRun, f"{[e['text'] for e in errors]}")
    arr, img = grab(view)
    img.save(str(OUT / "prep5_2_error.png"))
    prep.run()
    pump(app, 0.2)
    check("run is refused while there are errors", "错误" in prep.message and not prep.running, prep.message)
    prep.setParam("processing.lowpass_pass_hz", 40)
    check("fixing the value clears the error", prep.canRun)

    # B. switch ASR and interpolation on and run for real
    prep.setSwitch("asr", True)
    prep.setParam("repair.interpolate", True)
    prep.setParam("repair.asr_calibration_seconds", 30)
    click(view, find(root, "step_asr"))
    pump(app, 0.3)
    arr, img = grab(view)
    check("ASR card carries the seizure-rhythm warning", any("发作期" in i["text"] for i in prep.cards[3]["issues"]))
    t = time.time()
    click(view, find(root, "runButton"))
    check("run started from the button", pump_until(app, lambda: prep.running, 5))
    seen = set()
    pump_until(app, lambda: (seen.add(round(prep.progress, 1)) or True) and not prep.running, 600)
    dt = time.time() - t
    check("run finished with a fresh result", prep.state == "fresh" and (prep.session.sessions[0].result_dir / "processed.npy").exists(), f"{dt:.0f} s, message: {prep.message}")
    check("progress advanced through the run", len(seen) >= 3, f"{sorted(seen)}")
    pump(app, 1.0)
    check("viewer follows the new result (steps listed in run order)", [k for k, _ in be._steps] == ["S0", "S1", "S2", "S3", "S4", "S6", "S7"], f"{[k for k, _ in be._steps]}")
    items = {i["id"]: i for c in prep.cards for i in c["items"]}
    check("check items appear for the cards, ASR retention uses the doctor flags", {"qc.list", "repair.share", "hp.response", "lp.response", "asr.share", "asr.retention"} <= set(items), f"{sorted(items)}")
    print("   asr.retention:", items["asr.retention"]["value"], "|", items["asr.retention"]["detail"][:80])
    arr, img = grab(view)
    img.save(str(OUT / "prep5_3_after_run.png"))

    # C. confirmations: a name is required
    click(view, find(root, "step_qc_mask"))
    pump(app, 0.4)
    before = prep.pending
    fl = find(root, "prepFlick")
    fl.setProperty("contentY", max(0.0, fl.property("contentHeight") - fl.height()))  # the manual checks are at the bottom of the page
    pump(app, 0.3)
    btn = find(root, "confirm_qc.list")
    click(view, btn)
    pump(app, 0.3)
    check("confirming without an operator name is refused", prep.pending == before and "姓名" in prep.message, prep.message)
    op = find(root, "globalOperator")
    op.forceActiveFocus()
    op.setProperty("text", "tester")
    QCoreApplication.sendEvent(view, QKeyEvent(QEvent.Type.KeyPress, Qt.Key.Key_A, Qt.KeyboardModifier.NoModifier, "a"))  # makes textEdited fire
    pump(app, 0.2)
    prep.operatorName = "tester"
    click(view, find(root, "confirm_qc.list"))
    pump(app, 0.3)
    saved = json.loads((WORK / "checks.json").read_text(encoding="utf-8"))
    check("confirmation is stored with the person's name and the result id", saved and saved[-1]["by"] == "tester" and saved[-1]["item"] == "qc.list" and len(saved[-1]["result"]) == 12, f"{saved[-1]}")
    check("pending count dropped by one", prep.pending == before - 1, f"{before} -> {prep.pending}")
    check("the viewer got the operator name too", be._operator == "tester")
    arr, img = grab(view)
    img.save(str(OUT / "prep5_4_checks.png"))

    # D. compare with the previous step from the ASR card
    find(root, "prepFlick").setProperty("contentY", 0.0)
    pump(app, 0.3)
    click(view, find(root, "step_asr"))
    pump(app, 0.3)
    click(view, find(root, "previewButton"))
    pump_until(app, lambda: not prep.previewing and prep.workActive, 120)
    pump(app, 1.0)
    pages = find(root, "pages")
    check("'compare with previous' opens the viewer on S3 | S4", pages.property("currentIndex") == 2 and list(be.vm.pane_keys) == ["S3", "S4"], f"{list(be.vm.pane_keys)}")
    be.vm.jump_to(300.0, span=60.0)
    be.refresh()
    ok = pump_until(app, lambda: not be._pending and be._pane_info and all(p["notice"] == "" for p in be._pane_info), 90)
    pump(app, 0.5)
    arr, img = grab(view)
    img.save(str(OUT / "prep5_5_compare.png"))
    w = root.findChild(wave_item.WaveItem, "wave_0_0")
    p0 = w.mapToScene(QPointF(0, 0))
    region = arr[int(p0.y() * dpr): int((p0.y() + w.height()) * dpr), int(p0.x() * dpr): int((p0.x() + w.width()) * dpr)]
    check("both panes draw the step snapshots", ok and int((region < 200).any(axis=2).sum()) > 2000, f"{[p['title'] for p in be._pane_info]}")

    # E. editing makes the result stale; another order changes the step list after a new run
    pages.setProperty("currentIndex", 1)
    pump(app, 0.3)
    prep.setParam("processing.highpass_hz", 1.0)
    pump(app, 0.2)
    check("editing a parameter marks the result stale", prep.state == "stale" and "过期" in prep.stateText, prep.stateText)
    prep.setParam("processing.highpass_hz", 0.5)
    check("restoring the value makes it fresh again", prep.state == "fresh")
    prep.setOrderIndex(1)
    check("another order is offered and warned about", prep.state == "stale" and any("顺序" in i["text"] for i in prep.issues if i["level"] == "warning"))
    click(view, find(root, "runButton"))
    pump_until(app, lambda: prep.running, 5)
    pump_until(app, lambda: not prep.running, 600)
    pump(app, 1.0)
    steps = [k for k, _ in be._steps]
    check("after a run in another order the viewer lists the steps in that order", steps == ["S0", "S1", "S3", "S2", "S4", "S6", "S7"] and prep.state == "fresh", f"{steps} state={prep.state} msg={prep.message} order={prep.session.cfg[chr(112)+chr(114)+chr(111)+chr(99)+chr(101)+chr(115)+chr(115)+chr(105)+chr(110)+chr(103)].get(chr(111)+chr(114)+chr(100)+chr(101)+chr(114))}")
    pend_new = prep.pending
    check("a new result needs the person's confirmation again", pend_new >= 1 and not {i["id"]: i for c in prep.cards for i in c["items"]}["qc.list"]["confirmed"])
    arr, img = grab(view)
    img.save(str(OUT / "prep5_6_new_order.png"))

    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
