"""P4 real-window check of the analysis tools on REAL data (small window, D3D11 default adapter, closes itself).

    .venv/Scripts/python.exe -I spikes/viewer4_check.py [record_dir processed_dir]
"""
import os
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QMouseEvent  # noqa: E402
from PyQt6.QtQuick import QQuickItem  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ui import wave_item  # noqa: E402
from eegstudio.ui.app import open_viewer  # noqa: E402
from eegstudio.viewer_core import analysis as an  # noqa: E402

REC = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "out/ingest/records/DC0382IU")
PROC = sys.argv[2] if len(sys.argv) > 2 else str(ROOT / "out/process/DC0382IU")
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


def rect_of(item, dpr):
    p = item.mapToScene(QPointF(0, 0))
    return int(p.x() * dpr), int(p.y() * dpr), int(item.width() * dpr), int(item.height() * dpr)


def colour_count(arr, r, rgb, tol=40):
    x, y, w, h = r
    return int((np.abs(arr[y:y + h, x:x + w].astype(int) - np.array(rgb)).max(axis=2) <= tol).sum())


def mouse(view, kind, x, y, buttons):
    p = QPointF(x, y)
    button = Qt.MouseButton.LeftButton if kind != QEvent.Type.MouseMove or buttons else Qt.MouseButton.NoButton
    QCoreApplication.sendEvent(view, QMouseEvent(kind, p, p, button, Qt.MouseButton.LeftButton if buttons else Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier))


