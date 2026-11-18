import sys, time, numpy as np
sys.path.insert(0, 'spikes')
from PyQt6 import QtCore
from PyQt6.QtQuick import QQuickWindow
from PyQt6.QtGui import QGuiApplication, QColor
import qml_render_bench as b

pn = []
orig = b.WaveItem.updatePaintNode
def timed(self, old, data):
    a = time.perf_counter(); r = orig(self, old, data); pn.append((time.perf_counter() - a) * 1e3); return r
b.WaveItem.updatePaintNode = timed

class D(QtCore.QObject):
    def __init__(s, win, item, ch, px, frames=200):
        super().__init__(); s.win, s.item, s.ch, s.px, s.frames, s.n, s.sw, s.last = win, item, ch, px, frames, 0, [], None
        s.rng = np.random.default_rng(0); s.plo = s.rng.normal(-30, 5, (ch, px)).astype(np.float32)
        win.frameSwapped.connect(s.on, QtCore.Qt.ConnectionType.QueuedConnection)
    @QtCore.pyqtSlot()
    def on(s):
        now = time.perf_counter()
        if s.last: s.sw.append((now - s.last) * 1e3)
        s.last = now; s.step()
    def step(s):
        s.item.set_vertices(b.build_vertices(s.plo + s.n * 0.01, s.plo + 40, 1400, 900)); s.n += 1
        if s.n == s.frames:
            sw = np.array(s.sw[30:]); p = np.array(pn[30:])
            print(f"ch={s.ch:<3} px={s.px:<5} vertices={s.item.verts.shape[0]*s.item.verts.shape[1]:>7}  frame median {np.median(sw):7.1f} ms  updatePaintNode median {np.median(p):6.2f} ms")
            QGuiApplication.quit()

ch, px = int(sys.argv[1]), int(sys.argv[2])
app = QGuiApplication(sys.argv)
win = QQuickWindow(); win.resize(1400, 900); win.setColor(QColor("white"))
item = b.WaveItem(win.contentItem()); item.setWidth(1400); item.setHeight(900); win.show()
d = D(win, item, ch, px); QtCore.QTimer.singleShot(800, d.step); QtCore.QTimer.singleShot(60000, app.quit); app.exec()
