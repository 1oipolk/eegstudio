"""P3 real-window check of the full viewer on REAL data (small window, D3D11 default adapter, closes itself).

    .venv/Scripts/python.exe -I spikes/viewer3_check.py [record_dir processed_dir]

Defaults: out/ingest/records/DC0382IU (4 h, 500 Hz) and its pipeline result out/process/DC0382IU. Screenshots go to out/.
"""
import json
import os
import sys
import time
from pathlib import Path

os.environ["QSG_RHI_BACKEND"] = "d3d11"
os.environ.setdefault("QT_QUICK_CONTROLS_STYLE", "Basic")

import numpy as np  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QPoint, QPointF, Qt  # noqa: E402
from PyQt6.QtGui import QColor, QKeyEvent, QMouseEvent, QWheelEvent  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from eegstudio.ui import wave_item  # noqa: E402
from eegstudio.ui.app import open_viewer  # noqa: E402
from eegstudio.viewer_core.quality_view import STATUS_COLORS, load_overrides  # noqa: E402

REC = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "out/ingest/records/DC0382IU")
PROC = sys.argv[2] if len(sys.argv) > 2 else str(ROOT / "out/process/DC0382IU")
OUT = ROOT / "out"
results = []


def check(name, ok, detail=""):
    results.append((name, bool(ok), detail))
    print(f"  [{'PASS' if ok else 'FAIL'}] {name}  {detail}", flush=True)


def pump(app, seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def pump_until(app, cond, timeout=60.0):
    end = time.time() + timeout
    while time.time() < end:
        app.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    return False


def grab(view):
    img = view.grabWindow().convertToFormat(view.grabWindow().Format.Format_RGBA8888)
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    return np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, :img.width(), :3].copy(), img


def rect(view, item, dpr):
    p = item.mapToScene(QPointF(0, 0))
    return int(p.x() * dpr), int(p.y() * dpr), int(item.width() * dpr), int(item.height() * dpr)


def ink(arr, r):
    x, y, w, h = r
    return int(((arr[y:y + h, x:x + w] < 200).any(axis=2)).sum())


def near(arr, r, hex_color, tol=10):
    x, y, w, h = r
    c = QColor(hex_color)
    return int((np.abs(arr[y:y + h, x:x + w].astype(int) - np.array([c.red(), c.green(), c.blue()])).max(axis=2) <= tol).sum())


def blend(hex_color, alpha):
    c = QColor(hex_color)
    return "#%02x%02x%02x" % tuple(int(255 * (1 - alpha) + v * alpha) for v in (c.red(), c.green(), c.blue()))