def main():
    app, view, be = open_viewer(REC, PROC, str(OUT / "viewer_cache"), size=(1100, 680))
    print("opened", flush=True)
    analysis = view._analysis
    pump(app, 2.0)
    root = view.rootObject()
    dpr = view.devicePixelRatio()
    vm = be.vm
    wave0 = root.findChild(wave_item.WaveItem, "wave_0_0")
    vm.jump_to(7230.0, span=120.0)
    be.setTool("analysis")
    be.refresh()
    pump(app, 0.5)

    print("ready for drag", flush=True)
    # A. a real mouse drag over the left pane selects a span and starts the analysis
    root.findChild(QQuickItem, "tabs").setProperty("currentIndex", 2)  # the analysis page is open: a drag boxes a span and analyses it
    pump(app, 0.3)
    p0 = wave0.mapToScene(QPointF(0, 0))
    x_a, x_b = p0.x() + wave0.width() * 0.30, p0.x() + wave0.width() * 0.55
    y = p0.y() + wave0.height() * 0.5
    mouse(view, QEvent.Type.MouseButtonPress, x_a, y, True)
    for k in range(1, 9):
        mouse(view, QEvent.Type.MouseMove, x_a + (x_b - x_a) * k / 8, y, True)
    mouse(view, QEvent.Type.MouseButtonRelease, x_b, y, False)
    pump(app, 0.3)
    check("mouse drag selects a span", vm.selection is not None and 20 < vm.selection[1] - vm.selection[0] < 40, f"{vm.selection}")
    ok = pump_until(app, lambda: bool(analysis.data) and not analysis.busy, 60)
    d = analysis.data
    check("the drag on the analysis page analysed the box and the result arrived", ok and d.get("origin") == "选区", f"{analysis.message}")
    tabs = root.findChild(QQuickItem, "tabs")
    check("analysis tab is the visible one", tabs.property("currentIndex") == 2)
    t0, t1 = vm.selection

    # B. numbers shown equal an independent computation from the stored arrays
    src = vm.sources["S7"]
    x = src.window(t0, t1).astype(np.float64)
    f, p = an.welch_psd(x, src.fs)  # same parameters, all channels (no bad channel covers this span?)
    rows = {r["name"]: r for r in d["table"]}
    excluded = set(d["sides"][1]["excluded"])
    keep = [i for i, n in enumerate(src.names) if n not in excluded]
    ref = an.band_powers(f, p[keep].mean(axis=0, keepdims=True))
    alpha_ref = float(an.to_db(ref["α 8–13"])[0])
    check("final-signal alpha power in the table equals an independent Welch", abs(float(rows["α 8–13"]["b"]) - alpha_ref) < 0.06, f"{rows['α 8–13']['b']} vs {alpha_ref:.2f} dB")
    check("table has bands, RMS and line share", [r["name"] for r in d["table"]][-2:] == ["RMS (µV)", "工频占比 (%)"] and len(d["table"]) == 7)

    # C. what is on screen
    pump(app, 0.8)
    arr, img = grab(view)
    drawer = root.findChild(QQuickItem, "drawer")
    r = rect_of(drawer, dpr)
    teal = colour_count(arr, r, (0x28, 0x65, 0x79), 30)
    orange = colour_count(arr, r, (0xc2, 0x70, 0x1a), 30)
    check("PSD curves of A (teal) and B (orange) are drawn in the drawer", teal > 150 and orange > 150, f"teal {teal} px, orange {orange} px")
    yellowish = colour_count(arr, r, (253, 231, 37), 60) + colour_count(arr, r, (33, 144, 140), 40)
    check("spectrogram pictures are drawn (viridis colours)", yellowish > 800, f"{yellowish} px")
    img.save(str(OUT / "viewer4_1_analysis.png"))

    # D. A/B between two pipeline steps (computed on demand), a single channel, other parameters
    be.setStep(0, "S2")
    be.setStep(1, "S3")
    vm.set_selection(t0, t0 + 30.0)
    analysis.setChannel("C3")
    analysis.run()
    ok = pump_until(app, lambda: not analysis.busy and analysis.data.get("channel") == "C3", 90)
    labels = [s["label"] for s in analysis.data.get("sides", [])]
    check("A/B of two step snapshots on one channel", ok and len(labels) == 2, f"{labels}")
    s2, s3 = analysis.data["sides"]
    check("high-pass step lowers the power below 0.5 Hz region: delta band row exists", all(r["delta"] != "" for r in analysis.data["table"]))
    arr, img = grab(view)
    img.save(str(OUT / "viewer4_2_ab_steps.png"))
    analysis.setChannel("全部（平均）")
    analysis.setParam("window", "4")
    analysis.setParam("fmax", "40")
    analysis.run()
    ok = pump_until(app, lambda: not analysis.busy and analysis.data.get("xTicks") and analysis.data["xTicks"][-1]["v"] == 40.0, 60)
    check("window length and highest frequency options take effect", ok)

    # E. too short / too long spans give a message instead of a wrong picture
    vm.set_selection(100.0, 100.8)
    analysis.run()
    pump(app, 0.2)
    check("span shorter than 2 s is refused with a message", "太短" in analysis.message and analysis.data == {}, analysis.message)
    vm.set_selection(0.0, 900.0)
    analysis.run()
    pump(app, 0.2)
    check("span longer than 5 min is refused with a message", "太长" in analysis.message, analysis.message)

    # F. whole-record spectrum overview
    t = time.time()
    analysis.runOverview()
    ok = pump_until(app, lambda: analysis.overviewRevision >= 1, 180)
    dt = time.time() - t
    pump(app, 0.5)
    check("whole-record spectrum overview finishes", ok, f"{dt:.1f} s for a 4 h record, 400 bins")
    arr, img = grab(view)
    strip = root.findChild(QQuickItem, "overviewBar")
    img.save(str(OUT / "viewer4_3_overview.png"))
    check("overview strip is visible with coloured bands", analysis.overviewRevision >= 1 and colour_count(arr, (0, int(view.height() * dpr * 0.85), int(view.width() * dpr * 0.7), int(view.height() * dpr * 0.15)), (33, 144, 140), 60) > 300)
    t = time.time()
    analysis.overviewRevision  # cached run
    analysis._ov_progress = -1.0
    analysis.runOverview()
    pump_until(app, lambda: analysis.overviewRevision >= 2, 30)
    check("second overview comes from the disk cache", time.time() - t < 3.0, f"{time.time() - t:.2f} s")

    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
