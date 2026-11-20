"""Screenshots for the user manual, taken on the person's test project (1280 x 800). The source-folder field is emptied first (its path carries a patient
name); the one segment made for the judging picture is deleted again.

    .venv/Scripts/python.exe -X utf8 -u spikes/manual_shots.py [work folder]
"""
import os
import sys
import time
from pathlib import Path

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
IMG = ROOT / "docs" / "manual" / "img"
pump, pump_until, find, click = h.pump, h.pump_until, h.find, h.click


def main():
    app, view, be, prep, analysis = open_app(str(W / "records"), str(W), size=(1280, 800))
    keep = view._keep
    labels, importer, timeline, exporter = keep[4], keep[6], keep[7], keep[10]
    root = view.rootObject()
    pages, tabs = find(root, "pages"), find(root, "tabs")
    importer.setFolder("")  # (never show the source path: it carries a patient name)
    for o in (prep, be, labels):
        o.operatorName = "操作者"
    pump_until(app, lambda: not timeline.busy and be.scope == "timeline", 600)
    tl = be.vm.timeline

    def shot(name, wait=0.8):
        pump(app, wait)
        pump_until(app, lambda: not be._pending and not analysis.busy, 60)
        view.grabWindow().save(str(IMG / name))
        print("  ", name, flush=True)

    pages.setProperty("currentIndex", 0)
    shot("记录页.png")
    pages.setProperty("currentIndex", 1)
    shot("预处理页.png")
    pages.setProperty("currentIndex", 2)
    # the whole timeline, the final stage
    be.setMode("single")
    be.setStep(0, "S7")
    be.fitAll()
    tabs.setProperty("currentIndex", 1)
    shot("检查页-整段.png", 1.5)
    # split: the first-round masks (S1) against the final result, a few minutes, the bad page
    seg = tl.segments[0]
    be.setMode("split")
    be.setStep(0, "S1")
    be.setStep(1, "S7")
    g = next((r for r in be.badGroups if r["n"] >= 10 and r["seconds"] >= 3), be.badGroups[0])
    be.vm.jump_to((g["start"] + g["end"]) / 2, span=60.0)
    be.refresh()
    tabs.setProperty("currentIndex", 0)
    shot("检查页-分屏对比.png")
    be.setMode("single")
    be.setStep(0, "S1")
    be.selectBadGroup(g["id"])
    shot("坏道页-调整.png")
    be.cancelBadAdjust()
    # the display options row
    click(view, find(root, "moreButton"))
    shot("更多.png", 0.5)
    click(view, find(root, "moreButton"))
    # overlay and vertical split
    be.setMode("overlay")
    be.setStep(0, "S0")
    be.setStep(1, "S7")
    be.vm.jump_to(seg.offset + 3000.0, span=20.0)
    be.refresh()
    tabs.setProperty("currentIndex", 1)
    shot("叠加.png")
    be.setVertical(True)
    be.setMode("split")
    shot("上下分屏.png")
    be.setVertical(False)
    # analysis of a span
    be.setMode("single")
    be.setStep(0, "S7")
    be.vm.jump_to(seg.offset + 3000.0, span=60.0)
    be.refresh()
    tabs.setProperty("currentIndex", 2)
    pump(app, 0.3)
    click(view, find(root, "anaBoxArm"))
    pump(app, 0.2)
    drag(view, plot_point(root, 0.25), plot_point(root, 0.6))
    pump_until(app, lambda: bool(analysis.data) and not analysis.busy, 60)
    shot("分析-PSD与时频.png", 1.0)
    click(view, find(root, "anaBoxArm"))
    # judging: one segment of the person's around a doctor's seizure start, selected (deleted afterwards)
    ref = next((r for r in labels.references if r["source"] == "doctor" and r["category"] == "onset"), None)
    made = None
    if ref is not None:
        made = labels.store.add_manual(ref["time"] - 5.0, ref["time"] + 40.0, "")
        labels._selected = made
        labels._changed()
        be.vm.jump_to(ref["time"] + 15.0, span=120.0)
        be.refresh()
    tabs.setProperty("currentIndex", 3)
    shot("判读页.png", 1.0)
    tabs.setProperty("currentIndex", 4)
    shot("标签页.png", 1.0)
    if made is not None:
        labels.store.remove_manual(made)
        labels._selected = ""
        labels._changed()
    # export page
    pages.setProperty("currentIndex", 3)
    shot("导出页.png", 1.0)
    print("ok", flush=True)
    view.close()


if __name__ == "__main__":
    main()
