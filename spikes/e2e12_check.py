"""Window check of step-by-step preprocessing on a real extracted record (small window, D3D11 default adapter, closes itself): the palette (leave steps
out / include), preview against the previous step, tuning next to the waveform, confirmation, the final run taking the view back.

    (needs out/e2e_work from spikes/e2e11_check.py; works on a copy)
    .venv/Scripts/python.exe -X utf8 -u spikes/e2e12_check.py
"""
import os
import shutil
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QMouseEvent  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ui import wave_item  # noqa: E402,F401
from eegstudio.ui.app import open_app  # noqa: E402

SRC = ROOT / "out/e2e_work"
WORK = ROOT / "out/e2e12_work"
OUT = ROOT / "out"
RID = "DR0462MD"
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
    return img


def find(root, name):
    """The VISIBLE item of this name (the step palette exists twice: on page 2 and in the viewer drawer); any one if none is visible."""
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


def card(prep, name):
    return next(c for c in prep.cards if c["name"] == name)


def main():
    if WORK.exists():
        shutil.rmtree(WORK)
    shutil.copytree(SRC, WORK, ignore=shutil.ignore_patterns("viewer_cache", "labels", "detections", "results", "work", "checks.json", "config.json", "current.json"))
    app, view, be, prep, analysis = open_app(str(WORK / "records"), str(WORK), size=(1100, 680))
    projects = view._keep[5]
    pump(app, 1.5)
    root = view.rootObject()
    pages = find(root, "pages")
    projects.openRecord(RID)
    pump(app, 1.0)
    check("opening a record moves to the preprocessing page", pages.property("currentIndex") == 1 and projects.current == RID)
    prep.operatorName = "tester"

    # A. the palette
    chips = find(root, "stepChips")
    check("the steps are a palette of chips (not a list), one per step", chips is not None and all(find(root, f"step_{c['name']}") is not None for c in prep.cards), f"{[c['name'] for c in prep.cards]}")
    img = grab(view)
    img.save(str(OUT / "e2e12_1_palette.png"))
    check("a step can be left out by its box (low-pass + decimation)", card(prep, "lp_decimate")["enabled"])
    click(view, find(root, "include_lp_decimate"))
    pump(app, 0.3)
    check("clicking the box leaves the step out", not card(prep, "lp_decimate")["enabled"] and [p["on"] for p in card(prep, "lp_decimate")["parts"]] == [False, False])
    click(view, find(root, "include_lp_decimate"))
    pump(app, 0.3)
    check("and clicking again includes it", card(prep, "lp_decimate")["enabled"])
    click(view, find(root, "step_hp_notch"))
    pump(app, 0.3)
    check("clicking a name selects the step and shows its parameters", prep.selected == "hp_notch" and find(root, "param_processing.highpass_hz") is not None)
    part = find(root, "part_processing.notch_enabled")
    click(view, part)
    pump(app, 0.3)
    check("a part of a step (the notch) can be left out alone", [p["on"] for p in card(prep, "hp_notch")["parts"]] == [True, False] and card(prep, "hp_notch")["enabled"])
    click(view, find(root, "part_processing.notch_enabled"))  # (the rows are rebuilt after every change: look it up again)
    pump(app, 0.3)

    # B. preview = quality check once, then the viewer shows this step against the previous one
    click(view, find(root, "previewButton"))
    check("the preview starts the quality check on a worker", pump_until(app, lambda: prep.previewing, 5) or prep.workActive)
    ok = pump_until(app, lambda: not prep.previewing and prep.workActive, 180)
    pump(app, 1.0)
    keys = [k for k, _ in be._steps]
    check("the preview is ready and the window moved to the waveform page", ok and pages.property("currentIndex") == 2, f"{prep.workText}")
    check("the viewer holds the raw signal and the steps, but no final result", keys[0] == "S0" and "S3" in keys and "S7" not in keys, f"{keys}")
    check("the panes show the previous step against the selected one", list(be.vm.pane_keys) == ["S2", "S3"] and "S3" in be.panes[1]["title"], f"{[p['title'] for p in be.panes]}")
    pump_until(app, lambda: not be._pending, 20)
    pump(app, 0.5)
    img = grab(view)
    img.save(str(OUT / "e2e12_2_preview.png"))
    check("the step panes carry traces (nothing is stuck on 'computing')", all(p["notice"] == "" for p in be.panes), f"{[p['notice'] for p in be.panes]}")

    # C. tune next to the waveform: the drawer's tab
    tabs = find(root, "tabs")
    tabs.setProperty("currentIndex", 5)
    pump(app, 0.5)
    tune = find(root, "tunePage")
    check("the drawer has a tuning tab with the same chips and the step's parameters", tune is not None and tune.isVisible() and find(root, "param_processing.highpass_hz") is not None)
    vm_before = be.vm
    t0 = be.panes[0]["t0"]
    be.vm.split.set_range("left", 100.0, 160.0)
    be.stateChanged.emit()
    prep.setParam("processing.highpass_hz", 1.0)
    ok = pump_until(app, lambda: be.vm is not vm_before, 20)
    pump_until(app, lambda: not be._pending, 20)
    pump(app, 0.5)
    check("editing a parameter rebuilds the preview by itself", ok)
    check("and keeps the window, panes and layout where they were", abs(be.vm.split.left.t0 - 100.0) < 1e-6 and list(be.vm.pane_keys) == ["S2", "S3"] and pages.property("currentIndex") == 2,
          f"t0 {be.vm.split.left.t0:.1f}, panes {list(be.vm.pane_keys)}")
    img = grab(view)
    img.save(str(OUT / "e2e12_3_tuning.png"))

    # D. confirm steps
    click(view, find(root, "confirmStepButton"))
    pump(app, 0.5)
    check("confirming the step records the named person and moves on to the next step", card(prep, "hp_notch")["confirmed"] and card(prep, "hp_notch")["confirmedBy"] == "tester" and prep.selected == "asr" and prep.reviewed == 1,
          f"selected {prep.selected}, reviewed {prep.reviewed}")
    prep.setParam("processing.highpass_hz", 0.5)
    pump(app, 0.5)
    check("changing the step's parameters afterwards makes the confirmation expire", not card(prep, "hp_notch")["confirmed"] and prep.reviewed == 0)

    # E. the ASR is switched on by its box: it is calibrated as part of the preview
    prep.setSwitch("asr", True)
    pump(app, 0.3)
    click(view, find(root, "previewButton"))
    ok = pump_until(app, lambda: not prep.previewing and "校准：已做" in prep.workText or "不足" in prep.workText, 120)
    pump_until(app, lambda: not be._pending, 20)
    pump(app, 0.5)
    check("ASR is calibrated by the preview and appears as its own step in the viewer", ok and "S4" in [k for k, _ in be._steps] and list(be.vm.pane_keys) == ["S3", "S4"], f"{prep.workText} {[k for k, _ in be._steps]}")
    prep.setSwitch("asr", False)
    pump(app, 0.3)

    # F. the whole thing at once; the view returns to the stored result
    pages.setProperty("currentIndex", 1)
    pump(app, 0.3)
    click(view, find(root, "runButton"))
    ok = pump_until(app, lambda: not prep.running and prep.state == "fresh", 240)
    pump(app, 1.0)
    check("'全部自动运行' finishes and reuses the reviewed quality check", ok and prep.state == "fresh", prep.message)
    check("the viewer now shows the stored result again (a final stage exists)", "S7" in [k for k, _ in be._steps] and not prep.workActive, f"{[k for k, _ in be._steps]}")
    img = grab(view)
    img.save(str(OUT / "e2e12_4_after_run.png"))

    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
