import sys, time, numpy as np
sys.path.insert(0, 'spikes')
from PyQt6 import QtCore
from PyQt6.QtQuick import QQuickWindow
from PyQt6.QtGui import QGuiApplication, QColor
import qml_render_bench as b

app = QGuiApplication(sys.argv)
win = QQuickWindow(); win.resize(1400, 900); win.setColor(QColor("white"))
item = b.WaveItem(win.contentItem()); item.setWidth(1400); item.setHeight(900); win.show()
t = {}; rec = {k: [] for k in ("sync", "render_submit", "swap_to_swap", "paintnode")}
DC = QtCore.Qt.ConnectionType.DirectConnection
orig = b.WaveItem.updatePaintNode
def timed(self, old, data):
    a = time.perf_counter(); r = orig(self, old, data); rec["paintnode"].append((time.perf_counter() - a) * 1e3); return r
b.WaveItem.updatePaintNode = timed
win.beforeSynchronizing.connect(lambda: t.__setitem__("bs", time.perf_counter()), DC)
win.afterSynchronizing.connect(lambda: rec["sync"].append((time.perf_counter() - t["bs"]) * 1e3), DC)
win.beforeRendering.connect(lambda: t.__setitem__("br", time.perf_counter()), DC)
win.afterRenderPassRecording.connect(lambda: rec["render_submit"].append((time.perf_counter() - t["br"]) * 1e3), DC)
last = {"v": None}
def swapped():
    n = time.perf_counter()
    if last["v"]: rec["swap_to_swap"].append((n - last["v"]) * 1e3)
    last["v"] = n
win.frameSwapped.connect(swapped, DC)
rng = np.random.default_rng(0); ch, px = int(sys.argv[1]), int(sys.argv[2]); n = [0]
plo = rng.normal(-30, 5, (ch, px)).astype(np.float32)
def step():
    item.set_vertices(b.build_vertices(plo + n[0] * 0.01, plo + 40, 1400, 900)); n[0] += 1
    if n[0] == 150:
        for k, v in rec.items():
            v = np.array(v[10:] or [0]); print(f"{k:<14} median {np.median(v):7.2f} ms   p95 {np.percentile(v,95):7.2f} ms   n={len(v)}")
        print("vertices", len(item.verts)); app.quit()
tm = QtCore.QTimer(); tm.setInterval(0); tm.timeout.connect(step); QtCore.QTimer.singleShot(800, tm.start); app.exec()
