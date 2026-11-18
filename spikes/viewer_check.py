"""Real-window check of the split viewer (small 900x560 window, short-lived).

    .venv/Scripts/python.exe -I spikes/viewer_check.py check   [d3d11|opengl]    # automated: render, synthetic input, pixel checks
    .venv/Scripts/python.exe -I spikes/viewer_check.py capture [seconds] [d3d11] # logs the REAL touchpad/mouse events you produce

`check` renders two panes (left: as recorded; right: average reference + 0.5-40 Hz) from a real P1 excerpt, with doctor/model/final
label overlays, sends synthetic wheel/mouse events to the window and verifies the result with pixel counts and viewport state.
Screenshots go to out/. Nothing here touches the full display; the window closes itself.
"""
import json
import os
import sys
import time
from pathlib import Path

backend_name = "d3d11"
mode = sys.argv[1] if len(sys.argv) > 1 else "check"
if mode == "check" and len(sys.argv) > 2:
    backend_name = sys.argv[2]
if mode == "capture" and len(sys.argv) > 3:
    backend_name = sys.argv[3]
os.environ["QSG_RHI_BACKEND"] = backend_name  # before any Qt object exists

import numpy as np  # noqa: E402
from PyQt6.QtCore import QCoreApplication, QEvent, QObject, QPoint, QPointF, Qt, QUrl  # noqa: E402
from PyQt6.QtGui import QColor, QGuiApplication, QMouseEvent, QWheelEvent  # noqa: E402
from PyQt6.QtQuick import QQuickView  # noqa: E402
from scipy.signal import butter, sosfiltfilt  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from eegstudio.ingest.raw_npz import RawNpz  # noqa: E402
from eegstudio.ui import wave_item  # noqa: E402,F401  (registers the QML type)
from eegstudio.ui.split_backend import Label, SplitBackend  # noqa: E402

OUT = Path(__file__).resolve().parents[1] / "out"
OUT.mkdir(exist_ok=True)
CH19 = ["Fp1", "F3", "C3", "P3", "O1", "F7", "T3", "T5", "Fz", "Cz", "Pz", "Fp2", "F4", "C4", "P4", "O2", "F8", "T4", "T6"]
T_A, T_B = 3700.0, 4200.0  # excerpt of P1 record #3 around the reviewed seizure 3931-3969 s


def load_excerpt():
    base = Path(r"D:/Projects/Motion/Epilepsy/d-example/NPZ/P1")
    pkg = json.load(open(base / "raw_package.json", encoding="utf-8"))
    with RawNpz(base / pkg["records"][3]["npz"]) as r:
        fs = r.fs
        x = np.stack([r.read_uv(int(T_A * fs), int(T_B * fs), [n])[0] for n in CH19]).astype(np.float64)
    left = x - x.mean(axis=1, keepdims=True)
    avg = x - x.mean(axis=0, keepdims=True)
    right = sosfiltfilt(butter(4, [0.5, 40], btype="band", fs=fs, output="sos"), avg, axis=1)
    return left.astype(np.float32), right.astype(np.float32), fs


def make_app():
    app = QGuiApplication(sys.argv)
    left, right, fs = load_excerpt()
    labels = [Label("doctor", 3931.4, None, "Sezure--on"), Label("model", 3940.6, 3968.4, "DINO 0.39 (5 ch)"),
              Label("final", 3931.4, 3969.3, "发作 · 已审核", "accepted")]
    be = SplitBackend(left, right, fs, T_A, labels, CH19)
    view = QQuickView()
    view.setResizeMode(QQuickView.ResizeMode.SizeRootObjectToView)
    view.engine().rootContext().setContextProperty("backend", be)
    view.setSource(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "src/eegstudio/ui/qml/SplitViewer.qml")))
    if view.status() != QQuickView.Status.Ready:
        raise SystemExit("QML errors: " + "; ".join(e.toString() for e in view.errors()))
    view.resize(900, 560)
    view.setPosition(60, 60)
    view.show()
    return app, view, be


def pump(app, seconds):
    end = time.time() + seconds
    while time.time() < end:
        app.processEvents()
        time.sleep(0.01)