def main():
    overrides_file = OUT / "viewer3_overrides.json"
    overrides_file.unlink(missing_ok=True)
    t = time.time()
    app, view, be = open_viewer(REC, PROC, str(OUT / "viewer_cache"), size=(1100, 680))
    be.on_overrides = lambda o: __import__("eegstudio.viewer_core.quality_view", fromlist=["x"]).save_overrides(overrides_file, o)
    print(f"viewer assembled in {time.time()-t:.1f}s (includes building/loading the 4 h raw pyramid)")
    pump(app, 2.5)
    root = view.rootObject()
    wave = lambda p, l=0: root.findChild(wave_item.WaveItem, f"wave_{p}_{l}")
    dpr = view.devicePixelRatio()
    vm = be.vm
    from eegstudio.viewer_core.viewmodel import LabelItem
    vm.labels = [LabelItem('doctor', 7200.0, None, 'demo flag (test data)'), LabelItem('model', 7210.0, 7250.0, 'demo model (test data)'),
                 LabelItem('manual', 7208.0, 7240.0, 'demo manual (test data)'), LabelItem('final', 7205.0, 7255.0, 'demo final (test data)', 'accepted')]
    be.refresh()
    print("window", view.width(), "x", view.height(), "dpr", dpr, "| steps:", [k for k, _ in be._steps], "| channels", len(vm.names), "| bad stretches", len(be.badList))

    # A. whole record, raw vs final, pyramid path
    arr, img = grab(view)
    img.save(str(OUT / "viewer3_1_whole_record.png"))
    check("whole 4 h record: raw pane draws", ink(arr, rect(view, wave(0), dpr)) > 5000, f"{ink(arr, rect(view, wave(0), dpr))} px")
    check("whole 4 h record: final pane draws", ink(arr, rect(view, wave(1), dpr)) > 5000, f"{ink(arr, rect(view, wave(1), dpr))} px")
    check("overview shows the mask density, a view box and the doctor flags", len(be.overview["density"]) > 0 and be.overview["view"]["w"] > 0.99 and len(be.overview["labels"]) == 4,
          f"{len(be.overview['density'])} bins, {len(be.overview['labels'])} labels")
    check("bad-channel list is filled", len(be.badList) > 0, f"{len(be.badList)} stretches")
    be.refresh()
    check("refresh of the whole record (pyramid) is fast", be.render_ms < 60, f"{be.render_ms:.1f} ms")

    # B. jump to a bad stretch, masks drawn
    first = be.badList[0]
    vm.jump_to((first["start"] + first["end"]) / 2, span=40.0)
    be.refresh()
    pump(app, 1.0)
    arr, img = grab(view)
    img.save(str(OUT / "viewer3_2_bad_stretch.png"))
    color = blend(STATUS_COLORS[first["status"]], 0.20)
    n_mask = near(arr, rect(view, wave(0), dpr), color, tol=12)
    check("masked stretch is tinted behind the traces", n_mask > 200, f"{n_mask} px of {color}")
    check("pane rows carry the channel names", len(be.panes[0]["rows"]) == len(vm.names) and be.panes[0]["rows"][0]["name"] == vm.names[0])

    vm.jump_to(7230.0, span=120.0)
    be.refresh()
    pump(app, 0.8)
    arr, img = grab(view)
    lane = (rect(view, wave(0), dpr)[0], rect(view, wave(0), dpr)[1] - int(56 * dpr), rect(view, wave(0), dpr)[2], int(56 * dpr))
    img.save(str(OUT / "viewer3_2b_label_lanes.png"))
    def over(hex_color, bg_hex, alpha=0.9):  # the lane items are drawn at 90 % opacity over the lane background
        c, b = QColor(hex_color), QColor(bg_hex)
        return "#%02x%02x%02x" % tuple(int(round(v * alpha + w * (1 - alpha))) for v, w in ((c.red(), b.red()), (c.green(), b.green()), (c.blue(), b.blue())))

    got = {tr: near(arr, lane, over(col, bg, al), 8) for tr, col, bg, al in (("doctor", "#d0364a", "#eef2f5", 0.72), ("model", "#8b4fc4", "#f6f8fa", 0.72),
                                                                    ("manual", "#2e9e5b", "#eef2f5", 0.72), ("final", "#1b4f9c", "#f6f8fa", 0.95))}  # pending candidates are drawn lighter than final events
    check("four label lanes show doctor / model / manual / final in their colours", all(v > 20 for v in got.values()), str(got))

    # C. step B = S3 is computed on a worker thread
    be.setStep(1, "S3")
    notice_first = be.panes[1]["notice"]
    t = time.time()
    done = pump_until(app, lambda: be.panes[1]["notice"] == "" and len(vm.render(*be._size()).panes[1].layers) == 1, 60)
    dt = time.time() - t
    check("step snapshot shows 'computing' first, then the picture", notice_first == "正在计算…" and done, f"notice={notice_first!r}, ready after {dt:.2f}s")
    pump(app, 0.8)
    arr, img = grab(view)
    img.save(str(OUT / "viewer3_3_step_S3.png"))
    check("step S3 pane draws after the worker finished", ink(arr, rect(view, wave(1), dpr)) > 3000, f"{ink(arr, rect(view, wave(1), dpr))} px")
    t = time.time()
    be.panFraction(0, 0.1)
    pump(app, 0.3)
    check("panning inside the cached margin does not recompute", be.panes[1]["notice"] == "" and time.time() - t < 1.0)

    # D. overlay
    be.setStep(0, "S2")
    pump_until(app, lambda: be.panes[0]["notice"] == "", 60)
    be.setMode("overlay")
    pump_until(app, lambda: len(be.panes) == 1 and be.panes[0]["notice"] == "", 60)
    pump(app, 1.0)
    arr, img = grab(view)
    img.save(str(OUT / "viewer3_4_overlay.png"))
    r0 = rect(view, wave(0), dpr)
    check("overlay: both steps visible in two colours in one pane", near(arr, r0, "#286579", 20) > 300 and near(arr, r0, "#d9822b", 40) > 100,
          f"A {near(arr, r0, '#286579', 20)} px, B {near(arr, r0, '#d9822b', 40)} px")

    # E. diff
    be.setStep(0, "S2")
    be.setStep(1, "S3")
    be.setMode("diff")
    pump_until(app, lambda: len(be.panes) == 2 and all(p["notice"] == "" for p in be.panes), 60)
    pump(app, 1.0)
    arr, img = grab(view)
    img.save(str(OUT / "viewer3_5_diff.png"))
    check("diff: second pane is A minus B", len(be.panes) == 2 and "−" in be.panes[1]["title"] and ink(arr, rect(view, wave(1), dpr)) > 1000)
    be.setMode("split")
    be.setStep(0, "S3")
    be.setStep(1, "S6")
    be.setMode("diff")
    pump(app, 0.8)
    check("diff between different sampling rates is refused with a notice", "采样率" in be.panes[1]["notice"], be.panes[1]["notice"][:40])
    be.setMode("split")
    be.setStep(0, "S0")
    be.setStep(1, "S7")

    # F. channels, montage, filter
    n0 = len(be.panes[0]["rows"])
    be.toggleHidden(vm.names[3])
    pump(app, 0.2)
    check("hiding a channel removes its row", len(be.panes[0]["rows"]) == n0 - 1)
    be.showAllChannels()
    vm.jump_to((first["start"] + first["end"]) / 2, span=20.0)
    be.setMontage("双极（双香蕉）")
    be.setFilterPreset("0.5–40 Hz + 50 Hz 陷波")
    pump(app, 1.0)
    check("bipolar montage + display filter in a 20 s window", len(be.panes[0]["rows"]) == 18 and "显示滤波" in be.status, f"{len(be.panes[0]['rows'])} rows")
    arr, img = grab(view)
    img.save(str(OUT / "viewer3_6_bipolar_filtered.png"))
    check("bipolar view draws", ink(arr, rect(view, wave(0), dpr)) > 3000)
    vm.split.left.fit(); vm.split.right.fit()
    be.refresh()
    check("long span falls back to the plain envelope with a notice", "≤5 分钟" in be.panes[0]["notice"] or "5" in be.panes[0]["notice"], be.panes[0]["notice"][:50])
    be.setMontage("原样")
    be.setFilterPreset("无")

    # G. the person's decision on a bad stretch
    count = len(be.badList)
    ok1 = be.dismissBad(be.badList[0]["id"])
    check("dismissing without an operator name is refused", not ok1 and len(be.badList) == count and "姓名" in be.status)
    be.operatorName = "检查脚本"
    target = be.badList[0]
    ok2 = be.dismissBad(target["id"])
    check("dismissing with a name removes the stretch and records it", ok2 and len(be.badList) == count - 1 and len(be.overrides) == 1)
    saved = load_overrides(overrides_file)
    check("the override is persisted with its author", len(saved) == 1 and saved[0].by == "检查脚本" and saved[0].action == "dismiss" and saved[0].channel == target["channel"])

    # H. input: synthetic wheel / key / mouse events through the real window
    vm.jump_to(7200.0, span=60.0)
    be.refresh()
    pump(app, 0.5)
    p = wave(0).mapToScene(QPointF(wave(0).width() * 0.5, 200))
    ev = QMouseEvent(QEvent.Type.MouseMove, p, p, Qt.MouseButton.NoButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier)
    QCoreApplication.sendEvent(view, ev)
    pump(app, 0.2)
    span0 = vm.vp(0).span
    QCoreApplication.sendEvent(view, QWheelEvent(p, p, QPoint(0, 40), QPoint(0, 120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.ControlModifier, Qt.ScrollPhase.NoScrollPhase, False))
    pump(app, 0.5)
    check("Ctrl+wheel through the window zooms", vm.vp(0).span < span0 * 0.9, f"{span0:.1f} -> {vm.vp(0).span:.1f} s")
    t0 = vm.vp(0).t0
    QCoreApplication.sendEvent(view, QWheelEvent(p, p, QPoint(0, 0), QPoint(120, 0), Qt.MouseButton.NoButton, Qt.KeyboardModifier.AltModifier, Qt.ScrollPhase.NoScrollPhase, False))
    pump(app, 0.3)
    check("Alt+wheel (arrives horizontal on Windows) changes the gain", vm.split.gain["left"] != 1.0, f"gain {vm.split.gain['left']:.2f}")
    root.forceActiveFocus()
    for key in (Qt.Key.Key_Right, Qt.Key.Key_Right):
        QCoreApplication.sendEvent(view, QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier))
        QCoreApplication.sendEvent(view, QKeyEvent(QEvent.Type.KeyRelease, key, Qt.KeyboardModifier.NoModifier))
    pump(app, 0.4)
    check("arrow keys pan", vm.vp(0).t0 > t0, f"t0 {t0:.1f} -> {vm.vp(0).t0:.1f}")
    # click sets the cursor, analysis drag sets a selection
    be.setTool("analysis")
    be.setSelectionFraction(0, 0.3, 0.5)
    be.setCursorFraction(0, 0.7, 0)
    pump(app, 0.6)
    arr, img = grab(view)
    check("selection and cursor are shown", len(be.panes[0]["sel"]) == 2 and be.panes[0]["cursorX"] > 0)
    check("selection tint is visible", near(arr, rect(view, wave(0), dpr), blend("#188c91", 0.18), 14) > 500)
    img.save(str(OUT / "viewer3_7_selection.png"))

    # I. refresh cost
    vm.split.left.fit(); vm.split.right.fit()
    times = []
    rng = np.random.default_rng(0)
    for _ in range(40):
        c = rng.uniform(100, vm.duration - 100)
        vm.jump_to(c, span=float(rng.choice([10, 30, 60, 600, 3600])))
        be.refresh()
        times.append(be.render_ms)
    check("refresh cost over random views (pyramid path, raw vs final)", np.median(times) < 40 and max(times) < 150, f"median {np.median(times):.1f} ms, max {max(times):.1f} ms")
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed")
    view.close()
    return 0 if all(r[1] for r in results) else 1


if __name__ == "__main__":
    sys.exit(main())