def grab(view):
    img = view.grabWindow().convertToFormat(view.grabWindow().Format.Format_RGBA8888)
    ptr = img.constBits()
    ptr.setsize(img.sizeInBytes())
    return np.frombuffer(ptr, np.uint8).reshape(img.height(), img.bytesPerLine() // 4, 4)[:, :img.width(), :3].copy(), img


def region(view, item, dpr):
    p = item.mapToScene(QPointF(0, 0))
    return int(p.x() * dpr), int(p.y() * dpr), int(item.width() * dpr), int(item.height() * dpr)


def count_color(img, rect, hex_color, tol=40):
    x, y, w, h = rect
    c = QColor(hex_color)
    target = np.array([c.red(), c.green(), c.blue()])
    sub = img[y:y + h, x:x + w].astype(int)
    return int((np.abs(sub - target).max(axis=2) <= tol).sum())


def wheel(view, pos, ady=0, adx=0, pdy=0, pdx=0, mods=Qt.KeyboardModifier.NoModifier):
    ev = QWheelEvent(QPointF(pos), QPointF(pos), QPoint(int(pdx), int(pdy)), QPoint(int(adx), int(ady)), Qt.MouseButton.NoButton, mods,
                     Qt.ScrollPhase.NoScrollPhase, False)
    QCoreApplication.sendEvent(view, ev)


def mouse(view, kind, pos, button=Qt.MouseButton.NoButton):
    ev = QMouseEvent(kind, QPointF(pos), QPointF(pos), button, button, Qt.KeyboardModifier.NoModifier)
    QCoreApplication.sendEvent(view, ev)


def run_check():
    app, view, be = make_app()
    pump(app, 2.0)
    root = view.rootObject()
    items = {n: root.findChild(wave_item.WaveItem, f"{n}Wave") for n in ("left", "right")}
    be.set_items(items["left"], items["right"])
    dpr = view.devicePixelRatio()
    results = []

    def check(name, ok, detail=""):
        results.append((name, bool(ok), detail))
        print(f"  [{'PASS' if ok else 'FAIL'}] {name}  {detail}")

    be.set_range("left", 3880, 4020)  # linked: both panes
    pump(app, 1.0)
    arr, img = grab(view)
    img.save(str(OUT / "viewer_check_1_initial.png"))
    for pane in ("left", "right"):
        rect = region(view, items[pane], dpr)
        inked = int(((arr[rect[1]:rect[1] + rect[3], rect[0]:rect[0] + rect[2]] < 200).any(axis=2)).sum())
        check(f"{pane} pane draws waveform pixels", inked > 5000, f"{inked} dark px in {rect[2]}x{rect[3]}")
    lane_rects = {}
    for pane in ("left", "right"):
        p = items[pane].mapToScene(QPointF(0, -48)).y()
        lane_rects[pane] = (int(items[pane].mapToScene(QPointF(0, 0)).x() * dpr), int(p * dpr), int(items[pane].width() * dpr), int(48 * dpr))
        for track, col in (("doctor", "#d0364a"), ("model", "#8b4fc4"), ("final", "#1b4f9c")):
            n = count_color(arr, lane_rects[pane], col, 30)
            check(f"{pane} lane shows {track} label colour", n > 20, f"{n} px")
    # label geometry vs the viewport (140 s window, final block 3931.4-3969.3)
    for pane in ("left", "right"):
        geo = [g for g in be._labels[pane] if g["track"] == "final"][0]
        exp_x = (3931.4 - T_A - be._vp(pane).t0) / be._vp(pane).span * items[pane].width()
        check(f"{pane} final block x matches viewport", abs(geo["x"] - exp_x) < 0.5 and geo["w"] > 10, f"x={geo['x']:.1f} expected {exp_x:.1f}, w={geo['w']:.1f}")

    # ---- synthetic input -------------------------------------------------------------------------------------
    lx = items["left"].mapToScene(QPointF(0, 0)).x()
    pos = QPointF(lx + items["left"].width() * 0.5, 300)
    mouse(view, QEvent.Type.MouseMove, pos)
    pump(app, 0.3)
    span0 = be.split.left.span
    wheel(view, pos, pdy=40, mods=Qt.KeyboardModifier.ControlModifier)  # Ctrl+wheel (a touchpad pinch) -> zoom in
    pump(app, 0.5)
    check("Ctrl+wheel zooms the linked panes in", be.split.left.span < span0 * 0.8 and abs(be.split.left.span - be.split.right.span) < 1e-9,
          f"span {span0:.1f} -> {be.split.left.span:.1f}, right {be.split.right.span:.1f}")
    t0_before = be.split.left.t0
    wheel(view, pos, ady=120)  # plain wheel: vertical scroll, time must not change
    pump(app, 0.3)
    check("plain wheel leaves the time range alone", abs(be.split.left.t0 - t0_before) < 1e-9)
    wheel(view, pos, ady=120, mods=Qt.KeyboardModifier.ShiftModifier)
    pump(app, 0.3)
    check("Shift+wheel pans time", abs(be.split.left.t0 - t0_before) > 0.1, f"t0 {t0_before:.2f} -> {be.split.left.t0:.2f}")
    g0 = be.split.gain["left"]
    wheel(view, pos, ady=120, mods=Qt.KeyboardModifier.AltModifier)
    pump(app, 0.3)
    check("Alt+wheel changes amplitude (gain linked)", be.split.gain["left"] > g0 and be.split.gain["right"] == be.split.gain["left"], f"gain {g0:.2f} -> {be.split.gain['left']:.2f}")
    # horizontal two-finger swipe
    t0_before = be.split.left.t0
    wheel(view, pos, pdx=60)
    pump(app, 0.3)
    check("horizontal touchpad swipe pans time", abs(be.split.left.t0 - t0_before) > 0.1, f"t0 {t0_before:.2f} -> {be.split.left.t0:.2f}")
    # drag pan
    t0_before = be.split.left.t0
    mouse(view, QEvent.Type.MouseButtonPress, pos, Qt.MouseButton.LeftButton)
    for k in range(1, 9):
        mouse(view, QEvent.Type.MouseMove, QPointF(pos.x() + 12 * k, pos.y()), Qt.MouseButton.LeftButton)
        pump(app, 0.03)
    mouse(view, QEvent.Type.MouseButtonRelease, QPointF(pos.x() + 96, pos.y()), Qt.MouseButton.LeftButton)
    pump(app, 0.3)
    check("mouse drag pans time (dragging right moves earlier)", be.split.left.t0 < t0_before, f"t0 {t0_before:.2f} -> {be.split.left.t0:.2f}")
    # independent panes
    be.setLink("time", False)
    r_before = (be.split.right.t0, be.split.right.t1)
    wheel(view, pos, pdy=40, mods=Qt.KeyboardModifier.ControlModifier)
    pump(app, 0.4)
    check("unlinked: zoom on the left does not move the right pane", (be.split.right.t0, be.split.right.t1) == r_before and be.split.left.span < (be.split.right.span),
          f"left span {be.split.left.span:.1f}, right span {be.split.right.span:.1f}")
    arr2, img2 = grab(view)
    img2.save(str(OUT / "viewer_check_2_after_input.png"))
    # labels follow the viewport: a label block in the zoomed pane must be wider than in the unzoomed one
    wl = [g for g in be._labels["left"] if g["track"] == "final"][0]["w"]
    wr = [g for g in be._labels["right"] if g["track"] == "final"][0]["w"]
    check("label block widths follow each pane's own zoom", wl > wr * 1.1, f"left {wl:.0f} px vs right {wr:.0f} px")
    be.setLink("time", True)
    pump(app, 0.4)
    check("re-linking aligns the right pane to the left", abs(be.split.right.t0 - be.split.left.t0) < 1e-9 and abs(be.split.right.span - be.split.left.span) < 1e-9)
    # extreme zoom: no fixed limit, labels stay finite
    be.set_range("left", 3935.0, 3935.0 + 16 / be.fs)
    pump(app, 0.6)
    check("zoom down to 16 samples renders", np.isfinite(items["left"].verts).all() and be.split.left.span <= 20 / be.fs, f"span {be.split.left.span*1000:.1f} ms")
    be.split.left.fit(); be.split.right.fit(); be.refresh()
    pump(app, 0.6)
    arr3, img3 = grab(view)
    img3.save(str(OUT / "viewer_check_3_full_excerpt.png"))
    check("whole excerpt (500 s) renders", int(((arr3 < 200).any(axis=2)).sum()) > 20000)
    ok = all(r[1] for r in results)
    print(f"\n{sum(r[1] for r in results)}/{len(results)} checks passed (backend {backend_name}, dpr {dpr})")
    view.close()
    return 0 if ok else 1


class Logger(QObject):
    def __init__(self):
        super().__init__()
        self.events = []

    def eventFilter(self, obj, ev):
        try:
            return self._filter(ev)
        except Exception:  # never let a logging bug take the app down
            import traceback
            traceback.print_exc()
            return False

    def _filter(self, ev):
        t = ev.type()
        n0 = len(self.events)
        if t == QEvent.Type.Wheel:
            self.events.append(dict(t="wheel", ady=ev.angleDelta().y(), adx=ev.angleDelta().x(), pdy=ev.pixelDelta().y(), pdx=ev.pixelDelta().x(),
                                    ctrl=bool(ev.modifiers() & Qt.KeyboardModifier.ControlModifier), shift=bool(ev.modifiers() & Qt.KeyboardModifier.ShiftModifier),
                                    alt=bool(ev.modifiers() & Qt.KeyboardModifier.AltModifier), phase=str(ev.phase()).split('.')[-1], source=(str(ev.pointingDevice().type()).split('.')[-1] if ev.pointingDevice() else 'none'),
                                    inverted=ev.inverted()))
        elif t == QEvent.Type.NativeGesture:
            self.events.append(dict(t="native_gesture", gesture=str(ev.gestureType()).split('.')[-1], value=float(ev.value()),
                                    source=(str(ev.pointingDevice().type()).split('.')[-1] if ev.pointingDevice() else 'none')))
        elif t in (QEvent.Type.TouchBegin, QEvent.Type.TouchUpdate, QEvent.Type.TouchEnd):
            self.events.append(dict(t="touch", kind=str(t), points=len(ev.points())))
        elif t == QEvent.Type.MouseMove and (ev.buttons() & Qt.MouseButton.LeftButton):
            self.events.append(dict(t="mouse_drag_move", x=ev.position().x()))
        elif t == QEvent.Type.MouseButtonPress:
            self.events.append(dict(t="mouse_press", button=str(ev.button())))
        if len(self.events) > n0:
            self.events[-1]["phase"] = getattr(self, "phase", "")
        return False


PHASES = [("1 按住 Alt + 鼠标滚轮（向前/向后各滚几下）", 7), ("2 先松开所有按键，然后按住鼠标左键在波形上左右拖动（拖几次）", 12)]


def run_capture(seconds):
    print('capture: building window', flush=True)
    app, view, be = make_app()
    print('capture: window shown', flush=True)
    pump(app, 1.5)
    root = view.rootObject()
    be.set_items(root.findChild(wave_item.WaveItem, "leftWave"), root.findChild(wave_item.WaveItem, "rightWave"))
    be.set_range("left", 3880, 4020)
    lg = Logger()
    lg.phase = "idle"
    view.installEventFilter(lg)
    summary = {}
    # self-test of the logger with one synthetic Ctrl+wheel (no user input needed)
    wheel(view, QPointF(300, 300), pdy=20, ady=120, mods=Qt.KeyboardModifier.ControlModifier)
    pump(app, 0.3)
    print(f"logger self-test: {'OK' if any(e['t'] == 'wheel' and e['ctrl'] for e in lg.events) else 'FAILED'} ({len(lg.events)} event(s) seen)")
    lg.events.clear()
    if seconds <= 0:
        view.close()
        return 0
    print("Guided capture: the window title shows what to do and the time left. Keep the pointer inside the window.")
    for name, secs in PHASES:
        lg.phase = name
        start, before = time.time(), len(lg.events)
        t0 = (be.split.left.t0, be.split.left.span, be.split.gain["left"])
        while time.time() - start < secs:
            view.setTitle(f"手势测试 · 现在请做：{name} · 剩余 {secs - (time.time() - start):.0f} s")
            pump(app, 0.2)
        summary[name] = dict(events=len(lg.events) - before, t0=(t0[0], be.split.left.t0), span=(t0[1], be.split.left.span), gain=(t0[2], be.split.gain["left"]))
        pump(app, 1.0)  # short pause between phases
    view.setTitle("完成")
    pump(app, 0.5)
    view.close()
    (OUT / "gesture_log.json").write_text(json.dumps(dict(events=lg.events, summary=summary), indent=1), encoding="utf-8")
    print(f"{len(lg.events)} events captured")
    for name, _ in PHASES:
        ev = [e for e in lg.events if e["phase"] == name]
        kinds = {}
        for e in ev:
            key = (e["t"], e.get("ctrl"), e.get("shift"), bool(e.get("pdy") or e.get("pdx")) if e["t"] == "wheel" else None, e.get("gesture"), e.get("source"))
            kinds[key] = kinds.get(key, 0) + 1
        sm = summary[name]
        print(f"{chr(10)}{name}: {len(ev)} events; viewer: t0 {sm['t0'][0]:.1f}->{sm['t0'][1]:.1f}, span {sm['span'][0]:.1f}->{sm['span'][1]:.1f}, gain {sm['gain'][0]:.2f}->{sm['gain'][1]:.2f}")
        for k, n in sorted(kinds.items(), key=lambda kv: -kv[1])[:6]:
            print(f"   {n:4d} x {k[0]} ctrl={k[1]} shift={k[2]} pixel_delta={k[3]} gesture={k[4]} source={k[5]}")
    return 0


if __name__ == "__main__":
    sys.exit(run_check() if mode == "check" else run_capture(float(sys.argv[2]) if len(sys.argv) > 2 else 25.0))
